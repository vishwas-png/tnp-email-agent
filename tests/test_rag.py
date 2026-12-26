from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlmodel import select

from backend import pipeline
from backend.db.models import Email, ExtractedInfoDB, NoticeChunk
from backend.rag import embedder
from backend.rag.chunking import CHUNK_CHARS, chunk_notice, split_text, thread_key
from backend.rag.index import embed_missing
from backend.rag.search import SearchFilters, escape_like, limit_threads, list_matching, merge
from tests.conftest import make_user

NOW = datetime(2026, 1, 5, tzinfo=timezone.utc)


def add_notice(session, user, msg_id, subject="Acme | SDE", body="Apply now", status="verified",
               company="Acme", deadline=None, received_at=NOW):
    email = Email(gmail_message_id=msg_id, user_id=user.id, subject=subject, body=body, received_at=received_at)
    session.add(email)
    session.commit()
    session.add(ExtractedInfoDB(email_id=email.id, company_name=company, category="placement",
                                deadline=deadline, summary="s", processing_status=status))
    session.commit()
    return email


# --- chunking ---

def test_short_reply_keeps_subject_and_company():
    email = SimpleNamespace(subject="Re: RE: Acme | SDE", body="PFA the shortlist")
    chunks = chunk_notice(email, SimpleNamespace(company_name="Acme", role=None))
    assert chunks == ["Subject: Acme | SDE\nCompany: Acme\nPFA the shortlist"]


def test_empty_body_still_gives_one_chunk():
    # Otherwise the notice would look "not embedded yet" forever.
    email = SimpleNamespace(subject=None, body=None)
    assert len(chunk_notice(email, SimpleNamespace(company_name=None, role=None))) == 1


def test_long_text_is_split_without_losing_words():
    words = [f"word{i}" for i in range(1000)]
    pieces = split_text(" ".join(words))
    assert len(pieces) > 1 and all(len(p) <= CHUNK_CHARS for p in pieces)
    assert set(words) <= set(" ".join(pieces).split())


def test_text_without_spaces_still_splits():
    assert all(len(p) <= CHUNK_CHARS for p in split_text("x" * 5000))


def test_reply_and_original_share_a_thread():
    assert thread_key("Re: Fwd:  Acme | SDE") == thread_key("acme | sde")


# --- indexing ---

def test_embeds_only_verified_notices_and_only_once(session, user, fake_embeddings):
    good = add_notice(session, user, "m1")
    add_notice(session, user, "m2", status="failed_validation")
    assert embed_missing(session, user.id) == 1
    assert embed_missing(session, user.id) == 0
    assert [c.email_id for c in session.exec(select(NoticeChunk)).all()] == [good.id]
    assert len(fake_embeddings) == 1


def test_changing_the_model_replaces_old_vectors(session, user, monkeypatch):
    add_notice(session, user, "m1")
    embed_missing(session, user.id)
    monkeypatch.setattr(embedder, "MODEL_NAME", "new-model")
    assert embed_missing(session, user.id) == 1
    assert [c.model for c in session.exec(select(NoticeChunk)).all()] == ["new-model"]


def test_embedding_failure_does_not_stop_the_pipeline_and_is_retried(session, user, monkeypatch):
    add_notice(session, user, "m1")
    with monkeypatch.context() as m:
        m.setattr(embedder, "embed_texts", lambda texts: 1 / 0)
        pipeline.index_for_search(session, user)    # must not raise
    assert session.exec(select(NoticeChunk)).all() == []
    pipeline.index_for_search(session, user)
    assert len(session.exec(select(NoticeChunk)).all()) == 1


# --- search (the vector and keyword SQL needs Postgres, so it is not covered here) ---

def test_filter_search_never_returns_another_users_notices(session, user):
    other = make_user(session, "other@example.com")
    mine = add_notice(session, user, "m1")
    add_notice(session, other, "m2")
    result = list_matching(session, user.id, SearchFilters(company="acme"), k=8)
    assert [h.email.id for h in result.hits] == [mine.id]


def test_filters_cannot_carry_a_user_id():
    assert not hasattr(SearchFilters(user_id=2), "user_id")


def test_deadline_list_shows_each_thread_once_soonest_first(session, user):
    add_notice(session, user, "m1", subject="Late", deadline=NOW + timedelta(days=5))
    add_notice(session, user, "m2", subject="Soon", deadline=NOW + timedelta(days=1))
    newest = add_notice(session, user, "m3", subject="Re: Soon", deadline=NOW + timedelta(days=2),
                        received_at=NOW + timedelta(hours=1))
    add_notice(session, user, "m4", subject="No deadline")
    result = list_matching(session, user.id, SearchFilters(deadline_from=NOW), k=8)
    assert [h.email.subject for h in result.hits] == ["Re: Soon", "Late"]
    assert result.hits[0].email.id == newest.id and result.total == 2


def test_like_wildcards_are_escaped():
    assert escape_like("100%_a\\b") == r"100\%\_a\\b"


def row(email_id, subject="s", score=0.5):
    return SimpleNamespace(id=email_id, subject=subject), SimpleNamespace(), f"chunk {email_id}", score


def test_notice_found_by_both_searches_ranks_first():
    hits = merge({"vector": [row(1), row(2)], "keyword": [row(3), row(2)]})
    assert hits[0].email.id == 2


def test_long_notice_is_not_boosted_by_its_many_chunks():
    hits = merge({"vector": [row(1), row(2), row(2), row(2)]})
    assert [h.email.id for h in hits] == [1, 2]


def test_one_busy_thread_cannot_fill_every_slot():
    hits = merge({"vector": [row(1, "Acme"), row(2, "Re: Acme"), row(3, "Re: Acme"), row(4, "Other")]})
    assert [h.email.id for h in limit_threads(hits, 2)] == [1, 2, 4]
