"""In-house staff login + MFA (11 Nov, D26; replaces Amazon Cognito).

Flow (platform docs: Recommendation "Staff login + MFA", Fallback plan "Staff login"):
1. `login(email, password)` -> a short-lived challenge and the second steps on offer.
2. `verify_second_step(challenge, code, "totp")` (the authenticator app) or `"email"` after
   `send_email_code` -> tokens with `mfa=true`: #333 (17 Dec, Hamthan) either one is the two-step sign-in,
   for every approval and action the role allows (it replaced #49, which wanted the authenticator for
   approvals). The break-glass admin alone needs its authenticator. Replacing an active authenticator still
   needs an authenticator sign-in (D4: someone with only the mailbox cannot swap it).
3. Access token: RS256, 15 minutes. Refresh token: random, only its hash stored, rotated on every use.
* 5 wrong passwords or codes from one client IP lock that IP out of the account for 15 minutes; 50 from all
  IPs lock the account (M3: one attacker cannot keep a staff member out from everywhere). #274 / #277
  (16 Dec): the three numbers are CRM settings (`auth.*`) the manager, the MD or the admin change, and a
  lock-out says how many minutes to wait (`Retry-After`).
* #280 (16 Dec): a one-time password works 24 hours; #334 (17 Dec): the admin, the manager and the MD issue a
  new one at any time. #270: a refused authenticator code says why (already used, the phone's clock, an
  older QR code). Sign-in, the email
  code and password recovery have per-IP and per-account rate limits (`kx.crm.auth.throttle`). Every login,
  failure, lock and MFA change is audited.
* A break-glass admin still needs its TOTP (no MFA bypass) and every use notifies the MD and the manager.

Functions return an outcome instead of raising for a refused attempt, so the caller can commit the
failed-attempt counter before answering 401/429 (a raised error would roll it back).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.causes import fix_for
from kx.core.errors import Forbidden, NotFound, RuleViolation, Unavailable
from kx.core.event_payloads import StaffNotice
from kx.core.identity import new_id, normalise_email
from kx.core.logging import get_logger
from kx.core.passwords import (
    CodeRefusal,
    hash_password,
    new_numeric_code,
    new_token,
    new_totp_secret,
    otpauth_uri,
    password_problem,
    temporary_password,
    token_hash,
    totp_refusal,
    verify_password,
    verify_totp,
)
from kx.core.settings import RateLimit
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.auth.session_guard import closed_account
from kx.crm.auth.throttle import account_key, ip_key
from kx.crm.deps import CrmDeps
from kx.crm.models import AuthChallenge, AuthSession, StaffCredential, User

log = get_logger(__name__)
Factor = Literal["totp", "email"]
# #357 (22 Dec, Hamthan): a refused sign-in says what is wrong (before: "email or password is not correct" for
# all of them). A deactivated or deleted account is named only after its right password (session_guard).
NO_ACCOUNT: Final = "there is no account with this email address"
WRONG_PASSWORD: Final = "the password is not correct"  # noqa: S105 - a message, not a password
NO_PASSWORD: Final = "this account has no password yet: ask your manager or an admin"  # noqa: S105
SESSION_EXPIRED: Final = "session expired; sign in again"
# #358 (22 Dec, Hamthan): an already renewed sign-in came back (two tabs renewing at once, a reply lost on the
# way, or a stolen copy): every session of the user ends, and the person is told why in plain words.
SESSION_REUSED: Final = (
    "you were signed out to keep your account safe: this sign-in was renewed twice (two open tabs, or a lost "
    "connection). Sign in again with your email and password"
)
BUSY: Final = "too many requests; try again later"  # M3 rate limit (never says whether the account exists)
# M3: an IP where the account finished a sign-in lately is "known" for this long and skips the per-account
# bucket, so attempts on the account from elsewhere cannot keep the staff member out (lockout DoS)
KNOWN_IP_SECONDS: Final = 30 * 24 * 3600
LOCKED: Final = "too many failed attempts; try again later"
TEMP_PASSWORD_HOURS: Final = 24  # #280 (16 Dec): a one-time password works this long
TEMP_EXPIRED: Final = "your one-time password has expired: ask your manager for a new one"
# #270 (16 Dec): what a refused authenticator code tells the person (the cause also goes to the log)
CODE_HINTS: Final[dict[str, str]] = {
    "wrong_code": "the code is not correct",
    "code_reused": "this code was already used: wait for the next code in your authenticator app",
    "clock_drift": (
        "the code does not match the time: your phone's clock seems off; set it to set the time "
        "automatically, then use the newest code"
    ),
    "stale_enrolment": (
        "this code comes from an older QR code: setting up again made a new one; scan the newest QR code"
    ),
}


@dataclass(frozen=True, slots=True)
class Refused:
    status: Literal[401, 403, 429]
    detail: str
    cause: str | None = None  # 10 Dec: the real reason, for the log only (kx.core.causes.FIXES)
    retry_after: int | None = None  # #274: seconds until a lock-out ends (the Retry-After header)


@dataclass(frozen=True, slots=True)
class Lockout:
    """#274 / #277 (16 Dec): the lock-out numbers, from the CRM settings (the manager, the MD or the admin
    change them): wrong tries from one PC, from all PCs together, and the minutes a lock-out lasts."""

    per_pc: int
    account: int
    minutes: int


async def lockout_rules(session: AsyncSession, deps: CrmDeps) -> Lockout:
    s = await deps.settings.get(session)
    return Lockout(s.auth_max_failed_attempts, s.auth_account_lock_failures, s.auth_lockout_minutes)


def locked_refusal(cause: str, seconds: int) -> Refused:
    """#274 / #277: a lock-out says how long to wait (the same words for an address that does not exist)."""
    minutes = max(1, -(-seconds // 60))
    return Refused(
        429,
        f"too many failed attempts; try again in {minutes} minute{'s' if minutes != 1 else ''}",
        cause,
        retry_after=max(1, seconds),
    )


@dataclass(frozen=True, slots=True)
class Challenge:
    token: str
    methods: tuple[Factor, ...]
    totp_enrolled: bool
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime
    mfa: bool
    amr: tuple[str, ...]
    user: User
    must_change_password: bool
    totp_enrolled: bool


def _system() -> Actor:
    return Actor.system("staff_login")


def _as_user(user: User) -> Actor:
    return Actor("user", str(user.id), user.id)


async def _user_by_email(session: AsyncSession, email: str) -> User | None:
    try:
        address = normalise_email(email)
    except ValueError:
        return None
    return (await session.execute(select(User).where(User.email == address))).scalar_one_or_none()


async def _over_limit(deps: CrmDeps, *buckets: tuple[str, str, RateLimit]) -> bool:
    """M3: True when any (scope, key, limit) bucket is empty (each one is charged until one refuses)."""
    for scope, key, limit in buckets:
        if not await deps.throttle.take(scope, key, limit):
            log.warning("auth.rate_limited", scope=scope)
            return True
    return False


def _fail_key(email: str, ip: str | None) -> str:
    return f"fail:{account_key(email)}:{ip_key(ip)}"


def _known_key(email: str, ip: str | None) -> str:
    return f"known:{account_key(email)}:{ip_key(ip)}"


async def _locked(
    deps: CrmDeps,
    rules: Lockout,
    cred: StaffCredential | None,
    *,
    email: str,
    ip: str | None,
    now: datetime,
) -> Refused | None:
    """M3: locked for this client IP (per account + IP failures) or, as the backstop, for every IP. Says which
    (`account_locked` / `ip_locked`, 10 Dec) and, #274, for how long; else None."""
    if cred is not None and cred.locked_until is not None and cred.locked_until > now:
        return locked_refusal("account_locked", int((cred.locked_until - now).total_seconds()))
    key = _fail_key(email, ip)
    if await deps.throttle.count(key) >= rules.per_pc:
        return locked_refusal("ip_locked", await deps.throttle.seconds_left(key) or rules.minutes * 60)
    return None


# ---------------------------------------------------------------- step 1: password
async def login(
    session: AsyncSession, deps: CrmDeps, email: str, password: str, *, ip: str | None = None
) -> Challenge | Refused:
    now = deps.now()
    a = deps.auth
    buckets = [("login_ip", ip_key(ip), a.rate_login_ip)]
    if ip is None or await deps.throttle.count(_known_key(email, ip)) == 0:
        buckets.append(("login_account", account_key(email), a.rate_login_account))
    if await _over_limit(deps, *buckets):
        return Refused(429, BUSY, "rate_limited")
    user = await _user_by_email(session, email)
    cred = await session.get(StaffCredential, user.id, with_for_update=True) if user else None
    who = str(user.email) if user else email
    rules = await lockout_rules(session, deps)
    if lock := await _locked(deps, rules, cred, email=who, ip=ip, now=now):  # an unknown address too
        return lock
    if user is None or cred is None:  # tries on an unknown address still count toward this PC's lock-out
        await deps.throttle.bump(_fail_key(who, ip), rules.minutes * 60)
        if user is None:
            return Refused(401, NO_ACCOUNT, "unknown_email")
        return Refused(401, NO_PASSWORD, "no_password_set")
    closed = closed_account(is_active=user.is_active, deleted=user.deleted_at is not None)
    if not verify_password(password, cred.password_hash):
        # #357: a wrong password counts the same on every account (this PC, the account-wide lock, the audit),
        # so neither the answer nor a later lock-out tells a switched-off account from a live one
        await _failed(session, deps, rules, user, cred, now=now, what="password", ip=ip)
        why = f"{closed[1]} (and a wrong password)" if closed is not None else "wrong_password"
        return Refused(401, WRONG_PASSWORD, why)
    # #357: deactivated / deleted is named only to someone who typed the right password
    if closed is not None:
        return Refused(401, *closed)
    expiry = cred.temp_password_expires_at if cred.must_change_password else None
    if expiry is not None and expiry <= now:  # #280: the right one-time password, too late
        return Refused(401, TEMP_EXPIRED, "temp_password_expired")
    token = new_token()
    expires = now + timedelta(seconds=deps.auth.code_ttl_seconds)
    session.add(
        AuthChallenge(
            id=new_id(), user_id=user.id, purpose="login", token_hash=token_hash(token), expires_at=expires
        )
    )
    await session.flush()
    enrolled = cred.totp_enabled_at is not None
    if cred.is_break_glass and enrolled:  # #333: the break-glass admin signs in with its authenticator only
        return Challenge(token, ("totp",), enrolled, expires)
    return Challenge(token, ("totp", "email") if enrolled else ("email",), enrolled, expires)


async def _failed(
    session: AsyncSession,
    deps: CrmDeps,
    rules: Lockout,
    user: User,
    cred: StaffCredential,
    *,
    now: datetime,
    what: str,
    ip: str | None,
) -> None:
    """M3: a wrong password or code counts for this account + client IP (`rules.per_pc` locks that IP out for
    `rules.minutes`) and toward the account-wide backstop (`rules.account`; #274: CRM settings)."""
    lock_seconds = rules.minutes * 60
    from_ip = await deps.throttle.bump(_fail_key(str(user.email), ip), lock_seconds)
    cred.failed_attempts += 1
    account_locked = cred.failed_attempts >= rules.account
    if account_locked:
        cred.locked_until = now + timedelta(minutes=rules.minutes)
        cred.failed_attempts = 0
    ip_locked = from_ip >= rules.per_pc
    await session.flush()
    await record(
        session,
        _system(),
        "auth.locked" if account_locked or ip_locked else "auth.login_failed",
        "user",
        user.id,
        after={
            "factor": what,
            "ip": ip,
            "scope": "account" if account_locked else "ip" if ip_locked else None,
            "locked_until": (
                cred.locked_until
                if account_locked
                else now + timedelta(seconds=lock_seconds)
                if ip_locked
                else None
            ),
        },
    )


# ---------------------------------------------------------------- step 2: TOTP or email code
async def _open_challenge(
    session: AsyncSession, token: str, now: datetime, purpose: str = "login"
) -> AuthChallenge | None:
    row = (
        await session.execute(
            select(AuthChallenge)
            .where(AuthChallenge.token_hash == token_hash(token), AuthChallenge.purpose == purpose)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None or row.consumed_at is not None or row.expires_at <= now:
        return None
    return row


async def send_email_code(
    session: AsyncSession, deps: CrmDeps, token: str, *, ip: str | None = None
) -> tuple[str, str] | Refused:
    """Fallback second step: a 6-digit code to the work address. Returns (address, code) for the caller to
    send after commit; only the code's hash is stored. M3: limited per client IP and per account."""
    now = deps.now()
    if await _over_limit(deps, ("mfa_send_ip", ip_key(ip), deps.auth.rate_mfa_send_ip)):
        return Refused(429, BUSY, "rate_limited")
    challenge = await _open_challenge(session, token, now)
    if challenge is None:
        return Refused(401, "the sign-in step expired; start again", "challenge_expired")
    user = await session.get(User, challenge.user_id)
    assert user is not None  # FK
    if await _over_limit(deps, ("mfa_send_account", str(user.id), deps.auth.rate_mfa_send_account)):
        return Refused(429, BUSY, "rate_limited")
    code = new_numeric_code()
    challenge.code_hash, challenge.tries = token_hash(code), 0
    challenge.expires_at = now + timedelta(seconds=deps.auth.code_ttl_seconds)
    await session.flush()
    return str(user.email), code


async def verify_second_step(
    session: AsyncSession,
    deps: CrmDeps,
    token: str,
    code: str,
    factor: Factor,
    *,
    ip: str | None = None,
    user_agent: str | None = None,
) -> Tokens | Refused:
    now = deps.now()
    challenge = await _open_challenge(session, token, now)
    if challenge is None:
        return Refused(401, "the sign-in step expired; start again", "challenge_expired")
    user = await session.get(User, challenge.user_id)
    cred = await session.get(StaffCredential, challenge.user_id, with_for_update=True)
    assert user is not None and cred is not None  # FK
    rules = await lockout_rules(session, deps)
    if lock := await _locked(deps, rules, cred, email=str(user.email), ip=ip, now=now):  # codes count too
        return lock
    challenge.tries += 1
    if challenge.tries > deps.auth.code_max_tries:
        challenge.consumed_at = now
        await session.flush()
        return Refused(429, "too many codes tried; sign in again", "too_many_codes")
    refusal = _check_factor(deps, cred, code=code, factor=factor, challenge=challenge, now=now)
    if refusal is not None:
        await _failed(session, deps, rules, user, cred, now=now, what=factor, ip=ip)
        return Refused(401, CODE_HINTS[refusal], refusal)  # #270: says why (the cause is logged too)
    challenge.consumed_at = now
    amr = ("pwd", "otp") if factor == "totp" else ("pwd", "email")
    await deps.throttle.clear(_fail_key(str(user.email), ip))  # signed in from here: this IP starts afresh
    if ip is not None:
        await deps.throttle.bump(_known_key(str(user.email), ip), KNOWN_IP_SECONDS)
    return await _issue(session, deps, user, cred, amr, ip=ip, user_agent=user_agent)


def _check_factor(
    deps: CrmDeps,
    cred: StaffCredential,
    *,
    code: str,
    factor: Factor,
    challenge: AuthChallenge,
    now: datetime,
) -> CodeRefusal | None:
    """None when the code is right; else why not (#270: an authenticator code says what to do)."""
    if factor == "email":
        ok = challenge.code_hash is not None and challenge.code_hash == token_hash(code.strip())
        return None if ok else "wrong_code"
    if cred.totp_secret_enc is None or cred.totp_enabled_at is None or deps.seed_box is None:
        return "wrong_code"
    secret = deps.seed_box.open(cred.totp_secret_enc)
    step = verify_totp(secret, code, now, last_step=cred.totp_last_step)
    if step is None:
        return _why_refused(deps, cred, secret, code, now)
    cred.totp_last_step = step  # a code can never be replayed
    return None


def _why_refused(
    deps: CrmDeps,
    cred: StaffCredential,
    secret: str,
    code: str,
    now: datetime,
    *,
    older: str | None = None,
) -> CodeRefusal:
    """Why an authenticator code was refused; `older` is the sealed seed of the older QR code (default: the
    one a set-up replaced; while a replacement waits: the live one)."""
    previous = None
    sealed = older or cred.totp_previous_enc
    if sealed is not None and deps.seed_box is not None:
        try:
            previous = deps.seed_box.open(sealed)
        except Exception:  # an old seed sealed with a key since rotated: no hint, never an error
            previous = None
    return totp_refusal(secret, code, now, last_step=cred.totp_last_step, previous=previous)


async def _issue(
    session: AsyncSession,
    deps: CrmDeps,
    user: User,
    cred: StaffCredential,
    amr: tuple[str, ...],
    *,
    ip: str | None,
    user_agent: str | None,
    expires_at: datetime | None = None,
) -> Tokens:
    if deps.tokens is None:
        raise Unavailable("staff login is not configured (no token signing key)")
    now = deps.now()
    # #333 (17 Dec): the authenticator or the emailed code is the second step (the break-glass admin: TOTP)
    mfa = "otp" in amr or ("email" in amr and not cred.is_break_glass)
    refresh = new_token()
    # L7: a refreshed session keeps the sign-in's end (absolute lifetime = refresh_ttl_seconds)
    expires = expires_at or now + timedelta(seconds=deps.auth.refresh_ttl_seconds)
    session_id = new_id()
    session.add(
        AuthSession(
            id=session_id,
            user_id=user.id,
            token_hash=token_hash(refresh),
            amr=list(amr),
            mfa=mfa,
            expires_at=expires,
            user_agent=(user_agent or "")[:300] or None,
            ip=ip,
        )
    )
    cred.last_login_at, cred.failed_attempts, cred.locked_until = now, 0, None
    await session.flush()
    emits = (await _break_glass_notice(session, user, now),) if cred.is_break_glass else ()
    await record(session, _as_user(user), "auth.login", "user", user.id, after={"amr": list(amr)}, emit=emits)
    return Tokens(
        access_token=deps.tokens.issue(  # WP-E10: the name shows as the author of CMS versions
            user_id=user.id,
            role=user.role,
            mfa=mfa,
            amr=amr,
            now=now,
            session_id=session_id,
            name=user.full_name,
        ),
        expires_in=deps.tokens.ttl_seconds,
        refresh_token=refresh,
        refresh_expires_at=expires,
        mfa=mfa,
        amr=amr,
        user=user,
        must_change_password=cred.must_change_password,
        totp_enrolled=cred.totp_enabled_at is not None,
    )


async def _break_glass_notice(session: AsyncSession, user: User, now: datetime) -> Emit:
    """Fallback plan: "Break-glass admin account (no MFA bypass, every use alerted)"."""
    people = {
        u.id: staff.staff_contact(u)
        for u in (await staff.md_user(session), await staff.manager_user(session))
    }
    people.pop(user.id, None)
    return Emit(
        ev.STAFF_NOTICE,
        "user",
        user.id,
        StaffNotice(
            deal_ref=None,
            notify=tuple(people.values()),
            text=f"Break-glass admin account {user.email} signed in at {now:%Y-%m-%d %H:%M} UTC.",
            key=f"break-glass:{user.id}:{now:%Y%m%d%H%M%S}",
        ),
    )


# ---------------------------------------------------------------- refresh / logout
async def refresh(
    session: AsyncSession, deps: CrmDeps, token: str, *, ip: str | None = None, user_agent: str | None = None
) -> Tokens | Refused:
    """Rotate: the presented refresh token is revoked and a new session replaces it. A reused (already
    rotated) token revokes every session of that user (token theft), while its sign-in still lives."""
    now = deps.now()
    row = (
        await session.execute(
            select(AuthSession).where(AuthSession.token_hash == token_hash(token)).with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        return Refused(401, SESSION_EXPIRED, "session_not_found")
    # an old token says nothing more (a forgotten one may sit in a log); #358 review: checked before reuse, so
    # a rotated token replayed after its sign-in's end (every link shares that end) no longer signs the user
    # out everywhere, and the answer does not confirm the string was ever a real token
    if row.expires_at <= now:
        return Refused(401, SESSION_EXPIRED, "session_expired")
    if row.revoked_at is not None:
        if row.replaced_by is not None:  # replay of a rotated token: theft, or two tabs, or a lost reply
            await _revoke_all(session, row.user_id, now)
            return Refused(401, SESSION_REUSED, "refresh_reused")
        return Refused(401, SESSION_EXPIRED, "session_revoked")
    user = await session.get(User, row.user_id)
    cred = await session.get(StaffCredential, row.user_id)
    if user is None or cred is None:
        return Refused(401, SESSION_EXPIRED, "token_user_gone")
    # #357: a live refresh token proves who this is, so a switched-off account hears why
    if closed := closed_account(is_active=user.is_active, deleted=user.deleted_at is not None):
        return Refused(401, *closed)
    if cred.locked_until is not None and cred.locked_until > now:  # L7: a locked account cannot refresh
        return Refused(401, SESSION_EXPIRED, "refresh_locked")
    tokens = await _issue(
        session, deps, user, cred, tuple(row.amr), ip=ip, user_agent=user_agent, expires_at=row.expires_at
    )
    new_session = await session.scalar(
        select(AuthSession.id).where(AuthSession.token_hash == token_hash(tokens.refresh_token))
    )
    row.revoked_at, row.replaced_by = now, new_session
    await session.flush()
    return tokens


async def _revoke_all(
    session: AsyncSession, user_id: uuid.UUID, now: datetime, *, keep: uuid.UUID | None = None
) -> None:
    stmt = update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if keep is not None:
        stmt = stmt.where(AuthSession.id != keep)
    await session.execute(stmt.values(revoked_at=now))


async def logout(
    session: AsyncSession,
    deps: CrmDeps,
    tokens: Sequence[str] = (),
    *,
    session_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> None:
    """End a sign-in: the session each refresh token belongs to and / or the one a valid access token names
    (`sid`), both followed to the newest link of their refresh chain. L1 (19 Nov live re-test): a client
    without the refresh cookie used to sign out without ending anything, and its access token kept working.
    #359 (22 Dec): a browser still holding an older, rotated cookie (a refresh reply lost on the way) ends the
    live session too; such a token could end every session through a refresh replay anyway."""
    now = deps.now()
    heads: set[uuid.UUID] = set()
    for token in tokens:
        row = await session.scalar(select(AuthSession.id).where(AuthSession.token_hash == token_hash(token)))
        if row is not None:
            heads.add(await _chain_head(session, row))
    if heads:
        await session.execute(
            update(AuthSession)
            .where(AuthSession.id.in_(heads), AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    if session_id is not None and user_id is not None:
        head = await _chain_head(session, session_id)
        await session.execute(
            update(AuthSession)
            .where(AuthSession.id == head, AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )


# ---------------------------------------------------------------- TOTP enrolment, passwords
async def begin_totp(
    session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID, *, mfa: bool
) -> tuple[str, str, str | None]:
    """A new seed (not active until confirmed with a code). Returns (secret, otpauth URI, address to warn).

    D4 (architecture guide): replacing an ACTIVE authenticator needs a TOTP (MFA) session. Otherwise anyone
    who can read the staff member's mailbox could sign in with an email code, swap the authenticator and gain
    approval rights. A lost phone is reset by an admin (`reset_mfa`), after which enrolling works again from
    an email-code session. A replacement is journalled and the user is told by email (third value)."""
    if deps.seed_box is None:
        raise Unavailable("TOTP is not configured (no KX_AUTH__ENCRYPTION_KEY)")
    user, cred = await _user_and_cred(session, user_id)
    replacing = cred.totp_enabled_at is not None
    if replacing and not mfa:
        raise Forbidden(
            "sign in with your authenticator app to replace it; if you lost it, ask an admin to reset it"
        )
    secret = new_totp_secret()
    if replacing:  # BE-04 (19 Dec): the live authenticator keeps working until the new one's first code
        cred.totp_pending_enc = deps.seed_box.seal(secret)
    else:
        if cred.totp_secret_enc is not None:  # #270: kept only to say "scan the newest QR code"
            cred.totp_previous_enc = cred.totp_secret_enc
        cred.totp_secret_enc, cred.totp_enabled_at, cred.totp_last_step = (
            deps.seed_box.seal(secret),
            None,
            None,
        )
        cred.totp_pending_enc = None
    await session.flush()
    if replacing:
        await record(session, _as_user(user), "auth.totp_replacement_started", "user", user.id)
    return (
        secret,
        otpauth_uri(secret, str(user.email), deps.auth.totp_issuer),
        str(user.email) if replacing else None,
    )


async def confirm_totp(
    session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID, code: str
) -> CodeRefusal | None:
    """The first code from the app switches TOTP on: None, or why the code was refused (#270: the code of
    an older QR code, a phone clock that is off)."""
    user, cred = await _user_and_cred(session, user_id)
    pending = cred.totp_pending_enc  # BE-04: a replacement waiting beside the live authenticator
    sealed = pending or cred.totp_secret_enc
    if sealed is None or deps.seed_box is None:
        return "wrong_code"
    secret = deps.seed_box.open(sealed)
    step = verify_totp(secret, code, deps.now())
    if step is None:
        return _why_refused(
            deps, cred, secret, code, deps.now(), older=cred.totp_secret_enc if pending else None
        )
    if pending is not None:  # the new one goes live; the old one is kept only for the "newest QR" hint
        cred.totp_previous_enc, cred.totp_secret_enc, cred.totp_pending_enc = (
            cred.totp_secret_enc,
            pending,
            None,
        )
    cred.totp_enabled_at, cred.totp_last_step = deps.now(), step
    await session.flush()
    await record(session, _as_user(user), "auth.totp_enrolled", "user", user.id)
    return None


async def change_password(
    session: AsyncSession,
    deps: CrmDeps,
    user_id: uuid.UUID,
    current: str,
    new: str,
    *,
    ip: str | None = None,
    keep_session: uuid.UUID | None = None,
) -> Refused | None:
    """The signed-in user changes their password: every OTHER session ends, the one in use stays (L1: the
    API now checks sessions on every request, so ending it too would sign the user out mid-way)."""
    user, cred = await _user_and_cred(session, user_id)
    if not verify_password(current, cred.password_hash):
        rules = await lockout_rules(session, deps)
        await _failed(session, deps, rules, user, cred, now=deps.now(), what="password_change", ip=ip)
        return Refused(401, "the current password is not correct", "wrong_current_password")
    keep = await _chain_head(session, keep_session) if keep_session is not None else None
    await _set_password(session, deps, user, cred, new, must_change=False, keep=keep)
    return None


async def _chain_head(session: AsyncSession, session_id: uuid.UUID) -> uuid.UUID:
    """The newest session of a refresh-rotation chain (a token may name an older link of it)."""
    current = session_id
    for _ in range(500):
        nxt = await session.scalar(select(AuthSession.replaced_by).where(AuthSession.id == current))
        if nxt is None:
            return current
        current = nxt
    return current


async def _set_password(
    session: AsyncSession,
    deps: CrmDeps,
    user: User,
    cred: StaffCredential,
    new: str,
    *,
    must_change: bool,
    keep: uuid.UUID | None = None,
) -> None:
    if (problem := password_problem(new)) is not None:
        raise RuleViolation(problem, reason="weak_password")
    cred.password_hash, cred.password_changed_at, cred.must_change_password = (
        hash_password(new),
        deps.now(),
        must_change,
    )
    if not must_change:  # #280: the person's own password: no one-time password is waiting any more
        cred.temp_password_expires_at = None
    await _revoke_all(session, user.id, deps.now(), keep=keep)  # the other sessions end with the old password
    await session.flush()
    await record(session, _system(), "auth.password_changed", "user", user.id)


def _reset_wrong_key(email: str) -> str:
    return f"reset_wrong:{account_key(email)}"


async def _reset_refused(deps: CrmDeps, email: str, ip: str | None, step: Literal["start", "finish"]) -> bool:
    """M3: per-IP and per-account buckets, and the reset lock after `reset_max_wrong_codes` wrong codes.
    Keyed by the typed address, so an unknown address is refused exactly like a real one."""
    a = deps.auth
    ip_limit, account_limit = (
        (a.rate_reset_start_ip, a.rate_reset_start_account)
        if step == "start"
        else (a.rate_reset_finish_ip, a.rate_reset_finish_account)
    )
    if await _over_limit(
        deps,
        (f"reset_{step}_ip", ip_key(ip), ip_limit),
        (f"reset_{step}_account", account_key(email), account_limit),
    ):
        return True
    return await deps.throttle.count(_reset_wrong_key(email)) >= a.reset_max_wrong_codes


async def start_reset(
    session: AsyncSession, deps: CrmDeps, email: str, *, ip: str | None = None
) -> tuple[str, str] | Refused | None:
    """Recovery by email code. Returns (address, code) to send, or None (unknown address: same answer to the
    caller, so nobody learns which addresses exist). M3: rate limited (at most `rate_reset_start_account`
    starts per account), and only the newest code is live: a new start ends the previous one."""
    if await _reset_refused(deps, email, ip, "start"):
        return Refused(429, BUSY, "rate_limited")
    user = await _user_by_email(session, email)
    if user is None or not user.is_active or await session.get(StaffCredential, user.id) is None:
        # the caller hears "sent" either way (no enumeration); the log says why nothing was sent (10 Dec)
        why = (
            "unknown_email" if user is None else "user_inactive" if not user.is_active else "no_password_set"
        )
        log.info("auth.reset_not_sent", cause=why, fix=fix_for(why))
        return None
    await session.execute(
        update(AuthChallenge)
        .where(
            AuthChallenge.user_id == user.id,
            AuthChallenge.purpose == "reset",
            AuthChallenge.consumed_at.is_(None),
        )
        .values(consumed_at=deps.now())
    )
    code = new_numeric_code()
    session.add(
        AuthChallenge(
            id=new_id(),
            user_id=user.id,
            purpose="reset",
            token_hash=token_hash(f"reset:{user.id}:{new_token()}"),
            code_hash=token_hash(code),
            expires_at=deps.now() + timedelta(seconds=deps.auth.code_ttl_seconds),
        )
    )
    await session.flush()
    return str(user.email), code


async def finish_reset(
    session: AsyncSession, deps: CrmDeps, email: str, code: str, new: str, *, ip: str | None = None
) -> Refused | None:
    """M3: every wrong code (or unknown address) counts toward the reset lock of that address."""
    now = deps.now()
    if await _reset_refused(deps, email, ip, "finish"):
        return Refused(429, BUSY, "rate_limited")
    wrong = _reset_wrong_key(email)
    lock_seconds = (await lockout_rules(session, deps)).minutes * 60
    user = await _user_by_email(session, email)
    if user is None:
        await deps.throttle.bump(wrong, lock_seconds)
        return Refused(401, "the code is not correct or has expired", "unknown_email")
    row = (
        await session.execute(
            select(AuthChallenge)
            .where(
                AuthChallenge.user_id == user.id,
                AuthChallenge.purpose == "reset",
                AuthChallenge.consumed_at.is_(None),
                AuthChallenge.expires_at > now,
            )
            .order_by(AuthChallenge.created_at.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if row is None:
        await deps.throttle.bump(wrong, lock_seconds)
        return Refused(401, "the code is not correct or has expired", "reset_code_wrong")
    row.tries += 1
    if row.tries > deps.auth.code_max_tries or row.code_hash != token_hash(code.strip()):
        if row.tries > deps.auth.code_max_tries:
            row.consumed_at = now
        await session.flush()
        await deps.throttle.bump(wrong, lock_seconds)
        why = "too_many_codes" if row.tries > deps.auth.code_max_tries else "reset_code_wrong"
        return Refused(401, "the code is not correct or has expired", why)
    row.consumed_at = now
    _, cred = await _user_and_cred(session, user.id)
    await _set_password(session, deps, user, cred, new, must_change=False)
    await deps.throttle.clear(wrong)
    return None


# ---------------------------------------------------------------- administration
async def create_user(
    session: AsyncSession,
    deps: CrmDeps,
    *,
    email: str,
    full_name: str,
    role: str,
    actor: Actor,
    phone_e164: str | None = None,
    break_glass: bool = False,
) -> tuple[User, str]:
    """A staff user with a one-time password (must be changed at first login; then the person enrols an
    authenticator app). Returns (user, temporary password) — shown once, never stored."""
    address = normalise_email(email)
    if await _user_by_email(session, address) is not None:
        raise RuleViolation("a user with this email exists", reason="duplicate")
    if role == "md" and await md_exists(session):
        # 4 Dec (the owner): exactly one MD, the master user; the CLI, first-run and the API all come here
        raise RuleViolation("there is already an MD: the platform has exactly one", reason="md_exists")
    user = User(id=new_id(), email=address, full_name=full_name, role=role, phone_e164=phone_e164)
    session.add(user)
    await session.flush()
    password = temporary_password()
    session.add(
        StaffCredential(
            user_id=user.id,
            password_hash=hash_password(password),
            is_break_glass=break_glass,
            temp_password_expires_at=deps.now() + timedelta(hours=TEMP_PASSWORD_HOURS),  # #280
        )
    )
    await session.flush()
    await record(
        session, actor, "user.created", "user", user.id, after={"role": role, "break_glass": break_glass}
    )
    return user, password


async def transfer_md(
    session: AsyncSession, deps: CrmDeps, to_email: str, actor: Actor
) -> tuple[User, User | None]:
    """#169 (16 Dec): the one MD changes. Only on the server (`kx md transfer --to`), never from a screen;
    logged in the audit. The new MD must be an active staff user; the old MD becomes a manager. Every session
    of both ends, so each signs in again with the new role. Returns (new MD, old MD)."""
    new = await _user_by_email(session, to_email)
    if new is None or not new.is_active or new.deleted_at is not None:
        raise NotFound("no active staff user with this email: create the user first (kx create-user)")
    old = (
        await session.execute(select(User).where(User.role == "md").with_for_update())
    ).scalar_one_or_none()
    if old is not None and old.id == new.id:
        raise RuleViolation("this user is already the MD", reason="already_md")
    now = deps.now()
    if old is not None:
        old.role = "manager"
        await session.flush()  # `users_one_md`: the old MD steps down before the new one steps up
        await _revoke_all(session, old.id, now)
    before_role = new.role
    new.role = "md"
    await _revoke_all(session, new.id, now)
    await session.flush()
    await record(
        session,
        actor,
        "user.md_transferred",
        "user",
        new.id,
        before={"md_user_id": str(old.id) if old else None, "role": before_role},
        after={"md_user_id": str(new.id), "old_md_role": "manager" if old else None},
    )
    return new, old


async def the_md(session: AsyncSession) -> User | None:
    return (await session.execute(select(User).where(User.role == "md").limit(1))).scalar_one_or_none()


async def md_exists(session: AsyncSession) -> bool:
    """4 Dec (the owner): the MD is the one master user."""
    return await session.scalar(select(User.id).where(User.role == "md").limit(1)) is not None


async def reset_mfa(session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID, actor: Actor) -> None:
    """A lost authenticator: the person signs in with the email code and enrols a new one."""
    user, cred = await _user_and_cred(session, user_id)
    cred.totp_secret_enc = cred.totp_enabled_at = cred.totp_last_step = cred.totp_previous_enc = None
    cred.totp_pending_enc = None
    await _revoke_all(session, user.id, deps.now())
    await session.flush()
    await record(session, actor, "auth.mfa_reset", "user", user.id)


async def unlock(session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID, actor: Actor) -> None:
    user, cred = await _user_and_cred(session, user_id)
    cred.locked_until, cred.failed_attempts = None, 0
    # M3: also the per-IP lockouts (a person locked out at the office signs in again at once, not in 15 min)
    await deps.throttle.clear_prefix(f"fail:{account_key(str(user.email))}:")
    # ARIFA-011: and the account's sign-in rate bucket: the next correct password is not "too many requests"
    await deps.throttle.reset("login_account", account_key(str(user.email)))
    await session.flush()
    await record(session, actor, "auth.unlocked", "user", user.id)


async def reissue_password(
    session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID, actor: Actor
) -> tuple[str, datetime]:
    """#280 (16 Dec), #334 (17 Dec): a new one-time password (24 hours), issued by the admin, the manager or
    the MD at any time (before #334 the admin had to wait until the last one expired). Every session of the
    person ends; they choose their own password at the next sign-in. Returns (password, expires at): shown
    once, never stored."""
    user, cred = await _user_and_cred(session, user_id)
    now = deps.now()
    password = temporary_password()
    expires = now + timedelta(hours=TEMP_PASSWORD_HOURS)
    cred.password_hash, cred.must_change_password = hash_password(password), True
    cred.password_changed_at, cred.temp_password_expires_at = now, expires
    await _revoke_all(session, user.id, now)
    await session.flush()
    await record(session, actor, "auth.password_reissued", "user", user.id, after={"expires_at": expires})
    return password, expires


@dataclass(frozen=True, slots=True)
class PcLockout:
    """#274: one PC's wrong tries on an account (the Users screen)."""

    ip: str
    failures: int
    locked: bool
    seconds_left: int


async def pc_lockouts(session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID) -> list[PcLockout]:
    """#274 (16 Dec): the PCs with wrong passwords or codes on this account, those locked out first."""
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound("staff user not found")
    rules = await lockout_rules(session, deps)
    rows = await deps.throttle.entries(f"fail:{account_key(str(user.email))}:")
    found = [PcLockout(ip, n, n >= rules.per_pc, left) for ip, n, left in rows]
    return sorted(found, key=lambda x: (not x.locked, -x.failures, x.ip))


async def _user_and_cred(session: AsyncSession, user_id: uuid.UUID) -> tuple[User, StaffCredential]:
    user = await session.get(User, user_id)
    cred = await session.get(StaffCredential, user_id, with_for_update=True)
    if user is None or cred is None:
        raise NotFound("staff user not found")
    return user, cred


async def active_sessions(session: AsyncSession, user_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count()).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        )
        or 0
    )
