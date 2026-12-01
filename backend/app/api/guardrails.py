"""Per-client rate limiting for endpoints that cost money (indexing, Q&A, reviews).

In-memory sliding window: fine for one API instance. With several instances, move the counter to Redis.
"""

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from app.config import get_settings

_hits: dict[str, deque] = defaultdict(deque)
_lock = threading.Lock()


def rate_limit(request: Request) -> None:
    limit = get_settings().rate_limit_per_minute
    if limit <= 0:
        return
    client = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    now = time.monotonic()
    with _lock:
        window = _hits[client]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            raise HTTPException(429, "Too many requests. Wait a minute and try again.")
        window.append(now)


def reset() -> None:
    with _lock:
        _hits.clear()
