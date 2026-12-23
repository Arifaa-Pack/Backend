"""A scripted Telegram buyer for the live stack on the FAKE Bot API (3 Dec): checks the AI's answers end to end
(webhook → CRM → agent with the real model → guards → outbound) without a person on the other side.

The stack must run WITHOUT live-test/compose/telegram.yml (the app then talks to the fake Bot API in the
`fakes` container, which records what the bot "sent"). Each `say` posts one buyer message exactly as Telegram
would (POST /webhooks/telegram with the secret header) and prints the bot's messages as they arrive.

    py live-test/scripts/telegram_sim_buyer.py new                 # a new buyer (a new Telegram chat)
    py live-test/scripts/telegram_sim_buyer.py say "foil details"   # one message, then the bot's replies
    py live-test/scripts/telegram_sim_buyer.py wait [seconds]       # only wait for the bot (a quote being sent)
    py live-test/scripts/telegram_sim_buyer.py transcript           # everything the bot sent this buyer

The chat id is kept in live-test/.local/sim_chat.txt (git-ignored). Approvals: telegram_live_3dec.py approve.
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
STATE = HERE.parent / ".local" / "sim_chat.txt"
API = os.environ.get("LIVE_API", "http://localhost:38000")
FAKES = os.environ.get("LIVE_FAKES", "http://localhost:39000")
SECRET = os.environ.get("LIVE_TELEGRAM_SECRET", "live-telegram-secret")  # live.yml's test-only secret
QUIET_S = 10.0  # the bot is done when nothing new came for this long after its first message


def chat_id() -> int:
    if not STATE.exists():
        sys.exit("no simulated buyer yet: run `new` first")
    return int(STATE.read_text(encoding="utf-8").strip())


def sent_to(chat: int) -> list[dict[str, Any]]:
    calls = httpx.get(f"{FAKES}/_telegram", timeout=10).json()["calls"]
    return [c for c in calls if c.get("chat_id") == str(chat) and c["method"] in ("sendMessage", "sendDocument")]


def show(call: dict[str, Any]) -> str:
    if call["method"] == "sendDocument":
        doc = call.get("document") or {}
        return f"[document {doc.get('filename')}] {call.get('caption') or ''}".strip()
    return str(call.get("text") or "")


def wait_for_bot(chat: int, before: int, timeout: float) -> list[dict[str, Any]]:
    """The bot's new messages: wait for the first, then until QUIET_S passes with nothing new."""
    start = last = time.monotonic()
    seen = before
    while True:
        calls = sent_to(chat)
        if len(calls) > seen:
            for c in calls[seen:]:
                print(f"BOT  > {show(c)}\n", flush=True)
            seen, last = len(calls), time.monotonic()
        now = time.monotonic()
        if seen > before and now - last >= QUIET_S:
            return calls[before:]
        if now - start >= timeout:
            if seen == before:
                print(f"(no reply from the bot within {timeout:.0f} s)", flush=True)
            return calls[before:]
        time.sleep(1.5)


def say(text: str) -> None:
    chat = chat_id()
    before = len(sent_to(chat))
    update_id = int(time.time() * 1000) % 2_000_000_000
    update = {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": int(time.time()),
            "chat": {"id": chat, "type": "private", "first_name": "Sim"},
            "from": {"id": chat, "is_bot": False, "first_name": "Sim", "language_code": "en"},
            "text": text,
        },
    }
    r = httpx.post(
        f"{API}/webhooks/telegram",
        json=update,
        headers={"X-Telegram-Bot-Api-Secret-Token": SECRET},
        timeout=30,
    )
    print(f"BUYER> {text}   (webhook {r.status_code})\n", flush=True)
    r.raise_for_status()
    wait_for_bot(chat, before, timeout=180)


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "new":
        STATE.parent.mkdir(parents=True, exist_ok=True)
        chat = random.randint(710_000_000, 719_999_999)  # noqa: S311 - a test id, not a secret
        STATE.write_text(str(chat), encoding="utf-8")
        print(f"new simulated buyer: Telegram chat {chat}")
    elif action == "say" and len(sys.argv) > 2:
        say(" ".join(sys.argv[2:]))
    elif action == "wait":
        chat = chat_id()
        wait_for_bot(chat, len(sent_to(chat)), timeout=float(sys.argv[2]) if len(sys.argv) > 2 else 120)
    elif action == "transcript":
        for c in sent_to(chat_id()):
            print(f"BOT  > {show(c)}\n")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
