"""Asks the real /chat route from the terminal (uses Neon and the Groq quota).

Usage (from the project root): python -m scripts.ask "question" ["follow-up" ...]
Each later question gets the earlier ones as conversation history.
"""
import json
import sys
import time

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api import main
from backend.auth.jwt_handler import create_access_token
from backend.db.database import engine
from backend.db.models import User
from backend.rag import planner


def ask(client, question, history):
    start = time.time()
    response = client.post("/chat", json={"message": question, "history": history[-6:]})
    if response.status_code != 200:
        return f"HTTP {response.status_code}: {response.json()['detail']}"
    answer, sources, cited = "", [], []
    for block in response.text.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        data = json.loads(data.removeprefix("data: "))
        if name == "event: sources":
            sources = data
        elif name == "event: done":
            cited = data["cited"]
        else:
            answer += data
    print(f"\nQ: {question}\nA: {answer}\n({len(sources)} notices, {time.time() - start:.1f}s)")
    for source in sources:
        if source["number"] in cited:
            print(f"  [{source['number']}] {source['subject']}")
    history += [{"role": "user", "content": question}, {"role": "assistant", "content": answer[:4000]}]


if __name__ == "__main__":
    original = main.make_plan

    def show_plan(*args):
        text, filters = original(*args)
        print(f"\nplan: text={text!r} {filters.model_dump(exclude_none=True, mode='json')}")
        return text, filters

    main.make_plan = show_plan
    with Session(engine) as session:
        email = session.exec(select(User.email).order_by(User.id)).first()
    client = TestClient(main.app)
    client.cookies.set("access_token", create_access_token(email))
    history = []
    for question in sys.argv[1:]:
        error = ask(client, question, history)
        if error:
            print(error)
