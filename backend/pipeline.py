from datetime import datetime, timezone, timedelta
import groq
from sqlmodel import Session, select

from backend.gmail.fetch import fetch_tnp_emails
from backend.graph.graph import workflow
from backend.db.database import create_db_and_tables, engine, pipeline_lock
from backend.db.models import User
from backend.schemas.models import RawEmail
from backend.db.crud import (
    is_duplicate_email,
    save_email,
    save_extraction_result,
    record_failure,
    reuse_extraction,
    get_latest_received_at,
    get_stuck_emails,
)
from backend.timeutils import as_utc, to_ist
from backend.notification.push import send_push_notification
from backend.auth.gmail_auth import get_gmail_service
from backend.rag.index import embed_missing

# Only notify about emails that arrived recently. Stops a first sync, or a run
# after the scheduler was down, from sending a burst of old notifications.
NOTIFY_WINDOW = timedelta(hours=1)
PUSH_BODY_MAX_CHARS = 100   # keep lock-screen text short

# The LLM service or our key is the problem, not the email.
LLM_UNAVAILABLE = (groq.RateLimitError, groq.APIConnectionError, groq.InternalServerError,
                   groq.AuthenticationError, groq.PermissionDeniedError)


# Logs use ids, never subjects or addresses: on GitHub Actions they are public.

def notify_if_verified(session, user, extraction_row, email_row):
    if extraction_row.processing_status != "verified":
        return False
    if as_utc(email_row.received_at) < datetime.now(timezone.utc) - NOTIFY_WINDOW:
        return False

    title = extraction_row.company_name or "New TNP Notice"
    if extraction_row.deadline:
        body = f"Deadline: {to_ist(extraction_row.deadline).strftime('%b %d, %I:%M %p')} IST"
    else:
        body = (extraction_row.summary or "")[:PUSH_BODY_MAX_CHARS]
    send_push_notification(session, user.id, title, body)
    return True


def process_email(session, user, email_row, raw_email):
    extraction_row = reuse_extraction(session, email_row)
    if extraction_row:
        print(f"Email {email_row.id} reused: same email already read for another account")
    else:
        try:
            result = workflow.invoke({"raw_email": raw_email})
        except LLM_UNAVAILABLE:
            # Nothing is wrong with this email, so it must not use up one of its attempts.
            # The next email would hit the same problem, so the caller stops this user's run.
            raise
        except Exception as e:
            failure = record_failure(session, email_row.id)
            print(f"Email {email_row.id} failed (attempt {failure.retry_count}): {type(e).__name__}")
            return
        extraction_row = save_extraction_result(session, email_row.id, result)
        print(f"Email {email_row.id} saved: {extraction_row.processing_status}")

    try:
        notify_if_verified(session, user, extraction_row, email_row)
    except Exception as e:
        print(f"Notify failed for email {email_row.id}: {type(e).__name__}")


def process_user(session, user):
    service = get_gmail_service(user.email)

    # Read this list first, so an email that fails in pass 1 is not retried in the same run.
    stuck_emails = get_stuck_emails(session, user_id=user.id)

    # Pass 1: new emails since the newest one we have saved (the bookmark). They go first,
    # so a backlog cannot use up the LLM quota before today's notices are read.
    latest = get_latest_received_at(session, user_id=user.id)
    for raw_email in fetch_tnp_emails(service, after=latest):
        if is_duplicate_email(session, raw_email.gmail_message_id):
            continue
        email_row = save_email(session, raw_email, user_id=user.id)
        process_email(session, user, email_row, raw_email)

    # Pass 2: saved emails whose processing crashed or never finished.
    for email_row in stuck_emails:
        raw_email = RawEmail(
            gmail_message_id=email_row.gmail_message_id,
            subject=email_row.subject or "",
            body=email_row.body or "",
            received_at=as_utc(email_row.received_at),
        )
        print(f"Retrying stuck email {email_row.id}")
        process_email(session, user, email_row, raw_email)


def index_for_search(session, user):
    # Search is an extra: if embedding fails, the notice is already saved and notified.
    # Notices without vectors are picked up again on the next run.
    try:
        embed_missing(session, user.id)
    except Exception as e:
        session.rollback()
        print(f"Search indexing failed, will retry next run: {type(e).__name__}")


def run_pipeline() -> int:
    """Processes every user once. Returns how many users had to be skipped."""
    create_db_and_tables()
    with pipeline_lock() as locked:
        if not locked:
            print("Another pipeline run is in progress, nothing to do.")
            return 0
        return process_all_users()


def process_all_users() -> int:
    skipped = 0
    with Session(engine) as session:
        users = session.exec(select(User)).all()
        for user in users:
            # One user's failure (revoked token, Gmail outage) must not stop the others.
            try:
                process_user(session, user)
            except groq.RateLimitError:
                # Only this user stops: the next one may still get free copies of emails read already.
                session.rollback()
                print(f"LLM limit reached for user {user.id}; the next run continues with the remaining emails.")
            except Exception as e:
                session.rollback()
                skipped += 1
                print(f"Skipping user {user.id}: {type(e).__name__}")
            index_for_search(session, user)
    return skipped
