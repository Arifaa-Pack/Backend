"""One channel per buyer, and only their own words change it (28 Dec, Hamthan, fix.md 46).

"i want in telegram" was saved and said back; the same buyer then wrote "no no contact me email" and an older
chat brought Telegram back, because the AI passes every detail it knows with each save, the channel too. A save
that would change a channel they chose is read once more: does their last message choose it?
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from test_one_deal_per_product import ctx_for

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.llm.service import ModelSet
from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.channel import ChannelChoice
from kx.core.contracts import DealStage, OtherDeal

OTHER = OtherDeal(number="D-2026-00096", stage=DealStage.NEW, products="8325 container x 8 units")


async def _saves(
    said: str, *read: Any, now: str | None = "telegram", channel: str = "telegram", **contact: Any
) -> tuple[str, AgentContext, ScriptedChatModel]:
    """The buyer writes `said` and the AI saves `contact`. `read`: what the small reading answers."""
    deal = make_deal(DealStage.NEW)
    before = deal.contact.model_copy(update={"preferred_channel": now, "has_email": True})
    gw = FakeCrmGateway(deal.model_copy(update={"contact": before, "other_open_deals": (OTHER,)}))
    ctx = ctx_for(gw)
    ctx.channel = channel  # type: ignore[assignment]
    small = ScriptedChatModel(script=list(read))
    ctx.specialist_model = ModelSet(small)
    model = ScriptedChatModel(script=[tool_call("set_contact", {"contact": contact}), "Thank you."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(said)]}, context=ctx
    )
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    return told, ctx, small


async def test_the_buyers_new_choice_counts_for_all_their_enquiries() -> None:
    said = "no no contact me email"
    told, ctx, small = await _saves(said, ChannelChoice(chosen=True), preferred_channel="email")
    assert ctx.deal.contact.preferred_channel == "email"
    assert "we write to them by email, for all their enquiries" in told and '"Email it is!"' in told
    ((_, patch),) = ctx.gateway.calls  # type: ignore[attr-defined]
    assert patch.consent_wording == said  # their own words: the proof, and the reason in the history
    (asked,) = small.calls
    assert f"Buyer: {said}" in str(asked) and "by email" in str(asked)


async def test_a_channel_they_did_not_choose_now_is_left_out_and_the_rest_is_saved() -> None:
    told, ctx, _ = await _saves(
        "my name is Rohi", ChannelChoice(chosen=False), now="email", name="Rohi", preferred_channel="telegram"
    )
    assert (ctx.deal.contact.preferred_channel, ctx.deal.contact.name) == ("email", "Rohi")
    assert told.startswith("saved.") and "From now on we write to them" not in told


@pytest.mark.parametrize(("now", "wanted"), [(None, "email"), ("email", "email"), ("email", None)])
async def test_a_first_or_an_unchanged_choice_costs_no_reading(now: str | None, wanted: str | None) -> None:
    given = {"name": "Rohi"} | ({"preferred_channel": wanted} if wanted else {})
    _, ctx, small = await _saves("I am Rohi, by email please", now=now, **given)
    assert ctx.deal.contact.preferred_channel == "email" and small.calls == []


async def test_a_reading_that_fails_never_costs_the_buyer_their_change() -> None:
    _, ctx, _ = await _saves("no no contact me email", preferred_channel="email")  # the small model is down
    assert ctx.deal.contact.preferred_channel == "email"


async def test_telegram_chosen_on_the_website_comes_with_its_link() -> None:
    told, *_ = await _saves("telegram please", now=None, channel="web_chat", preferred_channel="telegram")
    assert '"Telegram it is!"' in told and "offer_telegram_link" in told
    told, *_ = await _saves("telegram please", now=None, preferred_channel="telegram")  # they write there
    assert '"Telegram it is!"' in told and "offer_telegram_link" not in told
