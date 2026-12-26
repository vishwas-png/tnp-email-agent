import json
from datetime import datetime, timedelta, timezone
import secrets
from typing import Literal
from fastapi import FastAPI, Depends, Response, Cookie, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from google.auth.exceptions import RefreshError
from google_auth_oauthlib.flow import Flow
import groq
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from backend.config import API_URL, COOKIE_SECURE, FRONTEND_DIST, FRONTEND_URL, google_client_config
from backend.db.database import get_session
from backend.db.crud import get_verified_notices, get_notice_stats, get_or_create_user, get_latest_received_at, save_email, threads_to_ask_about, to_ist
from backend.db.models import Email, User, PushSubscriptionDB
from backend.api.limits import DailyLimit
from backend.auth.gmail_auth import SCOPES, get_account_email, get_gmail_service
from backend.auth.encrypt import encrypt_token
from backend.gmail.fetch import SYNC_WINDOW_DAYS, fetch_older_emails
from backend.rag.chat import build_prompt, nothing_found, stream_answer
from backend.rag.planner import make_plan
from backend.rag.search import search_notices
from backend.auth.jwt_handler import (
    create_access_token,
    create_refresh_token,
    verify_token,
    ACCESS_TOKEN_LIFETIME,
    REFRESH_TOKEN_LIFETIME,
)


app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_URL],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True
)

REDIRECT_URI = f"{API_URL}/oauth/callback"

OAUTH_STATE_COOKIE = "oauth_state"
OAUTH_STATE_LIFETIME_SECONDS = 600


AUTH_COOKIES = ("access_token", "refresh_token")
COOKIE_FLAGS = dict(
    path="/",
    httponly=True,       # JavaScript cannot read it, so XSS cannot steal it
    secure=COOKIE_SECURE,
    samesite="lax",      # not sent on cross-site POSTs, which blocks CSRF on our POST routes
)


def set_cookie(response: Response, key: str, value: str, max_age: int):
    response.set_cookie(key=key, value=value, max_age=max_age, **COOKIE_FLAGS)


def clear_cookie(response: Response, key: str):
    # The browser only removes a cookie if path/flags match the ones it was set with.
    response.delete_cookie(key=key, **COOKIE_FLAGS)


def set_auth_cookies(response: Response, email: str):
    set_cookie(response, "access_token", create_access_token(email), int(ACCESS_TOKEN_LIFETIME.total_seconds()))
    set_cookie(response, "refresh_token", create_refresh_token(email), int(REFRESH_TOKEN_LIFETIME.total_seconds()))


def get_current_user(access_token: str = Cookie(None), session: Session = Depends(get_session)) -> User:
    if access_token is None:
        raise HTTPException(status_code=401, detail="Not logged in")

    payload = verify_token(access_token, expected_type="access")
    user = session.exec(select(User).where(User.email == payload["sub"])).first()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    return user


def make_flow():
    return Flow.from_client_config(
        google_client_config(),
        scopes=SCOPES,
        redirect_uri=REDIRECT_URI,
        autogenerate_code_verifier=False
    )


class SubscriptionData(BaseModel):
    endpoint: str
    p256dh: str
    auth: str


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    history: list[ChatTurn] = Field(default=[], max_length=6)


CHAT_TEXT_RESULTS = 8
chat_limit = DailyLimit(20)     # Groq's free plan gave us 100 requests a day; a question uses 2, and the pipeline shares them
CHAT_WIDE_RESULTS = 15      # lists use short summaries; one company's updates are mostly short


def notice_to_dict(email, extraction) -> dict:
    return {
        "gmail_message_id": email.gmail_message_id,
        "subject": email.subject,
        "received_at": to_ist(email.received_at),
        "category": extraction.category,
        "company_name": extraction.company_name,
        "role": extraction.role,
        "eligibility": extraction.eligibility,
        "apply_link": extraction.apply_link,
        "deadline": to_ist(extraction.deadline),
        "summary": extraction.summary,
        "action_items": json.loads(extraction.action_items) if extraction.action_items else [],
    }


