"""§7A.5 / §20.11 "Users and roles" (admin) and each person's alert channels; with the in-house login (D26):
create with a one-time password, reset a lost authenticator, unlock after failed attempts. 16 Dec: a one-time
password works 24 hours and can be issued again (#280; by the admin, manager or MD at any time since #334);
the PCs locked out of an account are listed (#274).
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.db import get_or_404
from kx.core.errors import Forbidden, RuleViolation
from kx.crm._shared.api_context import ApiContext, Staff
from kx.crm._shared.contact_details import normalised
from kx.crm._shared.journal import Actor, record
from kx.crm.auth import service as auth_svc
from kx.crm.auth.router import StaffUserOut
from kx.crm.models import StaffCredential, User

# §3 "Admin / IT: users, roles, settings"; the manager and MD see the team (team board, reassign).
# D12(a) (17 Nov): the MD may also manage users, because only an MD may give or remove the MD role, deactivate
# an MD or reset an MD's authenticator (the MD role reads cost data); nobody changes their own role. The first
# MD is created on the server with `kx create-user --role md`.
# #258 (16 Dec): the MD is named among the readers, so the code and the API docs say it plainly (the MD could
# already read the list, #105)
Reader = Annotated[Principal, Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MD))]
# 4 Dec (the owner): the manager has near-MD access, so the manager manages users too (never the MD's row)
Admin = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN, Role.MANAGER, Role.MD))]
StaffRole = Literal["md", "manager", "admin", "sales", "content_editor"]  # content_editor: CMS only (D54)
AlertChannel = Literal["whatsapp", "email", "call", "in_app", "browser"]  # D71: browser = Web Push


def _md_only(p: Principal, what: str) -> None:
    if p.role is not Role.MD:
        raise Forbidden(f"only the MD may {what}")


def _md_protected(what: str) -> RuleViolation:
    """4 Dec (the owner): the MD is the one master user: created once, never deleted, deactivated or
    demoted by anyone (the MD included), and nobody else edits the MD's account."""
    return RuleViolation(f"the MD account is protected: {what}", reason="md_protected")


def _guard_md(p: Principal, user: User, changes: dict[str, object]) -> None:
    new_role = changes.get("role", user.role)
    if user.role == "md":
        if p.user_id != user.id:
            raise _md_protected("only the MD may edit the MD's own details")
        if new_role != "md":
            raise _md_protected("the MD role is never removed")
        if changes.get("is_active") is False:
            raise _md_protected("the MD is never deactivated")
    elif new_role == "md":
        raise _md_protected("there is exactly one MD; the role is never given by an edit")


class UserCreateIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=200)
    role: StaffRole
    phone_e164: str | None = Field(default=None, max_length=40)  # #369: checked whole, stored as E.164
    break_glass: bool = False


class UserCreatedOut(BaseModel):
    user: StaffUserOut
    temporary_password: str  # shown once; the person changes it at first sign-in, then enrols TOTP


class UserPatchIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    role: StaffRole | None = None
    phone_e164: str | None = Field(default=None, max_length=40)
    is_active: bool | None = None
    languages: list[str] | None = None  # §9 assignment rules: languages, countries, product categories
    countries: list[str] | None = None
    category_codes: list[str] | None = None
    alert_channels: list[AlertChannel] | None = None  # §7A.5 / §16 each person's alert channels


class UserAdminOut(StaffUserOut):
    backup_user_id: uuid.UUID | None
    totp_enrolled: bool
    locked: bool
    # #280 (16 Dec): a one-time password is waiting to be used until this time (null: none waiting)
    temp_password_expires_at: datetime | None = None


class BackupOut(BaseModel):
    """BE-12 (19 Dec, the frontend team): a colleague who can cover a salesperson's deals while they are away
    (§9.3); only what the "who covers me" list needs."""

    id: uuid.UUID
    full_name: str
    role: str


class PasswordIssuedOut(BaseModel):
    """#280: a new one-time password, shown once; it works until `expires_at` (24 hours)."""

    temporary_password: str
    expires_at: datetime


class PcLockoutOut(BaseModel):
    """#274: one PC (its IP address) with wrong passwords or codes on the account."""

    ip: str
    failures: int
    locked: bool
    seconds_left: int  # until the counter (and a lock-out) ends


