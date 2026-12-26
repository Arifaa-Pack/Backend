"""#243 / #151 (17 Dec live test, SRS §23 scenario 2): the CRM recorded a counter-offer, the website turn then
passed its time limit, and the visitor read only "Let me check that for you." plus a question; the buyer's
next "we accept your last offer" bought a price they had never seen. The fallback now says the offer.
#362 (26 Dec): the quotation is per unit of 500 pcs and the CRM's offer is per unit; the buyer still names a
piece price, which the graph turns into a unit price."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatResult

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage

pytestmark = pytest.mark.db


class SlowReplies(ScriptedChatModel):
    """Reads the buyer at once (structured output) but writes every reply too slowly for the website."""

    delay: float = 3.0

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        await asyncio.sleep(self.delay)
        return self._generate(messages, stop, None, **kwargs)


async def test_the_offer_made_before_the_time_limit_is_said_in_fixed_words(databases: Any) -> None:
    deal = make_deal(
        DealStage.NEGOTIATION, allowed=[("56.35", "unit")], unit_price="56.35", pieces_per_unit=500
    )
    verdict = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=Decimal("52.65"),
        pieces_per_unit=500,
        currency="AED",
        concessions_left=1,
    )
    gw = FakeCrmGateway(deal, [verdict])
    ask = BuyerAsk(intent="counter", ask_unit_price=Decimal("0.102"), price_per="piece")
    model = SlowReplies(script=[ask, "never read: too late"] * 3)
    svc = AgentService(
        databases=databases,
        gateway=gw,
        models=ModelRouter.static(model),
        deal_summaries=False,
        web_turn_seconds=1.0,
    )
    out = await svc.handle_turn(
        InboundTurn(
            channel="web_chat",
            text="If we increase to 70,000 pieces, can you do AED 0.102 a piece?",
            deal_id=deal.deal_id,
            thread_key=f"web_chat:{uuid.uuid7()}",
            trigger_event="website.message",
            trigger_event_id=uuid.uuid7(),
        )
    )
    assert out.reply is not None
    assert "Our offer is AED 52.65 per unit of 500 pcs." in out.reply, out.reply
    assert "Let me check that for you" not in out.reply and out.reply.rstrip().endswith("?")
    assert gw.asks[0][0] == Decimal("51.00")  # 0.102 a piece x 500: the CRM hears a unit price
