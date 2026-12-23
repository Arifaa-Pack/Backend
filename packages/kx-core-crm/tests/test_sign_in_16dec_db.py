"""WP-H10, step 9 (16 Dec): staff sign-in decisions.

* #274 / #277: the lock-out numbers are CRM settings (the manager, the MD or the admin change them); a
  lock-out says how many minutes to wait (`Retry-After`); the Users screen lists the PCs locked out.
* #280: a one-time password works 24 hours; the manager or the MD issues a new one at any time, the admin
  only once it has expired.
* #270: a refused authenticator code says why: already used, the phone's clock, an older QR code.
* #169: the MD role is handed on only by the server command (`transfer_md`), in the audit.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import pytest
from conftest import MD_ID, set_setting
from sqlalchemy import select, update
from test_auth_db import (
    Env,
    _mfa_session,
    bearer,
    email_login,
    new_user,
)
from test_auth_db import env as env  # noqa: PLC0414 - re-export the `env` fixture

from kx.core.passwords import totp_at, totp_now, totp_step
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.auth import service as svc
from kx.crm.models import AuditEvent, StaffCredential, User

pytestmark = pytest.mark.db


def _from(ip: str) -> dict[str, str]:
    return {"X-Forwarded-For": ip}


async def test_lockout_numbers_are_settings_and_the_answer_says_how_long(env: Env) -> None:
    """#274 / #277: 3 wrong tries from one PC lock it for 5 minutes once the manager says so; the 429 says
    "try again in 5 minutes" with Retry-After; the Users screen shows that PC; unlock clears it."""
    admin, _ = await _mfa_session(env, "admin")
    email, password, user_id = await new_user(env, "sales")
    await set_setting(env.databases, "auth.max_failed_attempts", 3)
    await set_setting(env.databases, "auth.lockout_minutes", 5)
    try:
        wrong = {"email": email, "password": "wrong-password"}
        codes = [(await env.client.post("/v1/auth/login", json=wrong)).status_code for _ in range(3)]
        assert codes == [401, 401, 401]
        locked = await env.client.post("/v1/auth/login", json={"email": email, "password": password})
        assert locked.status_code == 429
        assert locked.json()["detail"] == "too many failed attempts; try again in 5 minutes"
        assert 240 < int(locked.headers["Retry-After"]) <= 300
        ghost = {"email": f"ghost-{uuid.uuid4().hex[:6]}@test.ae", "password": "wrong-password"}
        ghost_codes = [(await env.client.post("/v1/auth/login", json=ghost)).status_code for _ in range(4)]
        assert ghost_codes == [401, 401, 401, 429]  # an unknown address is answered the same way
        listed = await env.client.get(f"/v1/users/{user_id}/lockouts", headers=bearer(admin))
        assert listed.status_code == 200, listed.text
        (pc,) = listed.json()["pcs"]
        assert pc["locked"] and pc["failures"] == 3 and 0 < pc["seconds_left"] <= 300
        assert listed.json()["account_locked_until"] is None  # one PC, not the whole account
        unlocked = await env.client.post(f"/v1/users/{user_id}/unlock", headers=bearer(admin))
        assert unlocked.status_code == 200
        again = await env.client.get(f"/v1/users/{user_id}/lockouts", headers=bearer(admin))
        assert again.json()["pcs"] == []
        bad = await env.client.put(
            "/v1/settings/auth.account_lock_failures", json={"value": 2}, headers=bearer(admin)
        )
        assert bad.status_code == 422  # the whole account never locks before one PC does
    finally:
        await set_setting(env.databases, "auth.max_failed_attempts", 5)
        await set_setting(env.databases, "auth.lockout_minutes", 15)


async def test_a_one_time_password_works_24_hours_and_who_may_issue_a_new_one(env: Env) -> None:
    """#280: after 24 hours the right one-time password is refused with a clear reason. #334 (17 Dec): the
    admin, the manager and the MD issue a new one at any time (the admin no longer waits for the 24 hours); a
    new one works and ends the old sessions; nobody issues one for themselves."""
    email, _, user_id = await new_user(env, "sales")
    admin, admin_id = await _mfa_session(env, "admin")
    listed = {u["id"]: u for u in (await env.client.get("/v1/users", headers=bearer(admin))).json()}
    assert listed[str(user_id)]["temp_password_expires_at"] is not None
    early = await env.client.post(f"/v1/users/{user_id}/one-time-password", headers=bearer(admin))
    assert early.status_code == 200, early.text  # #334: while the first one is still valid
    async with env.databases.transaction(LogicalDb.CRM) as s:  # a day passes (tokens keep the real time)
        cred = await s.get(StaffCredential, user_id)
        assert cred is not None and cred.temp_password_expires_at is not None
        cred.temp_password_expires_at = env.clock() - timedelta(minutes=1)
    late = await env.client.post(
        "/v1/auth/login", json={"email": email, "password": early.json()["temporary_password"]}
    )
    assert late.status_code == 401 and late.json()["detail"] == svc.TEMP_EXPIRED
    manager, _ = await _mfa_session(env, "manager")
    issued = await env.client.post(f"/v1/users/{user_id}/one-time-password", headers=bearer(admin))
    assert issued.status_code == 200, issued.text
    fresh = issued.json()["temporary_password"]
    tokens = await email_login(env, email, fresh)
    assert tokens["must_change_password"] is True
    again = await env.client.post(f"/v1/users/{user_id}/one-time-password", headers=bearer(manager))
    assert again.status_code == 200
    assert (await env.client.get("/v1/auth/me", headers=bearer(tokens))).status_code == 401  # sessions ended
    own = await env.client.post(f"/v1/users/{admin_id}/one-time-password", headers=bearer(admin))
    assert own.status_code == 403  # never for oneself: change password, or Forgot password by email
    async with env.databases.transaction(LogicalDb.CRM) as s:
        actions = list(await s.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == str(user_id))))
    assert actions.count("auth.password_reissued") == 3


async def test_a_refused_authenticator_code_says_why(env: Env) -> None:
    """#270: the code already used, a phone clock minutes off, and the code of an older QR code each get
    their own hint; a plain wrong code stays "not correct"."""
    email, password, user_id = await new_user(env, "sales")
    first = await email_login(env, email, password)
    enrol = (await env.client.post("/v1/auth/totp/enrol", headers=bearer(first))).json()
    old_secret = enrol["secret"]
    newer = (await env.client.post("/v1/auth/totp/enrol", headers=bearer(first))).json()  # set up again
    stale = await env.client.post(
        "/v1/auth/totp/confirm", json={"code": totp_now(old_secret, env.clock())}, headers=bearer(first)
    )
    assert stale.status_code == 401 and "scan the newest QR code" in stale.json()["detail"]
    code = totp_now(newer["secret"], env.clock())
    assert (
        await env.client.post("/v1/auth/totp/confirm", json={"code": code}, headers=bearer(first))
    ).status_code == 204

    async def second_step(code: str) -> dict[str, Any]:
        login = {"email": email, "password": password}
        challenge = (await env.client.post("/v1/auth/login", json=login)).json()
        body = {"challenge_token": challenge["challenge_token"], "code": code}
        r = await env.client.post("/v1/auth/mfa/totp", json=body)
        out: dict[str, Any] = {"status": r.status_code, **r.json()}
        return out

    reused = await second_step(code)  # the enrolment code, again
    assert reused["status"] == 401 and "already used" in reused["detail"]
    now = totp_step(env.clock())
    drifted = await second_step(totp_at(newer["secret"], now - 6))  # three minutes behind
    assert drifted["status"] == 401 and "clock" in drifted["detail"]
    wrong = await second_step("000000" if totp_now(newer["secret"], env.clock()) != "000000" else "111111")
    assert wrong["status"] == 401 and wrong["detail"] == "the code is not correct"
    async with env.databases.transaction(LogicalDb.CRM) as s:
        causes = list(
            await s.scalars(
                select(AuditEvent.after).where(
                    AuditEvent.entity_id == str(user_id), AuditEvent.action == "auth.login_failed"
                )
            )
        )
    assert len(causes) >= 3  # each refused code still counts toward the lock-out


async def test_the_md_role_is_handed_on_only_by_the_server_command(env: Env) -> None:
    """#169: `kx md transfer --to` (the service): the new MD signs in again; the old MD is a manager; one MD
    at any time; the audit has it."""
    md, md_id = await _mfa_session(env, "md")
    _, manager_id = await _mfa_session(env, "manager")
    async with env.databases.transaction(LogicalDb.CRM) as s:
        manager = await s.get(User, manager_id)
        assert manager is not None
        new, old = await svc.transfer_md(s, env.deps, str(manager.email), Actor.system("cli"))
    assert old is not None and (new.id, old.id) == (manager_id, md_id)
    async with env.databases.transaction(LogicalDb.CRM) as s:
        roles = {
            u.id: u.role for u in (await s.scalars(select(User).where(User.id.in_([md_id, manager_id]))))
        }
        mds = list(await s.scalars(select(User.id).where(User.role == "md")))
        audit = await s.scalar(
            select(AuditEvent.action).where(
                AuditEvent.entity_id == str(manager_id), AuditEvent.action == "user.md_transferred"
            )
        )
        cred = await s.get(StaffCredential, md_id)
    assert roles == {md_id: "manager", manager_id: "md"} and mds == [manager_id] and audit is not None
    assert cred is not None
    assert (await env.client.get("/v1/auth/me", headers=bearer(md))).status_code == 401  # signed out
    with pytest.raises(Exception, match="already the MD"):
        async with env.databases.transaction(LogicalDb.CRM) as s:
            manager = await s.get(User, manager_id)
            assert manager is not None
            await svc.transfer_md(s, env.deps, str(manager.email), Actor.system("cli"))
    async with env.databases.transaction(LogicalDb.CRM) as s:  # the seeded MD back for the other tests
        await s.execute(
            update(User).where(User.id.in_([md_id, manager_id])).values(role="manager", is_active=False)
        )
        await s.execute(update(User).where(User.id == MD_ID).values(role="md"))
