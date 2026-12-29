from datetime import datetime, timedelta, timezone
from sqlmodel import select
import pytest

from backend import pipeline
from backend.db.crud import save_email, save_extraction_result, MAX_PIPELINE_ATTEMPTS
from backend.db.models import ExtractedInfoDB, Email
from backend.schemas.models import RawEmail, ExtractedInfo, EmailCategory
from tests.conftest import make_user

IST = timezone(timedelta(hours=5, minutes=30))


def raw(msg_id, received_at):
    return RawEmail(gmail_message_id=msg_id, subject=f"Subject {msg_id}", body="body", received_at=received_at)


def verified_result(deadline=None):
    info = ExtractedInfo(category=EmailCategory.PLACEMENT, summary="Apply soon", company_name="Acme", deadline=deadline)
    return {"extracted_info": info, "processing_status": "verified", "retry_count": 0}


@pytest.fixture
def pushes(monkeypatch):
    sent = []
    monkeypatch.setattr(pipeline, "send_push_notification",
                        lambda session, user_id, title, body: sent.append((user_id, title, body)))
    return sent


def save_verified(session, user, received_at, deadline=None):
    # Round-trips through SQLite, so received_at comes back naive (the original crash).
    email_row = save_email(session, raw("m1", received_at), user_id=user.id)
    session.refresh(email_row)
    return email_row, save_extraction_result(session, email_row.id, verified_result(deadline))


def test_recent_verified_email_notifies(session, user, pushes):
    email_row, extraction = save_verified(session, user, datetime.now(timezone.utc) - timedelta(minutes=5))
    assert email_row.received_at.tzinfo is None
    assert pipeline.notify_if_verified(session, user, extraction, email_row) is True
    assert pushes == [(user.id, "Acme", "Apply soon")]


def test_old_email_does_not_notify(session, user, pushes):
    email_row, extraction = save_verified(session, user, datetime.now(timezone.utc) - timedelta(hours=2))
    assert pipeline.notify_if_verified(session, user, extraction, email_row) is False
    assert pushes == []


def test_push_deadline_is_shown_in_ist(session, user, pushes):
    deadline = datetime(2026, 11, 2, 23, 59, tzinfo=IST)
    email_row, extraction = save_verified(session, user, datetime.now(timezone.utc), deadline=deadline)
    pipeline.notify_if_verified(session, user, extraction, email_row)
    assert pushes[0][2] == "Deadline: Nov 02, 11:59 PM IST"


class FakeWorkflow:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = 0

    def invoke(self, state):
        self.calls += 1
        if self.fail:
            raise RuntimeError("LLM returned bad JSON")
        return verified_result()


@pytest.fixture
def wired(engine, monkeypatch, pushes):
    """Point run_pipeline at the test DB, with Gmail and the LLM replaced."""
    monkeypatch.setattr(pipeline, "engine", engine)
    monkeypatch.setattr(pipeline, "create_db_and_tables", lambda: None)
    monkeypatch.setattr(pipeline, "get_gmail_service", lambda email: email)
    inbox = {}
    monkeypatch.setattr(pipeline, "fetch_tnp_emails", lambda service, known_ids: inbox.get(service, []))
    return inbox


def test_one_broken_user_does_not_stop_the_others(session, wired, monkeypatch):
    make_user(session, "broken@example.com")
    good = make_user(session, "good@example.com")
    wired["good@example.com"] = [raw("g1", datetime.now(timezone.utc))]

    def gmail(email):
        if email == "broken@example.com":
            raise RuntimeError("token revoked")
        return email

    monkeypatch.setattr(pipeline, "get_gmail_service", gmail)
    monkeypatch.setattr(pipeline, "workflow", FakeWorkflow())
    pipeline.run_pipeline()

    saved = session.exec(select(Email)).all()
    assert [(e.gmail_message_id, e.user_id) for e in saved] == [("g1", good.id)]


def test_failing_email_is_retried_then_given_up(session, user, wired, monkeypatch):
    wired[user.email] = [raw("m1", datetime.now(timezone.utc))]
    flow = FakeWorkflow(fail=True)
    monkeypatch.setattr(pipeline, "workflow", flow)

    for _ in range(MAX_PIPELINE_ATTEMPTS + 2):
        pipeline.run_pipeline()

    rows = session.exec(select(ExtractedInfoDB)).all()
    assert len(rows) == 1
    assert rows[0].processing_status == "failed_error"
    assert flow.calls == MAX_PIPELINE_ATTEMPTS


