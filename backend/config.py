"""Settings that differ between the laptop and production. Everything comes from environment variables."""
import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# In production the API also serves the website, so one address covers both.
# Not set: local development, where Vite (5173) and the API (8000) run separately.
PUBLIC_URL = (os.getenv("PUBLIC_URL") or "").rstrip("/")
FRONTEND_URL = PUBLIC_URL or "http://localhost:5173"
API_URL = PUBLIC_URL or "http://localhost:8000"

# Secure cookies are only sent over HTTPS. Derived from the address, so it cannot be forgotten.
COOKIE_SECURE = PUBLIC_URL.startswith("https://")

FRONTEND_DIST = Path(os.getenv("FRONTEND_DIST") or "frontend/dist")


def google_client_config() -> dict:
    # Hosts have no credentials.json, so the same JSON can be given as a variable.
    if raw := os.getenv("GOOGLE_CLIENT_CONFIG"):
        return json.loads(raw)
    return json.loads(Path("credentials.json").read_text(encoding="utf-8"))


def vapid_private_key_pem() -> bytes:
    if raw := os.getenv("VAPID_PRIVATE_KEY"):
        return raw.replace("\\n", "\n").encode()    # some dashboards store line breaks as \n
    return Path(os.environ["VAPID_PRIVATE_KEY_PATH"]).read_bytes()


# Push services want a way to contact the sender. A site address works, so no personal email is needed.
VAPID_CONTACT = os.getenv("VAPID_CONTACT") or (PUBLIC_URL if COOKIE_SECURE else "mailto:you@example.com")
