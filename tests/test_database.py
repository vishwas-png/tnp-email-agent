import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from sqlmodel import Session, select

from backend.auth.encrypt import encrypt_token, decrypt_token
from backend.db.database import normalise_url
from backend.db.models import User, Email, ExtractedInfoDB, PushSubscriptionDB
from scripts.copy_sqlite_to_postgres import copy_all

ROOT = Path(__file__).resolve().parent.parent


def test_neon_url_is_switched_to_psycopg_driver():
    url = "postgresql://u:p@ep-x.ap-southeast-1.aws.neon.tech/db?sslmode=require"
    assert normalise_url(url) == "postgresql+psycopg://u:p@ep-x.ap-southeast-1.aws.neon.tech/db?sslmode=require"
    assert normalise_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert normalise_url("sqlite:///./x.db") == "sqlite:///./x.db"


def test_encrypted_token_is_text_and_old_bytes_still_decrypt():
    token = encrypt_token('{"refresh_token": "abc"}')
    assert isinstance(token, str)
    assert decrypt_token(token) == '{"refresh_token": "abc"}'
    assert decrypt_token(token.encode()) == '{"refresh_token": "abc"}'  # rows from the old code


def run_alembic(db_path, *args):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}"}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True)


def test_migrations_build_exactly_the_model_schema(tmp_path):
    db = tmp_path / "migrated.db"
    upgrade = run_alembic(db, "upgrade", "head")
    assert upgrade.returncode == 0, upgrade.stderr
    # `alembic check` fails if the models have changes no migration covers.
    check = run_alembic(db, "check")
    assert check.returncode == 0, check.stdout + check.stderr


def make_old_sqlite(path):
    """The pre-Stage-5 schema: token stored as bytes, naive UTC datetimes as text."""
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE user (id INTEGER PRIMARY KEY, email TEXT, name TEXT, token_json BLOB);
        CREATE TABLE email (id INTEGER PRIMARY KEY, gmail_message_id TEXT, user_id INTEGER,
                            subject TEXT, body TEXT, received_at TEXT);
        CREATE TABLE extractedinfodb (id INTEGER PRIMARY KEY, email_id INTEGER, category TEXT,
            deadline TEXT, company_name TEXT, role TEXT, eligibility TEXT, apply_link TEXT,
            summary TEXT, action_items TEXT, confidence_score REAL, processing_status TEXT,
            retry_count INTEGER, created_at TEXT);
        CREATE TABLE pushsubscriptiondb (id INTEGER PRIMARY KEY, user_id INTEGER, endpoint TEXT,
                                         p256dh TEXT, auth TEXT);
    """)
    db.execute("INSERT INTO user VALUES (3, 'a@example.com', NULL, ?)", (encrypt_token("tok").encode(),))
    db.execute("INSERT INTO email VALUES (7, 'm1', 3, 'Subject', 'Body', '2026-09-24 16:37:50.000000')")
    db.execute("""INSERT INTO extractedinfodb VALUES (9, 7, 'placement', '2026-09-30 18:29:59.000000',
               'Acme', NULL, NULL, NULL, 'Summary', NULL, 0.9, 'verified', 0, '2026-09-24 16:40:00.000000')""")
    db.execute("INSERT INTO pushsubscriptiondb VALUES (2, 3, 'https://push/x', 'p', 'a')")
    db.commit()
    db.close()


def test_copy_keeps_ids_and_converts_old_values(tmp_path, engine):
    source = tmp_path / "old.db"
    make_old_sqlite(source)

    counts = copy_all(source, engine)

    assert counts == {"user": 1, "email": 1, "extractedinfodb": 1, "pushsubscriptiondb": 1}
    with Session(engine) as s:
        user = s.exec(select(User)).one()
        assert user.id == 3 and isinstance(user.token_json, str) and decrypt_token(user.token_json) == "tok"
        email = s.exec(select(Email)).one()
        assert (email.id, email.user_id, email.received_at.hour) == (7, 3, 16)
        assert s.exec(select(ExtractedInfoDB)).one().email_id == 7
        assert s.exec(select(PushSubscriptionDB)).one().endpoint == "https://push/x"


def test_copy_refuses_to_run_twice(tmp_path, engine):
    source = tmp_path / "old.db"
    make_old_sqlite(source)
    copy_all(source, engine)
    try:
        copy_all(source, engine)
        raise AssertionError("second copy should have been refused")
    except SystemExit as e:
        assert "not empty" in str(e)


def test_dry_run_writes_nothing(tmp_path, engine):
    source = tmp_path / "old.db"
    make_old_sqlite(source)
    assert copy_all(source, engine, dry_run=True)["email"] == 1
    with Session(engine) as s:
        assert s.exec(select(Email)).all() == []
