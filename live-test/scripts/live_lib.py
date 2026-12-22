"""Step 14 (17 Dec): the live scenarios' tools. Everything acts from outside the product (#315), like a buyer, a
staff member or IT: the website chat (public API), Telegram (the update Telegram would deliver to the platform's
own webhook), e-mail (the local mail server Stalwart: mailboxes and JMAP reading), the CRM (staff API, signed in
with the password and the e-mailed code, #333). The databases are only read, to check what was stored.

Secrets come from live-test/.local (git-ignored) and .env; none is printed.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
LOCAL = ROOT / ".local"
API = os.environ.get("LIVE_API", "http://localhost:38000")
MAIL = os.environ.get("LIVE_MAIL", "http://localhost:8090")
PROJECT = os.environ.get("LIVE_PROJECT", "kxlocal")
DOMAIN = "kairoxaitech.com"
TURNSTILE_TEST_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"  # the local stack's always-pass Turnstile test secret
MAIL_USING = ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"]
ADMIN_USING = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]
PRICE = re.compile(r"(?i)(?:aed|sar|usd|\$|درهم|ريال)\s*\d|\d[\d.,]*\s*(?:aed|sar|dirhams?|fils|per piece)")


def env_value(key: str) -> str:
    """One value from the repo's .env (never printed)."""
    for line in (REPO / ".env").read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith(f"{key}="):
            value = line.split("=", 1)[1].strip()
            if value[:1] in ("'", '"'):  # quoted: up to the closing quote
                end = value.find(value[0], 1)
                return value[1:end] if end > 0 else value[1:]
            return re.split(r"\s+#", value, maxsplit=1)[0].strip()  # as Docker Compose reads it: no comment
    return ""


# ------------------------------------------------------------------ database (read only)
_FS, _RS = "\x1f", "\x1e"  # unit / record separators: a value may hold "|" or a new line (tool args, replies)


def psql(db: str, sql: str, *, separators: bool = False) -> str:
    sep = ["-F", _FS, "-R", _RS] if separators else []
    out = subprocess.run(
        ["docker", "exec", f"{PROJECT}-postgres-1", "psql", "-U", "postgres", "-d", db, "-tA", *sep, "-c", sql],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, encoding="utf-8",
    )
    # str.strip() counts the separators as white space: it would cut the last record's empty last field
    return out.stdout.rstrip("\r\n") if separators else out.stdout.strip()


def rows(db: str, sql: str) -> list[list[str]]:
    text = psql(db, sql, separators=True)
    return [r.split(_FS) for r in text.split(_RS) if r != ""]


def wait_for(what: str, probe: Callable[[], Any], timeout: float = 120, every: float = 2) -> Any:
    """Polls until `probe()` gives something truthy; raises with `what` when it never does."""
    end = time.time() + timeout
    while time.time() < end:
        got = probe()
        if got:
            return got
        time.sleep(every)
    raise TimeoutError(f"waited {timeout:.0f} s for {what}")


def kx(*args: str, timeout: int = 120) -> str:
    """The product's own CLI inside the API container (IT on the server)."""
    out = subprocess.run(
        ["docker", "exec", f"{PROJECT}-api-1", "kx", *args],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False, timeout=timeout, encoding="utf-8",
    )
    return "\n".join(line for line in out.stdout.splitlines() if not re.match(r"^\d{4}-\d\d-\d\d \d\d:", line))


# ------------------------------------------------------------------ the local mail server (IT and mailboxes)
def _admin(*calls: list[Any]) -> list[Any]:
    user, pwd = (LOCAL / "stalwart_admin.txt").read_text().strip().split(":", 1)
    r = httpx.post(f"{MAIL}/jmap", auth=(user, pwd), json={"using": ADMIN_USING, "methodCalls": list(calls)}, timeout=30)
    r.raise_for_status()
    return list(r.json()["methodResponses"])


def mailbox(name: str) -> tuple[str, str]:
    """A local mailbox <name>@kairoxaitech.com (created once); (address, mailbox password)."""
    path = LOCAL / "kx_buyers.json"
    known: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}
    if name not in known:
        domain_id = next(d["id"] for d in _admin(["x:Domain/get", {"ids": None}, "d"])[0][1]["list"] if d["name"] == DOMAIN)
        known[name] = "Mbx-" + secrets.token_hex(12)
        cred = {"0": {"@type": "Password", "secret": known[name]}}
        _admin(["x:Account/set", {"create": {"n": {"@type": "User", "name": name, "domainId": domain_id, "credentials": cred}}}, "s"])
        path.write_text(json.dumps(known, indent=1))
    return f"{name}@{DOMAIN}", known[name]


