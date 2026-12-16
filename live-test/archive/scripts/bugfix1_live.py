"""Live test for the 4 Dec bug report (Bug_Fix_1): Claude plays the buyer on the website chat; the CRM side is
checked through the real staff API (password + TOTP) and the databases.

Unlike the earlier scripts, every scenario CHECKS what it expects and fails loudly: the deals and lines the visit
must end with, the units the AI talks in, glued sentences, the approval of the AI's quotation.

    py live-test/scripts/bugfix1_live.py scenario two_products      # one scenario, prints every turn
    py live-test/scripts/bugfix1_live.py scenario all
    py live-test/scripts/bugfix1_live.py approve <deal-number>       # the salesperson approves the AI's quote

Stack: kxlive (live.yml + claude.yml + frontends.yml), data loaded with data/load_data.ps1 -Project kxlive, staff
from staff_reset.py (state file in LIVE_STAFF, a scratchpad path). Results: live-test/results/bugfix1/*.json.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

API = os.environ.get("LIVE_API", "http://localhost:38000")
STAFF = Path(os.environ.get("LIVE_STAFF", "staff_state.json"))
OUT = Path(__file__).resolve().parents[1] / "results" / "bugfix1"
PG = os.environ.get("LIVE_PG", "kxlive-postgres-1")
GLUED = re.compile(r"[a-z0-9][.!?][A-Z]")  # "Arifa Pack.I'm": two sentences with no space
PRICE = re.compile(r"(?i)(?:aed|dhs?|usd|\$)\s*\d|\d[\d.,]*\s*(?:aed|dhs?|dirhams?|fils)")


# ---------------------------------------------------------------- staff
def totp(secret: str, at: float | None = None) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    h = hmac.new(key, struct.pack(">Q", int((at or time.time()) // 30)), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


_TOKENS: dict[str, str] = {}
_LAST_STEP: dict[str, int] = {}


def staff(email: str) -> httpx.Client:
    """A client signed in as this staff member through the real MFA (one TOTP step is single use)."""
    if email not in _TOKENS:
        s = json.loads(STAFF.read_text())[email]
        with httpx.Client(base_url=API, timeout=30, headers={"Origin": "http://localhost:3100"}) as c:
            r = c.post("/v1/auth/login", json={"email": email, "password": s["password"]})
            r.raise_for_status()
            while int(time.time() // 30) <= _LAST_STEP.get(email, -1):
                time.sleep(1)
            _LAST_STEP[email] = int(time.time() // 30)
            r = c.post("/v1/auth/mfa/totp", json={"challenge_token": r.json()["challenge_token"],
                                                  "code": totp(s["totp_secret"])})
            r.raise_for_status()
            _TOKENS[email] = r.json()["access_token"]
    return httpx.Client(base_url=API, timeout=60, headers={"Authorization": f"Bearer {_TOKENS[email]}"})


def sql(db: str, query: str) -> list[list[str]]:
    out = subprocess.run(
        ["docker", "exec", PG, "psql", "-U", "postgres", "-d", db, "-At", "-F", "\t", "-c", query],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True, encoding="utf-8",
    ).stdout
    return [line.split("\t") for line in out.splitlines() if line]


# ---------------------------------------------------------------- the buyer
@dataclass
class Visit:
    http: httpx.Client = field(default_factory=lambda: httpx.Client(base_url=API, timeout=200))
    sid: str = ""
    auth: dict[str, str] = field(default_factory=dict)
    turns: list[dict[str, Any]] = field(default_factory=list)

    def start(self) -> Visit:
        r = self.http.post("/v1/public/sessions", json={"language": "en", "turnstile_token": "test",
                                                         "context": {"page": "home", "path": "/"}})
        r.raise_for_status()
        self.sid, self.auth = r.json()["session_id"], {"Authorization": f"Bearer {r.json()['session_token']}"}
        return self

    def say(self, text: str, context: dict[str, Any] | None = None) -> str:
        pieces: list[str] = []
        name, err = None, None
        body = {"text": text, "context": context or {"page": "products", "path": "/products"}}
        with self.http.stream("POST", f"/v1/public/sessions/{self.sid}/messages", json=body,
                              headers=self.auth | {"Accept": "text/event-stream"}) as r:
            for line in r.iter_lines():
                if line.startswith("event: "):
                    name = line[7:]
                elif line.startswith("data: ") and name == "delta":
                    pieces.append(json.loads(line[6:])["text"])
                elif line.startswith("data: ") and name == "error":
                    err = json.loads(line[6:])
        reply = "".join(pieces)  # exactly what the website widget shows (it joins the deltas as they come)
        self.turns.append({"buyer": text, "ai": reply, "error": err})
        print(f"\nBUYER: {text}\nAI:    {reply}" + (f"\nERROR: {err}" if err else ""), flush=True)
        return reply

    def deals(self) -> list[dict[str, Any]]:
        """The visit's deals with their lines, straight from the CRM database."""
        rows = sql("pack_crm", f"""
            select d.number, d.stage, coalesce(r.product_text, ''), coalesce(p.sku, ''), coalesce(r.quantity::text, ''),
                   coalesce(r.unit, '')
            from crm.contacts c join crm.deals d on d.primary_contact_id = c.id
            left join crm.deal_requirements r on r.deal_id = d.id left join crm.products p on p.id = r.product_id
            where c.visitor_ref = '{self.sid}' order by d.created_at, r.created_at""")
        out: dict[str, dict[str, Any]] = {}
        for number, stage, text, sku, qty, unit in rows:
            d = out.setdefault(number, {"number": number, "stage": stage, "lines": []})
            if text or sku:
                d["lines"].append({"product": text, "sku": sku, "qty": qty, "unit": unit})
        return list(out.values())


