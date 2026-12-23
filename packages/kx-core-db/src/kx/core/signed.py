"""Small HMAC-signed tokens for public, short-lived capabilities (website chat sessions).

`<base64url(json claims)>.<hex HMAC-SHA256>` with an `exp` claim (unix seconds). Not a JWT on purpose: the
claims are ours only, never read by another party, and a tampered or expired token is simply refused.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from kx.core.identity import constant_time_equals, hmac_sha256_hex


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(secret: str, claims: dict[str, Any], *, expires_at: datetime) -> str:
    body = _b64(json.dumps({**claims, "exp": int(expires_at.timestamp())}, separators=(",", ":")).encode())
    return f"{body}.{hmac_sha256_hex(secret.encode(), body.encode())}"


def verify(
    secret: str, token: str, *, now: datetime, grace: timedelta | None = None
) -> dict[str, Any] | None:
    """The claims, or None when the token is malformed, tampered with or expired. `grace`: an expired token is
    still accepted for that long (only to RENEW a website session, 4 Dec: the visit keeps its deals)."""
    body, _, mac = token.partition(".")
    if not body or not mac or not constant_time_equals(hmac_sha256_hex(secret.encode(), body.encode()), mac):
        return None
    try:
        claims = json.loads(_unb64(body))
    except ValueError:
        return None
    limit = now - grace if grace is not None else now
    if not isinstance(claims, dict) or int(claims.get("exp", 0)) <= int(limit.timestamp()):
        return None
    return claims


# ---------------------------------------------------------------- channel link tokens (4 Dec)
_LINK_TTL_S = 24 * 3600


def link_token(secret: str, deal_id: uuid.UUID, *, now: datetime) -> str:
    """A Telegram deep-link payload (t.me/<bot>?start=<token>) that joins the chat to this deal's buyer:
    deal id (16 bytes) + issue time (4) + a 12-byte HMAC, base64url without padding: 43 characters, inside
    Telegram's 64-character [A-Za-z0-9_-] limit. Valid 24 hours; nothing is stored."""
    body = deal_id.bytes + int(now.timestamp()).to_bytes(4, "big")
    mac = bytes.fromhex(hmac_sha256_hex(secret.encode(), b"tg-link:" + body))[:12]
    return _b64(body + mac)


def read_link_token(secret: str, token: str, *, now: datetime) -> uuid.UUID | None:
    """The deal a link token names, or None when it is forged, malformed or older than 24 hours."""
    try:
        raw = _unb64(token)
    except ValueError:
        return None
    if len(raw) != 32:
        return None
    body, mac = raw[:20], raw[20:]
    good = bytes.fromhex(hmac_sha256_hex(secret.encode(), b"tg-link:" + body))[:12]
    if not constant_time_equals(good.hex(), mac.hex()):
        return None
    issued = int.from_bytes(body[16:], "big")
    if not 0 <= int(now.timestamp()) - issued <= _LINK_TTL_S:
        return None
    return uuid.UUID(bytes=body[:16])


# #149 (16 Dec, Hamthan): a staff member starts the bot once from the CRM (t.me/<bot>?start=st_<token>) so
# that staff notices also reach their Telegram; the token names the user, its HMAC has its own domain (a
# buyer's link token never stands in for it), valid 24 hours
STAFF_LINK_PREFIX = "st_"


def staff_link_token(secret: str, user_id: uuid.UUID, *, now: datetime) -> str:
    """The deep-link payload that tells the bot this chat is that staff member's (46 characters)."""
    body = user_id.bytes + int(now.timestamp()).to_bytes(4, "big")
    mac = bytes.fromhex(hmac_sha256_hex(secret.encode(), b"tg-staff:" + body))[:12]
    return STAFF_LINK_PREFIX + _b64(body + mac)


def read_staff_link(secret: str, payload: str, *, now: datetime) -> uuid.UUID | None:
    """The staff user a link payload names, or None when it is forged, malformed or older than 24 hours."""
    if not payload.startswith(STAFF_LINK_PREFIX):
        return None
    try:
        raw = _unb64(payload.removeprefix(STAFF_LINK_PREFIX))
    except ValueError:
        return None
    if len(raw) != 32:
        return None
    body, mac = raw[:20], raw[20:]
    good = bytes.fromhex(hmac_sha256_hex(secret.encode(), b"tg-staff:" + body))[:12]
    if not constant_time_equals(good.hex(), mac.hex()):
        return None
    if not 0 <= int(now.timestamp()) - int.from_bytes(body[16:], "big") <= _LINK_TTL_S:
        return None
    return uuid.UUID(bytes=body[:16])


# #299 (15 Dec, Hamthan): the "continue the chat" link in the Requirement Summary and quotation messages opens
# the website chat already as that buyer, on that deal, for 30 days. Its claim ("cont") is not a session's
# ("sid"), so neither token stands in for the other.
CONTINUE_DAYS = 30


def continue_token(secret: str, deal_id: uuid.UUID, *, now: datetime) -> str:
    """The token of a "continue the chat" link for `deal_id`, valid for `CONTINUE_DAYS`."""
    return sign(secret, {"cont": str(deal_id)}, expires_at=now + timedelta(days=CONTINUE_DAYS))


def continued_deal(secret: str, token: str, *, now: datetime) -> uuid.UUID | None:
    """The deal a "continue the chat" link opens, or None (tampered, expired, or another kind of token)."""
    claims = verify(secret, token, now=now)
    if not claims or "cont" not in claims:
        return None
    try:
        return uuid.UUID(str(claims["cont"]))
    except ValueError:
        return None


def continue_url(website_url: str, secret: str, deal_id: uuid.UUID, *, now: datetime) -> str:
    """The link itself: the website opens its chat with `?continue=<token>` (the widget sends it on start)."""
    return f"{website_url.rstrip('/')}/?continue={continue_token(secret, deal_id, now=now)}"
