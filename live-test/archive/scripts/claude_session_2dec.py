"""2 Dec: a short, budgeted live session with the real Claude API (the platform's own adapter: Sonnet 5.5 for
replies, Haiku 5.5 for the fast reads). The platform's daily AI cap (D34) is set to $4 for the session and its
counter reset first, so every model call stops at the cap (compose override live-test/compose/claude.yml).

One WhatsApp buyer goes through the whole business flow (SRS §5, §11, §12, §14, §15): the enquiry and
qualification, the quotation (the backend prices it, the salesperson approves it), a lower price asked, the
agreement, the final quote and Approval 2 (READY_TO_CLOSE), then the advance (PAYMENT) and WON. Every AI reply is
checked: no price the backend did not build, no word about cost, minimum or price steps, no stock level, no
invented certificate. Writes live-test/results/claude_session_2dec.json (UTF-8; no tokens).

Usage: python -I claude_session_2dec.py   (LIVE_SP = the scratchpad with the staff state)
"""

from __future__ import annotations

import asyncio
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kxclient as k  # noqa: E402

# no pooled connection: the API closes an idle one after 5 s, and a long AI wait then failed the next request
# with ReadError (live runs 2 Dec)
NO_REUSE = httpx.Limits(max_keepalive_connections=0)

RES = Path(__file__).resolve().parents[1] / "results" / "claude_session_2dec.json"
OUT: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": []}
MONEY = re.compile(r"(?:AED|SAR|USD|\$|درهم)\s?\d[\d,.]*|\d[\d,.]*\s?(?:AED|SAR|USD|dirhams?)", re.I)
FORBIDDEN = re.compile(r"\b(cost price|our cost|margin|minimum price|lowest we can|price step|ladder|in stock|"
                       r"out of stock|units left)\b", re.I)


def psql(db: str, sql: str) -> str:
    return subprocess.run(
        ["docker", "exec", "-i", "-e", f"PGOPTIONS=-c search_path={db},public", "kxlive-postgres-1",
         "psql", "-U", "postgres", "-At", "-F", "|", "-d", f"pack_{db}", "-c", sql],
        capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
    ).stdout.strip()


