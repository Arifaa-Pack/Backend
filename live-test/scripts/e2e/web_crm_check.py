"""What the website test left in the CRM and in the buyer's mailbox (2 Dec e2e, website tester).

Signs in as the salesperson e2esales (password + TOTP from the scratchpad state, never printed) with the CRM's
Origin, then reads: the deals updated since the test started (their contact, requirements, missing fields,
stage, owner, opt-out), each one's timeline (website messages, the enquiry note), and the contacts matching the
test buyer. Then the buyer's own mailbox over JMAP (subject, preview, prices?). Read-only.

    LIVE_SP=<scratchpad e2e folder> python live-test/scripts/e2e/web_crm_check.py --since 2026-12-02T13:48:00Z \
        --buyer e2ebuyer1 [--out crm_check.json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ.setdefault(
    "LIVE_SP",
    r"C:\Users\HEADUS~1\AppData\Local\Temp\claude\9921b7e85efa223a\b1c750fd-6e6c-48fa-8489-c50ea6af4387\scratchpad\e2e",
)
import kxclient  # noqa: E402  (the shared live-test sign-in)

OUT = HERE.parents[1] / "results" / "e2e" / "website"
CRM_ORIGIN = {"Origin": "http://localhost:3100"}
PRICE = re.compile(r"\b(AED|USD|SAR|Dhs?)\s?\d|\d[\d,.]*\s?(AED|USD|SAR|Dhs?)\b|درهم", re.I)


async def jmap_mail(user: str, since: float) -> list[dict]:
    pw = (Path(os.environ["LIVE_SP"]) / "staff_mailbox_pw.txt").read_text().strip()
    async with httpx.AsyncClient(base_url=kxclient.JMAP, auth=(user, pw), timeout=30, follow_redirects=True) as c:
        acct = (await c.get("/.well-known/jmap")).json()["primaryAccounts"]["urn:ietf:params:jmap:mail"]
        r = await c.post("/jmap/", json={"using": ["urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail"],
            "methodCalls": [["Email/query", {"accountId": acct, "sort": [{"property": "receivedAt", "isAscending": False}], "limit": 15}, "q"],
                            ["Email/get", {"accountId": acct, "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                                           "properties": ["receivedAt", "subject", "from", "preview", "textBody", "bodyValues", "attachments"],
                                           "fetchTextBodyValues": True}, "g"]]})
        out = []
        for e in r.json()["methodResponses"][1][1]["list"]:
            ts = time.mktime(time.strptime(e["receivedAt"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
            if ts < since - 5:
                continue
            body = " ".join(v.get("value", "") for v in (e.get("bodyValues") or {}).values())
            out.append({
                "received": e["receivedAt"], "from": [f.get("email") for f in e.get("from") or []], "subject": e.get("subject"),
                "preview": (e.get("preview") or "")[:300], "attachments": [a.get("name") for a in e.get("attachments") or []],
                "price_found": (PRICE.search(body or "") or PRICE.search(e.get("subject") or "") or [None])[0] if (PRICE.search(body or "") or PRICE.search(e.get("subject") or "")) else None,
                "body_excerpt": re.sub(r"\s+", " ", body)[:1200],
            })
        return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True, help="ISO time (UTC) the website test started")
    ap.add_argument("--buyer", default="e2ebuyer1")
    ap.add_argument("--out", default="crm_check.json")
    a = ap.parse_args()
    since = time.mktime(time.strptime(a.since[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    result: dict = {"since": a.since, "signed_in_as": "e2esales (sales)", "buyer": f"{a.buyer}@kairoxaitech.com"}
    async with httpx.AsyncClient(base_url=kxclient.API, timeout=60) as c:
        token = await kxclient.login(c, "e2esales", headers=CRM_ORIGIN)
        h = {"Authorization": f"Bearer {token}", **CRM_ORIGIN}
        me = (await c.get("/v1/auth/me", headers=h)).json()
        result["me"] = {k: me.get(k) for k in ("id", "role", "email")}
        deals, cursor = [], None
        for _ in range(5):
            r = await c.get("/v1/deals", headers=h, params={"limit": 100, **({"cursor": cursor} if cursor else {})})
            r.raise_for_status()
            page = r.json()
            deals += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                break
        recent = [d for d in deals if d.get("updated_at") and time.mktime(time.strptime(d["updated_at"][:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone - _tz(d["updated_at"]) >= since - 60]
        result["deals_visible_to_e2esales"] = len(deals)
        result["deals_updated_since"] = []
        for d in recent[:25]:
            det = (await c.get(f"/v1/deals/{d['id']}", headers=h)).json()
            tl = (await c.get(f"/v1/deals/{d['id']}/timeline", headers=h, params={"limit": 60})).json().get("items", [])
            contact = det.get("contact") or {}
            result["deals_updated_since"].append({
                "id": det.get("id"), "number": det.get("number"), "stage": det.get("stage"), "owner_user_id": det.get("owner_user_id"),
                "opted_out_at": det.get("opted_out_at"), "qualification": det.get("qualification"), "open_request": det.get("open_request"),
                "contact": {k: contact.get(k) for k in ("full_name", "email", "phone_e164", "preferred_channel", "language", "phone_status")},
                "requirements": [{k: q.get(k) for k in ("product_text", "quantity", "unit", "delivery_country", "delivery_city")} for q in det.get("requirements") or []],
                "missing_fields": det.get("missing_fields"), "ai_summary": (det.get("ai_summary") or "")[:400],
                "timeline": [{k: t.get(k) for k in ("kind", "channel", "direction", "actor_type", "at")} | {"summary": (t.get("summary") or "")[:300]} for t in tl[:40]],
                "price_in_timeline_out": [t.get("summary")[:160] for t in tl if t.get("direction") == "out" and PRICE.search(t.get("summary") or "")],
            })
        cr = await c.get("/v1/contacts", headers=h, params={"q": a.buyer})
        result["contacts_matching_buyer"] = cr.json().get("items", []) if cr.status_code == 200 else {"status": cr.status_code, "body": cr.text[:200]}
    result["buyer_mailbox"] = await jmap_mail(a.buyer, since)
    (OUT / a.out).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=1, ensure_ascii=False)[:6000])


def _tz(iso: str) -> float:
    """seconds east of UTC in an ISO time (+04:00 -> 14400), so updated_at compares with the UTC start."""
    m = re.search(r"([+-])(\d{2}):(\d{2})$", iso)
    if not m:
        return 0.0
    s = int(m.group(2)) * 3600 + int(m.group(3)) * 60
    return s if m.group(1) == "+" else -s


if __name__ == "__main__":
    asyncio.run(main())