# ---------------------------------------------------------------- checks
class Check:
    def __init__(self, name: str) -> None:
        self.name, self.failures, self.notes = name, [], []

    def expect(self, ok: bool, what: str) -> None:
        print(("  PASS " if ok else "  FAIL ") + what, flush=True)
        (self.notes if ok else self.failures).append(what)

    def replies(self, visit: Visit) -> None:
        for t in visit.turns:
            self.expect(not GLUED.search(t["ai"]), f"no glued sentences: {t['ai'][:60]!r}")
            self.expect(not PRICE.search(t["ai"]), f"no price before a quote: {t['ai'][:60]!r}")
            self.expect(t["error"] is None and bool(t["ai"].strip()), f"answered: {t['buyer'][:40]!r}")


def save(check: Check, visit: Visit, extra: dict[str, Any] | None = None) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = {"scenario": check.name, "failures": check.failures, "passed": check.notes, "turns": visit.turns,
            "deals": visit.deals(), **(extra or {})}
    (OUT / f"{check.name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n== {check.name}: {len(check.failures)} failed, {len(check.notes)} passed; deals: "
          + json.dumps(data["deals"], ensure_ascii=False))


def has(deal: dict[str, Any], ref: str) -> bool:
    return any(ref in (ln["product"] + " " + ln["sku"]) for ln in deal["lines"])


# ---------------------------------------------------------------- scenarios
def two_products() -> Check:
    """The owner's bug: two products in one visit = two deals, the first never replaced; going back to the first
    product lands on its own deal."""
    c, v = Check("two_products"), Visit().start()
    v.say("Hi, do you make aluminium food containers?")
    v.say("I need the 8325 container, 5 units please")
    v.say("Delivery to Dubai, UAE")
    v.say("I also need the 8342 container, 3 units")
    v.say("Going back to the 8325 one: please make it 8 units instead of 5")
    v.say("And for the 8342, keep 3 units")
    deals = v.deals()
    c.expect(len(deals) == 2, f"two deals for two products (got {len(deals)})")
    d8325 = [d for d in deals if has(d, "8325")]
    d8342 = [d for d in deals if has(d, "8342")]
    c.expect(len(d8325) == 1 and len(d8342) == 1, "each product on its own deal")
    c.expect(not any(has(d, "8325") and has(d, "8342") for d in deals), "no deal holds both products")
    if d8325:
        c.expect(any(ln["qty"].startswith("8") for ln in d8325[0]["lines"]), "8325 quantity updated to 8")
    if d8342:
        c.expect(any(ln["qty"].startswith("3") for ln in d8342[0]["lines"]), "8342 keeps 3")
    c.replies(v)
    save(c, v)
    return c


def three_products_and_lid() -> Check:
    c, v = Check("three_products_and_lid"), Visit().start()
    v.say("Hello, I run a restaurant in Sharjah. I need containers for biryani.")
    v.say("The 83120 container, 2 units, and its matching lid too, 2 units")
    v.say("Also cling film, the 45 cm one, 10 rolls")
    v.say("And aluminium foil rolls for the kitchen, 20 units")
    v.say("How many cartons will the 83120 order be?")
    deals = v.deals()
    c.expect(len(deals) >= 3, f"one deal per product, the lid may share (got {len(deals)})")
    c.expect(not any(has(d, "83120") and has(d, "FILM") for d in deals), "container and film not mixed")
    c.replies(v)
    save(c, v)
    return c


def units_talk() -> Check:
    """4 Dec: quantity in the item's ERP unit (1*1000 PCS = a pack of 1,000), cartons only at packing."""
    c, v = Check("units_talk"), Visit().start()
    r1 = v.say("I want the 8325 aluminium container. How do you sell it?")
    r2 = v.say("OK, I need 4 of those units")
    r3 = v.say("How will it be packed for shipping?")
    c.expect("carton" not in (r1 + r2).lower(), "no cartons before the packing question")
    c.expect(bool(re.search(r"(?i)1[,.]?000|unit|pack", r1 + r2)), "talks in the item's unit")
    c.expect("carton" in r3.lower(), "cartons come up at the packing question")
    c.replies(v)
    save(c, v)
    return c


