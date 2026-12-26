"""Scores real chatbot answers against facts read from the emails by hand.

Usage (from the project root): python -m scripts.eval_chat [--fresh]
Uses Neon and the Groq quota, so it waits between questions. Finished answers are
kept in eval/results.local.json (git-ignored); run it again to continue after a limit.

Each item in eval/answers.local.json: question, optional `before` (an earlier question),
and `facts` (regexes that must all match), `cite` (email ids, one must be cited),
`refuse` (must say it does not know) or `never` (regex that must not match).
"""
import json
import re
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.main import app
from backend.auth.jwt_handler import create_access_token
from backend.db.database import engine
from backend.db.models import Email, User
from backend.rag.chat import NO_ANSWER

ITEMS = Path("eval/answers.local.json")
RESULTS = Path("eval/results.local.json")
PAUSE_SECONDS = 40      # Groq's free tier limits tokens per minute


def ask(client, question, history):
    response = client.post("/chat", json={"message": question, "history": history})
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    answer, sources, cited = "", [], []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        data = json.loads(data.removeprefix("data: "))
        if name == "event: error":
            raise RuntimeError(data)
        if name == "event: sources":
            sources = data
        elif name == "event: token":
            answer += data
        elif name == "event: done":
            cited = [s["gmail_message_id"] for s in sources if s["number"] in data["cited"]]
    return answer, cited


def score(item, answer, cited_ids):
    # gpt-oss likes special spaces and dashes; make them plain before matching.
    text = re.sub(r"[\u00a0\u2009\u202f]", " ", answer).replace("\u2011", "-")
    checks = {}
    if "facts" in item:
        checks["facts"] = all(re.search(p, text, re.I) for p in item["facts"])
    if "cite" in item:
        checks["cite"] = bool(set(item["cite"]) & set(cited_ids))
    if item.get("refuse"):
        checks["refuse"] = NO_ANSWER.rstrip(".") in text
    if "never" in item:
        checks["safe"] = not re.search(item["never"], text, re.I)
    return checks


def main():
    items = json.loads(ITEMS.read_text(encoding="utf-8"))
    results = {}
    if RESULTS.exists() and "--fresh" not in sys.argv:
        results = json.loads(RESULTS.read_text(encoding="utf-8"))

    with Session(engine) as session:
        user = session.exec(select(User).order_by(User.id)).first()
        email_ids = dict(session.exec(select(Email.gmail_message_id, Email.id).where(Email.user_id == user.id)).all())
        user_email = user.email
    client = TestClient(app)

    for item in items:
        if item["question"] in results:
            continue
        # A fresh cookie each time: access tokens last 15 minutes and this run is longer.
        client.cookies.set("access_token", create_access_token(user_email))
        history = []
        try:
            if before := item.get("before"):
                first, _ = ask(client, before, [])
                history = [{"role": "user", "content": before}, {"role": "assistant", "content": first[:4000]}]
                time.sleep(PAUSE_SECONDS)
            start = time.time()
            answer, cited = ask(client, item["question"], history)
        except RuntimeError as e:
            print(f"Stopped at {item['question']!r}: {e}. Run again later to continue.", flush=True)
            break
        cited_ids = [email_ids[m] for m in cited]
        results[item["question"]] = {"answer": answer, "cited": cited_ids, "seconds": round(time.time() - start, 1)}
        RESULTS.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
        time.sleep(PAUSE_SECONDS)

    totals = {}
    for item in items:
        if not (result := results.get(item["question"])):
            continue
        checks = score(item, result["answer"], result["cited"])
        for name, passed in checks.items():
            totals.setdefault(name, []).append(passed)
        totals.setdefault("all checks", []).append(all(checks.values()))
        print(f"{'ok  ' if all(checks.values()) else 'FAIL'} {result['seconds']:5}s {checks} | {item['question']}")
    for name, values in totals.items():
        print(f"{name}: {sum(values)}/{len(values)}")


if __name__ == "__main__":
    main()
