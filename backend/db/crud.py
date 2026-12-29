from sqlmodel import Session, select, func
from sqlalchemy import case
from backend.db.models import User, Email, ExtractedInfoDB
import json
from datetime import datetime, timedelta, timezone
from backend.rag.chunking import is_reply, thread_key
from backend.timeutils import as_utc, to_ist  # to_ist is re-exported for the API

# Statuses that end processing. Anything else (no row, or "error") is retried.
TERMINAL_STATUSES = ["verified", "failed_validation", "failed_error"]
MAX_PIPELINE_ATTEMPTS = 3


def get_or_create_user(session: Session, email: str, name: str = None) -> User:
    statement = select(User).where(User.email == email)
    existing_user = session.exec(statement).first()
    if existing_user:
        return existing_user

    user = User(email=email, name=name)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def is_duplicate_email(session: Session, gmail_message_id: str) -> bool:
    statement = select(Email).where(Email.gmail_message_id == gmail_message_id)
    return session.exec(statement).first() is not None


def save_email(session: Session, raw_email, user_id: int) -> Email:
    email_row = Email(
        gmail_message_id=raw_email.gmail_message_id,
        user_id=user_id,
        subject=raw_email.subject,
        body=raw_email.body,
        received_at=as_utc(raw_email.received_at),
    )
    session.add(email_row)
    session.commit()
    session.refresh(email_row)
    return email_row


def get_extraction(session: Session, email_id: int) -> ExtractedInfoDB | None:
    statement = select(ExtractedInfoDB).where(ExtractedInfoDB.email_id == email_id)
    return session.exec(statement).first()


def save_extraction_result(session: Session, email_id: int, result: dict) -> ExtractedInfoDB:
    info = result["extracted_info"]

    # Reuse the row left by an earlier failed attempt, so each email has one row.
    extraction_row = get_extraction(session, email_id) or ExtractedInfoDB(email_id=email_id)
    extraction_row.category = info.category.value if info.category else None
    extraction_row.deadline = as_utc(info.deadline)
    extraction_row.company_name = info.company_name
    extraction_row.role = info.job_role
    extraction_row.eligibility = info.eligibility
    extraction_row.apply_link = info.apply_link
    extraction_row.summary = info.summary
    extraction_row.action_items = json.dumps(info.action_items) if info.action_items else None
    extraction_row.confidence_score = info.confidence_score
    extraction_row.processing_status = result.get("processing_status")
    extraction_row.retry_count = result.get("retry_count", 0)

    session.add(extraction_row)
    session.commit()
    session.refresh(extraction_row)
    return extraction_row


# Everything the LLM worked out from the email text. Attempts and dates belong to each copy.
COPIED_FIELDS = ("category", "deadline", "company_name", "role", "eligibility", "apply_link",
                 "summary", "action_items", "confidence_score", "processing_status")


def reuse_extraction(session: Session, email_row: Email) -> ExtractedInfoDB | None:
    """TNP sends one email to many students. If another account already has the identical email
    (same subject, body and time), copies that result instead of asking the LLM again.
    Safe for privacy: the LLM saw only these three fields, and this user has the same ones."""
    twin = session.exec(
        select(ExtractedInfoDB)
        .join(Email, Email.id == ExtractedInfoDB.email_id)
        .where(
            Email.received_at == email_row.received_at,
            Email.subject == email_row.subject,
            Email.body == email_row.body,
            Email.id != email_row.id,
            ExtractedInfoDB.processing_status == "verified",
        )
        .order_by(ExtractedInfoDB.id)
    ).first()
    if twin is None:
        return None

    extraction_row = get_extraction(session, email_row.id) or ExtractedInfoDB(email_id=email_row.id)
    for name in COPIED_FIELDS:
        setattr(extraction_row, name, getattr(twin, name))
    session.add(extraction_row)
    session.commit()
    session.refresh(extraction_row)
    return extraction_row


