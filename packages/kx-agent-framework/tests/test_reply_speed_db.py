"""27 Dec ("more than 10 seconds is too slow"): a website visitor reads the reply before the AI writes its own
notes about the chat; on the written channels the reply already left before them."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest

from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import DealStage

pytestmark = pytest.mark.db


@pytest.mark.parametrize("channel", ["web_chat", "telegram"])
async def test_the_reply_never_waits_for_the_summaries(databases: Any, channel: str) -> None:
    deal = make_deal(DealStage.NEW, missing=["quantity"])
    model = ScriptedChatModel(script=["Hello! I'm Zara, the AI assistant. How many units do you need?"])
    svc = AgentService(databases=databases, gateway=FakeCrmGateway(deal), models=ModelRouter.static(model))
    may_finish, order = asyncio.Event(), []

    async def slow_summary(*_: Any, **__: Any) -> bool:
        await may_finish.wait()
        order.append("summary")
        return False

    async def deliver(body: str, language: str) -> None:
        order.append("reply")
        may_finish.set()

    svc.turns.summarise = slow_summary  # type: ignore[method-assign]
    turn = InboundTurn(
        channel=channel,
        text="Hi, I need foil containers",
        deal_id=deal.deal_id,
        thread_key=f"{channel}:{uuid.uuid7()}",
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
    )
    async with asyncio.timeout(20):
        out = await svc.handle_turn(turn, None if channel == "web_chat" else deliver)
        assert out.reply
        if channel == "web_chat":  # the turn is back, the visitor reads the reply, nothing is written yet
            order.append("reply")
            may_finish.set()
            await svc.settled()
    assert order == ["reply", "summary"]
