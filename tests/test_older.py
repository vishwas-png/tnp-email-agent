from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError
from sqlmodel import select

from backend.api import main
from backend.auth.jwt_handler import create_access_token
from backend.db.crud import get_latest_received_at, get_stuck_emails, threads_to_ask_about
from backend.db.database import get_session
from backend.db.models import Email
from backend.schemas.models import RawEmail
from backend.timeutils import as_utc
from tests.conftest import make_user
from tests.test_rag import add_notice

NOW = datetime.now(timezone.utc)


@pytest.fixture
def client(session, user, monkeypatch):
    main.app.dependency_overrides[get_session] = lambda: session
    monkeypatch.setattr(main, "get_gmail_service", lambda email: None)
    c = TestClient(main.app)
    c.cookies.set("access_token", create_access_token(user.email))
    yield c
    main.app.dependency_overrides.clear()


def test_asks_once_per_recent_thread_without_its_original(session, user):
    add_notice(session, user, "r1", subject="Re: Acme", received_at=NOW - timedelta(days=2))
    add_notice(session, user, "r2", subject="Re: Acme", received_at=NOW - timedelta(days=1))
    add_notice(session, user, "o", subject="Globex", received_at=NOW - timedelta(days=3))
    add_notice(session, user, "r3", subject="Re: Globex", received_at=NOW)
    add_notice(session, user, "old", subject="Re: Initech", received_at=NOW - timedelta(days=60))
    assert threads_to_ask_about(session, user.id, since=NOW - timedelta(days=21)) == {"r2"}


def test_loading_saves_emails_for_the_next_pipeline_run(client, session, user, monkeypatch):
    add_notice(session, user, "r1", subject="Re: Acme", received_at=NOW)
    assert client.get("/notices").json()["items"][0]["older_missing"] is True
    original = RawEmail(gmail_message_id="o1", subject="Acme", body="b", received_at=NOW - timedelta(days=90))
    monkeypatch.setattr(main, "fetch_older_emails", lambda service, subject, known: [original])

    assert client.post("/notices/r1/older").json() == {"found": 1}
    assert [e.gmail_message_id for e in get_stuck_emails(session, user.id)] == ["o1"]
    assert as_utc(get_latest_received_at(session, user.id)) == NOW      # the bookmark did not move back
    assert client.get("/notices").json()["items"][0]["older_missing"] is False


def test_cannot_use_another_users_notice(client, session):
    add_notice(session, make_user(session, "other@example.com"), "theirs", subject="Re: Acme")
    assert client.post("/notices/theirs/older").status_code == 404


def test_expired_gmail_access_asks_to_log_in_again(client, session, user, monkeypatch):
    add_notice(session, user, "r1", subject="Re: Acme", received_at=NOW)

    def expired(*args):
        raise RefreshError("expired")

    monkeypatch.setattr(main, "fetch_older_emails", expired)
    response = client.post("/notices/r1/older")
    assert response.status_code == 409 and "log in again" in response.json()["detail"]
    assert len(session.exec(select(Email)).all()) == 1
