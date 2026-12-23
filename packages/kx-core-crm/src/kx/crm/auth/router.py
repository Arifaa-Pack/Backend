"""Staff login + MFA routes (11 Nov, D26). Public: login, second step, refresh, recovery, logout (it always
works, #359). Authenticated: me, TOTP enrolment, password change.

The refresh token travels only in an HttpOnly, Secure, SameSite=Strict cookie scoped to `/v1/auth` (the CRM
screens and the API share the company domain); the access token is returned in the body and sent as
`Authorization: Bearer`. Each route opens its own transaction so a refused attempt still counts toward the
lock-out before the 401/429 answer.

M2: the public website is the same site as the API, so SameSite alone does not keep a script on it from
swapping the cookie for an access token. Every /v1/auth route therefore refuses a browser request whose
`Origin` is not a CRM origin (`AuthSettings.crm_origins`); non-browser clients send no Origin.
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import uuid
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Cookie, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, computed_field
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import JwtVerifier, Principal, current_principal, token_verifier
from kx.core.clientip import client_ip
from kx.core.errors import (
    DomainError,
    Forbidden,
    TooManyRequests,
    Unauthorized,
    Unavailable,
    problem_response,
)
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.core.signed import staff_link_token
from kx.crm._shared.api_context import ApiContext
from kx.crm.auth import service as svc
from kx.crm.auth.session_guard import signing_out
from kx.crm.models import User

log = get_logger(__name__)

COOKIE = "kx_refresh"
COOKIE_PATH = "/v1/auth"
Signed = Annotated[Principal, Depends(current_principal)]


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class ChallengeOut(BaseModel):
    challenge_token: str
    methods: list[Literal["totp", "email"]]  # what the buyer of this screen may use next, TOTP first
    totp_enrolled: bool
    expires_at: datetime


class ChallengeIn(BaseModel):
    challenge_token: str = Field(min_length=10, max_length=200)


class CodeIn(ChallengeIn):
    code: str = Field(min_length=6, max_length=10)


class StaffUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    role: str
    phone_e164: str | None
    is_active: bool
    is_away: bool
    languages: list[str]
    countries: list[str]
    category_codes: list[str]
    alert_channels: list[str]
    telegram_chat_id: str | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def telegram_linked(self) -> bool:
        """#149 (16 Dec): the staff member started the bot from the CRM's link: notices reach Telegram."""
        return self.telegram_chat_id is not None


class TelegramLinkOut(BaseModel):
    """#149: open this on the phone and press Start once; valid 24 hours."""

    url: str
    linked: bool


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"  # noqa: S105 - the OAuth token type name, not a secret
    expires_in: int
    mfa: bool  # #333: true after the two-step sign-in (authenticator or email code): approvals need it
    amr: list[str]
    must_change_password: bool
    totp_enrolled: bool
    user: StaffUserOut


class RefreshIn(BaseModel):
    refresh_token: str | None = None  # non-browser clients; browsers use the HttpOnly cookie


class TotpEnrolOut(BaseModel):
    secret: str  # show once, for manual entry
    otpauth_uri: str  # render as a QR code


class TotpConfirmIn(BaseModel):
    code: str = Field(min_length=6, max_length=10)


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class ResetStartIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ResetFinishIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    code: str = Field(min_length=6, max_length=10)
    new_password: str = Field(min_length=12, max_length=256)


def _client(request: Request, ip_header: str | None = None) -> tuple[str | None, str | None]:
    """M3: the client IP by the same rule as the website limits (Cloudflare header only from Cloudflare)."""
    return client_ip(request, ip_header), request.headers.get("user-agent")