class LockoutsOut(BaseModel):
    account_locked_until: datetime | None  # the whole account (all PCs), else null
    pcs: list[PcLockoutOut]


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per user action
    r = APIRouter(prefix="/users", tags=["users"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    async def out(s: AsyncSession, user: User) -> UserAdminOut:
        cred = await s.get(StaffCredential, user.id)
        locked = bool(cred and cred.locked_until and cred.locked_until > deps.now())
        waiting = cred.temp_password_expires_at if cred and cred.must_change_password else None
        return UserAdminOut.model_validate(
            {
                **StaffUserOut.model_validate(user).model_dump(),
                "backup_user_id": user.backup_user_id,
                "totp_enrolled": bool(cred and cred.totp_enabled_at),
                "locked": locked,
                "temp_password_expires_at": waiting,
            }
        )

    @r.get("", response_model=list[UserAdminOut])
    async def list_users(s: Session, _: Reader) -> list[UserAdminOut]:
        """§20.11 users and roles: every staff member with MFA enrolment and lock state."""
        live = select(User).where(User.deleted_at.is_(None))  # 4 Dec: deleted accounts: GET /v1/deleted
        users = (await s.execute(live.order_by(User.role, User.full_name))).scalars()
        return [await out(s, u) for u in users]

    @r.get("/backups", response_model=list[BackupOut])
    async def backups(s: Session, p: Staff) -> list[BackupOut]:
        """§9.3 / BE-12: who can cover the caller's deals while they are away: the active salespeople and
        managers (the rule `PUT /v1/users/{id}/availability` checks), never the caller; for any signed-in
        staff member, so a salesperson picks a backup without the users list (admin, manager and MD only)."""
        rows = await s.execute(
            select(User)
            .where(
                User.deleted_at.is_(None),
                User.is_active.is_(True),
                User.role.in_(("sales", "manager")),
                User.id != p.user_id,
            )
            .order_by(User.full_name)
        )
        return [BackupOut(id=u.id, full_name=u.full_name, role=u.role) for u in rows.scalars()]

    @r.post("", response_model=UserCreatedOut, status_code=201)
    async def create(body: UserCreateIn, s: Session, p: Admin) -> UserCreatedOut:
        """Admin, manager or MD (MFA): a new staff user; the one-time password in the answer is shown once.
        21 Dec (Hamthan): the manager has the admin's full power over staff accounts, an admin's included;
        only the MD creates an MD."""
        if body.role == "md":
            _md_only(p, "create an MD account")
        user, password = await auth_svc.create_user(
            s,
            deps,
            email=body.email,
            full_name=body.full_name,
            role=body.role,
            phone_e164=normalised("phone", body.phone_e164) if body.phone_e164 else None,
            break_glass=body.break_glass,
            actor=Actor.user(p),
        )
        return UserCreatedOut(user=StaffUserOut.model_validate(user), temporary_password=password)

    @r.patch("/{user_id}", response_model=UserAdminOut)
    async def patch(user_id: uuid.UUID, body: UserPatchIn, s: Session, p: Admin) -> UserAdminOut:
        """Admin (MFA): role, active flag, phone, languages / countries / categories for assignment (§9),
        alert channels."""
        user = await get_or_404(s, User, user_id, "user not found", lock=True)
        changes = body.model_dump(exclude_unset=True)
        if "phone_e164" in changes:  # #369: click-to-call and the alerts need a number that exists
            changes["phone_e164"] = normalised("phone", body.phone_e164) if body.phone_e164 else None
        _guard_md(p, user, changes)
        new_role = changes.get("role", user.role)
        if new_role != user.role and user.id == p.user_id:
            raise Forbidden("nobody may change their own role")
        if changes.get("is_active") is False and user.id == p.user_id:
            # #357 (22 Dec): a deactivated person cannot sign in to undo it; someone else decides it
            raise Forbidden("nobody may deactivate their own account")
        before = {k: getattr(user, k) for k in changes}
        for key, value in changes.items():
            setattr(user, key, value)
        await s.flush()
        await record(s, Actor.user(p), "user.updated", "user", user.id, before=before, after=changes)
        return await out(s, user)

    @r.post("/{user_id}/reset-mfa", response_model=UserAdminOut)
    async def reset_mfa(user_id: uuid.UUID, s: Session, p: Admin) -> UserAdminOut:
        """A lost authenticator: sessions end; the person signs in with an email code and enrols again."""
        target = await get_or_404(s, User, user_id, "user not found")
        if target.role == "md":
            _md_only(p, "reset an MD's authenticator")
        await auth_svc.reset_mfa(s, deps, user_id, Actor.user(p))
        user = await s.get(User, user_id)
        assert user is not None
        return await out(s, user)

    @r.post("/{user_id}/unlock", response_model=UserAdminOut)
    async def unlock(user_id: uuid.UUID, s: Session, p: Admin) -> UserAdminOut:
        """Admin (MFA): lift a lock-out after too many wrong passwords or codes (the whole account and every
        PC locked out of it)."""
        await auth_svc.unlock(s, deps, user_id, Actor.user(p))
        user = await s.get(User, user_id)
        assert user is not None
        return await out(s, user)

    @r.get("/{user_id}/lockouts", response_model=LockoutsOut)
    async def lockouts(user_id: uuid.UUID, s: Session, _: Reader) -> LockoutsOut:
        """#274 (16 Dec): the PCs with wrong passwords or codes on this account (locked ones first) and the
        account-wide lock, for the Users screen. `POST /users/{id}/unlock` clears them all."""
        await get_or_404(s, User, user_id, "user not found")
        cred = await s.get(StaffCredential, user_id)
        until = cred.locked_until if cred and cred.locked_until and cred.locked_until > deps.now() else None
        found = await auth_svc.pc_lockouts(s, deps, user_id)
        pcs = [
            PcLockoutOut(ip=x.ip, failures=x.failures, locked=x.locked, seconds_left=x.seconds_left)
            for x in found
        ]
        return LockoutsOut(account_locked_until=until, pcs=pcs)

    @r.post("/{user_id}/one-time-password", response_model=PasswordIssuedOut)
    async def reissue_password(user_id: uuid.UUID, s: Session, p: Admin) -> PasswordIssuedOut:
        """#280 (16 Dec), #334 (17 Dec): a new one-time password for 24 hours (shown once), by the admin, the
        manager or the MD at any time. The person's sessions end; they choose their own password at the next
        sign-in. Nobody issues one for themselves (change password, or Forgot password by email); only the MD
        for the MD. 21 Dec: the manager also for the admin account."""
        target = await get_or_404(s, User, user_id, "user not found")
        if target.id == p.user_id:
            raise Forbidden("use 'change password' for your own account")
        if target.role == "md":
            _md_only(p, "issue the MD a one-time password")
        password, expires = await auth_svc.reissue_password(s, deps, user_id, Actor.user(p))
        return PasswordIssuedOut(temporary_password=password, expires_at=expires)

    return r
