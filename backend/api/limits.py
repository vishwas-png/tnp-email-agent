import threading
import time
from collections import deque


class DailyLimit:
    """At most `limit` uses per user in any 24 hours. Kept in memory: it resets when the server
    restarts, and it would not be shared between several servers. Enough to stop one person
    from using up the shared free LLM quota by accident."""

    def __init__(self, limit: int, seconds: int = 24 * 60 * 60):
        self.limit, self.seconds = limit, seconds
        self.uses: dict[int, deque] = {}
        self.lock = threading.Lock()    # FastAPI runs normal routes in several threads

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        with self.lock:
            uses = self.uses.setdefault(user_id, deque())
            while uses and now - uses[0] > self.seconds:
                uses.popleft()
            if len(uses) >= self.limit:
                return False
            uses.append(now)
            return True
