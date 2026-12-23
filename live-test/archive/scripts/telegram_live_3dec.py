"""Real-Telegram live test (3 Dec): Claude plays the SALESPERSON through the CRM API while a colleague is the buyer
on his own Telegram, writing to the bot. The salesperson's own mobile is LIVE_SALESPERSON_PHONE, the buyer's
LIVE_BUYER_PHONE (both in .env, E.164; this script prints neither in full, nor any secret).

    py live-test/scripts/telegram_live_3dec.py setup      # the test salesperson gets LIVE_SALESPERSON_PHONE; the
                                                           # second salesperson is away (backup: the first), so
                                                           # every new deal comes to the test salesperson
    py live-test/scripts/telegram_live_3dec.py status     # the newest Telegram deal: stage, owner, buyer number
                                                           # check, inbox items, the conversation so far
    py live-test/scripts/telegram_live_3dec.py approve    # approve the deal's open approval (salesperson, MFA)
    py live-test/scripts/telegram_live_3dec.py inbox      # the salesperson's inbox for that deal

The stack must run with live-test/compose/telegram.yml and telegram_forward.py must be forwarding (runbook §8).
Staff logins come from live-test/.local/ (git-ignored), signed in through the platform's real MFA (kxclient).
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
os.environ.setdefault("LIVE_SP", str(HERE.parent / ".local"))
sys.path.insert(0, str(HERE))

import kxclient  # noqa: E402

SALES, SALES2, MANAGER, ADMIN = "e2esales", "e2esales2", "e2emanager", "e2eadmin"


def env() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in (HERE.parent.parent / ".env").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v.split(" #", 1)[0].strip()
    return values


def masked(number: str | None) -> str:
    return f"{number[:3]}******{number[-3:]}" if number else "-"


async def as_user(c: httpx.AsyncClient, user: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {await kxclient.login(c, user)}"}


async def users(c: httpx.AsyncClient, h: dict[str, str]) -> dict[str, dict[str, Any]]:
    r = await c.get("/v1/users", headers=h)
    r.raise_for_status()
    return {u["email"].split("@")[0]: u for u in r.json()}


async def setup(c: httpx.AsyncClient) -> None:
    phone = env().get("LIVE_SALESPERSON_PHONE")
    if not phone:
        sys.exit("LIVE_SALESPERSON_PHONE is not set in .env")
    admin = await as_user(c, ADMIN)
    team = await users(c, admin)
    sales, sales2 = team[SALES], team[SALES2]
    r = await c.patch(f"/v1/users/{sales['id']}", headers=admin, json={"phone_e164": phone})
    r.raise_for_status()
    manager = await as_user(c, MANAGER)
    r = await c.put(
        f"/v1/users/{sales2['id']}/availability",
        headers=manager,
        json={"is_away": True, "backup_user_id": sales["id"]},
    )
    r.raise_for_status()
    print(f"test salesperson {SALES}: phone {masked(phone)}; {SALES2} away, backup {SALES}")


async def telegram_deals(c: httpx.AsyncClient, h: dict[str, str], limit: int = 50) -> list[dict[str, Any]]:
    """The Telegram buyers' deals among the newest `limit`, newest first."""
    r = await c.get("/v1/deals", headers=h, params={"limit": limit})
    r.raise_for_status()
    found = []
    for row in r.json().get("items", []):
        detail = (await c.get(f"/v1/deals/{row['id']}", headers=h)).json()
        contact = detail.get("contact") or {}
        if contact.get("telegram_chat_id") or (detail.get("source") == "telegram"):
            found.append(detail)
    return found


async def newest_telegram_deal(c: httpx.AsyncClient, h: dict[str, str]) -> dict[str, Any] | None:
    found = await telegram_deals(c, h)
    return found[0] if found else None


async def status(c: httpx.AsyncClient) -> None:
    h = await as_user(c, MANAGER)  # sees every deal
    deal = await newest_telegram_deal(c, h)
    if deal is None:
        print("no Telegram deal yet: the buyer has not written to the bot (or the forwarder is not running)")
        return
    contact = deal.get("contact") or {}
    buyer = env().get("LIVE_BUYER_PHONE")
    got = contact.get("phone_e164") or contact.get("whatsapp_e164")
    print(f"deal {deal.get('number')}  stage {deal.get('stage')}  qualification {deal.get('qualification')}")
    print(f"owner {deal.get('owner_name') or deal.get('owner_user_id')}  ai {deal.get('ai_enabled')}")
    print(f"buyer name {contact.get('full_name')!r}  phone {masked(got)}  matches LIVE_BUYER_PHONE: {got == buyer}")
    tl = (await c.get(f"/v1/deals/{deal['id']}/timeline", headers=h, params={"limit": 40})).json()
    items = tl.get("items", tl) if isinstance(tl, dict) else tl
    print("--- timeline (oldest first)")
    for e in reversed(items[:40]):
        text = " / ".join(x.strip() for x in str(e.get("summary", "")).splitlines() if x.strip())
        print(f"{str(e.get('at', ''))[11:19]} {e.get('kind', ''):<22} {text[:600]}")


