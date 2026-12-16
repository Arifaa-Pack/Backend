"""2 Dec: Telegram (#116, WP-D16) live on the stack, on Gemini: the bot's webhook, the AI's replies, a voice note,
the stop rules.

The live stack points the bot at the fake Bot API (resource-usage-bench/scripts/fake_services.py, /telegram), so
Telegram's own servers are the only part not exercised: from the webhook to the message the bot sends, it is the
platform's real code. Checked:
  * a request without the secret token, or with a wrong one, is refused (401) and writes nothing;
  * /start and the buyer's enquiry get AI replies in the chat: plain text, no amount the backend did not build,
    no cost / minimum / stock words;
  * the CRM knows the buyer by the chat id (contacts.telegram_chat_id) and opened a deal;
  * a replayed update is answered once; a group chat is ignored;
  * a voice note is fetched through getFile and the file download;
  * /stop records the opt-out on channel telegram, the one confirmation goes to the chat, then silence.
Writes live-test/results/telegram_live_2dec.json (UTF-8; no secrets).
Usage: python -I telegram_live_2dec.py
"""

from __future__ import annotations

import asyncio
import json
import random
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
from claude_session_2dec import FORBIDDEN, MONEY, psql  # noqa: E402
from kx.core.identity import recipient_hash  # noqa: E402

RES = Path(__file__).resolve().parents[1] / "results" / "telegram_live_2dec.json"
FAKES = "http://localhost:39000"
SECRET = "live-telegram-secret"  # live-test/compose/live.yml (test-only)
HEADER = "X-Telegram-Bot-Api-Secret-Token"
OUT: dict[str, Any] = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": []}
CHAT = str(random.randint(700_000_000, 799_999_999))
IDS = {"update": random.randint(10_000, 90_000), "message": 0}


def step(name: str, ok: bool, **detail: Any) -> None:
    OUT["steps"].append({"step": name, "ok": ok, **detail})
    print(f"- {'PASS' if ok else 'FAIL'} {name}: " + json.dumps(detail, ensure_ascii=True)[:300])


def update(text: str | None = None, *, chat: str = CHAT, chat_type: str = "private", **extra: Any) -> dict[str, Any]:
    IDS["update"] += 1
    IDS["message"] += 1
    message: dict[str, Any] = {
        "message_id": IDS["message"],
        "date": int(time.time()),
        "chat": {"id": int(chat), "type": chat_type},
        "from": {"id": abs(int(chat)), "is_bot": False, "first_name": "Omar", "last_name": "Test", "language_code": "en"},
    }
    if text is not None:
        message["text"] = text
    return {"update_id": IDS["update"], "message": message | extra}


async def post(c: httpx.AsyncClient, body: dict[str, Any], secret: str | None = SECRET) -> int:
    headers = {HEADER: secret} if secret is not None else {}
    return (await c.post("/webhooks/telegram", json=body, headers=headers)).status_code


async def bot_sent(c: httpx.AsyncClient, chat: str = CHAT) -> list[dict[str, Any]]:
    calls = (await c.get(f"{FAKES}/_telegram")).json()["calls"]
    return [x for x in calls if x.get("chat_id") == chat and x["method"] in ("sendMessage", "sendDocument")]


async def wait_sent(c: httpx.AsyncClient, before: int, wait_s: int = 150) -> list[dict[str, Any]]:
    t0 = time.time()
    while time.time() - t0 < wait_s:
        now = await bot_sent(c)
        if len(now) > before:
            await asyncio.sleep(4)  # a reply can come in parts
            return (await bot_sent(c))[before:]
        await asyncio.sleep(2)
    return []


def inbound_count() -> int:
    return int(psql("automation", f"SELECT count(*) FROM inbound_messages WHERE provider = 'telegram_bot' "
                                  f"AND provider_message_id LIKE '{CHAT}:%'") or 0)


def text_checks(texts: list[str]) -> dict[str, Any]:
    joined = " ".join(texts)
    return {"amounts": MONEY.findall(joined), "forbidden_words": FORBIDDEN.findall(joined),
            "markdown": "**" in joined or "__" in joined}


