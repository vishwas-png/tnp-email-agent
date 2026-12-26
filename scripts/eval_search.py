"""Measures search quality on hand-labelled questions (read-only on the database).

Usage (from the project root): python -m scripts.eval_search [--show]
Reads eval/questions.local.json (git-ignored, about real notices).
eval/questions.example.json shows the format; `expect` holds email ids.
"""
import json
import sys
from pathlib import Path

from sqlmodel import Session, select

from backend.db.database import engine
from backend.db.models import Email, User
from backend.rag.chunking import thread_key
from backend.rag.search import SearchFilters, search_notices

QUESTIONS = Path("eval/questions.local.json")
MODES = {"vector": ("vector",), "keyword": ("keyword",), "hybrid": ("vector", "keyword")}


def evaluate(session, user_id, questions, modes):
    rows = []
    for item in questions:
        result = search_notices(session, user_id, item.get("query", item["question"]),
                                SearchFilters(**item.get("filters", {})), k=item.get("k", 8), modes=modes)
        found, expect = [h.email.id for h in result.hits], item["expect"]
        if item.get("match") == "thread":   # any email of the right thread counts
            found = [thread_key(h.email.subject) for h in result.hits]
            expect = {thread_key(session.get(Email, i).subject) for i in expect}
        ranks = [n for n, value in enumerate(found, 1) if value in expect]
        rows.append({
            "item": item, "first": ranks[0] if ranks else None,
            "recall": len(ranks) / len(expect) if expect else None,
            "similarity": max((h.similarity or 0 for h in result.hits), default=0),
        })
    return rows


if __name__ == "__main__":
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    with Session(engine) as session:
        user_id = session.exec(select(User.id).order_by(User.id)).first()
        for name, modes in MODES.items():
            rows = evaluate(session, user_id, questions, modes)
            text_rows = [r for r in rows if r["item"]["expect"] and "query" not in r["item"]]
            n = len(text_rows)
            print(f"{name:8} n={n} hit@1={sum(r['first'] == 1 for r in text_rows) / n:.2f} "
                  f"hit@8={sum(r['first'] is not None for r in text_rows) / n:.2f} "
                  f"recall@8={sum(r['recall'] for r in text_rows) / n:.2f} "
                  f"MRR={sum(1 / r['first'] for r in text_rows if r['first']) / n:.2f}")
        if "--show" in sys.argv:    # rows of the last mode, hybrid
            for r in rows:
                recall = "-" if r["recall"] is None else f"{r['recall']:.2f}"
                print(f"{r['item']['type']:9} first={r['first']} recall={recall} "
                      f"sim={r['similarity']:.2f} | {r['item']['question']}")