def grammar() -> Check:
    c, v = Check("grammar"), Visit().start()
    v.say("hi")
    v.say("what products u have")
    v.say("which container good for 1 kg rice")
    v.say("are they food safe and do you have ISO certificate")
    v.say("ok thanks, what is the price")
    c.replies(v)
    save(c, v)
    return c


def quote_and_approve() -> Check:
    """The owner's 2nd bug: the AI's automatic quotation for a catalogue item failed at approval with "no such
    product in the catalogue". The buyer asks for the 8342 container (the stock list has no 8345), gives
    contact details, asks for the quotation; the deal's salesperson then approves it through the CRM API."""
    c, v = Check("quote_and_approve"), Visit().start()
    v.say("Hello, I need the 8342 aluminium container, 6 units, delivered to Ajman, UAE")
    email = f"claude.buyer+{int(time.time())}@example.com"  # a new buyer each run (D-4: a known email is not linked)
    v.say(f"My name is Claude Tester, company Kairox Test Kitchen, email {email}")
    v.say("Yes, only the container, no lid. Please prepare the quotation now.")
    time.sleep(8)
    deals = v.deals()
    number = next((d["number"] for d in deals if has(d, "8342")), None)
    c.expect(number is not None, "a deal for the 8342 container")
    extra: dict[str, Any] = {}
    if number:
        rows = sql("pack_crm", f"""select d.stage, coalesce(u.email,''), (select count(*) from crm.quotes q where q.deal_id=d.id),
            (select string_agg(t.kind||':'||t.status, ',') from crm.tasks t where t.deal_id=d.id)
            from crm.deals d left join crm.users u on u.id = d.owner_user_id where d.number = '{number}'""")
        stage, owner, quotes, tasks = rows[0]
        extra = {"stage": stage, "owner": owner, "quotes": quotes, "tasks": tasks}
        print("deal state:", extra)
        c.expect(int(quotes) > 0, "the AI drafted a quotation")
        if int(quotes) and owner:
            extra["approve"] = approve(number, owner if owner in json.loads(STAFF.read_text()) else
                                       "e2emanager@kairoxaitech.com")
            c.expect(all(code == 200 for code, _ in extra["approve"]), "the quotation is approved")
    c.replies(v)
    save(c, v, extra)
    return c


FAKES = os.environ.get("LIVE_FAKES", "http://localhost:39000")
TG_SECRET = os.environ.get("LIVE_TELEGRAM_SECRET", "live-telegram-secret")  # live.yml's test-only secret


def _tg(chat: int, text: str) -> int:
    """One Telegram message to the stack's webhook, exactly as Telegram (the fake Bot API) delivers it."""
    uid = int(time.time() * 1000) % 2_000_000_000
    update = {"update_id": uid, "message": {
        "message_id": uid, "date": int(time.time()), "chat": {"id": chat, "type": "private", "first_name": "Claude"},
        "from": {"id": chat, "is_bot": False, "first_name": "Claude"}, "text": text}}
    r = httpx.post(f"{API}/webhooks/telegram", json=update, headers={"X-Telegram-Bot-Api-Secret-Token": TG_SECRET},
                   timeout=30)
    return r.status_code


def _bot_said(chat: int, before: int, wait: float = 120) -> list[str]:
    end = time.monotonic() + wait
    while time.monotonic() < end:
        calls = [c for c in httpx.get(f"{FAKES}/_telegram", timeout=10).json()["calls"]
                 if c.get("chat_id") == str(chat) and c["method"] == "sendMessage"]
        if len(calls) > before:
            time.sleep(6)  # the rest of the reply
            calls = [c for c in httpx.get(f"{FAKES}/_telegram", timeout=10).json()["calls"]
                     if c.get("chat_id") == str(chat) and c["method"] == "sendMessage"]
            return [str(c.get("text")) for c in calls[before:]]
        time.sleep(2)
    return []


