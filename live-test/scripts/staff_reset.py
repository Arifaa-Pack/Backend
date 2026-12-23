"""TEST STACKS ONLY (4 Dec): give the live-test staff users a known password and a fresh authenticator seed, so a
scripted test can sign in through the real MFA without the e-mailed code (no Stalwart needed).

Runs INSIDE the API container (it uses the container's KX_AUTH__ENCRYPTION_KEY and CRM database):

    docker exec -i kxlive-api-1 python - < live-test/scripts/staff_reset.py > <scratchpad>/staff_state.json

Prints JSON {email: {"password", "totp_secret", "role"}} on stdout: keep it in the scratchpad, never commit it.
Refuses to run unless KX_ENV is local or test.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys

from sqlalchemy import select

from kx.core.passwords import SeedBox, hash_password, new_totp_secret
from kx.core.settings import CoreSettings, LogicalDb

EMAILS = os.environ.get(
    "STAFF", "e2emd@kairoxaitech.com,e2emanager@kairoxaitech.com,e2esales@kairoxaitech.com,e2eadmin@kairoxaitech.com,"
    "e2eeditor@kairoxaitech.com"
).split(",")


async def main() -> None:
    core = CoreSettings()
    if core.env.value not in ("local", "test"):
        sys.exit("refused: test stacks only")
    from kx.core.db import Databases
    from kx.crm.models import StaffCredential, User

    box = SeedBox(core.auth.encryption_key.get_secret_value())  # type: ignore[union-attr]
    dbs = Databases(core, only={LogicalDb.CRM})
    out: dict[str, dict[str, str]] = {}
    async with dbs.transaction(LogicalDb.CRM) as s:
        for email in EMAILS:
            user = (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if user is None:
                continue
            cred = await s.get(StaffCredential, user.id)
            if cred is None:
                continue
            password, seed = "Live-" + secrets.token_hex(12), new_totp_secret()
            cred.password_hash, cred.must_change_password = hash_password(password), False
            cred.totp_secret_enc, cred.totp_last_step = box.seal(seed), None
            cred.totp_enabled_at = cred.totp_enabled_at or user.created_at
            cred.failed_attempts, cred.locked_until = 0, None
            user.is_active = True
            out[email] = {"password": password, "totp_secret": seed, "role": user.role}
    await dbs.dispose()
    print(json.dumps(out))


asyncio.run(main())