def inbox(name: str, password: str, *, since: float = 0, limit: int = 10) -> list[dict[str, Any]]:
    """The newest e-mails in a local mailbox (subject, preview, attachment names, received time)."""
    with httpx.Client(base_url=MAIL, auth=(name, password), timeout=20, follow_redirects=True) as c:
        acct = c.get("/.well-known/jmap").json()["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        r = c.post("/jmap", json={"using": MAIL_USING, "methodCalls": [
            ["Email/query", {"accountId": acct, "sort": [{"property": "receivedAt", "isAscending": False}], "limit": limit}, "q"],
            ["Email/get", {"accountId": acct, "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                           "properties": ["receivedAt", "subject", "preview", "from", "attachments"]}, "g"]]})
    out = []
    for e in r.json()["methodResponses"][1][1]["list"]:
        at = time.mktime(time.strptime(e["receivedAt"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        if at >= since - 2:
            out.append({"at": e["receivedAt"], "subject": e.get("subject"), "preview": e.get("preview"),
                        "from": [f.get("email") for f in e.get("from") or []],
                        "attachments": [a.get("name") for a in e.get("attachments") or []]})
    return out


def email_code(name: str, password: str, since: float) -> str:
    def probe() -> str | None:
        for e in inbox(name, password, since=since, limit=5):
            m = re.search(r"\b(\d{6})\b", f"{e['subject']} {e['preview']}")
            if m:
                return m.group(1)
        return None
    return str(wait_for(f"a sign-in code for {name}", probe, timeout=90, every=1))


# ------------------------------------------------------------------ staff (the CRM API, signed in like a person)
class Staff:
    """One staff member signed in with the password and the e-mailed code (#333)."""

    def __init__(self, role: str) -> None:
        state = json.loads((LOCAL / "kx_staff.json").read_text())
        self.role, self.entry = role, state[role]
        self.name = self.entry["email"].split("@", 1)[0]
        self.http = httpx.Client(base_url=API, timeout=90)
        self.token = ""
        if not self.refresh():
            self.sign_in()

    def _keep(self, r: httpx.Response) -> None:
        """The access token, and the session's rotating refresh token (the HttpOnly cookie a browser keeps),
        kept between runs so each run needs fewer e-mailed codes (M3 limits them per account)."""
        self.token = r.json()["access_token"]
        refresh = r.cookies.get("kx_refresh")
        if refresh:
            path = LOCAL / "kx_sessions.json"
            known = json.loads(path.read_text()) if path.exists() else {}
            known[self.role] = refresh
            path.write_text(json.dumps(known))

    def refresh(self) -> bool:
        path = LOCAL / "kx_sessions.json"
        token = (json.loads(path.read_text()) if path.exists() else {}).get(self.role)
        if not token:
            return False
        r = self.http.post("/v1/auth/refresh", json={"refresh_token": token})
        if r.status_code != 200:
            return False
        self._keep(r)
        return True

    def sign_in(self) -> None:
        r = self.http.post("/v1/auth/login", json={"email": self.entry["email"], "password": self.entry["password"]})
        r.raise_for_status()
        challenge = r.json()["challenge_token"]
        t0 = time.time()
        for _ in range(8):  # M3: at most 3 codes per account in a burst, one more every 2 minutes
            sent = self.http.post("/v1/auth/mfa/email/send", json={"challenge_token": challenge})
            if sent.status_code != 429:
                break
            time.sleep(30)
        sent.raise_for_status()
        code = email_code(self.name, self.entry["mailbox_password"], t0)
        r = self.http.post("/v1/auth/mfa/email/verify", json={"challenge_token": challenge, "code": code})
        r.raise_for_status()
        self._keep(r)

    def call(self, method: str, path: str, **kw: Any) -> httpx.Response:
        for _ in range(2):
            r = self.http.request(method, path, headers={"Authorization": f"Bearer {self.token}"}, **kw)
            if r.status_code != 401:
                return r
            if not self.refresh():  # the 15-minute access token ran out
                self.sign_in()
        return r

    def ok(self, method: str, path: str, **kw: Any) -> Any:
        r = self.call(method, path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{self.role} {method} {path} -> {r.status_code}: {r.text[:400]}")
        return r.json() if r.content else None


# ------------------------------------------------------------------ the website chat (as a visitor)
@dataclass
class Visitor:
    language: str = "en"
    key: str = field(default_factory=lambda: "live-" + uuid.uuid4().hex[:12])
    context: dict[str, Any] = field(default_factory=lambda: {"page": "products", "path": "/products"})
    turns: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.http = httpx.Client(base_url=API, timeout=150)
        r = self.http.post("/v1/public/sessions", json={
            "language": self.language, "turnstile_token": TURNSTILE_TEST_TOKEN, "visitor_key": self.key,
            "context": self.context})
        r.raise_for_status()
        s = r.json()
        self.sid, self.auth = s["session_id"], {"Authorization": f"Bearer {s['session_token']}"}

    def say(self, text: str) -> str:
        started = time.perf_counter()
        reply: list[str] = []
        statuses: list[str] = []
        error = None
        with self.http.stream("POST", f"/v1/public/sessions/{self.sid}/messages",
                              json={"text": text, "context": self.context},
                              headers=self.auth | {"Accept": "text/event-stream"}) as r:
            name = None
            for line in r.iter_lines():
                if line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    data = json.loads(line.removeprefix("data: "))
                    if name == "delta":
                        reply.append(data["text"])
                    elif name == "status":
                        statuses.append(str(data.get("text")))
                    elif name == "error":
                        error = data
        out = "".join(reply)
        self.turns.append({"channel": "web_chat", "buyer": text, "ai": out, "statuses": statuses, "error": error,
                           "ms": round((time.perf_counter() - started) * 1000), "status": r.status_code})
        return out

    def deal(self) -> tuple[str, str] | None:
        """(deal id, deal number) of this visit, read from the agents and CRM databases."""
        ref = psql("pack_agents", f"select deal_ref from agents.conversations where langgraph_thread_id = "
                                  f"'web:{self.sid}' and deal_ref is not null order by started_at desc limit 1")
        if not ref:
            return None
        number = psql("pack_crm", f"select number from crm.deals where id = '{ref}'")
        return (ref, number) if number else None


# ------------------------------------------------------------------ Telegram (the update Telegram would deliver)
@dataclass
class TelegramBuyer:
    first_name: str
    language_code: str = "en"
    chat_id: int = field(default_factory=lambda: 7_000_000_000 + secrets.randbelow(900_000_000))
    turns: list[dict[str, Any]] = field(default_factory=list)

    def send(self, text: str) -> int:
        """Delivers one buyer message to the platform's Telegram webhook, as Telegram's servers do."""
        update = {
            "update_id": secrets.randbelow(2_000_000_000),
            "message": {
                "message_id": secrets.randbelow(1_000_000),
                "from": {"id": self.chat_id, "is_bot": False, "first_name": self.first_name,
                         "language_code": self.language_code},
                "chat": {"id": self.chat_id, "type": "private", "first_name": self.first_name},
                "date": int(time.time()),
                "text": text,
            },
        }
        r = httpx.post(f"{API}/webhooks/telegram", json=update, timeout=30,  # the app mounts it without /v1
                       headers={"X-Telegram-Bot-Api-Secret-Token": env_value("KX_AUTO_TELEGRAM__WEBHOOK_SECRET")})
        self.turns.append({"channel": "telegram", "buyer": text, "webhook_status": r.status_code})
        return r.status_code


# ------------------------------------------------------------------ results
@dataclass
class Scenario:
    key: str
    title: str
    channels: list[str]
    checks: list[dict[str, Any]] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    conversation: list[dict[str, Any]] = field(default_factory=list)
    deals: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    started: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def step(self, text: str) -> None:
        stamp = datetime.now(UTC).strftime("%H:%M:%S")
        self.steps.append(f"{stamp} UTC  {text}")
        print(f"  [{self.key}] {text}", flush=True)

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"label": label, "ok": bool(ok), "detail": detail[:600]})
        print(f"  [{self.key}] {'PASS' if ok else 'FAIL'}  {label}{(' - ' + detail[:200]) if detail and not ok else ''}", flush=True)
        return bool(ok)

    @property
    def passed(self) -> bool:
        return all(c["ok"] for c in self.checks) and bool(self.checks)
