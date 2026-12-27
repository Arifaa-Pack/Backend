"""Authentication (11 Nov, D26: in-house RS256 tokens; Cognito removed) and role checks.

Tokens are issued by the CRM's staff login (`kx.crm.auth.service`) and signed with the company's RSA key;
every API process verifies them with the public key (or, for another issuer, a JWKS URL). `mfa` is true only
after the authenticator-app (TOTP) step: an email-code login lets a person in but is not MFA for approvals,
price edits or settings (NIST SP 800-63B-4; OPEN_QUESTIONS #49).

Approvals and settings changes require a *human* principal with MFA; service tokens are refused.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, Final

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, Header, Request

from kx.core.errors import Forbidden, Unauthorized
from kx.core.logging import bind_ids
from kx.core.settings import CoreSettings, get_settings


class Role(StrEnum):
    MD = "md"
    MANAGER = "manager"
    ADMIN = "admin"
    SALES = "sales"
    CONTENT_EDITOR = "content_editor"  # D54 / SRS §3: edits and publishes website content; no CRM access
    SERVICE = "service"


@dataclass(frozen=True, slots=True)
class Principal:
    subject: str
    user_id: uuid.UUID | None
    role: Role
    mfa: bool
    is_human: bool
    session_id: uuid.UUID | None = None  # L1: the sign-in session the token belongs to (claim `sid`)
    # WP-E10 (CMS-AUTHOR): the person's readable name (claim `name`), so a package with its own database (the
    # CMS) can show who saved or published without reading the CRM's users table. None in older tokens.
    name: str | None = None
    # #333 (17 Dec): the sign-in used the authenticator app (claim `amr` has "otp"); `mfa` is any second step
    # (the authenticator or the emailed code). Only replacing an active authenticator needs this one (D4).
    authenticator: bool = False

    def has(self, *roles: Role) -> bool:
        """D70 (#105, 1 Dec): the MD is the master user and holds every role (manager and admin actions)."""
        return self.role in roles or self.role is Role.MD


class TokenIssuer:
    """Signs staff access tokens (RS256). Claims: sub, user_id, role, mfa, amr, iss, aud, iat, exp, jti, and
    when known `sid` (the sign-in session) and `name` (the person's full name, for display only)."""

    def __init__(
        self, private_key_pem: str, key_id: str, issuer: str, audience: str, ttl_seconds: int
    ) -> None:
        key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise TypeError("KX_JWT_PRIVATE_KEY must be an RSA private key")
        self._key: rsa.RSAPrivateKey = key
        self.key_id = key_id
        self._issuer, self._audience, self.ttl_seconds = issuer, audience, ttl_seconds

    @classmethod
    def from_settings(cls, settings: CoreSettings) -> TokenIssuer:
        pem = settings.jwt_private_key.get_secret_value() if settings.jwt_private_key else dev_private_key()
        return cls(
            pem,
            settings.jwt_key_id,
            settings.jwt_issuer,
            settings.jwt_audience,
            settings.auth.access_ttl_seconds,
        )

    @property
    def public_key(self) -> rsa.RSAPublicKey:
        return self._key.public_key()

    def issue(
        self,
        *,
        user_id: uuid.UUID,
        role: str,
        mfa: bool,
        amr: tuple[str, ...],
        now: datetime,
        session_id: uuid.UUID | None = None,
        name: str | None = None,
    ) -> str:
        claims: dict[str, Any] = {
            "sub": str(user_id),
            "user_id": str(user_id),
            "role": role,
            "mfa": mfa,
            "amr": list(amr),
            "iss": self._issuer,
            "aud": self._audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(seconds=self.ttl_seconds)).timestamp()),
            "jti": uuid.uuid4().hex,
        }
        if session_id is not None:  # L1: the API checks the session is still alive (sign-out, deactivation)
            claims["sid"] = str(session_id)
        display = clean_name(name)
        if display:  # WP-E10: shown as the author of CMS versions; never used for an access decision
            claims["name"] = display
        return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": self.key_id})

    def jwks(self) -> dict[str, Any]:
        """`GET /.well-known/jwks.json`: the public key for anyone verifying our tokens."""
        jwk: dict[str, Any] = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.public_key))
        jwk.update({"kid": self.key_id, "use": "sig", "alg": "RS256"})
        return {"keys": [jwk]}


_DEV_KEY: list[str] = []


def dev_private_key() -> str:
    """A process-local key for development and tests only (tokens die with the process)."""
    if not _DEV_KEY:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        _DEV_KEY.append(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ).decode()
        )
    return _DEV_KEY[0]


