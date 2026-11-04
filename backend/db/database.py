import os
from dotenv import load_dotenv
from sqlmodel import SQLModel, create_engine, Session
from backend.db.models import User, Email, ExtractedInfoDB, PushSubscriptionDB

load_dotenv()

# Postgres (Neon) when DATABASE_URL is set, SQLite file otherwise (local fallback).
SQLITE_URL = "sqlite:///./tnp_agent.db"


def normalise_url(url: str) -> str:
    # Neon gives "postgresql://..."; SQLAlchemy needs the driver named to use psycopg 3.
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


DATABASE_URL = normalise_url(os.getenv("DATABASE_URL") or SQLITE_URL)
IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine = create_engine(
    DATABASE_URL,
    # echo=True printed every SQL statement with its values (email bodies, encrypted tokens).
    echo=os.getenv("SQL_ECHO") == "1",
    # Neon suspends idle databases and drops their connections. pre_ping tests a
    # pooled connection before use; recycle replaces connections older than 5 minutes.
    **({} if IS_SQLITE else {"pool_pre_ping": True, "pool_recycle": 300}),
)


def create_db_and_tables():
    # Only for SQLite and tests. On Postgres the schema is owned by Alembic
    # (`alembic upgrade head`), so tables are never created behind its back.
    if IS_SQLITE:
        SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session
