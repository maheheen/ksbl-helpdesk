"""Small, dependency-free safety helpers shared by the API: per-IP rate limiting and security headers."""
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from .config import HTTPS, MAX_BODY_BYTES, MAX_UPLOAD_BYTES, TRUSTED_PROXY_HOPS


def client_ip(request: Request) -> str:
    """The visitor's address, used as the key of the per-IP rate limits.

    X-Forwarded-For is a list that every proxy appends to: "what-the-visitor-claims, ..., what-our-proxy-saw".
    Only the right-most entries were written by proxies we trust, so we count TRUSTED_PROXY_HOPS from the right.
    (uvicorn's --forwarded-allow-ips="*" takes the LEFT-most entry, which the visitor can set to anything, so a
    fake header per request would have skipped every rate limit.)"""
    peer = request.client.host if request.client else "local"
    if TRUSTED_PROXY_HOPS <= 0:
        return peer
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    return hops[-TRUSTED_PROXY_HOPS] if len(hops) >= TRUSTED_PROXY_HOPS else peer


class RateLimiter:
    """Sliding-window limiter: at most `limit` events per `window` seconds for each key (an IP or an email).

    check() counts every call. blocked()/hit() count only what you tell it to (e.g. failed sign-ins), so a
    real user who types the right password is never slowed down by an attacker's successes elsewhere.
    Empty entries are dropped, so random keys (made-up emails) cannot fill the server's memory."""

    MAX_KEYS = 50_000

    def __init__(self, limit: int, window: float, message: str):
        self.limit, self.window, self.message = limit, window, message
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque:
        if len(self._hits) > self.MAX_KEYS:                   # sweep entries whose window has passed
            for k in [k for k, q in self._hits.items() if not q or now - q[-1] > self.window]:
                del self._hits[k]
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def check(self, key: str) -> None:
        now = time.time()
        with self._lock:
            q = self._recent(key, now)
            if len(q) >= self.limit:
                raise HTTPException(429, self.message)
            q.append(now)

    def blocked(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self._recent(key, now)
            if not q:
                del self._hits[key]
            return len(q) >= self.limit

    def hit(self, key: str) -> None:
        with self._lock:
            self._recent(key, time.time()).append(time.time())

    def size(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def cross_site(request: Request) -> bool:
    """True when a state-changing request comes from another website (CSRF). Browsers always send Origin on
    such requests; it must match this site's own host. SameSite=Lax cookies already block most of this, so
    this is a second, independent layer."""
    if request.method not in UNSAFE_METHODS:
        return False
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin == "null"                 # no Origin = not a browser form (curl, tests); "null" = sandboxed
    return urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()


def body_too_big(request: Request) -> int:
    """0 if the request body is acceptable, else the HTTP status to refuse it with (413 too large, 411 when a
    streamed body gives no size, so it cannot be checked before it is read)."""
    if request.method not in UNSAFE_METHODS:
        return 0
    size = request.headers.get("content-length")
    if size is None:
        return 411 if "chunked" in request.headers.get("transfer-encoding", "").lower() else 0
    try:
        limit = MAX_UPLOAD_BYTES if request.url.path == "/api/admin/documents" else MAX_BODY_BYTES   # admin uploads only
        return 413 if int(size) > limit else 0
    except ValueError:
        return 400


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    # The UI only loads its own files; inline style attributes are used for small layout tweaks.
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                "base-uri 'none'; form-action 'self'; object-src 'none'"),
    "Cross-Origin-Opener-Policy": "same-origin",
}
if HTTPS:       # tell browsers to use HTTPS only for this site from now on (no downgrade to plain HTTP)
    SECURITY_HEADERS["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
