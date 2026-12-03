"""Per-user stateless signed tokens for the S6 self-service preference center.

The token IS the identity: a footer link carries a signed `user_id`, and the
Web app trusts it after verifying the signature with PREF_TOKEN_SECRET. Users
never type their email (that would enable IDOR / list enumeration — see
tasks/07-S6 §安全基线). Tokens have no expiry so links in old emails keep
working; rotating the secret invalidates every link at once.

Pure functions, secret injected by the caller (never reads env here) so they
stay trivially unit-testable.
"""

from __future__ import annotations

from itsdangerous import BadSignature, URLSafeSerializer

# Namespacing salt — distinct from any other use of the same secret (e.g. CSRF).
_SALT = "paper-daily.prefs.identity"


def _serializer(secret: str) -> URLSafeSerializer:
    return URLSafeSerializer(secret, salt=_SALT)


def sign(user_id: str, secret: str) -> str:
    """Return a URL-safe signed token carrying `user_id`."""
    return _serializer(secret).dumps(user_id)


def verify(token: str, secret: str) -> str | None:
    """Return the embedded `user_id`, or None if tampered / wrong secret.

    Never raises on bad input: callers treat None as "reject".
    """
    if not token:
        return None
    try:
        value = _serializer(secret).loads(token)
    except BadSignature:
        return None
    return value if isinstance(value, str) else None