def record_failure(session: Session, email_id: int) -> ExtractedInfoDB:
    # The pipeline raised (LLM error, bad JSON, ...). Count the attempt and give up
    # after MAX_PIPELINE_ATTEMPTS, so a broken email is not retried every 5 minutes forever.
    extraction_row = get_extraction(session, email_id) or ExtractedInfoDB(email_id=email_id, retry_count=0)
    extraction_row.retry_count += 1
    if extraction_row.retry_count >= MAX_PIPELINE_ATTEMPTS:
        extraction_row.processing_status = "failed_error"
    else:
        extraction_row.processing_status = "error"

    session.add(extraction_row)
    session.commit()
    session.refresh(extraction_row)
    return extraction_row


def verified_notices_query(user_id: int, *columns):
    return (
        select(*(columns or (Email, ExtractedInfoDB)))
        .select_from(Email)
        .join(ExtractedInfoDB, ExtractedInfoDB.email_id == Email.id)
        .where(ExtractedInfoDB.processing_status == "verified")
        .where(Email.user_id == user_id)
    )


def get_verified_notices(session: Session, user_id: int, limit: int = 20, offset: int = 0,
                         category: str | None = None, q: str | None = None, sort: str = "received"):
    statement = verified_notices_query(user_id)

    if category:
        statement = statement.where(ExtractedInfoDB.category == category)
    if q:
        pattern = f"%{q}%"
        statement = statement.where(
            Email.subject.ilike(pattern)
            | ExtractedInfoDB.summary.ilike(pattern)
            | ExtractedInfoDB.company_name.ilike(pattern)
        )

    if sort == "deadline":
        # Upcoming deadlines first (soonest on top), then everything else, newest first.
        now = datetime.now(timezone.utc)  # aware, so Postgres does not guess the timezone
        is_upcoming = case((ExtractedInfoDB.deadline >= now, 0), else_=1)
        upcoming_deadline = case((ExtractedInfoDB.deadline >= now, ExtractedInfoDB.deadline), else_=None)
        statement = statement.order_by(is_upcoming, upcoming_deadline, Email.received_at.desc())
    else:
        statement = statement.order_by(Email.received_at.desc())

    statement = statement.order_by(Email.id.desc()).offset(offset).limit(limit)
    return session.exec(statement).all()


def get_notice_stats(session: Session, user_id: int) -> dict:
    now = datetime.now(timezone.utc)
    week_ago, week_ahead = now - timedelta(days=7), now + timedelta(days=7)

    def count(*conditions):
        statement = verified_notices_query(user_id, func.count(Email.id)).where(*conditions)
        return session.exec(statement).one()

    return {
        "total": count(),
        "new_this_week": count(Email.received_at >= week_ago),
        "deadlines_next_7_days": count(ExtractedInfoDB.deadline >= now, ExtractedInfoDB.deadline <= week_ahead),
    }


def get_latest_received_at(session: Session, user_id: int) -> datetime | None:
    statement = select(func.max(Email.received_at)).where(Email.user_id == user_id)
    result = session.exec(statement).first()
    return as_utc(result)


def threads_to_ask_about(session: Session, user_id: int, since: datetime) -> set[str]:
    """Newest email of each recent thread where only replies are saved, not the original.
    Returns Gmail ids. One per thread, so the user is asked once and not on every reply."""
    rows = session.exec(
        select(Email.gmail_message_id, Email.subject, Email.received_at)
        .where(Email.user_id == user_id).order_by(Email.received_at, Email.id)
    ).all()
    has_original = {thread_key(subject) for _, subject, _ in rows if not is_reply(subject)}
    newest = {thread_key(subject): (message_id, received_at) for message_id, subject, received_at in rows}
    return {
        message_id for key, (message_id, received_at) in newest.items()
        if key and key not in has_original and as_utc(received_at) >= since
    }


def get_saved_gmail_ids(session: Session, user_id: int) -> set[str]:
    return set(session.exec(select(Email.gmail_message_id).where(Email.user_id == user_id)).all())


def get_stuck_emails(session: Session, user_id: int) -> list[Email]:
    statement = (
        select(Email)
        .outerjoin(ExtractedInfoDB, Email.id == ExtractedInfoDB.email_id)
        .where(
            Email.user_id == user_id,
            (ExtractedInfoDB.id == None) |
            (~ExtractedInfoDB.processing_status.in_(TERMINAL_STATUSES))
        )
        .order_by(Email.received_at.desc())      # newest first: old deadlines matter least
    )
    return session.exec(statement).all()
