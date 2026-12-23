"""L1 + L7 (security review 19 Nov): a staff access token is honoured only while its sign-in session lives.

Before, a token was trusted for its whole 15 minutes: signing out, a password change, an MFA reset, a
deactivation or a role change did not stop it, and a user still on the one-time password could use every
route. Now every staff route first checks (cached for a few seconds, so about one small query per user every
CACHE_SECONDS) that:
* the session the token was issued for (claim `sid`), followed through its refresh rotations to the newest
  one, is neither revoked nor expired;
* the user is active and still has the role the token states;
* the one-time password has been changed: until then only `/v1/auth/*` works (change password, MFA, logout).
Tokens without `sid` (service tokens; tests that inject a principal) are left to the route's own checks.
Two routes are never refused here (22 Dec): `/v1/auth/refresh` (#358, the refresh token alone proves who it
is) and `/v1/auth/logout` (#359, signing out always works and only drops the cached state).
"""

# No `from __future__ import annotations` here: FastAPI evaluates the closure's dependency annotations.

import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final

from fastapi import Depends, Request
from sqlalchemy import text

from kx.core.auth import JwtVerifier, Principal, bearer_principal, token_verifier
from kx.core.causes import fix_for
from kx.core.db import Databases
from kx.core.errors import Forbidden, Unauthorized
from kx.core.settings import LogicalDb

CACHE_SECONDS: Final = 10.0
AUTH_PREFIX: Final = "/v1/auth/"
# #359 (22 Dec, Hamthan): signing out is never refused here (an expired, broken or already ended token, or a
# switched-off account); the route ends what it can and clears the cookie. Only the cached state of a valid
# token's session is dropped, so the next call with that token reads the database and finds it ended.
LOGOUT_PATH: Final = AUTH_PREFIX + "logout"
# #358 (22 Dec, Hamthan): refresh proves who the caller is with the refresh token alone, and it is called just
# when the access token has run out; an old `Authorization` header sent with it is ignored, never refused.
REFRESH_PATH: Final = AUTH_PREFIX + "refresh"
ENDED: Final = "your session has ended; sign in again"
CHANGE_FIRST: Final = "change your one-time password first"
# #357 (22 Dec, Hamthan): a switched-off account says so, but only to someone who proved who they are (the
# right password at sign-in, a live refresh token, or an access token here); deleted is checked first, as a
# deleted account is also inactive. Deactivated: the admin, the manager or the MD turns it back on (PATCH
# /v1/users/{id}); deleted: the manager or the MD restores it (POST /v1/deleted/user/{id}/restore).
DEACTIVATED: Final = "this account is deactivated: ask your manager or an admin to activate it again"
DELETED: Final = "this account was deleted: ask your manager to restore it"


def signing_out(authorization: str | None, verifier: JwtVerifier) -> Principal | None:
    """#359 (22 Dec, Hamthan): the caller a sign-out's access token names, only while that token is valid.
    An expired, broken or missing one names nobody and is never refused: signing out always works, and the
    refresh token (the cookie, or the body of a client without cookies) says which session to end."""
    try:
        return bearer_principal(authorization, verifier)
    except Unauthorized:
        return None


def closed_account(*, is_active: bool, deleted: bool) -> tuple[str, str] | None:
    """(what the person is told, the log's cause) for a deleted or deactivated account, else None."""
    if deleted:
        return DELETED, "user_deleted"
    if not is_active:
        return DEACTIVATED, "user_inactive"
    return None


_STATE_SQL = text(
    """
    WITH RECURSIVE chain AS (
        SELECT id, replaced_by, revoked_at, expires_at, 0 AS depth
        FROM crm.auth_sessions WHERE id = :sid AND user_id = :uid
        UNION ALL
        SELECT s.id, s.replaced_by, s.revoked_at, s.expires_at, c.depth + 1
        FROM crm.auth_sessions s JOIN chain c ON s.id = c.replaced_by
        WHERE c.depth < 500
    )
    SELECT c.revoked_at IS NULL AND c.expires_at > :now AS alive, u.is_active, u.role,
           u.deleted_at IS NOT NULL AS deleted,
           coalesce(cr.must_change_password, false) AS must_change
    FROM chain c
    JOIN crm.users u ON u.id = :uid
    LEFT JOIN crm.staff_credentials cr ON cr.user_id = :uid
    WHERE c.replaced_by IS NULL
    ORDER BY c.depth DESC
    LIMIT 1
    """
)


@dataclass(frozen=True, slots=True)
class _State:
    alive: bool
    role: str | None
    must_change: bool
    closed: tuple[str, str] | None = None  # #357: (message, cause) when the account is deactivated or deleted


class SessionGuard:
    def __init__(self, databases: Databases, now: Callable[[], datetime], cache_seconds: float | None = None):
        self._db = databases
        self._now = now
        self._ttl = CACHE_SECONDS if cache_seconds is None else cache_seconds  # read now: tests set it to 0
        self._cache: dict[uuid.UUID, tuple[float, _State]] = {}

    async def state(self, session_id: uuid.UUID, user_id: uuid.UUID) -> _State:
        hit = self._cache.get(session_id)
        if hit is not None and hit[0] > time.monotonic():
            return hit[1]
        async with self._db.transaction(LogicalDb.CRM) as s:
            row = (
                await s.execute(_STATE_SQL, {"sid": session_id, "uid": user_id, "now": self._now()})
            ).first()
        state = (
            _State(False, None, False)
            if row is None
            else _State(
                bool(row.alive and row.is_active),
                str(row.role),
                bool(row.must_change),
                closed_account(is_active=bool(row.is_active), deleted=bool(row.deleted)),
            )
        )
        if len(self._cache) > 10_000:  # bounded: a burst of sign-ins never grows it without limit
            self._cache.clear()
        self._cache[session_id] = (time.monotonic() + self._ttl, state)
        return state

    def dependency(self) -> Callable[..., Awaitable[None]]:
        async def live_session(
            request: Request, verifier: Annotated[JwtVerifier, Depends(token_verifier)]
        ) -> None:
            if request.url.path == REFRESH_PATH:
                return
            if request.url.path == LOGOUT_PATH:
                gone = signing_out(request.headers.get("authorization"), verifier)
                if gone is not None and gone.session_id is not None:
                    self._cache.pop(gone.session_id, None)
                return
            p = bearer_principal(request.headers.get("authorization"), verifier)
            if p is None or p.session_id is None or p.user_id is None:
                return
            state = await self.state(p.session_id, p.user_id)
            if state.closed is not None:  # #357: the token proves who this is, so they hear why
                detail, cause = state.closed
                raise Unauthorized(detail, cause=cause, fix=fix_for(cause))
            if not state.alive or state.role != p.role.value:
                ended = (
                    "session_ended"
                    if not state.alive
                    else f"role_changed (token says {p.role.value}, the user is now {state.role})"
                )
                raise Unauthorized(ENDED, cause=ended, fix=fix_for("session_ended"))
            if state.must_change and not request.url.path.startswith(AUTH_PREFIX):
                raise Forbidden(CHANGE_FIRST, cause="must_change_password")

        return live_session
