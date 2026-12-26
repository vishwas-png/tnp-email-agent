"""Embeds all verified notices that have no vectors yet. Safe to run again.

Usage (from the project root): python -m scripts.embed_notices
"""
from sqlmodel import Session, select

from backend.db.database import engine
from backend.db.models import User
from backend.rag.index import embed_missing

if __name__ == "__main__":
    with Session(engine) as session:
        for user_id in session.exec(select(User.id)).all():
            print(f"User {user_id}: embedded {embed_missing(session, user_id)} notices")
