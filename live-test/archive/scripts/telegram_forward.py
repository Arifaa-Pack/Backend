"""Real-Telegram live test (3 Dec): hand the bot's new messages to the local stack.

Telegram delivers a bot's messages only to a public HTTPS webhook, and this PC has no public address. This
script stands in for that one hop and nothing else: it asks Telegram for the bot's new messages (getUpdates,
long polling) and posts each update, unchanged, to the stack's own webhook (POST /webhooks/telegram) with the
stack's secret header, exactly as Telegram would. Everything after that is the platform: the stop rules, the
CRM, the real AI, and the replies, which the stack sends to Telegram itself (sendMessage / sendDocument).

    py live-test\\scripts\\telegram_forward.py                 (the stack on http://localhost:38000)
    py live-test\\scripts\\telegram_forward.py --api http://localhost:38000

Ctrl+C stops it. Needs `httpx` (runbook step 0) and the bot with no webhook set (Telegram refuses getUpdates
otherwise; `docker exec kxuser-api-1 kx telegram info` shows it). Reads KX_AUTO_TELEGRAM__BOT_TOKEN and
KX_AUTO_TELEGRAM__WEBHOOK_SECRET from .env in the current folder; prints neither, nor any message text.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

TELEGRAM = "https://api.telegram.org"


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", default="http://localhost:38000", help="the stack's API address")
    parser.add_argument("--env", default=".env", help="the settings file with the bot token")
    args = parser.parse_args()
    env = read_env(Path(args.env))
    token = env.get("KX_AUTO_TELEGRAM__BOT_TOKEN", "")
    secret = env.get("KX_AUTO_TELEGRAM__WEBHOOK_SECRET", "")
    if not token or not secret:
        print("KX_AUTO_TELEGRAM__BOT_TOKEN and KX_AUTO_TELEGRAM__WEBHOOK_SECRET must be set in .env")
        return 2
    hook = f"{args.api.rstrip('/')}/webhooks/telegram"
    with httpx.Client(timeout=70) as http:
        me = http.get(f"{TELEGRAM}/bot{token}/getMe").json()
        if not me.get("ok"):
            print(f"Telegram refused the token: {me.get('description')}")
            return 2
        info = http.get(f"{TELEGRAM}/bot{token}/getWebhookInfo").json().get("result", {})
        if info.get("url"):
            print("The bot has a webhook set; getUpdates cannot work. Remove it first (deleteWebhook).")
            return 2
        print(f"Forwarding messages for @{me['result'].get('username')} to {hook}. Ctrl+C stops.")
        offset = 0
        while True:
            try:
                got = http.get(
                    f"{TELEGRAM}/bot{token}/getUpdates",
                    params={"timeout": 50, "offset": offset, "allowed_updates": '["message"]'},
                ).json()
            except httpx.HTTPError as exc:
                print(f"Telegram not reachable ({type(exc).__name__}); retrying in 5 s")
                time.sleep(5)
                continue
            for update in got.get("result", []):
                try:
                    r = http.post(hook, json=update, headers={"X-Telegram-Bot-Api-Secret-Token": secret})
                except httpx.HTTPError as exc:
                    print(f"the stack is not reachable ({type(exc).__name__}); retrying in 5 s")
                    time.sleep(5)
                    break
                kind = "text" if "text" in update.get("message", {}) else "file / other"
                print(f"{time.strftime('%H:%M:%S')} update {update['update_id']} ({kind}) -> {r.status_code}")
                if r.status_code >= 500:  # the stack failed: keep the update and try it again
                    time.sleep(5)
                    break
                offset = update["update_id"] + 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("stopped")
        sys.exit(0)
