from sqlmodel import SQLModel, Field
from sqlalchemy import Column, DateTime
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


class PushSubscriptionDB(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    # endpoint identifies one browser on one device
    endpoint: str = Field(unique=True)
    p256dh: str
    auth: str
