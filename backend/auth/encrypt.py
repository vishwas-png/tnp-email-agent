from cryptography.fernet import Fernet
import os
from dotenv import load_dotenv

load_dotenv()

key = os.getenv("FERNET_KEY")
fernet = Fernet(key.encode())


def encrypt_token(token_str: str) -> str:
    # A Fernet token is URL-safe base64 (plain ASCII), so it is stored as text.
    # Before Stage 5 it was stored as raw bytes, which Postgres rejects in a text column.
    return fernet.encrypt(token_str.encode()).decode()


def decrypt_token(token: str | bytes) -> str:
    # Accepts bytes too, for rows written by the old SQLite code.
    if isinstance(token, str):
        token = token.encode()
    return fernet.decrypt(token).decode()
