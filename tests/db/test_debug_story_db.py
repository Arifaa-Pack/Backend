"""WP-G5 (8 Dec): `kx debug deal` reads one deal from the CRM, automation and agents databases (one after
another, never SQL across them), merges the rows by time and says what the deal waits for. Here a Telegram
buyer wrote and no AI run answered: the story shows the message and the verdict names the missing run."""

from __future__ import annotations

import random
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update

from arifaa_pack.debugstory import deal_story, recent_deals, render
from kx.automation._shared.settings import TelegramSettings
from kx.automation.inbound.service import record_telegram
from kx.automation.models import Thread
from kx.automation.telegram.channel import parse_update
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals.service import resolve_deal

pytestmark = pytest.mark.db
BOT = TelegramSettings(
    bot_token=SecretStr("7000001:test-token"), webhook_secret=SecretStr("secret"), bot_username="arifa_bot"
)


async def test_the_story_of_a_deal_whose_buyer_got_no_answer(databases: Any) -> None:
    chat = str(random.randint(700_000_000, 799_999_999))
    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await resolve_deal(s, "telegram", chat, None, Actor.system("test"))
        deal_id, number = deal.id, deal.number
    message = parse_update(
        {
            "update_id": random.randint(1, 10**9),
            "message": {
                "message_id": 1,
                # Telegram dates are whole seconds: the next one, so the message never sorts before the
                # deal created a moment earlier in the same second (it did, now and then)
                "date": int(datetime.now(UTC).timestamp()) + 1,
                "chat": {"id": int(chat), "type": "private"},
                "from": {"id": int(chat), "is_bot": False, "first_name": "Omar"},
                "text": "Can you do 10,000 boxes? call +971501234567",
            },
        }
    )
    assert message is not None
    async with databases.transaction(LogicalDb.AUTOMATION) as s:
        await record_telegram(s, message, BOT)
        thread = (await s.execute(select(Thread.id).where(Thread.external_key == chat))).scalar_one()
        await s.execute(update(Thread).where(Thread.id == thread).values(deal_ref=deal_id))

    story = await deal_story(databases, number)  # by its number, as the CRM shows it
    assert story is not None and story.deal["id"] == deal_id
    whats = [st.what for st in story.steps]
    assert whats[0] == "deal created" and "buyer message in (telegram, text)" in whats
    assert all(st.detail == "" for st in story.steps if st.what.startswith("buyer message"))  # no --texts
    out = render(story, "Asia/Dubai")
    assert "has no AI run yet" in out and "10,000" not in out

    with_texts = render(await deal_story(databases, str(deal_id), texts=True), "Asia/Dubai")  # type: ignore[arg-type]
    assert "10,000 boxes" in with_texts and "+971501234567" not in with_texts  # masked
    assert deal_id in [r["id"] for r in await recent_deals(databases, 50)]
    assert await deal_story(databases, "no-such-deal") is None