def test_stuck_email_recovers_into_a_single_row(session, user, wired, monkeypatch, pushes):
    wired[user.email] = [raw("m1", datetime.now(timezone.utc))]
    monkeypatch.setattr(pipeline, "workflow", FakeWorkflow(fail=True))
    pipeline.run_pipeline()

    monkeypatch.setattr(pipeline, "workflow", FakeWorkflow())
    pipeline.run_pipeline()

    rows = session.exec(select(ExtractedInfoDB)).all()
    assert [r.processing_status for r in rows] == ["verified"]
    assert len(pushes) == 1


def test_rate_limit_stops_the_users_run_without_using_up_attempts(session, engine, user, monkeypatch):
    import groq
    import httpx
    make_user(session, "second@example.com")
    response = httpx.Response(429, request=httpx.Request("POST", "https://llm"))
    calls = []

    class LimitedWorkflow:
        def invoke(self, state):
            calls.append(state["raw_email"].gmail_message_id)
            raise groq.RateLimitError("limit", response=response, body=None)

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(pipeline, "engine", engine)
    monkeypatch.setattr(pipeline, "workflow", LimitedWorkflow())
    monkeypatch.setattr(pipeline, "get_gmail_service", lambda email: None)
    monkeypatch.setattr(pipeline, "fetch_tnp_emails", lambda service, known_ids: [raw("m1", now), raw("m2", now)])

    for _ in range(MAX_PIPELINE_ATTEMPTS + 1):
        assert pipeline.process_all_users() == 0
    session.expire_all()
    assert len(calls) == MAX_PIPELINE_ATTEMPTS + 1     # one try per run, although two emails wait
    assert session.exec(select(ExtractedInfoDB)).all() == []    # still waiting, never given up


class CountingWorkflow:
    calls = 0

    def invoke(self, state):
        self.calls += 1
        return verified_result(datetime(2026, 11, 2, 18, 0, tzinfo=timezone.utc))


def same_email(msg_id, at, **changes):
    return RawEmail(**{"gmail_message_id": msg_id, "subject": "Acme", "body": "Apply", "received_at": at, **changes})


def process(session, user, email):
    row = save_email(session, email, user_id=user.id)
    pipeline.process_email(session, user, row, email)
    return session.exec(select(ExtractedInfoDB).where(ExtractedInfoDB.email_id == row.id)).first()


def test_identical_email_for_a_second_user_needs_no_llm_and_still_notifies(session, user, pushes, monkeypatch):
    llm = CountingWorkflow()
    monkeypatch.setattr(pipeline, "workflow", llm)
    other, now = make_user(session, "second@example.com"), datetime.now(timezone.utc)

    first = process(session, user, same_email("a", now))
    copy = process(session, other, same_email("b", now))

    assert llm.calls == 1
    assert copy.id != first.id and copy.processing_status == "verified"
    assert (copy.company_name, copy.summary, copy.deadline) == (first.company_name, first.summary, first.deadline)
    assert [user_id for user_id, *_ in pushes] == [user.id, other.id]


@pytest.mark.parametrize("change", [{"body": "Apply, Asha"}, {"subject": "Acme 2"},
                                    {"received_at": datetime.now(timezone.utc) - timedelta(days=1)}])
def test_any_difference_means_the_llm_reads_it(session, user, pushes, monkeypatch, change):
    llm = CountingWorkflow()
    monkeypatch.setattr(pipeline, "workflow", llm)
    now = datetime.now(timezone.utc)
    process(session, user, same_email("a", now))
    process(session, make_user(session, "second@example.com"), same_email("b", now, **change))
    assert llm.calls == 2


def test_failed_result_is_not_copied(session, user, pushes, monkeypatch):
    now = datetime.now(timezone.utc)
    row = save_email(session, same_email("a", now), user_id=user.id)
    save_extraction_result(session, row.id, {**verified_result(), "processing_status": "failed_validation"})
    llm = CountingWorkflow()
    monkeypatch.setattr(pipeline, "workflow", llm)
    process(session, make_user(session, "second@example.com"), same_email("b", now))
    assert llm.calls == 1


