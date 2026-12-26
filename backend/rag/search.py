"""Finds the notices that answer a question. Needs Postgres (pgvector + full-text search)."""
import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import case, func, literal_column, or_
from sqlmodel import Session, select

from backend.db.crud import verified_notices_query
from backend.db.models import Email, ExtractedInfoDB, NoticeChunk
from backend.rag import embedder
from backend.rag.chunking import thread_key
from backend.timeutils import as_utc

CANDIDATES = 40         # chunks taken from each search before merging
RRF_K = 60              # standard constant for reciprocal rank fusion
MAX_PER_THREAD = 2      # one busy thread must not fill every slot

# The saved category is often wrong ("6m intern + ppo" saved as general_notice),
# so the subject line can also qualify a notice. Postgres regex: \m \M = word edges.
CATEGORY_SUBJECT_HINTS = {
    "internship": r"\mintern|\mco-?op\M|\m\d+\s*-?\s*m(onths?)?\M",
    "placement": r"\mfte\M|\mppo\M|full.?time|\mplacement|graduate engineer",
}


class SearchFilters(BaseModel):
    """The only things the LLM may choose. user_id is deliberately not here."""
    category: Literal["placement", "internship", "general_notice"] | None = None
    company: str | None = None
    deadline_from: datetime | None = None
    deadline_to: datetime | None = None
    received_from: datetime | None = None
    received_to: datetime | None = None


@dataclass
class Hit:
    email: Email
    extraction: ExtractedInfoDB
    score: float = 0.0
    similarity: float | None = None     # cosine, only when the vector search found it
    passages: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    hits: list[Hit]
    total: int | None = None    # all matches; only known when there is no search text
    without_deadline: int = 0   # threads a deadline filter could not judge


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def filter_conditions(filters: SearchFilters) -> list:
    conditions = []
    if filters.category:
        condition = ExtractedInfoDB.category == filters.category
        hint = CATEGORY_SUBJECT_HINTS.get(filters.category)
        conditions.append(or_(condition, Email.subject.op("~*")(hint)) if hint else condition)
    if filters.company:
        pattern = f"%{escape_like(filters.company.strip())}%"
        conditions.append(or_(ExtractedInfoDB.company_name.ilike(pattern, escape="\\"),
                              Email.subject.ilike(pattern, escape="\\")))
    for column, low, high in (
        (ExtractedInfoDB.deadline, filters.deadline_from, filters.deadline_to),
        (Email.received_at, filters.received_from, filters.received_to),
    ):
        if low:
            conditions.append(column >= low)
        if high:
            conditions.append(column <= high)
    return conditions


def list_matching(session: Session, user_id: int, filters: SearchFilters, k: int) -> SearchResult:
    """No search text ("which internships are open"): a plain filter query, not a similarity guess."""
    by_deadline = bool(filters.deadline_from or filters.deadline_to)
    # Deadlines are checked below, after finding each thread's newest one. Checking them in SQL
    # would match the first email's old date even when a later reply extended it.
    other_filters = filters.model_copy(update={"deadline_from": None, "deadline_to": None})
    rows = session.exec(
        verified_notices_query(user_id).where(*filter_conditions(other_filters))
        .order_by(Email.received_at.desc(), Email.id.desc())
    ).all()

    without_deadline = 0
    if by_deadline or not filters.company:  # for one company every update matters
        newest = {}
        for email, extraction in rows:
            key = thread_key(email.subject)
            if key not in newest or (by_deadline and newest[key][1].deadline is None and extraction.deadline):
                newest[key] = (email, extraction)
        rows = list(newest.values())
    if by_deadline:
        without_deadline = sum(extraction.deadline is None for _, extraction in rows)
        low, high = as_utc(filters.deadline_from), as_utc(filters.deadline_to)
        rows = [
            (email, extraction) for email, extraction in rows
            if (deadline := as_utc(extraction.deadline))
            and (low is None or deadline >= low) and (high is None or deadline <= high)
        ]
        rows.sort(key=lambda row: row[1].deadline)
    # One company's updates need the full text: a summary can lose "starts at 3:15" or a new date.
    return SearchResult([Hit(e, x, passages=[e.body or ""] if filters.company else []) for e, x in rows[:k]],
                        total=len(rows), without_deadline=without_deadline)


