"""Runs before any other backend module, so every setting is clean by the time it is read."""
import os

from dotenv import load_dotenv

load_dotenv()

# Values pasted into a hosting dashboard often carry a stray space or line break.
# In an API key that breaks every request; in PUBLIC_URL it breaks login.
for _name in ("DATABASE_URL", "FERNET_KEY", "JWT_SECRET", "GROQ_API_KEY", "PUBLIC_URL",
              "GOOGLE_CLIENT_CONFIG", "VAPID_PRIVATE_KEY"):
    if _name in os.environ:
        os.environ[_name] = os.environ[_name].strip()
