"""Signed, expiring links for the web charts page (Phase 7). Pure: `now` is passed in.

A link token is "<user id>.<expiry unix seconds>.<signature>", where the signature
is an HMAC-SHA256 of the first two parts with a server secret. Anyone holding the
link can view those charts until it expires; nobody can forge or extend one
without the secret. No login is needed, which keeps it effortless.
"""

import base64
import hashlib
import hmac
from datetime import datetime, timedelta
from uuid import UUID

LINK_LIFETIME = timedelta(hours=24)


def _signature(payload: str, secret: str) -> str:
    digest = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def sign_link(user_id: UUID, secret: str, now: datetime) -> str:
    expires = int((now + LINK_LIFETIME).timestamp())
    payload = f"{user_id.hex}.{expires}"
    return f"{payload}.{_signature(payload, secret)}"


def verify_link(token: str, secret: str, now: datetime) -> UUID | None:
    """The user id in a valid, unexpired token; None otherwise."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    user_hex, expires_text, signature = parts
    expected = _signature(f"{user_hex}.{expires_text}", secret)
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return None
    try:
        user_id = UUID(hex=user_hex)
        expires = int(expires_text)
    except ValueError:
        return None
    if now.timestamp() >= expires:
        return None
    return user_id


def hash_token(token: str) -> str:
    """sha256 hex of a per-user Apple Health token (only the hash is stored)."""
    return hashlib.sha256(token.encode()).hexdigest()
