"""#116 (live test 2 Dec): the agents answer on the thread a message came on. ThreadAddressBook (the app's
ReplyAddressBook over automation.threads) resolved only WhatsApp and email threads, so every message to the
Telegram bot was skipped with no reply. A Telegram chat, recorded the way the bot's webhook records it, resolves
to its chat id on channel telegram, by thread and by deal."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update

from arifaa_pack.adapters import ThreadAddressBook
from kx.automation._shared.settings import TelegramSettings
from kx.automation.inbound.service import record_telegram
from kx.automation.models import Thread
from kx.automation.telegram.channel import parse_update
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AUTO = LogicalDb.AUTOMATION
BOT = TelegramSettings(
    bot_token=SecretStr("7000001:test-token"), webhook_secret=SecretStr("secret"), bot_username="arifa_bot"
)


async def test_a_telegram_chat_resolves_to_its_reply_address(databases: Any) -> None:
    chat = str(random.randint(700_000_000, 799_999_999))
    message = parse_update(
        {
            "update_id": random.randint(1, 10**9),
            "message": {
                "message_id": 1,
                "date": int(datetime.now(UTC).timestamp()),
                "chat": {"id": int(chat), "type": "private"},
                "from": {"id": int(chat), "is_bot": False, "first_name": "Omar"},
                "text": "Hello",
            },
        }
    )
    assert message is not None
    deal = uuid.uuid4()
    async with databases.transaction(AUTO) as s:
        await record_telegram(s, message, BOT)
        thread_id = (await s.execute(select(Thread.id).where(Thread.external_key == chat))).scalar_one()
        await s.execute(update(Thread).where(Thread.id == thread_id).values(deal_ref=deal))
    book = ThreadAddressBook(databases)
    for found in (await book.for_thread(thread_id), await book.for_deal(deal)):
        assert found is not None and (found.channel, found.address) == ("telegram", chat)