@app.get("/notices")
def read_notices(
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
    category: Literal["placement", "internship", "general_notice"] | None = None,
    q: str | None = Query(None, max_length=100),
    sort: Literal["received", "deadline"] = "received",
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    # Ask for one extra row: if it comes back, there is another page.
    rows = get_verified_notices(session, user.id, limit=limit + 1, offset=offset,
                                category=category, q=q.strip() if q else None, sort=sort)
    ask = threads_to_ask_about(session, user.id, since=datetime.now(timezone.utc) - timedelta(days=SYNC_WINDOW_DAYS))
    return {
        "items": [
            {**notice_to_dict(email, extraction), "older_missing": email.gmail_message_id in ask}
            for email, extraction in rows[:limit]
        ],
        "has_more": len(rows) > limit,
    }


@app.post("/notices/{gmail_message_id}/older")
def load_older_emails(gmail_message_id: str, user: User = Depends(get_current_user),
                      session: Session = Depends(get_session)):
    """Saves earlier emails with the same heading. It does not call the LLM: a saved email without
    an extraction is exactly what the pipeline's "stuck emails" pass picks up on its next run."""
    notice = session.exec(
        select(Email).where(Email.gmail_message_id == gmail_message_id, Email.user_id == user.id)
    ).first()
    if notice is None:
        raise HTTPException(status_code=404, detail="Notice not found")

    known = set(session.exec(select(Email.gmail_message_id).where(Email.user_id == user.id)).all())
    try:
        older = fetch_older_emails(get_gmail_service(user.email), notice.subject, known)
    except (RefreshError, ValueError):
        raise HTTPException(status_code=409, detail="Gmail access has expired. Please log out and log in again.")
    except Exception as e:
        print(f"Loading older emails failed: {type(e).__name__}")
        raise HTTPException(status_code=502, detail="Could not reach Gmail. Please try again.")
    for raw_email in older:
        save_email(session, raw_email, user_id=user.id)
    return {"found": len(older)}


@app.get("/stats")
def read_stats(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return get_notice_stats(session, user.id)


@app.get("/connect-gmail")
def connect_gmail():
    # state is a random one-time value. Google sends it back, and the callback checks
    # it matches this cookie, so an attacker cannot start a login for someone else.
    state = secrets.token_urlsafe(32)
    authorization_url, _ = make_flow().authorization_url(
        access_type='offline',
        prompt='consent',
        state=state
    )
    response = RedirectResponse(authorization_url)
    set_cookie(response, OAUTH_STATE_COOKIE, state, OAUTH_STATE_LIFETIME_SECONDS)
    return response


def login_failed(reason: str):
    response = RedirectResponse(f"{FRONTEND_URL}/login?error={reason}")
    clear_cookie(response, OAUTH_STATE_COOKIE)
    return response


@app.get("/oauth/callback")
def callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    oauth_state: str | None = Cookie(None),
    session: Session = Depends(get_session),
):
    if error:
        return login_failed("denied")
    if not code or not state or not oauth_state or not secrets.compare_digest(state, oauth_state):
        return login_failed("state")

    flow = make_flow()
    flow.fetch_token(code=code)
    creds = flow.credentials

    # Identity comes from Google: whoever owns this token is who logs in.
    email = get_account_email(creds)
    user = get_or_create_user(session, email)
    user.token_json = encrypt_token(creds.to_json())
    session.add(user)
    session.commit()

    # Back to the app, logged in. Cookies go on the redirect itself.
    response = RedirectResponse(f"{FRONTEND_URL}/")
    clear_cookie(response, OAUTH_STATE_COOKIE)
    set_auth_cookies(response, email)
    return response


@app.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"email": user.email, "name": user.name}


@app.post("/logout")
def logout(response: Response):
    # Only removes the browser's copy. The JWTs stay valid until they expire,
    # because nothing is stored on the server to revoke (see LEARNING_NOTES).
    for key in AUTH_COOKIES:
        clear_cookie(response, key)
    return {"status": "logged out"}


@app.post("/refresh-token")
def refresh_token_route(response: Response, refresh_token: str = Cookie(None)):
    if refresh_token is None:
        raise HTTPException(status_code=401, detail="Not logged in")
    payload = verify_token(refresh_token, expected_type="refresh")

    set_cookie(response, "access_token", create_access_token(payload["sub"]), int(ACCESS_TOKEN_LIFETIME.total_seconds()))
    return {"status": "refreshed"}


@app.post("/save-subscription")
def save_subscription(
    data: SubscriptionData,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session)
):
    # endpoint identifies one browser on one device, so it is the real key.
    # Update if we have it (also moves it to whoever is logged in on that device now).
    subscription = session.exec(
        select(PushSubscriptionDB).where(PushSubscriptionDB.endpoint == data.endpoint)
    ).first() or PushSubscriptionDB(endpoint=data.endpoint)
    subscription.user_id = user.id
    subscription.p256dh = data.p256dh
    subscription.auth = data.auth
    session.add(subscription)
    session.commit()

    return {"status": "subscription saved"}


@app.post("/chat")
def chat(data: ChatRequest, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    now = datetime.now(timezone.utc)
    question = data.message.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Message is empty")
    if not chat_limit.allow(user.id):
        raise HTTPException(status_code=429, detail="You have reached today's question limit. Please try again tomorrow.")
    try:
        text, filters = make_plan(question, data.history, now)
    except groq.RateLimitError:
        raise HTTPException(status_code=429, detail="The AI service is busy. Please try again in a minute.")
    except groq.APIError:
        raise HTTPException(status_code=503, detail="The AI service is not available right now.")

    # user.id comes from the login cookie, never from the plan the LLM made.
    result = search_notices(session, user.id, text, filters,
                            k=CHAT_WIDE_RESULTS if filters.company or not text else CHAT_TEXT_RESULTS)
    newest = get_latest_received_at(session, user.id)
    prompt, sources, fallback = None, [], nothing_found(result, newest, now)
    if result.hits:
        prompt, used = build_prompt(question, data.history, result, user.email, now, newest)
        sources = [{"number": n, **notice_to_dict(h.email, h.extraction)} for n, h in enumerate(used, 1)]
    session.close()     # do not hold a database connection while the answer streams
    return StreamingResponse(stream_answer(prompt, sources, fallback, is_list=not text and not filters.company),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/healthz")
def health():
    # Does not touch the database, so the host's checks do not keep Neon awake.
    return {"status": "ok"}


# Keep this last: it answers every GET that no route above matched.
@app.get("/{path:path}", include_in_schema=False)
def website(path: str):
    """Serves the built website. Page addresses like /dashboard exist only in React,
    so anything that is not a real file gets index.html."""
    root = FRONTEND_DIST.resolve()
    if not (root / "index.html").is_file():
        raise HTTPException(status_code=404, detail="Not found")     # local development: Vite serves the site
    file = (root / path).resolve()
    if file.is_file() and file.is_relative_to(root):    # blocks ../ tricks
        # Vite puts a content hash in asset names, so those files never change.
        hashed = path.startswith("assets/")
        return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache"})
    if path.startswith("assets/"):
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