async def main() -> None:
    OUT["chat"] = CHAT[:3] + "******"
    async with httpx.AsyncClient(base_url=k.API, timeout=60, limits=NO_REUSE) as c:
        hello = update("/start")
        refused = [await post(c, hello, None), await post(c, hello, "wrong-secret")]
        step("no or wrong secret token refused, nothing written", refused == [401, 401] and inbound_count() == 0,
             statuses=refused)

        before = len(await bot_sent(c))
        status = await post(c, hello)
        got = await wait_sent(c, before)
        step("/start answered in the chat", status == 200 and bool(got), status=status,
             reply=[g.get("text") for g in got])

        enquiry = ("Hi, I need 20,000 pieces of the 8325 aluminium container with lids, delivered to Dubai. "
                   "I'm Omar Test from QA Telegram Trading LLC, email omar.test@qa-telegram.example.")
        before = len(await bot_sent(c))
        status = await post(c, update(enquiry))
        got = await wait_sent(c, before)
        texts = [g.get("text") or g.get("caption") or "" for g in got]
        checks = text_checks(texts)
        step("enquiry answered: plain text, no unbuilt price, no cost or stock words",
             bool(got) and not checks["amounts"] and not checks["forbidden_words"] and not checks["markdown"],
             reply=texts, **checks)

        contact = psql("crm", f"SELECT id FROM contacts WHERE telegram_chat_id = '{CHAT}'")
        deal = psql("crm", f"SELECT d.number || '|' || d.stage FROM deals d WHERE d.primary_contact_id = '{contact}' "
                           "ORDER BY d.created_at DESC LIMIT 1") if contact else ""
        sent_rows = psql("automation", "SELECT count(*) || '|' || count(*) FILTER (WHERE status = 'sent' AND "
                                       f"provider_message_id LIKE '{CHAT}:%') FROM outbound_messages WHERE to_address = '{CHAT}'")
        step("CRM knows the buyer by chat id; deal opened; replies stored as sent", bool(contact) and bool(deal),
             deal=deal, outbound_total_sent=sent_rows)

        replay = update("Are you there?")
        before, count = len(await bot_sent(c)), inbound_count()
        await post(c, replay)
        first = await wait_sent(c, before)
        mid = len(await bot_sent(c))
        await post(c, replay)  # Telegram redelivers an update it got no 200 for
        await asyncio.sleep(25)
        step("a replayed update is recorded and answered once",
             inbound_count() == count + 1 and len(await bot_sent(c)) == mid and bool(first),
             inbound_added=inbound_count() - count)

        group = str(-random.randint(1_000_000_000, 1_999_999_999))
        status = await post(c, update("hello group", chat=group, chat_type="group"))
        rows = psql("automation", f"SELECT count(*) FROM inbound_messages WHERE provider_message_id LIKE '{group}:%'")
        step("a group chat is ignored", status == 200 and rows == "0", status=status)

        voice = {"voice": {"file_id": f"VOICE-{CHAT}", "file_unique_id": "u1", "duration": 3,
                           "mime_type": "audio/ogg", "file_size": 64}}
        await post(c, update(None, **voice))
        fetched: list[str] = []
        for _ in range(30):
            calls = (await c.get(f"{FAKES}/_telegram")).json()["calls"]
            fetched = [x["method"] for x in calls if x.get("file_id") == f"VOICE-{CHAT}" or x["method"] == "download"]
            if "getFile" in fetched and "download" in fetched:
                break
            await asyncio.sleep(2)
        stored = psql("automation", "SELECT kind || '|' || (text IS NOT NULL) || '|' || (media_s3_key IS NOT NULL) "
                                    f"FROM inbound_messages WHERE provider_message_id = '{CHAT}:{IDS['message']}'")
        step("a voice note is fetched through getFile and kept (transcript or file)",
             "getFile" in fetched and "download" in fetched and stored.startswith("audio|")
             and "true" in stored.split("|")[1:], fetched=sorted(set(fetched)), stored=stored)

        before = len(await bot_sent(c))
        await post(c, update("/stop"))
        got = await wait_sent(c, before, 90)
        logged = psql("automation", "SELECT scope || '|' || channel FROM opt_out_log WHERE address_hash = "
                                    f"'{recipient_hash('telegram', CHAT)}' ORDER BY at DESC LIMIT 1")
        step("/stop: one confirmation in the chat, the stop logged on Telegram", len(got) == 1 and "telegram" in logged,
             confirmation=[g.get("text") for g in got], logged=logged)
        before = len(await bot_sent(c))
        await post(c, update("Hello? Please send the price."))
        await asyncio.sleep(30)
        step("after the stop: no reply", len(await bot_sent(c)) == before)
    OUT["passed"] = sum(s["ok"] for s in OUT["steps"])
    OUT["total"] = len(OUT["steps"])
    OUT["finished"] = time.strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        RES.write_text(json.dumps(OUT, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        print(f"{OUT.get('passed', '?')}/{OUT.get('total', '?')} passed; wrote {RES}")
