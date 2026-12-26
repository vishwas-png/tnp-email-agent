"""Turns a question into search text + safe filters. The LLM fills fixed fields; it never writes SQL."""
from datetime import date, datetime, time
from typing import Literal

import groq
from pydantic import BaseModel, Field

from backend.rag.llm import get_llm
from backend.rag.search import SearchFilters
from backend.timeutils import IST

PLANNER_PROMPT = """You turn a student's question about their college placement notices into a search plan.
Today is {today} (India time). A week runs Monday to Sunday.

Rules:
- search_text: the topic to look for, as a short standalone phrase. Use the conversation to replace words like "it" or "that company". Always fill it for a specific fact (time, venue, stipend, a rule). Leave it empty only when the filters alone answer the question, for example "which internships are open", "deadlines this week" or "everything about Acme".
- category: only when the user asks for internships, or for placements / full-time jobs. Otherwise null.
- company: only a company the user names or clearly refers to.
- only_open: true only when the user asks what is open now, with words like "still open", "currently" or "can still apply". Asking about rules or eligibility ("can I apply if...") is not that.
- Any condition with no field of its own (a city, a branch, a type of student, a skill) goes in search_text. Example: "drives in Pune for diploma students" gives search_text "Pune diploma students".
- deadline_from / deadline_to: days, only when the user asks about deadlines in a period. "Missed" deadlines end today.
- received_from / received_to: days, only when the user asks when a notice was sent.
- Do not add a filter the user did not ask for. A wrong filter hides the right notice.

Conversation so far:
{history}

Question: {question}"""


NOT_COMPANIES = {"tnp", "t&p", "nsut", "placement cell"}     # the sender, not an employer


class SearchPlan(BaseModel):
    search_text: str = Field(description="Standalone topic. Empty only for a pure list or everything-about-a-company question")
    category: Literal["placement", "internship"] | None = None
    company: str | None = None
    only_open: bool = False
    deadline_from: date | None = None
    deadline_to: date | None = None
    received_from: date | None = None
    received_to: date | None = None


def day_start(day: date | None):
    return datetime.combine(day, time.min, IST) if day else None


def day_end(day: date | None):
    return datetime.combine(day, time.max, IST) if day else None


def to_filters(plan: SearchPlan, now: datetime) -> SearchFilters:
    company = (plan.company or "").strip() or None
    if company and company.lower() in NOT_COMPANIES:
        company = None
    deadline_from = day_start(plan.deadline_from)
    # For one company, show its notices and let the answer say whether the date has passed.
    # Filtering would turn "can I apply to both roles?" into "nothing found".
    if plan.only_open and not company:
        deadline_from = max(deadline_from or now, now)
    return SearchFilters(
        # A company is already precise. Categories are often saved wrong, so adding one could hide a match.
        category=None if company else plan.category, company=company,
        deadline_from=deadline_from, deadline_to=day_end(plan.deadline_to),
        received_from=day_start(plan.received_from), received_to=day_end(plan.received_to),
    )


def format_history(history) -> str:
    return "\n".join(f"{turn.role}: {turn.content}" for turn in history) or "(none)"


def make_plan(question: str, history, now: datetime) -> tuple[str, SearchFilters]:
    prompt = PLANNER_PROMPT.format(today=now.astimezone(IST).strftime("%A, %d %B %Y, %H:%M"),
                                   history=format_history(history), question=question)
    try:
        # Not the default tool-calling mode: there the model may just reply in words, which Groq rejects with a 400.
        plan = get_llm().with_structured_output(SearchPlan, method="json_schema").invoke(prompt)
        filters = to_filters(plan, now)
    except (groq.RateLimitError, groq.APIConnectionError, groq.AuthenticationError):
        raise       # the answer step would fail the same way
    except Exception as e:
        # Malformed plan: a plain search on the question still gives a useful answer.
        print(f"Planner failed, using plain search: {type(e).__name__}")
        return question, SearchFilters()

    text = plan.search_text.strip()
    if not text and not filters.model_dump(exclude_none=True):
        text = question     # nothing to search by, so use the question itself
    return text, filters