def _refuse(r: svc.Refused) -> DomainError:
    """The caller gets the refusal's text (#357: sign-in names the problem; a refused refresh mostly says
    "session expired"); the log line gets the real cause (10 Dec). #274: a lock-out also says how long to wait
    (`retry_after`, the Retry-After header)."""
    if r.status == 429 and r.retry_after is not None:
        return TooManyRequests(r.detail, cause=r.cause, retry_after=r.retry_after)
    if r.status == 429:
        return TooManyRequests(r.detail, cause=r.cause)
    return Unauthorized(r.detail, cause=r.cause)


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per auth step
    deps = ctx.deps
    dbs = ctx.databases

    def crm_origin_only(request: Request) -> None:
        """M2: a browser call from any origin but the CRM screens is refused before the cookie is read."""
        origin = request.headers.get("origin")
        allowed = deps.auth.crm_origins
        if origin is not None and allowed is not None and origin not in allowed:
            raise Forbidden(
                "staff sign-in is only available from the CRM", cause=f"wrong_origin (Origin: {origin})"
            )

    r = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(crm_origin_only)])

    def tx() -> AbstractAsyncContextManager[AsyncSession]:
        return dbs.transaction(LogicalDb.CRM)

    def who(request: Request) -> tuple[str | None, str | None]:
        return _client(request, deps.auth.client_ip_header)

    def token_out(t: svc.Tokens, response: Response) -> TokenOut:
        # #358: the cookie lives as long as the session has left (the 12 h run from the sign-in, never from
        # the latest refresh), so the browser never keeps a refresh token the server would only refuse
        left = int((t.refresh_expires_at - deps.now()).total_seconds())
        response.set_cookie(
            COOKIE,
            t.refresh_token,
            max_age=max(left, 1),
            path=COOKIE_PATH,
            domain=deps.auth.cookie_domain,
            secure=deps.auth.cookie_secure,
            httponly=True,
            samesite="strict",  # M2
        )
        return TokenOut(
            access_token=t.access_token,
            expires_in=t.expires_in,
            mfa=t.mfa,
            amr=list(t.amr),
            must_change_password=t.must_change_password,
            totp_enrolled=t.totp_enrolled,
            user=StaffUserOut.model_validate(t.user),
        )

    @r.post("/login", response_model=ChallengeOut)
    async def login(body: LoginIn, request: Request) -> ChallengeOut:
        """Step 1: email + password. Answers the second steps on offer (TOTP first; email code fallback)."""
        async with tx() as s:
            result = await svc.login(s, deps, body.email, body.password, ip=who(request)[0])
        if isinstance(result, svc.Refused):
            raise _refuse(result)
        return ChallengeOut(
            challenge_token=result.token,
            methods=list(result.methods),
            totp_enrolled=result.totp_enrolled,
            expires_at=result.expires_at,
        )

    @r.post("/mfa/totp", response_model=TokenOut)
    async def mfa_totp(body: CodeIn, request: Request, response: Response) -> TokenOut:
        """Step 2 with the authenticator app: `mfa=true` (needed for approvals, price edits, settings)."""
        ip, ua = who(request)
        async with tx() as s:
            result = await svc.verify_second_step(
                s, deps, body.challenge_token, body.code, "totp", ip=ip, user_agent=ua
            )
        if isinstance(result, svc.Refused):
            raise _refuse(result)
        return token_out(result, response)

    @r.post("/mfa/email/send", status_code=204)
    async def mfa_email_send(body: ChallengeIn, request: Request) -> None:
        """Fallback second step: a 6-digit code to the staff member's work address (valid 10 minutes).
        Local stack only (`log_staff_codes`, KX_ENV=local): the code is also logged, and a mail failure is
        not an error, so staff can sign in on a PC with no mail server."""
        if deps.mailer is None and not deps.log_staff_codes:
            raise Unavailable("email codes are not available")
        async with tx() as s:
            result = await svc.send_email_code(s, deps, body.challenge_token, ip=who(request)[0])
        if isinstance(result, svc.Refused):
            raise _refuse(result)
        address, code = result
        if deps.log_staff_codes:
            log.warning("staff_sign_in_code_local_only", email=address, code=code, expires_in_minutes=10)
        if deps.mailer is None:
            return
        try:
            await deps.mailer.send_code(
                address, "Your sign-in code", f"Your sign-in code is {code}. It expires in 10 minutes."
            )
        except Unavailable:
            if not deps.log_staff_codes:
                raise

    @r.post("/mfa/email/verify", response_model=TokenOut)
    async def mfa_email_verify(body: CodeIn, request: Request, response: Response) -> TokenOut:
        """Step 2 with the email code: `mfa=true` like the authenticator (#333, 17 Dec), except the
        break-glass admin; replacing a working authenticator still needs an authenticator sign-in."""
        ip, ua = who(request)
        async with tx() as s:
            result = await svc.verify_second_step(
                s, deps, body.challenge_token, body.code, "email", ip=ip, user_agent=ua
            )
        if isinstance(result, svc.Refused):
            raise _refuse(result)
        return token_out(result, response)

    @r.post("/refresh", response_model=TokenOut)
    async def refresh(
        request: Request,
        response: Response,
        body: RefreshIn | None = None,
        kx_refresh: Annotated[str | None, Cookie()] = None,
    ) -> TokenOut | Response:
        """A new access token, at any time until the session's end (12 h after the sign-in; a refresh never
        moves it). Send no `Authorization` header (an old one is ignored) and no body in a browser: the
        `kx_refresh` cookie is sent by itself (`credentials: "include"`). The refresh token rotates and the
        new cookie ends with the session. Only one refresh at a time: a reused old token ends every session
        of the user (401 "you were signed out to keep your account safe ..."). Any 401 also clears the
        cookie: go to sign-in."""
        token = (body.refresh_token if body else None) or kx_refresh
        if not token:
            raise Unauthorized("no session", cause="no_refresh_token")
        ip, ua = who(request)
        async with tx() as s:
            result = await svc.refresh(s, deps, token, ip=ip, user_agent=ua)
        if isinstance(result, svc.Refused):
            # #359 review: returned, not raised. A raised refusal's answer is built anew without this
            # Set-Cookie, so the browser kept a refresh token the server only refuses, and after a lost reply
            # every CRM reload replayed it and signed the person out everywhere again.
            refused = problem_response(request, _refuse(result))
            refused.delete_cookie(COOKIE, path=COOKIE_PATH, domain=deps.auth.cookie_domain)
            return refused
        return token_out(result, response)

    @r.post("/logout", status_code=204)
    async def logout(
        request: Request,
        response: Response,
        verifier: Annotated[JwtVerifier, Depends(token_verifier)],
        body: RefreshIn | None = None,
        kx_refresh: Annotated[str | None, Cookie()] = None,
    ) -> None:
        """End this sign-in, always (#359, 22 Dec): `204`, and the `kx_refresh` cookie is cleared. Ended: the
        session of the refresh token (the cookie: send `credentials: "include"`; a client without cookies may
        send `{"refresh_token": ...}`), followed to the newest link of its chain, and the one a still-valid
        access token names. An expired, broken or missing access token is ignored, never refused, so signing
        out works after any idle time."""
        p = signing_out(request.headers.get("authorization"), verifier)
        sid, uid = (p.session_id, p.user_id) if p is not None else (None, None)
        tokens = sorted({t for t in (body.refresh_token if body else None, kx_refresh) if t})
        if tokens or sid is not None:
            async with tx() as s:
                await svc.logout(s, deps, tokens, session_id=sid, user_id=uid)
        # what named the ended session(s); a field ending in "cookie" or "token" would be hidden in the log
        named = [what for what, ok in (("refresh token", tokens), ("access token", sid)) if ok]
        log.info("auth.signed_out", sessions_named_by=named or ["nothing"])
        response.delete_cookie(COOKIE, path=COOKIE_PATH, domain=deps.auth.cookie_domain)

    @r.get("/me", response_model=StaffUserOut)
    async def me(p: Signed) -> StaffUserOut:
        """The signed-in staff member (name, role, languages, alert channels) for the screen header."""
        async with tx() as s:
            user = await s.get(User, p.user_id) if p.user_id else None
            if user is None:
                raise Unauthorized("unknown user", cause="token_user_gone")
            return StaffUserOut.model_validate(user)

    @r.get("/me/telegram-link", response_model=TelegramLinkOut)
    async def telegram_link(p: Signed) -> TelegramLinkOut:
        """#149 (16 Dec): the signed-in staff member's link to the company's Telegram bot (24 hours). Opening
        it and pressing Start once makes CRM notices (approval waiting, special price, pricing needed ...)
        reach their Telegram too. 503 when the bot is not set up."""
        uid = _uid(p)
        if not deps.telegram_bot or not deps.link_secret:
            raise Unavailable(
                "Telegram is not set up for this CRM",
                cause="telegram_unset",
                fix="set KX_AUTO_TELEGRAM__BOT_TOKEN, __BOT_USERNAME and __WEBHOOK_SECRET, then restart",
            )
        async with tx() as s:
            user = await s.get(User, uid)
            linked = user is not None and user.telegram_chat_id is not None
        token = staff_link_token(deps.link_secret, uid, now=deps.now())
        return TelegramLinkOut(
            url=f"https://t.me/{deps.telegram_bot.lstrip('@')}?start={token}", linked=linked
        )

    @r.post("/totp/enrol", response_model=TotpEnrolOut)
    async def totp_enrol(p: Signed) -> TotpEnrolOut:
        """A new authenticator seed for the signed-in user (active only after /totp/confirm). Replacing an
        active authenticator needs a TOTP sign-in (D4) and the user is told by email."""
        async with tx() as s:
            # D4 / #333: replacing an active authenticator needs an authenticator sign-in (not the email code)
            secret, uri, warn = await svc.begin_totp(s, deps, _uid(p), mfa=p.authenticator)
        if warn is not None and deps.mailer is not None:
            await deps.mailer.send_code(
                warn,
                "Your authenticator app is being replaced",
                "A new authenticator app is being set up for your CRM account. If this was not you, tell "
                "your admin at once.",
            )
        return TotpEnrolOut(secret=secret, otpauth_uri=uri)

    @r.post("/totp/confirm", status_code=204)
    async def totp_confirm(body: TotpConfirmIn, p: Signed) -> None:
        """The first code from the app switches TOTP on. Sign in again to get an MFA session."""
        async with tx() as s:
            refused = await svc.confirm_totp(s, deps, _uid(p), body.code)
        if refused is not None:  # #270: says why (an older QR code, the phone's clock)
            raise Unauthorized(svc.CODE_HINTS[refused], cause=refused)

    @r.post("/password", status_code=204)
    async def password_change(body: PasswordChangeIn, p: Signed, request: Request) -> None:
        """Change the password (ends every other session)."""
        ip = who(request)[0]
        async with tx() as s:
            result = await svc.change_password(
                s, deps, _uid(p), body.current_password, body.new_password, ip=ip, keep_session=p.session_id
            )
        if result is not None:
            raise _refuse(result)

    @r.post("/password/reset/start", status_code=202)
    async def reset_start(body: ResetStartIn, request: Request, background: BackgroundTasks) -> None:
        """Recovery: a code to the work address. Always 202 (nobody learns which addresses exist); 429 when
        the rate limit for this IP or this typed address is reached (the same for unknown addresses, M3).
        L6: the code is mailed after the response, so a real address answers as fast as an unknown one."""
        async with tx() as s:
            found = await svc.start_reset(s, deps, body.email, ip=who(request)[0])
        if isinstance(found, svc.Refused):
            raise _refuse(found)
        if found is not None and deps.mailer is not None:
            background.add_task(
                deps.mailer.send_code,
                found[0],
                "Reset your password",
                f"Your password reset code is {found[1]}. It expires in 10 minutes.",
            )

    @r.post("/password/reset/finish", status_code=204)
    async def reset_finish(body: ResetFinishIn, request: Request) -> None:
        """Recovery step 2: the emailed code + a new password (min 12 characters); every session ends."""
        ip = who(request)[0]
        async with tx() as s:
            result = await svc.finish_reset(s, deps, body.email, body.code, body.new_password, ip=ip)
        if result is not None:
            raise _refuse(result)

    return r


def _uid(p: Principal) -> uuid.UUID:
    if p.user_id is None:
        raise Unauthorized("token has no CRM user id", cause="token_no_user")
    return p.user_id


__all__ = ["COOKIE", "StaffUserOut", "router"]