class JwtVerifier:
    """Verifies RS256 tokens: our own public key by default, or a JWKS URL for another issuer."""

    def __init__(self, settings: CoreSettings) -> None:
        self._settings = settings
        self._jwks = (
            jwt.PyJWKClient(settings.jwks_url, cache_keys=True, lifespan=3600) if settings.jwks_url else None
        )
        self._local = None if self._jwks else TokenIssuer.from_settings(settings).public_key

    def verify(self, token: str) -> Principal:
        try:
            key: Any = self._jwks.get_signing_key_from_jwt(token).key if self._jwks else self._local
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self._settings.jwt_audience,
                issuer=self._settings.jwt_issuer,
                options={"require": ["exp", "iat", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise Unauthorized("invalid or expired token", cause=_token_cause(exc)) from exc
        return principal_from_claims(claims)


def _token_cause(exc: jwt.PyJWTError) -> str:
    """The reason behind "invalid or expired token" (10 Dec): for the log only, never for the caller."""
    if isinstance(exc, jwt.ExpiredSignatureError):
        return "token_expired"
    if isinstance(exc, jwt.InvalidSignatureError):
        return "token_bad_signature"
    if isinstance(exc, jwt.InvalidAudienceError | jwt.InvalidIssuerError):
        return "token_wrong_audience"
    if isinstance(exc, jwt.MissingRequiredClaimError):
        return "token_missing_claim"
    if isinstance(exc, jwt.DecodeError):  # not three base64 parts: an empty variable, quotes, `Bearer Bearer`
        return "token_malformed"
    return f"token_invalid ({type(exc).__name__}: {exc})"


NAME_MAX = 200  # the CMS stores the name in a varchar(200) column


def clean_name(value: object) -> str | None:
    """A display name fit for a token claim: text, trimmed, at most NAME_MAX characters; else None."""
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())[:NAME_MAX].strip()
    return text or None


def principal_from_claims(claims: dict[str, Any]) -> Principal:
    role = Role(claims.get("custom:role") or claims.get("role") or "sales")
    amr = claims.get("amr") or []
    user_id = claims.get("custom:user_id") or claims.get("user_id")
    sid = claims.get("sid")
    return Principal(
        subject=str(claims["sub"]),
        user_id=uuid.UUID(user_id) if user_id else None,
        role=role,
        mfa=bool(claims.get("mfa")) or "mfa" in amr,
        is_human=role is not Role.SERVICE,
        session_id=uuid.UUID(sid) if sid else None,
        name=clean_name(claims.get("name")),
        authenticator="otp" in amr,
    )


_verifier: JwtVerifier | None = None


def _get_verifier(settings: Annotated[CoreSettings, Depends(get_settings)]) -> JwtVerifier:
    global _verifier  # noqa: PLW0603 - process-wide JWKS cache
    if _verifier is None:
        _verifier = JwtVerifier(settings)
    return _verifier


async def current_principal(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    verifier: JwtVerifier = Depends(_get_verifier),
) -> Principal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise Unauthorized("missing bearer token", cause="no_bearer_token")
    p = _who(verifier.verify(authorization.split(" ", 1)[1]))
    if p.is_human:  # 27 Dec: a refusal then says why and how to fix it (kx.core.errors.problem_response)
        request.state.staff = described(p)
    return p


# how a refusal names the people of each role (27 Dec, Hamthan: "requires role manager" explained nothing)
_ROLE_WORDS: Final[dict[Role, str]] = {
    Role.MD: "the MD",
    Role.MANAGER: "a manager",
    Role.ADMIN: "an administrator",
    Role.SALES: "a salesperson",
    Role.CONTENT_EDITOR: "a content editor",
    Role.SERVICE: "a service",
}


def described(p: Principal) -> str:
    """ "Rizwan (salesperson)": who is signed in, as an error names them."""
    role = _ROLE_WORDS[p.role].split(" ", 1)[1]
    return f"{p.name} ({role})" if p.name else role


def _who(p: Principal) -> Principal:
    """WP-G12 (#153): every later log line of this request says who it runs for (user id and role)."""
    bind_ids(user_id=p.user_id or p.subject, user_role=p.role.value)
    return p


# The process-wide verifier as a FastAPI dependency without parameters of its own, so a router-wide check
# (the CRM's live-session guard, L1) can read the Authorization header itself and add nothing to OpenAPI.
token_verifier = _get_verifier


def bearer_principal(authorization: str | None, verifier: JwtVerifier) -> Principal | None:
    """The caller when a bearer token is sent, else None (the route's own dependency decides if one is
    required). An invalid token raises Unauthorized, as current_principal does."""
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    return _who(verifier.verify(authorization.split(" ", 1)[1]))


def _role_refused(p: Principal, roles: tuple[Role, ...]) -> Forbidden:
    """27 Dec (Hamthan): who is signed in, who may do this, and what to do, in the answer itself."""
    # the MD holds every role (D70), named last
    allowed = [_ROLE_WORDS[r] for r in dict.fromkeys((*(r for r in roles if r is not Role.MD), Role.MD))]
    who = ", ".join(allowed[:-1]) + (" or " if len(allowed) > 1 else "") + allowed[-1]
    need = " or ".join(r.value for r in roles)
    return Forbidden(
        f"Only {who} can do this. You are signed in as {described(p)}.",
        cause=f"role_not_allowed (signed in as {p.role.value}, needs {need})",
        fix=f"ask {who} to do it, or sign in with such an account",
        reason="role_not_allowed",
    )


def require_role(*roles: Role) -> Callable[..., Awaitable[Principal]]:
    async def _dep(p: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if not p.has(*roles):
            raise _role_refused(p, roles)
        return p

    return _dep


def require_human_mfa(*roles: Role) -> Callable[..., Awaitable[Principal]]:
    """For approvals and settings: a person, signed in with the two-step verification (the authenticator
    or the emailed code, #333, 17 Dec), holding one of `roles`."""

    async def _dep(p: Annotated[Principal, Depends(current_principal)]) -> Principal:
        if not p.is_human:
            raise Forbidden("service tokens cannot perform this action", cause="service_token")
        if not p.mfa:
            # BE-15 (frontend, 19 Dec): `reason` lets the CRM send the person to the two-step sign-in and back
            raise Forbidden(
                "sign in again with the authenticator code or the email code to do this",
                cause="mfa_required",
                reason="mfa_required",
            )
        if roles and not p.has(*roles):
            raise _role_refused(p, roles)
        return p

    return _dep
