"""One-off copy of the old SQLite data into the database in DATABASE_URL (Neon).

Usage (from the project root, after `alembic upgrade head`):
    python -m scripts.copy_sqlite_to_postgres            # copy
    python -m scripts.copy_sqlite_to_postgres --dry-run  # only count rows

The SQLite file is only read, never changed.
"""
import sqlite3
import sys
from datetime import datetime

from sqlalchemy import text
from sqlmodel import Session, select, func

from backend.db.models import User, Email, ExtractedInfoDB, PushSubscriptionDB
from backend.timeutils import as_utc

SQLITE_PATH = "tnp_agent.db"
TABLES = [  # parents before children, so foreign keys are satisfied
    ("user", User),
    ("email", Email),
    ("extractedinfodb", ExtractedInfoDB),
    ("pushsubscriptiondb", PushSubscriptionDB),
]
DATETIME_FIELDS = {"received_at", "deadline", "created_at"}


def parse_datetime(value):
    if value is None or isinstance(value, datetime):
        return as_utc(value)
    return as_utc(datetime.fromisoformat(value))  # SQLite stored naive UTC strings


def convert(column, value):
    if column in DATETIME_FIELDS:
        return parse_datetime(value)
    if column == "token_json" and isinstance(value, bytes):
        return value.decode()  # old code stored the Fernet token as bytes
    return value


def read_rows(sqlite_path, table):
    source = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)  # read-only
    source.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in source.execute(f'SELECT * FROM "{table}" ORDER BY id')]
    finally:
        source.close()


def copy_all(sqlite_path, engine, dry_run=False) -> dict:
    counts = {}
    with Session(engine) as session:
        for table, model in TABLES:
            if session.exec(select(func.count()).select_from(model)).one():
                raise SystemExit(f"Target table {table} is not empty; refusing to copy twice.")

        for table, model in TABLES:
            rows = read_rows(sqlite_path, table)
            counts[table] = len(rows)
            for row in rows:
                session.add(model(**{k: convert(k, v) for k, v in row.items() if k in model.model_fields}))
            session.flush()  # insert this table before its children

        if dry_run:
            session.rollback()
            return counts

        if engine.dialect.name == "postgresql":
            # Rows were inserted with their old ids, so move each id sequence past the max.
            for table, _ in TABLES:
                session.exec(text(
                    f"SELECT setval(pg_get_serial_sequence('\"{table}\"', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM \"{table}\"), 1), "
                    f"(SELECT MAX(id) FROM \"{table}\") IS NOT NULL)"
                ))
        session.commit()
    return counts


if __name__ == "__main__":
    from backend.db.database import engine, IS_SQLITE

    if IS_SQLITE:
        raise SystemExit("DATABASE_URL is not set to Postgres; nothing to copy into.")
    dry_run = "--dry-run" in sys.argv
    result = copy_all(SQLITE_PATH, engine, dry_run=dry_run)
    print(("Would copy" if dry_run else "Copied"), result)