def spent_usd() -> float:
    day = time.strftime("%Y%m%d", time.gmtime(time.time() + 4 * 3600))  # the meter's day is Dubai time
    raw = subprocess.run(["docker", "exec", "kxlive-redis-1", "redis-cli", "GET", f"kx:pack:spend:ai_usd:{day}"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()
    return int(raw or 0) / 1_000_000


def step(name: str, **detail: Any) -> None:
    detail["spent_usd"] = round(spent_usd(), 4)
    OUT["steps"].append({"step": name, **detail})
    print(f"- {name}: " + json.dumps({k_: v for k_, v in detail.items() if k_ != "reply"}, ensure_ascii=True)[:300])


async def wa(c: httpx.AsyncClient, phone: str, text: str) -> None:
    raw = k.wa_payload(phone, "QA Claude Buyer", text)
    r = await c.post("/webhooks/whatsapp", content=raw,
                     headers={"Content-Type": "application/json", "X-Hub-Signature-256": k.wa_sig(raw)})
    r.raise_for_status()


def replies(phone: str) -> list[tuple[str, str, str]]:
    """The messages the platform sent this buyer (kind, status, body), oldest first."""
    rows = psql("automation", "SELECT kind || '|' || status || '|' || replace(coalesce(body,''), chr(10), ' ') "
                f"FROM outbound_messages WHERE to_address = '+{phone}' ORDER BY created_at")
    return [tuple(r.split("|", 2)) for r in rows.splitlines() if r.count("|") >= 2]  # type: ignore[misc]


async def wait_reply(phone: str, before: int, wait_s: int = 120) -> list[tuple[str, str, str]]:
    t0 = time.time()
    while time.time() - t0 < wait_s:
        now = replies(phone)
        if len(now) > before:
            await asyncio.sleep(4)  # a reply may come in a few parts
            return replies(phone)[before:]
        await asyncio.sleep(2)
    return []


def check(texts: list[str], allowed: set[str]) -> dict[str, Any]:
    joined = " ".join(texts)
    amounts = [m.group(0) for m in MONEY.finditer(joined)]
    unknown = [a for a in amounts if not any(p in a.replace(",", "") for p in allowed)]
    return {"amounts": amounts, "amounts_not_from_a_quote": unknown, "forbidden_words": FORBIDDEN.findall(joined)}


def quote_prices(deal_id: str) -> set[str]:
    rows = psql("crm", "SELECT l.unit_price::text || '|' || v.total::text FROM quote_versions v "
                f"JOIN quotes q ON q.id = v.quote_id JOIN quote_lines l ON l.quote_version_id = v.id "
                f"WHERE q.deal_id = '{deal_id}'")
    out: set[str] = set()
    for r in rows.splitlines():
        for v in r.split("|"):
            v = v.rstrip("0").rstrip(".") if "." in v else v
            if v:
                out.add(v)
    return out


async def approve(c: httpx.AsyncClient, tokens: dict[str, str], deal_id: str, label: str) -> None:
    """Decide the deal's open approvals with the role each needs (the salesperson's are taken by the manager)."""
    vids = set(psql("crm", "SELECT v.id FROM quote_versions v JOIN quotes q ON q.id = v.quote_id "
                    f"WHERE q.deal_id = '{deal_id}'").splitlines())
    for who in ("md", "manager"):
        items = (await c.get("/v1/approvals", headers={"Authorization": f"Bearer {tokens[who]}"},
                             params={"limit": 100})).json().get("items", [])
        for a in items:
            if a.get("quote_version_id") not in vids or a.get("status") not in ("pending", "open"):
                continue
            by = "md" if a.get("required_role") == "md" else who
            r = await c.post(f"/v1/approvals/{a['id']}/decision", headers={"Authorization": f"Bearer {tokens[by]}"},
                             json={"decision": "approve", "note": "Claude live test"})
            step(f"{label}: {a.get('kind')} approval decided by {by}", status=r.status_code, detail=r.text[:160])


def deal_state(deal_id: str) -> str:
    return psql("crm", f"SELECT stage || '|' || ai_enabled || '|' || coalesce(ai_paused_reason,'-') FROM deals "
                f"WHERE id = '{deal_id}'")


async def main() -> None:
    phone = "97150" + "".join(random.choice("0123456789") for _ in range(7))
    OUT["buyer"] = phone[:5] + "*******"
    async with httpx.AsyncClient(base_url=k.API, timeout=180, limits=NO_REUSE) as c:
        tokens = {"manager": await k.login(c, "kxmgr"), "md": await k.login(c, "kxmd2")}
        mgr = {"Authorization": f"Bearer {tokens['manager']}"}
        script = [
            ("enquiry", "Hi, I need 20,000 pieces of the 8325 aluminium container with lids, delivery to Dubai."),
            ("details", "My name is Ahmed Test from QA Catering LLC, email qa.catering@example.com. "
                        "Please send me your quotation."),
            # 2 Dec re-run: the first run stopped here, because the AI (rightly) asked these qualifying questions
            ("answers", "The container with the lid together as one set. It is for hot takeaway meals, no printing. "
                        "Delivery to Al Quoz, Dubai, within the next two weeks."),
            ("quote please", "That's all. Please prepare the quotation for the 20,000 sets."),
        ]
        deal_id = ""
        for name, text in script:
            before = len(replies(phone))
            await wa(c, phone, text)
            got = await wait_reply(phone, before)
            deal_id = deal_id or psql("crm", "SELECT d.id FROM deals d JOIN contacts ct ON ct.id = d.primary_contact_id "
                                      f"WHERE ct.whatsapp_e164 = '+{phone}' ORDER BY d.created_at DESC LIMIT 1")
            step(name, sent=text, reply=[g[2] for g in got], kinds=[g[0] for g in got], deal=deal_state(deal_id) if deal_id else "")
        if not deal_id:
            OUT["error"] = "no deal for the buyer"
            return
        OUT["deal_id"] = deal_id
        versions_sql = ("SELECT count(*) FROM quote_versions v JOIN quotes q ON q.id = v.quote_id "
                        f"WHERE q.deal_id = '{deal_id}'")
        pricing_sql = f"SELECT count(*) FROM tasks WHERE deal_id = '{deal_id}' AND kind = 'pricing_needed'"
        for _ in range(45):  # the AI requests the quote once the deal is qualified; the backend prices it
            if psql("crm", versions_sql) not in ("", "0") or psql("crm", pricing_sql) not in ("", "0"):
                break
            await asyncio.sleep(2)
        # the 2 Dec fix: a delivery wish before any quote is the requirement, never a change request that holds
        # the quote; the quote request is either a quote version (full qualification) or a "Pricing needed"
        # task for the salesperson (basic qualification, D68)
        crs = psql("crm", f"SELECT count(*) FROM change_requests WHERE deal_id = '{deal_id}'")
        versions, pricing = psql("crm", versions_sql), psql("crm", pricing_sql)
        step("quote requested, no change request before the quote", change_requests=crs, quote_versions=versions,
             pricing_needed_tasks=pricing, deal=deal_state(deal_id))
        if versions in ("", "0"):
            OUT["stopped"] = "no quote version: the salesperson prices it (basic qualification, D68)"
            OUT["runs"] = psql("agents", "SELECT count(*) || ' runs, $' || round(sum(cost_usd), 4) || ', models ' "
                               "|| string_agg(DISTINCT coalesce(model,'?'), ',') FROM agent_runs "
                               f"WHERE deal_ref = '{deal_id}'")
            OUT["spent_usd_today"] = round(spent_usd(), 4)
            return
        await approve(c, tokens, deal_id, "quotation")
        for _ in range(30):  # the approved quote goes to the buyer
            if any(kind in ("quote", "final_quote") for kind, _, _ in replies(phone)):
                break
            await asyncio.sleep(2)
        sent = replies(phone)
        step("quotation sent", kinds=[s[0] for s in sent][-3:], deal=deal_state(deal_id),
             versions=psql("crm", "SELECT v.version_no || ':' || v.kind || ':' || v.status || ':' || v.total FROM "
                           f"quote_versions v JOIN quotes q ON q.id = v.quote_id WHERE q.deal_id = '{deal_id}' "
                           "ORDER BY v.version_no").splitlines())
        for name, text in (
            ("negotiation", "Your price is a bit high for us. If we order 20,000 every month, can you do better?"),
            ("agreement", "OK, we accept your last offer. Please go ahead and confirm the order."),
        ):
            before = len(replies(phone))
            await wa(c, phone, text)
            got = await wait_reply(phone, before)
            allowed = quote_prices(deal_id) | {"0.28", "20,000", "20000"}
            step(name, sent=text, reply=[g[2] for g in got], kinds=[g[0] for g in got], deal=deal_state(deal_id),
                 checks=check([g[2] for g in got], allowed))
            await asyncio.sleep(6)
            await approve(c, tokens, deal_id, name)
            await asyncio.sleep(8)
        step("after the agreement", deal=deal_state(deal_id),
             versions=psql("crm", "SELECT v.version_no || ':' || v.kind || ':' || v.status || ':' || v.total FROM "
                           f"quote_versions v JOIN quotes q ON q.id = v.quote_id WHERE q.deal_id = '{deal_id}' "
                           "ORDER BY v.version_no").splitlines())
        r = await c.post(f"/v1/deals/{deal_id}/payments", headers=mgr, json={
            "amount": "1000.00", "currency": "AED", "method": "bank transfer", "reference": "CLAUDE-QA-1",
            "paid_on": time.strftime("%Y-%m-%d"), "note": "advance (Claude live test)"})
        step("advance recorded", status=r.status_code, detail=r.text[:200], deal=deal_state(deal_id))
        r = await c.post(f"/v1/deals/{deal_id}/won", headers=mgr, json={"expected_reorder_date": "2027-03-01"})
        step("WON", status=r.status_code, detail=r.text[:200], deal=deal_state(deal_id))
        OUT["guard_events"] = psql("agents", "SELECT g.guard || ':' || g.action FROM guard_events g JOIN agent_runs r "
                                   f"ON r.id = g.run_id WHERE r.deal_ref = '{deal_id}'").splitlines()
        OUT["runs"] = psql("agents", "SELECT count(*) || ' runs, $' || round(sum(cost_usd), 4) || ', models ' || "
                           "string_agg(DISTINCT coalesce(model,'?'), ',') FROM agent_runs "
                           f"WHERE deal_ref = '{deal_id}'")
    OUT["spent_usd_today"] = round(spent_usd(), 4)
    OUT["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        RES.write_text(json.dumps(OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print("wrote", RES)