def vector_candidates(session, user_id, conditions, query):
    distance = NoticeChunk.embedding.cosine_distance(embedder.embed_query(query))
    return session.exec(
        chunk_query(user_id, conditions, Email, ExtractedInfoDB, NoticeChunk.content, (1 - distance).label("score"))
        .where(NoticeChunk.model == embedder.MODEL_NAME)
        .order_by(distance, NoticeChunk.id).limit(CANDIDATES)
    ).all()


def keyword_candidates(session, user_id, conditions, query):
    """Scores a chunk by the query words it contains, where a rare word ("jhansi") counts
    far more than a common one ("students"). Postgres' own ts_rank has no such weighting."""
    english = literal_column("'english'::regconfig")
    words = session.exec(select(func.unnest(func.tsvector_to_array(func.to_tsvector(english, query))))).all()
    if not words:
        return []       # only stop words, e.g. "what is the"

    document = func.to_tsvector(english, NoticeChunk.content)
    # The words are already stemmed, so 'simple' stops Postgres stemming them twice.
    has_word = [document.op("@@")(func.plainto_tsquery(literal_column("'simple'::regconfig"), w)) for w in words]
    total, *counts = session.exec(
        chunk_query(user_id, [], func.count(), *(func.count().filter(match) for match in has_word))
    ).one()
    score = sum(
        case((match, math.log((total + 1) / (count + 1))), else_=0.0) for match, count in zip(has_word, counts)
    )
    return session.exec(
        chunk_query(user_id, conditions, Email, ExtractedInfoDB, NoticeChunk.content, score.label("score"))
        .where(or_(*has_word))
        .order_by(score.desc(), NoticeChunk.id).limit(CANDIDATES)
    ).all()


def chunk_query(user_id, conditions, *columns):
    return (
        verified_notices_query(user_id, *columns)
        .join(NoticeChunk, NoticeChunk.email_id == Email.id)
        .where(*conditions)
    )


def merge(ranked_lists: dict[str, list]) -> list[Hit]:
    """Reciprocal rank fusion: each list gives 1 / (60 + position). It uses positions only,
    because a cosine similarity and a keyword score are not on the same scale."""
    hits: dict[int, Hit] = {}
    for name, rows in ranked_lists.items():
        seen = set()
        for email, extraction, content, score in rows:
            hit = hits.setdefault(email.id, Hit(email, extraction))
            if content not in hit.passages:
                hit.passages.append(content)
            if email.id in seen:
                continue        # only an email's best chunk counts in each list
            seen.add(email.id)
            hit.score += 1 / (RRF_K + len(seen))
            if name == "vector":
                hit.similarity = float(score)
    return sorted(hits.values(), key=lambda h: (-h.score, -h.email.id))


def limit_threads(hits: list[Hit], per_thread: int) -> list[Hit]:
    counts, kept = {}, []
    for hit in hits:
        key = thread_key(hit.email.subject)
        counts[key] = counts.get(key, 0) + 1
        if counts[key] <= per_thread:
            kept.append(hit)
    return kept


def search_notices(session: Session, user_id: int, query: str = "", filters: SearchFilters | None = None,
                   k: int = 8, modes: tuple[str, ...] = ("vector", "keyword")) -> SearchResult:
    filters = filters or SearchFilters()
    query = query.strip()
    if not query:
        return list_matching(session, user_id, filters, k)

    conditions = filter_conditions(filters)
    searches = {"vector": vector_candidates, "keyword": keyword_candidates}
    hits = merge({mode: searches[mode](session, user_id, conditions, query) for mode in modes})
    if not filters.company:
        hits = limit_threads(hits, MAX_PER_THREAD)
    return SearchResult(hits[:k])
