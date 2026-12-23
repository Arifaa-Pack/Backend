"""Step 14 (17 Dec): the local stack's staff, ready for the live scenarios, set up the way IT and the people would.

    uv run python live-test/scripts/live_staff_setup.py

* IT (the mail server's admin): a mailbox for each staff member on the local mail server (Stalwart, the stack's
  own domain), so the platform's e-mailed codes arrive locally and never leave this PC.
* Each person (the product's own pages): "Forgot password?" with the code from their mailbox, a new password,
  then a sign-in with the password and the e-mailed code (#333: enough for everything the role allows).

Secrets (mailbox and CRM passwords) go only to live-test/.local/kx_staff.json (git-ignored); nothing secret is
printed. Safe to run again: existing mailboxes are kept, passwords are renewed.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
STATE = LOCAL / "kx_staff.json"
API = "http://localhost:38000"
MAIL = "http://localhost:8090"
DOMAIN = "kairoxaitech.com"
STAFF = {"md": "kx.md", "manager": "kx.manager", "sales": "kx.sales", "admin": "kx.admin"}
ADMIN_USING = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]
MAIL_USING = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]


def admin_call(*calls: list[Any]) -> list[Any]:
    user, pwd = (LOCAL / "stalwart_admin.txt").read_text().strip().split(":", 1)
    r = httpx.post(f"{MAIL}/jmap", auth=(user, pwd), json={"using": ADMIN_USING, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return list(r.json()["methodResponses"])


def ensure_mailboxes(state: dict[str, Any]) -> None:
    domain_id = admin_call(["x:Domain/get", {"ids": None, "properties": ["name"]}, "d"])[0][1]["list"]
    domain_id = next(d["id"] for d in domain_id if d["name"] == DOMAIN)
    have = {a["name"] for a in admin_call(["x:Account/get", {"ids": None, "properties": ["name"]}, "a"])[0][1]["list"]}
    for role, name in STAFF.items():
        entry = state.setdefault(role, {"email": f"{name}@{DOMAIN}"})
        if name in have and entry.get("mailbox_password"):
            continue
        entry["mailbox_password"] = "Mbx-" + secrets.token_hex(12)
        cred = {"0": {"@type": "Password", "secret": entry["mailbox_password"]}}
        if name in have:
            ids = admin_call(["x:Account/query", {"filter": {"name": name}}, "q"])[0][1].get("ids", [])
            body = {"update": {ids[0]: {"credentials": cred}}} if ids else {}
        else:
            body = {"create": {"n": {"@type": "User", "name": name, "domainId": domain_id, "credentials": cred}}}
        resp = admin_call(["x:Account/set", body, "s"])[0][1]
        bad = resp.get("notCreated") or resp.get("notUpdated")
        print(f"mailbox {name}: {'refused ' + json.dumps(bad)[:300] if bad else 'ready'}")


def latest_code(name: str, mailbox_password: str, after: float) -> str:
    """The newest 6-digit code mailed to this person after `after` (waits up to 90 s), read over JMAP."""
    with httpx.Client(base_url=MAIL, auth=(name, mailbox_password), timeout=20, follow_redirects=True) as c:
        acct = c.get("/.well-known/jmap").json()["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        for _ in range(90):
            r = c.post("/jmap", json={"using": MAIL_USING, "methodCalls": [
                ["Email/query", {"accountId": acct, "sort": [{"property": "receivedAt", "isAscending": False}],
                                 "limit": 5}, "q"],
                ["Email/get", {"accountId": acct, "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                               "properties": ["receivedAt", "subject", "preview"]}, "g"]]})
            for e in r.json()["methodResponses"][1][1]["list"]:
                at = time.mktime(time.strptime(e["receivedAt"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
                m = re.search(r"\b(\d{6})\b", f"{e.get('subject', '')} {e.get('preview', '')}")
                if m and at >= after - 2:
                    return m.group(1)
            time.sleep(1)
    raise RuntimeError(f"no code arrived for {name}")


def reset_password(c: httpx.Client, role: str, entry: dict[str, Any]) -> None:
    """The person's own "Forgot password?": a code to their mailbox, then a new password."""
    t0 = time.time()
    r = c.post("/v1/auth/password/reset/start", json={"email": entry["email"]})
    print(f"{role}: forgot password -> {r.status_code}")
    code = latest_code(STAFF[role], entry["mailbox_password"], t0)
    new = "Live-" + secrets.token_hex(10)
    r = c.post("/v1/auth/password/reset/finish", json={"email": entry["email"], "code": code, "new_password": new})
    print(f"{role}: new password -> {r.status_code}")
    r.raise_for_status()
    entry["password"] = new


def sign_in(c: httpx.Client, role: str, entry: dict[str, Any]) -> str:
    """Password, then the e-mailed code (#333): the access token."""
    r = c.post("/v1/auth/login", json={"email": entry["email"], "password": entry["password"]})
    r.raise_for_status()
    challenge = r.json()["challenge_token"]
    t0 = time.time()
    c.post("/v1/auth/mfa/email/send", json={"challenge_token": challenge}).raise_for_status()
    code = latest_code(STAFF[role], entry["mailbox_password"], t0)
    r = c.post("/v1/auth/mfa/email/verify", json={"challenge_token": challenge, "code": code})
    r.raise_for_status()
    body = r.json()
    print(f"{role}: signed in, mfa={body['mfa']} amr={body['amr']} must_change={body['must_change_password']}")
    return str(body["access_token"])


def main() -> None:
    LOCAL.mkdir(exist_ok=True)
    state: dict[str, Any] = json.loads(STATE.read_text()) if STATE.exists() else {}
    ensure_mailboxes(state)
    STATE.write_text(json.dumps(state, indent=1))
    with httpx.Client(base_url=API, timeout=60) as c:
        for role, entry in state.items():
            reset_password(c, role, entry)
            STATE.write_text(json.dumps(state, indent=1))
            token = sign_in(c, role, entry)
            me = c.get("/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
            print(f"{role}: /me role={me.get('role')} name={me.get('full_name')}")
    print(f"saved: {STATE.relative_to(ROOT.parent)} (git-ignored)")


if __name__ == "__main__":
    main()
