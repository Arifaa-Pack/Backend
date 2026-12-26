"""#368 (26 Dec, Hamthan): the buyer changes the quantity or the delivery date of a quotation they have.

"No new revision on every mention: one new revision after the customer confirms it in the chat; the AI asks
only when necessary and never repeats the question." The CRM decides (its own tests: test_buyer_changes_db);
here: what the AI reads, asks once and answers.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.router.service import quote_issued
from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import (
    AiRole,
    CounterVerdict,
    CounterVerdictKind,
    DealContext,
    DealStage,
    OrderChange,
    OrderChangeResult,
    RequirementView,
)

REG = AgentRegistry()
CHANGE = "120 units (60,000 pcs) instead of 100 units (50,000 pcs)"
QUESTION = "Shall I note anything else for you?"


def quoted(**update: Any) -> DealContext:
    """100 units of 500 pcs at AED 125.00, sent; Sara is the salesperson."""
    deal = make_deal(
        DealStage.NEGOTIATION, allowed=[("125.00", "unit price")], unit_price="125.00", pieces_per_unit=500
    )
    line = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku="ALC-750-L",
        product_text="750 ml container",
        spec={},
        quantity=D(50_000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city=None,
        needed_by=None,
        units=D(100),
        pieces_per_unit=500,
    )
    return deal.model_copy(update={"salesperson_name": "Sara", "requirements": (line,), **update})


def ctx_for(gw: FakeCrmGateway, role: AiRole = AiRole.DEAL_CLOSER) -> AgentContext:
    return AgentContext(
        deal=gw.deal,
        spec=REG.get(role),
        channel="whatsapp",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )


async def say(gw: FakeCrmGateway, text: str, *script: Any) -> tuple[str, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(gw))
    return out["reply"], model


async def test_a_new_quantity_is_read_back_once_with_one_question() -> None:
    gw = FakeCrmGateway(quoted())
    gw.change_results = [OrderChangeResult(kind="ask", text=CHANGE)]
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(120), quantity_in="unit")
    reply, model = await say(gw, "what about 120 units?", ask, f"That would be {CHANGE}. Shall I revise it?")
    assert gw.changes == [OrderChange(quantity=D(120))]
    assert reply.endswith("Shall I revise it?")
    told = str(model.calls[1][0].content)
    assert CHANGE in told and "ONE short yes / no question" in told and "State no price" in told
    assert "raise_change_request" not in [c[0] for c in gw.calls]  # no card for the salesperson yet


async def test_pieces_become_the_quotations_units() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(60_200), quantity_in="piece")
    await say(gw, "what about 60,200 pieces?", ask, "Shall I revise it?")
    assert gw.changes == [OrderChange(quantity=D(121))]  # whole units, rounded up


async def test_their_yes_drafts_the_one_revision() -> None:
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    reply, model = await say(gw, "yes please", BuyerAsk(intent="change", change_answer="yes"), QUESTION)
    assert gw.changes == [OrderChange(confirmed=True)]
    assert "CHANGE WAITING FOR THE BUYER'S YES" in str(model.calls[0][0].content)
    assert reply == (
        "Thank you — I'm having your quotation revised with this change; Sara from our sales team will send "
        "it to you shortly. " + QUESTION
    )


async def test_no_keeps_the_quotation() -> None:
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    ask = BuyerAsk(intent="other", change_answer="no")
    await say(gw, "no, leave it as it is", ask, "Your quotation stays as it is. Shall we go ahead?")
    assert [c[0] for c in gw.calls] == ["drop_change"] and gw.changes == []


async def test_a_clear_order_needs_no_second_question() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="change", change_type="delivery", needed_by=date(2027, 1, 20), change_is_firm=True)
    reply, _ = await say(gw, "please change the delivery to 20 January", ask, QUESTION)
    assert gw.changes == [OrderChange(needed_by=date(2027, 1, 20), confirmed=True)]
    assert reply.startswith("Thank you — I'm having your quotation revised with this change")


async def test_agreeing_to_fewer_units_is_a_change_not_an_agreement() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="accept", ask_quantity=D(80), quantity_in="unit")
    await say(gw, "ok deal, but 80 units", ask, QUESTION)
    assert gw.changes == [OrderChange(quantity=D(80), confirmed=True)]
    assert "evaluate_counter" not in [c[0] for c in gw.calls]


async def test_a_price_with_a_date_is_one_question() -> None:
    verdict = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("121.67"),
        pieces_per_unit=500,
        currency="AED",
        concessions_left=2,
        traded_for="goodwill",
    )
    gw = FakeCrmGateway(quoted(), [verdict])
    gw.change_results = [OrderChangeResult(kind="ask", text="delivery by 20 January 2027")]
    ask = BuyerAsk(intent="counter", ask_unit_price=D(115), price_per="unit", needed_by=date(2027, 1, 20))
    reply, model = await say(
        gw,
        "AED 115 and delivery by 20 January",
        ask,
        "We can do AED 121.67 per unit of 500 pcs with delivery by 20 January 2027. Shall I revise it?",
    )
    assert gw.changes == [OrderChange(needed_by=date(2027, 1, 20))]  # not settled: the price is open
    assert "121.67" in reply and "delivery by 20 January 2027" in str(model.calls[1][0].content)


@pytest.mark.parametrize("intent", ["counter", "accept"])
async def test_no_price_talk_while_the_revision_waits(intent: Any) -> None:
    gw = FakeCrmGateway(quoted(latest_quote=None, allowed_prices=(), revision_waiting="120 units of lids"))
    ask = BuyerAsk(intent=intent, ask_unit_price=D(110), price_per="unit")
    reply, _ = await say(gw, "ok, but 110 per unit", ask, QUESTION)
    assert gw.calls == []  # nothing to negotiate on: before, the CRM refused it as an error
    assert reply == (
        "Your revised quotation is with Sara from our sales team for approval; you'll get it shortly, with "
        "its price. " + QUESTION
    )


async def test_a_place_with_the_new_quantity_reaches_the_salesperson() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(
        intent="change",
        change_type="delivery",
        change_field="delivery_place",
        requested="Sharjah",
        ask_quantity=D(120),
        quantity_in="unit",
        change_is_firm=True,
        change_else="deliver to Sharjah",
    )
    await say(gw, "make it 120 units and deliver to Sharjah", ask, QUESTION)
    assert [c[0] for c in gw.calls] == ["change_order", "raise_change_request"]
    assert gw.calls[1][1][0] == "delivery" and gw.calls[1][1][2][0].requested == "deliver to Sharjah"


@pytest.mark.parametrize(
    ("result", "said"),
    [
        (OrderChangeResult(kind="bad_date", text="5 January 2024", reason="past_date"), "already passed"),
        (OrderChangeResult(kind="same", text="100 units (50,000 pcs)"), "already says this"),
    ],
)
async def test_what_the_crm_refuses_is_explained(result: OrderChangeResult, said: str) -> None:
    gw = FakeCrmGateway(quoted())
    gw.change_results = [result]
    ask = BuyerAsk(intent="change", change_type="delivery", needed_by=date(2024, 1, 5))
    _, model = await say(gw, "by 5 January please", ask, "By which date do you need it?")
    assert said in str(model.calls[1][0].content) and result.text in str(model.calls[1][0].content)


def test_a_waiting_revision_still_goes_to_the_deal_graph() -> None:
    waiting = quoted(
        stage=DealStage.QUOTATION, latest_quote=None, allowed_prices=(), revision_waiting="120 units"
    )
    assert quote_issued(waiting)
    assert not quote_issued(waiting.model_copy(update={"revision_waiting": None}))  # the first draft waits


# ---------------------------------------------------------------- the tool of a conversation role
async def _tools(gw: FakeCrmGateway, words: str, *calls: tuple[str, dict[str, Any]]) -> list[str]:
    model = ScriptedChatModel(script=[*(tool_call(n, a) for n, a in calls), "Noted, thank you."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(words)]}, context=ctx_for(gw, AiRole.COMMUNICATION)
    )
    return [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]


async def test_the_save_tool_asks_before_it_changes_a_sent_quotation() -> None:
    gw = FakeCrmGateway(quoted())
    save = ("update_requirement", {"requirement": {"units": 120}})
    first, second = await _tools(gw, "I need 120 units", save, save)
    assert gw.changes == [OrderChange(quantity=D(120))]  # saved twice in one turn: not the buyer's yes
    assert first == second and first.startswith("not changed yet") and "yes / no question" in first
    assert "update_requirement" not in [c[0] for c in gw.calls]


async def test_the_save_tool_counts_pieces_in_units_and_keeps_the_rest() -> None:
    gw = FakeCrmGateway(quoted())
    patch = {"quantity": 60_000, "unit": "pcs", "delivery_city": "Sharjah", "needed_by": "2027-01-20"}
    await _tools(gw, "60,000 pcs to Sharjah by 20 January", ("update_requirement", {"requirement": patch}))
    assert gw.changes == [OrderChange(quantity=D(120), needed_by=date(2027, 1, 20))]
    ((name, saved),) = [c for c in gw.calls if c[0] == "update_requirement"]
    assert saved.model_dump(exclude_none=True) == {"delivery_city": "Sharjah"} and name


async def test_another_product_is_still_its_own_order() -> None:
    gw = FakeCrmGateway(quoted())
    patch = {"product_sku": "8325", "units": 5}
    await _tools(gw, "and 5 units of 8325", ("update_requirement", {"requirement": patch}))
    assert gw.changes == [] and gw.calls[0][0] == "update_requirement"  # the CRM says: its own deal


async def test_a_quantity_change_request_is_sent_to_the_save_tool() -> None:
    gw = FakeCrmGateway(quoted())
    args = {
        "type": "quantity",
        "buyer_words": "120 units please",
        "field": "quantity",
        "requested": "120 units",
    }
    (told,) = await _tools(gw, "120 units please", ("raise_change_request", args))
    assert told.startswith("not raised") and "update_requirement" in told and gw.calls == []


async def test_a_confirmed_order_is_the_salespersons() -> None:
    gw = FakeCrmGateway(quoted(agreement="locked"))
    (told,) = await _tools(gw, "make it 120 units", ("update_requirement", {"requirement": {"units": 120}}))
    assert told.startswith("not saved") and "raise_change_request" in told and gw.calls == []


async def test_before_a_quotation_is_sent_it_is_saved_as_usual() -> None:
    gw = FakeCrmGateway(quoted(stage=DealStage.QUOTATION, latest_quote=None, allowed_prices=()))
    await _tools(gw, "120 units", ("update_requirement", {"requirement": {"units": 120}}))
    assert gw.changes == [] and gw.calls[0][0] == "update_requirement"