def test_second_user_still_gets_free_copies_when_the_quota_is_used_up(session, engine, user, pushes, monkeypatch):
    import groq
    import httpx
    other, now = make_user(session, "second@example.com"), datetime.now(timezone.utc)
    row = save_email(session, same_email("a", now), user_id=user.id)
    save_extraction_result(session, row.id, verified_result())
    inbox = {user.email: [same_email("new", now + timedelta(minutes=1), subject="Other")],
             other.email: [same_email("b", now)]}

    class NoQuota:
        def invoke(self, state):
            raise groq.RateLimitError("limit", response=httpx.Response(429, request=httpx.Request("POST", "https://llm")), body=None)

    monkeypatch.setattr(pipeline, "engine", engine)
    monkeypatch.setattr(pipeline, "workflow", NoQuota())
    monkeypatch.setattr(pipeline, "get_gmail_service", lambda email: email)
    monkeypatch.setattr(pipeline, "fetch_tnp_emails", lambda service, known_ids: inbox[service])
    pipeline.process_all_users()
    session.expire_all()
    copied = session.exec(select(ExtractedInfoDB).join(Email).where(Email.user_id == other.id)).all()
    assert [c.processing_status for c in copied] == ["verified"]


@pytest.mark.parametrize("name", ["APIConnectionError", "AuthenticationError", "InternalServerError"])
def test_llm_outage_or_bad_key_costs_no_attempts_and_reports_the_user(session, engine, user, monkeypatch, name):
    import groq
    import httpx
    request = httpx.Request("POST", "https://llm")
    error = (groq.APIConnectionError(request=request) if name == "APIConnectionError"
             else getattr(groq, name)("down", response=httpx.Response(500, request=request), body=None))

    class Down:
        def invoke(self, state):
            raise error

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(pipeline, "engine", engine)
    monkeypatch.setattr(pipeline, "workflow", Down())
    monkeypatch.setattr(pipeline, "get_gmail_service", lambda email: None)
    monkeypatch.setattr(pipeline, "fetch_tnp_emails", lambda service, known_ids: [raw("m1", now), raw("m2", now)])
    assert pipeline.process_all_users() == 1        # the job turns red
    session.expire_all()
    assert session.exec(select(ExtractedInfoDB)).all() == []


@pytest.mark.parametrize("limited_replies, succeeds", [(4, True), (99, False)])
def test_llm_client_waits_out_a_short_limit_but_gives_up_on_a_long_one(monkeypatch, limited_replies, succeeds):
    import groq
    import httpx
    from langchain_groq import ChatGroq
    from backend.graph.nodes.llm import MAX_RETRIES, llm
    assert llm.max_retries == MAX_RETRIES
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    calls = []

    def reply(request):
        calls.append(1)
        if len(calls) <= limited_replies:
            return httpx.Response(429, headers={"retry-after": "5"}, json={"error": {"message": "limit"}})
        return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]})

    client = ChatGroq(model="m", api_key="k", max_retries=MAX_RETRIES,
                      http_client=httpx.Client(transport=httpx.MockTransport(reply)))
    if succeeds:
        assert client.invoke("hi").content == "ok"
    else:
        with pytest.raises(groq.RateLimitError):
            client.invoke("hi")
        assert len(calls) == MAX_RETRIES + 1


def test_free_copies_after_an_unread_email_still_go_through(session, engine, user, pushes, monkeypatch):
    import groq
    import httpx
    third, now = make_user(session, "third@example.com"), datetime.now(timezone.utc)
    done = save_email(session, same_email("a", now), user_id=user.id)
    save_extraction_result(session, done.id, verified_result())
    calls = []

    class NoQuota:
        def invoke(self, state):
            calls.append(1)
            raise groq.RateLimitError("limit", response=httpx.Response(429, request=httpx.Request("POST", "https://llm")), body=None)

    inbox = [same_email(f"old{i}", now - timedelta(days=3 - i), subject=f"Old {i}") for i in range(2)] + [same_email("c", now)]
    monkeypatch.setattr(pipeline, "workflow", NoQuota())
    monkeypatch.setattr(pipeline, "get_gmail_service", lambda email: None)
    monkeypatch.setattr(pipeline, "fetch_tnp_emails", lambda service, known_ids: inbox)
    with pytest.raises(groq.RateLimitError):
        pipeline.process_user(session, third)
    assert len(calls) == 1      # the LLM is asked once, not once per email
    assert len(session.exec(select(Email).where(Email.user_id == third.id)).all()) == 3
    copied = session.exec(select(ExtractedInfoDB).join(Email).where(Email.user_id == third.id)).all()
    assert [c.processing_status for c in copied] == ["verified"]