async def inbox(c: httpx.AsyncClient) -> list[dict[str, Any]]:
    h = await as_user(c, SALES)
    deal = await newest_telegram_deal(c, h)
    r = await c.get("/v1/inbox", headers=h)
    r.raise_for_status()
    items = [i for i in r.json() if deal is None or i.get("deal_id") == deal["id"]]
    for i in items:
        print(f"{i['kind']:<18} {i.get('deal_number')}  {str(i.get('title'))[:90]}  ref {i['ref_id']}")
    if not items:
        print("inbox: nothing for this deal")
    return items


async def approve(c: httpx.AsyncClient, who: str = SALES) -> None:
    """Approve the open approval(s) of the newest Telegram deal from `who`'s inbox (an approval, a special
    price or Approval 2), with the authenticator (MFA), exactly like the CRM screen does."""
    h = await as_user(c, who)
    deal = await newest_telegram_deal(c, h)
    if deal is None:
        sys.exit("no Telegram deal yet")
    r = await c.get("/v1/inbox", headers=h)
    r.raise_for_status()
    mine = [i for i in r.json() if i.get("deal_id") == deal["id"] and i["kind"] in ("approval", "special_price")]
    if not mine:
        print(f"no open approval for {who} on {deal.get('number')}")
        return
    for i in mine:
        d = await c.post(f"/v1/approvals/{i['ref_id']}/decision", headers=h, json={"decision": "approve"})
        print(f"{who} approved {i['kind']} on {deal.get('number')}: {d.status_code} {d.text[:160]}")


async def special(c: httpx.AsyncClient, price: str) -> None:
    """The salesperson revises line 1 of the newest Telegram deal's quote to `price` per piece (the CRM's
    "Revise quote"); below the minimum it goes to the manager first (§12.2 rule 4, D3)."""
    h = await as_user(c, SALES)
    deal = await newest_telegram_deal(c, h)
    if deal is None:
        sys.exit("no Telegram deal yet")
    body = {"lines": [{"line_no": 1, "unit_price": price}], "note": "special price for the buyer (live test)"}
    r = await c.post(f"/v1/deals/{deal['id']}/quotes/revise", headers=h, json=body)
    print(f"{SALES} revised {deal.get('number')} to {price}/pc: {r.status_code} {r.text[:200]}")


async def watch(c: httpx.AsyncClient) -> None:
    """Print every new timeline entry of the newest Telegram deal as it happens (buyer messages, AI replies,
    approvals, stage moves), and the deal's stage when it changes. Re-signs in when the token expires."""
    seen: set[str] = set()
    h = await as_user(c, MANAGER)
    stages: dict[str, str] = {}
    first = True
    while True:
        try:
            for deal in await telegram_deals(c, h, limit=8):  # every Telegram deal (a new product opens one)
                number = str(deal.get("number"))
                tl = (await c.get(f"/v1/deals/{deal['id']}/timeline", headers=h, params={"limit": 60})).json()
                items = tl.get("items", tl) if isinstance(tl, dict) else tl
                for e in reversed(items):
                    key = f"{number}|{e.get('at')}|{e.get('kind')}|{str(e.get('summary'))[:40]}"
                    if key in seen:
                        continue
                    seen.add(key)
                    if not first:
                        text = " / ".join(x.strip() for x in str(e.get("summary", "")).splitlines() if x.strip())
                        print(f"{number} {e.get('kind', ''):<20} {text[:700]}", flush=True)
                if deal.get("stage") != stages.get(number):
                    stages[number] = str(deal.get("stage"))
                    print(f"{number} STAGE {stages[number]}", flush=True)
            first = False
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401:
                h = await as_user(c, MANAGER)
                continue
            print(f"watch error {exc.response.status_code}", flush=True)
        except (httpx.HTTPError, ValueError) as exc:
            print(f"watch error {type(exc).__name__}", flush=True)
        await asyncio.sleep(4)


async def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    async with httpx.AsyncClient(base_url=kxclient.API, timeout=60) as c:
        if action == "setup":
            await setup(c)
        elif action == "status":
            await status(c)
        elif action == "inbox":
            await inbox(c)
        elif action == "approve":
            await approve(c, sys.argv[2] if len(sys.argv) > 2 else SALES)
        elif action == "special" and len(sys.argv) > 2:
            await special(c, sys.argv[2])
        elif action == "watch":
            await watch(c)
        else:
            sys.exit(__doc__)


if __name__ == "__main__":
    asyncio.run(main())
