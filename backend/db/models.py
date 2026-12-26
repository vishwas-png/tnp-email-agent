from sqlmodel import SQLModel, Field
from sqlalchemy import Column, DateTime, UniqueConstraint
from pgvector.sqlalchemy import Vector
from typing import Optional
from datetime import datetime, timezone


def utc_column(nullable=True):
    # timestamptz in Postgres: the DB stores an exact instant, so there is no
    # "naive or UTC?" guessing. (SQLite has no timezone type; as_utc() covers it.)
    return Field(default=None, sa_column=Column(DateTime(timezone=True), nullable=nullable))


class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: str = Field(unique=True)
    name: Optional[str] = None
    token_json: Optional[str] = None    # Fernet-encrypted Google token


class Email(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    gmail_message_id: str = Field(unique=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    subject: Optional[str] = None
    body: Optional[str] = None
    received_at: datetime = utc_column(nullable=False)


class ExtractedInfoDB(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email_id: int = Field(foreign_key="email.id", unique=True)   # one extraction per email
    category: Optional[str] = None
    deadline: Optional[datetime] = utc_column()
    company_name: Optional[str] = None
    role: Optional[str] = None
    eligibility: Optional[str] = None
    apply_link: Optional[str] = None
    summary: Optional[str] = None
    action_items: Optional[str] = None
    confidence_score: Optional[float] = None
    processing_status: Optional[str] = None
    retry_count: int = 0
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class NoticeChunk(SQLModel, table=True):
    # A searchable piece of one notice. Derived data: it can always be rebuilt from Email.
    # There is no user_id here; ownership comes from the email, so it cannot disagree.
    __tablename__ = "notice_chunk"
    __table_args__ = (UniqueConstraint("email_id", "chunk_index"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    email_id: int = Field(foreign_key="email.id", ondelete="CASCADE")
    chunk_index: int
    content: str
    embedding: list[float] = Field(sa_column=Column(Vector(384), nullable=False))  # size of bge-small
    model: str      # vectors from different models cannot be compared


class PushSubscriptionDB(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    # endpoint identifies one browser on one device
    endpoint: str = Field(unique=True)
    p256dh: str
    auth: str
