"""Small, dependency-free safety helpers shared by the API: per-IP rate limiting and security headers."""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


def client_ip(request: Request) -> str:
    # Behind a hosting proxy, run uvicorn with --proxy-headers so request.client is the real visitor.
    return request.client.host if request.client else "local"


class RateLimiter:
    """Sliding-window limiter: at most `limit` calls per `window` seconds for each key (IP address)."""

    def __init__(self, limit: int, window: float, message: str):
        self.limit, self.window, self.message = limit, window, message
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.time()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise HTTPException(429, self.message)
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # The UI only loads its own files; inline style attributes are used for small layout tweaks.
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"),
}