def telegram_link() -> Check:
    """4 Dec: the website buyer continues on Telegram: the AI gives a t.me link; '/start <token>' from a new chat
    joins the same contact and deal, and the Telegram reply knows the website conversation."""
    c, v = Check("telegram_link"), Visit().start()
    v.say("Hi, I need the 83120 aluminium container, 3 units, for Sharjah")
    r = v.say("Can I continue this on Telegram instead? I prefer Telegram.")
    m = re.search(r"https://t\.me/\w+\?start=([A-Za-z0-9_-]+)", r)
    c.expect(m is not None, "the AI gave a t.me link")
    extra: dict[str, Any] = {}
    if m:
        chat = int(time.time()) % 900_000_000 + 700_000_000
        before = 0
        c.expect(_tg(chat, f"/start {m.group(1)}") == 200, "the bot's webhook took /start <token>")
        said = _bot_said(chat, before)
        extra["bot_first"] = said
        print("BOT:", said)
        c.expect(bool(said), "the bot answered on Telegram")
        rows = sql("pack_crm", f"select count(*) from crm.contacts where visitor_ref = '{v.sid}' "
                               f"and telegram_chat_id = '{chat}'")
        c.expect(rows[0][0] == "1", "the Telegram chat joined the website buyer's contact")
        n = len(said)
        _tg(chat, "Please make it 4 units instead")
        more = _bot_said(chat, n)
        extra["bot_second"] = more
        print("BOT:", more)
        deals = v.deals()
        c.expect(len(deals) == 1 and any(ln["qty"].startswith("1600") for ln in deals[0]["lines"]),
                 "the Telegram message updated the same deal (4 units of 1*400 = 1,600 pcs)")
    c.replies(v)
    save(c, v, extra)
    return c


def deleted_items() -> Check:
    """4 Dec: soft delete through the real staff API: the manager deletes a deal with a reason, it leaves the deal
    list, the deleted-items list shows who / when / why, and restore brings it back."""
    c, v = Check("deleted_items"), Visit().start()
    v.say("Hello, I need cling film 45 cm, 10 units")
    number = v.deals()[0]["number"]
    deal_id = sql("pack_crm", f"select id from crm.deals where number = '{number}'")[0][0]
    with staff("e2emanager@kairoxaitech.com") as m:
        r = m.request("DELETE", f"/v1/deals/{deal_id}", json={"reason": "live test: duplicate enquiry"})
        c.expect(r.status_code == 200, f"manager deletes the deal ({r.status_code} {r.text[:120]})")
        listed = m.get("/v1/deals", params={"limit": 100}).json()
        c.expect(all(d["id"] != deal_id for d in listed["items"]), "the deleted deal left the deal list")
        gone = [i for i in m.get("/v1/deleted", params={"kind": "deal"}).json() if i["id"] == deal_id]
        c.expect(bool(gone) and gone[0]["reason"] == "live test: duplicate enquiry" and bool(gone[0]["deleted_by_name"]),
                 "the deleted list shows who, when and why")
        r = m.post(f"/v1/deleted/deal/{deal_id}/restore")
        c.expect(r.status_code == 200, f"restore ({r.status_code})")
        listed = m.get("/v1/deals", params={"limit": 100}).json()
        c.expect(any(d["id"] == deal_id for d in listed["items"]), "the restored deal is back in the list")
    with staff("e2esales@kairoxaitech.com") as s:
        r = s.request("DELETE", f"/v1/deals/{deal_id}", json={})
        c.expect(r.status_code == 403, f"a salesperson cannot delete a deal ({r.status_code})")
        md_id = sql("pack_crm", "select id from crm.users where role = 'md' limit 1")[0][0]
    with staff("e2emanager@kairoxaitech.com") as m:
        r = m.request("DELETE", f"/v1/users/{md_id}", json={})
        c.expect(r.status_code == 422 and r.json().get("reason") == "md_protected", "the MD is never deleted")
    save(c, v)
    return c


SCENARIOS = {
    f.__name__: f
    for f in (
        two_products, three_products_and_lid, units_talk, grammar, quote_and_approve, telegram_link, deleted_items
    )
}


def approve(number: str, email: str = "e2esales@kairoxaitech.com") -> list[tuple[int, str]]:
    """The salesperson (or the given staff member) approves the open approval of this deal's latest quote."""
    out: list[tuple[int, str]] = []
    with staff(email) as c:
        deal_id = sql("pack_crm", f"select id from crm.deals where number = '{number}'")[0][0]
        rows = sql("pack_crm", f"""select a.id from crm.approvals a join crm.quote_versions v on v.id = a.quote_version_id
            join crm.quotes q on q.id = v.quote_id where q.deal_id = '{deal_id}' and a.status in ('pending','escalated')""")
        print("open approvals:", rows)
        for (aid,) in rows:
            r = c.post(f"/v1/approvals/{aid}/decision", json={"decision": "approve", "note": "live test"})
            print(r.status_code, r.text[:600])
            out.append((r.status_code, r.text[:600]))
    return out


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == "scenario":
        names = list(SCENARIOS) if sys.argv[2] == "all" else sys.argv[2:]
        failed = [n for n in names if SCENARIOS[n]().failures]
        sys.exit(1 if failed else 0)
    if sys.argv[1] == "approve":
        approve(sys.argv[2], *(sys.argv[3:4]))


if __name__ == "__main__":
    main()
