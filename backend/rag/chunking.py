import re

# The model reads at most 512 tokens and silently ignores the rest. Lists of names and
# links take about 1.9 characters per token (normal text about 4), so 800 plus the header fits.
CHUNK_CHARS = 800
OVERLAP_CHARS = 100     # repeated text, so a sentence cut at the edge survives in one chunk

REPLY_PREFIX = re.compile(r"^(\s*(re|fwd?)\s*:\s*)+", re.IGNORECASE)


def clean_subject(subject: str | None) -> str:
    return re.sub(r"\s+", " ", REPLY_PREFIX.sub("", subject or "")).strip()


def is_reply(subject: str | None) -> bool:
    return bool(REPLY_PREFIX.match(subject or ""))


def thread_key(subject: str | None) -> str:
    # Gmail's thread id is not stored, so "same subject without Re:" stands in for it.
    return clean_subject(subject).lower()


def split_text(text: str) -> list[str]:
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    pieces = []
    start = 0
    while len(text) - start > CHUNK_CHARS:
        window = text[start:start + CHUNK_CHARS]
        # Prefer to cut at a line end, then a space; never in the first half.
        cut = max(window.rfind("\n"), 0)
        if cut < CHUNK_CHARS // 2:
            cut = window.rfind(" ")
        if cut < CHUNK_CHARS // 2:
            cut = CHUNK_CHARS
        pieces.append(text[start:start + cut].strip())
        start += max(cut - OVERLAP_CHARS, 1)
    pieces.append(text[start:].strip())
    return pieces


def chunk_notice(email, extraction) -> list[str]:
    """Always returns at least one chunk. Every chunk starts with the subject and
    company, because many replies only say "PFA the shortlist" and mean nothing alone."""
    header = [f"Subject: {clean_subject(email.subject)}"]
    if extraction.company_name:
        header.append(f"Company: {extraction.company_name}")
    if extraction.role:
        header.append(f"Role: {extraction.role}")
    return ["\n".join(header + [piece]).strip() for piece in split_text(email.body)]
