"""End-to-end test (2 Dec): staff users for every role on the fresh kxlive database, like a real launch day.

For each user: a mailbox on the live-test Stalwart (local domain kairoxaitech.com, so the e-mailed sign-in codes
never leave the box), `kx create-user` in the running API container (one-time password), then - except for the
users the browser test signs in for the first time - the real first sign-in through kxclient.login: e-mailed
code, password change, authenticator (TOTP) enrolment. Passwords, mailbox password and TOTP secrets are written
to LIVE_SP (the session scratchpad) only; nothing secret is printed.

Run:  LIVE_SP=<scratchpad>/e2e .venv/Scripts/python.exe live-test/scripts/e2e_bootstrap.py
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import httpx

sys.path.insert(0, os.path.dirname(__file__))
import envload  # noqa: E402

envload.load()
SP = Path(os.environ["LIVE_SP"])
SP.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("LIVE_SP", str(SP))
import kxclient  # noqa: E402  (reads LIVE_SP at import)

JMAP_ADMIN = os.environ.get("STALWART_URL", "http://localhost:38090/jmap")
ADMIN = ("admin", "live-test-admin")  # STALWART_RECOVERY_ADMIN in live.yml (test-only)
USING = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]

# user, role, full name, signed in here (False = the browser test does the first sign-in)
STAFF = [
    ("e2emd", "md", "E2E Managing Director", True),
    ("e2emanager", "manager", "E2E Sales Manager", True),
    ("e2esales", "sales", "E2E Salesperson", True),
    ("e2eadmin", "admin", "E2E Admin", True),
    ("e2esales2", "sales", "E2E Salesperson Two", False),
    ("e2eeditor", "content_editor", "E2E Content Editor", False),
]


def jmap(*calls: list) -> list:
    r = httpx.post(JMAP_ADMIN, auth=ADMIN, json={"using": USING, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return r.json()["methodResponses"]


def mailboxes(pw: str) -> None:
    domains = jmap(["x:Domain/get", {"ids": None, "properties": ["name"]}, "d"])[0][1]["list"]
    print("stalwart domains:", [d["name"] for d in domains])
    domain_id = next(d["id"] for d in domains if d["name"] == "kairoxaitech.com")
    existing = {a["name"]: a["id"] for a in jmap(["x:Account/get", {"ids": None, "properties": ["name"]}, "a"])[0][1]["list"]}
    for user, *_ in STAFF:
        cred = {"0": {"@type": "Password", "secret": pw}}
        if user in existing:
            resp = jmap(["x:Account/set", {"update": {existing[user]: {"credentials": cred}}}, "u"])
        else:
            resp = jmap(["x:Account/set", {"create": {"n": {"@type": "User", "name": user, "domainId": domain_id,
                                                              "credentials": cred}}}, "c"])
        body = resp[0][1]
        bad = body.get("notCreated") or body.get("notUpdated")
        print(f"mailbox {user}: {'ERROR ' + json.dumps(bad)[:200] if bad else 'ok'}")


def create_user(user: str, role: str, name: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "kxlive-api-1", "kx", "create-user", "--email", f"{user}@kairoxaitech.com",
         "--name", name, "--role", role],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
    )
    m = re.search(r"temporary password: (\S+)", out.stdout)
    if not m:
        raise SystemExit(f"create-user {user} failed: {out.stdout[-300:]} {out.stderr[-600:]}")
    print(out.stdout.splitlines()[0])
    return m.group(1)


async def first_sign_in(users: list[str]) -> None:
    async with httpx.AsyncClient(base_url=kxclient.API, timeout=60,
                                 headers={"Origin": "http://localhost:3100"}) as c:
        for u in users:
            for attempt in range(8):  # the sign-in code limits (5 a minute per IP burst, 1/min refill) are real:
                try:                  # wait for them like a person would, never go around them
                    token = await kxclient.login(c, u, headers={"Origin": "http://localhost:3100"})
                    break
                except httpx.HTTPStatusError as e:
                    if e.response.status_code != 429 or attempt == 7:
                        raise
                    print(f"{u}: 429 on {e.request.url.path}, waiting 65 s")
                    await asyncio.sleep(65)
            me = (await c.get("/v1/auth/me", headers={"Authorization": f"Bearer {token}",
                                                      "Origin": "http://localhost:3100"})).json()
            print(f"signed in {u}: role={me.get('role')} totp={bool(kxclient.load_state()[u].get('totp_secret'))}")


def main() -> None:
    pw_file = SP / "staff_mailbox_pw.txt"
    if not pw_file.exists():
        pw_file.write_text("Mbx-" + secrets.token_hex(12))
    mailboxes(pw_file.read_text().strip())
    users_file = SP / "staff_users.txt"
    if not users_file.exists():
        lines = [f"{u} {role} {create_user(u, role, name)}" for u, role, name, _ in STAFF]
        users_file.write_text("\n".join(lines) + "\n")
        (SP / "staff_state.json").unlink(missing_ok=True)
    asyncio.run(first_sign_in([u for u, *_, here in STAFF if here]))


if __name__ == "__main__":
    main()
