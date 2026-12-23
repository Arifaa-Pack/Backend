"""Browser notifications for staff (D71; OPEN_QUESTIONS #2, decided 1 Dec): Web Push with VAPID (RFC 8292).

The push carries no payload: it only wakes the CRM's service worker, which then reads `GET /v1/notifications`
with the person's own session. So nothing about a deal or a buyer ever passes through the browser vendors'
push services, and no message encryption (RFC 8291) is needed. Built on `cryptography` and `httpx`, both
already in the lock file (no new dependency).
"""

from __future__ import annotations

import base64
import time
from typing import Final
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

TTL_SECONDS: Final = 12 * 3600  # an alert older than half a day is no longer worth waking a phone for
_TOKEN_SECONDS: Final = 12 * 3600  # VAPID allows at most 24 h


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def new_keypair() -> tuple[str, str]:
    """A VAPID key pair: (private key PEM, public key for the browser's `applicationServerKey`)."""
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")
    return pem, public_key_of(pem)


def _key(private_pem: str) -> ec.EllipticCurvePrivateKey:
    key = serialization.load_pem_private_key(private_pem.encode("ascii"), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise TypeError("a VAPID key must be an EC P-256 key")
    return key


def public_key_of(private_pem: str) -> str:
    raw = (
        _key(private_pem)
        .public_key()
        .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    )
    return b64url(raw)


def vapid_header(private_pem: str, endpoint: str, subject: str, now: float | None = None) -> str:
    """`Authorization: vapid t=<JWT>, k=<public key>` for one push service (the JWT audience: its origin)."""
    key = _key(private_pem)
    parts = urlsplit(endpoint)
    claims = {
        "aud": f"{parts.scheme}://{parts.netloc}",
        "exp": int((now or time.time()) + _TOKEN_SECONDS),
        "sub": subject,
    }
    token = jwt.encode(claims, key, algorithm="ES256", headers={"typ": "JWT"})
    return f"vapid t={token}, k={public_key_of(private_pem)}"
