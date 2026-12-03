"""Stateless CSRF tokens + a best-effort in-memory rate limiter (S6).

CSRF: there is no login session — identity comes from the URL token. The form
page (only rendered after the identity token verifies) embeds a signed CSRF
token bound to the user_id with a short TTL. A cross-origin attacker cannot
read that page (same-origin policy) nor forge the signature (needs the secret),
so requiring it on POST blocks CSRF without cookies or server state.

Rate limit: a tiny per-key fixed-window counter. The Web app runs as a single
uvicorn worker, so in-process state is sufficient (best-effort, not a hard
guarantee). See tasks/07-S6 §安全基线.
"""

from __future__ import annotations

from collections import deque

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

_CSRF_SALT = "paper-daily.prefs.csrf"
CSRF_TTL_SECONDS = 3600  # form must be submitted within an hour of rendering


def issue_csrf(user_id: str, secret: str) -> str:
    """Mint a CSRF token bound to user_id (timestamped)."""
    return URLSafeTimedSerializer(secret, salt=_CSRF_SALT).dumps(user_id)


def check_csrf(token: str, user_id: str, secret: str) -> bool:
    """True iff token is a valid, unexpired CSRF token for this user_id."""
    if not token:
        return False
    try:
        value = URLSafeTimedSerializer(secret, salt=_CSRF_SALT).loads(
            token, max_age=CSRF_TTL_SECONDS
        )
    except (BadSignature, SignatureExpired):
        return False
    return value == user_id


class RateLimiter:
    """Fixed-window per-key limiter. Monotonic clock injected for testability."""

    def __init__(self, max_hits: int, window_seconds: float) -> None:
        self._max = max_hits
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, now: float) -> bool:
        bucket = self._hits.setdefault(key, deque())
        cutoff = now - self._window
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= self._max:
            return False
        bucket.append(now)
        return True
