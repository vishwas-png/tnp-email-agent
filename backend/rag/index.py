from sqlalchemy import delete, exists
from sqlmodel import Session, select

from backend.db.models import Email, ExtractedInfoDB, NoticeChunk
from backend.rag import embedder
from backend.rag.chunking import chunk_notice

EMAILS_PER_BATCH = 32


def notices_without_vectors(session: Session, user_id: int, limit: int):
    has_vectors = exists().where(
        NoticeChunk.email_id == Email.id, NoticeChunk.model == embedder.MODEL_NAME
    )
    return session.exec(
        select(Email, ExtractedInfoDB)
        .join(ExtractedInfoDB, ExtractedInfoDB.email_id == Email.id)
        .where(Email.user_id == user_id, ExtractedInfoDB.processing_status == "verified", ~has_vectors)
        .order_by(Email.id)
        .limit(limit)
    ).all()


def embed_missing(session: Session, user_id: int) -> int:
    """Embeds every verified notice that has no vectors yet. The same call covers new
    emails, emails whose embedding failed last time, the first backfill, and a model change."""
    done = 0
    while rows := notices_without_vectors(session, user_id, EMAILS_PER_BATCH):
        chunks = [
            NoticeChunk(email_id=email.id, chunk_index=i, content=content, model=embedder.MODEL_NAME)
            for email, extraction in rows
            for i, content in enumerate(chunk_notice(email, extraction))
        ]
        for chunk, vector in zip(chunks, embedder.embed_texts([c.content for c in chunks]), strict=True):
            chunk.embedding = vector

        # Vectors from an older model cannot be compared with new ones, so replace them.
        session.execute(delete(NoticeChunk).where(NoticeChunk.email_id.in_([email.id for email, _ in rows])))
        session.add_all(chunks)
        session.commit()
        done += len(rows)
    return done
