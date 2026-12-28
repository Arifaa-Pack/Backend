"""§8.1 with #302 (final live test, 19 Dec, e03): a buyer who has our quotation and asks us to stop messaging is
asked the one stop question by the conversation agent (`record_stop`), on a locked order too.

Before, the reading had no "stop": "Please stop sending me emails." was read as a refusal of the quotation, so a
locked order answered with the locked-order line, raised a change request "order" for the salesperson, and never
asked the stop question; the buyer kept getting emails.
"""

from __future__ import annotations

import pytest
from test_change_requests import ctx_for

from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.graphs.reading import READ
from kx.agents.llm.service import ModelSet
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import DealStage


@pytest.mark.parametrize("agreement", ["locked", None])
async def test_a_stop_after_the_quote_goes_to_the_conversation_agent(agreement: str | None) -> None:
    deal = make_deal(DealStage.READY_TO_CLOSE, allowed=[("0.2367", "unit")], unit_price="0.2367").model_copy(
        update={"salesperson_name": "Sara", "agreement": agreement}
    )
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="stop")])
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "Please stop sending me emails."}, context=ctx_for(deal, gw)
    )
    assert out["status"] == "conversation"  # the conversation agent asks "Do you want us to stop ...?"
    assert gw.calls == []  # no change request, no agreement, no counter
    assert "locked at the agreed terms" not in (out.get("reply") or "")


async def test_a_stop_is_never_held_for_an_open_request() -> None:
    deal = make_deal(DealStage.NEGOTIATION).model_copy(update={"open_request": "change_request"})
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="stop", about_open_request=True)])
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "stop emailing me"}, context=ctx_for(deal, gw)
    )
    assert out["status"] == "conversation" and gw.calls == []


def test_the_reading_names_a_stop_and_keeps_it_apart_from_a_refusal() -> None:
    assert "- stop: the buyer asks us to stop messaging them" in READ
    assert "never reject" in READ
