"""D71 (#2): the VAPID header of a payload-less Web Push (RFC 8292)."""

from __future__ import annotations

import base64

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from arifaa_pack.adapters import WebPushSender
from kx.core.webpush import new_keypair, public_key_of, vapid_header

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc:def"


def test_the_token_is_es256_for_the_push_services_origin() -> None:
    pem, public = new_keypair()
    header = vapid_header(pem, ENDPOINT, "mailto:it@example.com", now=1_800_000_000)
    token = header.removeprefix("vapid t=").split(", k=")[0]
    key = serialization.load_pem_private_key(pem.encode(), None).public_key()
    claims = jwt.decode(
        token, key, algorithms=["ES256"], audience="https://fcm.googleapis.com", options={"verify_exp": False}
    )
    assert claims == {
        "aud": "https://fcm.googleapis.com",
        "exp": 1_800_043_200,
        "sub": "mailto:it@example.com",
    }
    assert header.endswith(f", k={public}")
    raw = base64.urlsafe_b64decode(public + "=" * (-len(public) % 4))
    assert len(raw) == 65 and raw[0] == 4  # an uncompressed P-256 point (the browser's applicationServerKey)
    assert public_key_of(pem) == public


async def test_the_push_has_no_body_and_only_goes_to_https() -> None:
    pem, _ = new_keypair()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(201)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        sender = WebPushSender(http, pem, "mailto:it@example.com")
        assert await sender.push(ENDPOINT) == 201
        assert await sender.push("http://insecure.example.com/x") == 400
    (request,) = seen
    assert (
        request.content == b""
        and request.headers["TTL"]
        and request.headers["Authorization"].startswith("vapid t=")
    )


def test_a_non_ec_key_is_refused() -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        .decode()
    )
    with pytest.raises(TypeError):
        public_key_of(pem)
