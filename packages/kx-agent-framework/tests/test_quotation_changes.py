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
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.graphs.deal import BuyerAsk, LineAsk, build_deal_graph
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, ModelTier
from kx.agents.router.service import quote_issued, route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.service import RECURSION_LIMIT, GraphRunner
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.order_change import change_quotation
from kx.core.contracts import (
    AiRole,
    CounterVerdict,
    CounterVerdictKind,
    DealContext,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    QuoteLineView,
    RequirementPatch,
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


def quoted_two(*, lid_pack: int = 400, **update: Any) -> DealContext:
    """12 units of a container (1,000 pcs a unit) and 12 units of its lid, sent."""
    deal = quoted()
    assert deal.latest_quote is not None
    lines, reqs = [], []
    for name, pack in (("8325 container", 1000), ("8325 lid", lid_pack)):
        lines.append(
            QuoteLineView(
                description=name,
                quantity=D(12),
                unit="units",
                unit_price=D("84.60"),
                line_total=D("1015.20"),
                pieces_per_unit=pack,
            )
        )
        reqs.append(
            deal.requirements[0].model_copy(
                update={
                    "requirement_id": uuid.uuid7(),
                    "product_sku": name,
                    "product_text": name,
                    "quantity": D(12) * pack,
                    "units": D(12),
                    "pieces_per_unit": pack,
                }
            )
        )
    quote = deal.latest_quote.model_copy(update={"lines": tuple(lines), "total": D("2131.92")})
    return deal.model_copy(update={"latest_quote": quote, "requirements": tuple(reqs), **update})


def lines_of(**quantities: int) -> tuple[LineQuantity, ...]:
    numbers = {"container": 1, "lid": 2}
    return tuple(LineQuantity(line_no=numbers[n], quantity=D(q)) for n, q in quantities.items())


def ctx_for(gw: FakeCrmGateway, role: AiRole = AiRole.DEAL_CLOSER) -> AgentContext:
    return AgentContext(
        deal=gw.deal,
        spec=REG.get(role),
        channel="whatsapp",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )


async def say(
    gw: FakeCrmGateway, text: str, *script: Any, history: list[BaseMessage] | None = None
) -> tuple[str, ScriptedChatModel]:
    model = ScriptedChatModel(script=list(script))
    state = {"text": text, "history": history or []}
    out = await build_deal_graph(ModelSet(model)).ainvoke(state, context=ctx_for(gw))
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


# ---------------------------------------------------------------- a quotation of several lines (27 Dec)
async def test_every_line_the_buyer_names_is_one_change() -> None:
    gw = FakeCrmGateway(quoted_two())
    both = [
        LineAsk(line=1, quantity=D(15), quantity_in="unit"),
        LineAsk(line=2, quantity=D(5_900), quantity_in="piece"),  # 14.75 units of 400: 15 whole ones
    ]
    ask = BuyerAsk(intent="change", change_type="quantity", change_lines=both)
    _, model = await say(gw, "15 units for both?", ask, "Shall I revise it?")
    assert gw.changes == [OrderChange(lines=lines_of(container=15, lid=15))]
    assert "1. 8325 container: 12 units (12,000 pcs)" in str(model.calls[0][0].content)


async def test_no_only_the_lid_drops_the_rest() -> None:
    gw = FakeCrmGateway(quoted_two(pending_change="15 units of both"))
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        change_answer="no",
        change_is_firm=True,
        change_lines=[LineAsk(line=2, quantity=D(15))],
    )
    await say(gw, "no, only the lid", ask, QUESTION)
    assert gw.changes == [OrderChange(lines=lines_of(lid=15), confirmed=True, instead=True)]
    assert "drop_change" not in [c[0] for c in gw.calls]


@pytest.mark.parametrize(
    ("words", "ask"),
    [
        (  # the packs differ and no line is named: 20,000 pieces never become 20,000 units
            "make it 20,000 pieces",
            BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(20_000), quantity_in="piece"),
        ),
        (
            "15 containers and no lids",
            BuyerAsk(
                intent="change",
                change_type="quantity",
                change_lines=[LineAsk(line=1, quantity=D(15)), LineAsk(line=2, quantity=D(0))],
            ),
        ),
    ],
)
async def test_a_quantity_nobody_may_guess_goes_to_the_salesperson(words: str, ask: BuyerAsk) -> None:
    gw = FakeCrmGateway(quoted_two())
    await say(gw, words, ask.model_copy(update={"change_is_firm": True}), QUESTION)
    assert gw.changes == []
    ((name, card),) = gw.calls
    assert name == "raise_change_request" and card[0] == "quantity" and card[1] == words


@pytest.mark.parametrize(
    ("words", "answer", "quantity", "confirmed"),
    [
        ("add 5 more units of the lid", None, 17, False),  # the model worked it out: read back first
        ("yes, and 5 more lids", "yes", 20, False),
        ("make the lid \u0661\u0667 units", None, 17, True),  # 17 in Arabic digits: their own figure
        ("yes, the lid too", "yes", 15, True),  # the figure we read back to them
    ],
)
async def test_a_figure_the_buyer_did_not_write_is_read_back(
    words: str, answer: Any, quantity: int, confirmed: bool
) -> None:
    waiting = "15 units (6,000 pcs) of 8325 lid instead of 12 units (4,800 pcs)" if answer else None
    gw = FakeCrmGateway(quoted_two(pending_change=waiting))
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        change_answer=answer,
        change_is_firm=True,
        change_lines=[LineAsk(line=2, quantity=D(quantity), quantity_in="unit")],
    )
    await say(gw, words, ask, QUESTION, history=[AIMessage("15 units of the lid: shall we revise it?")])
    assert gw.changes == [OrderChange(lines=lines_of(lid=quantity), confirmed=confirmed)]


async def test_pieces_count_when_every_line_has_the_same_pack() -> None:
    gw = FakeCrmGateway(quoted_two(lid_pack=1000))
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(20_000), quantity_in="piece")
    await say(gw, "make it 20,000 pieces", ask, "Shall I revise it?")
    assert gw.changes == [OrderChange(quantity=D(20))]  # which line: the CRM decides


@pytest.mark.parametrize(
    ("words", "ask", "changes"),
    [
        (  # as quoted: an agreement
            "ok for 12 units each, go ahead",
            BuyerAsk(intent="accept", ask_quantity=D(12), quantity_in="unit"),
            [],
        ),
        (
            "ok, but 20 units of the lid",
            BuyerAsk(intent="accept", change_lines=[LineAsk(line=2, quantity=D(20))]),
            [OrderChange(lines=lines_of(lid=20), confirmed=True)],
        ),
    ],
)
async def test_agreeing_to_several_lines(words: str, ask: BuyerAsk, changes: list[OrderChange]) -> None:
    gw = FakeCrmGateway(quoted_two())
    await say(gw, words, ask, QUESTION)
    assert gw.changes == changes
    assert ("read_back_terms" in [c[0] for c in gw.calls]) is (not changes)


async def test_a_quotation_of_one_line_never_needs_its_number() -> None:
    gw = FakeCrmGateway(quoted())
    line = LineAsk(line=1, quantity=D(60_000), quantity_in="piece")
    ask = BuyerAsk(intent="change", change_type="quantity", change_lines=[line])
    await say(gw, "what about 60,000 pieces?", ask, "Shall I revise it?")
    assert gw.changes == [OrderChange(quantity=D(120))]


# ---------------------------------------------------------------- an empty reading (27 Dec, real model)
EMPTY = BuyerAsk(intent="change")


async def test_an_empty_change_is_read_once_more() -> None:
    """The live message "20 units for both" came back once as a change of nothing: a needless card."""
    gw = FakeCrmGateway(quoted_two())
    both = BuyerAsk(
        intent="change",
        change_type="quantity",
        change_lines=[LineAsk(line=1, quantity=D(20)), LineAsk(line=2, quantity=D(20))],
        change_is_firm=True,
    )
    await say(gw, "make it 20 units for both", EMPTY, both, "Which city is it for?")
    assert gw.changes == [OrderChange(lines=lines_of(container=20, lid=20), confirmed=True)]
    assert not [c for c in gw.calls if c[0] == "raise_change_request"]


async def test_an_empty_change_read_twice_goes_to_the_salesperson() -> None:
    gw = FakeCrmGateway(quoted_two())
    words = "please adapt it the way we said"
    reply, _ = await say(gw, words, EMPTY, EMPTY, "Is there anything else you need?")
    (card,) = [c[1] for c in gw.calls if c[0] == "raise_change_request"]
    assert (card[0], card[1]) == ("other", words) and "Sara" in reply and gw.changes == []


# ---------------------------------------------------------------- a question in the same message (27 Dec)
FSC = "Do you have FSC certificates?"
REVISED = (
    "Thank you — I'm having your quotation revised with this change; Sara from our sales team will send it to "
    "you shortly."
)


async def answered(
    gw: FakeCrmGateway, words: str, ask: BuyerAsk, *script: Any
) -> tuple[str, ScriptedChatModel]:
    """The whole path of one message: the reading, the change, then the conversation agent's answer."""
    fast = ScriptedChatModel(script=list(script))
    models = ModelRouter.static(fast)
    models._cache[ModelTier.SMART] = ModelSet(ScriptedChatModel(script=[ask]))
    reply, status = await GraphRunner(models, REG).run(
        route(gw.deal, channel="whatsapp"), ctx_for(gw), words, (), {"recursion_limit": RECURSION_LIMIT}
    )
    assert status == "ok" and reply is not None
    return reply, fast


async def test_a_question_that_comes_with_the_change_is_answered_too() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(120),
        quantity_in="unit",
        change_is_firm=True,
        other_question=FSC,
    )
    answer = "We deliver across the UAE. Which city is it for?"
    reply, model = await answered(gw, f"make it 120 units. {FSC}", ask, answer)
    assert reply == f"{REVISED} {answer}"  # one closing question, the agent's
    assert gw.changes == [OrderChange(quantity=D(120), confirmed=True)]
    told = "\n".join(str(m.content) for m in model.calls[0])
    assert FSC in told and "Do not save, repeat, confirm or question the change" in told


async def test_our_yes_or_no_question_stays_the_last_one() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(
        intent="change", change_type="quantity", ask_quantity=D(120), quantity_in="unit", other_question=FSC
    )
    back = f"That would be {CHANGE}. Shall we revise the quotation with it?"
    reply, model = await answered(
        gw, f"what about 120 units? {FSC}", ask, back, "We deliver across the UAE. Which city is it for?"
    )
    assert reply == f"We deliver across the UAE. {back}"
    assert "a colleague does, in this message" in str(model.calls[0][0].content)


async def test_a_question_nobody_answered_goes_to_the_salesperson() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(120),
        quantity_in="unit",
        change_is_firm=True,
        other_question=FSC,
    )
    words = f"make it 120 units. {FSC}"
    reply, _ = await answered(gw, words, ask, "")
    assert reply == (
        f"{REVISED} I've passed your question to Sara from our sales team, who will answer you within 4 "
        "working hours."
    )
    (card,) = [c[1] for c in gw.calls if c[0] == "raise_change_request"]
    assert (card[0], card[1], card[2][0].requested) == ("question", words, FSC)


# ---------------------------------------------------------------- the tool of a conversation role
async def _tools(
    gw: FakeCrmGateway, words: str, *calls: tuple[str, dict[str, Any]], before: tuple[BaseMessage, ...] = ()
) -> list[str]:
    model = ScriptedChatModel(script=[*(tool_call(n, a) for n, a in calls), "Noted, thank you."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [*before, HumanMessage(words)]}, context=ctx_for(gw, AiRole.COMMUNICATION)
    )
    return [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]


async def test_the_save_tool_asks_before_it_changes_a_sent_quotation() -> None:
    gw = FakeCrmGateway(quoted())
    save = ("update_requirement", {"requirement": {"units": 120}})
    first, second = await _tools(gw, "I need 120 units", save, save)
    # saved twice in one turn: not the buyer's yes
    assert gw.changes == [OrderChange(quantity=D(120), first_mention=True)]
    assert first == second and first.startswith("not changed yet") and "yes / no question" in first
    assert "update_requirement" not in [c[0] for c in gw.calls]


async def test_the_save_tool_counts_pieces_in_units_and_keeps_the_rest() -> None:
    gw = FakeCrmGateway(quoted())
    patch = {"quantity": 60_000, "unit": "pcs", "delivery_city": "Sharjah", "needed_by": "2027-01-20"}
    await _tools(gw, "60,000 pcs to Sharjah by 20 January", ("update_requirement", {"requirement": patch}))
    assert gw.changes == [OrderChange(quantity=D(120), needed_by=date(2027, 1, 20), first_mention=True)]
    ((name, saved),) = [c for c in gw.calls if c[0] == "update_requirement"]
    assert saved.model_dump(exclude_none=True) == {"delivery_city": "Sharjah"} and name


async def test_two_lines_saved_from_one_message_are_one_change() -> None:
    """The live check of 27 Dec: "15 units for both" was saved line by line, and only the last one stayed."""
    deal = quoted_two()
    gw = FakeCrmGateway(deal)
    calls = [
        ("update_requirement", {"requirement": {"requirement_id": str(r.requirement_id), "units": 15}})
        for r in deal.requirements
    ]
    by_date = ("update_requirement", {"requirement": {"needed_by": "2027-01-20"}})
    *_, last = await _tools(gw, "15 units for both, by 20 January", *calls, by_date, calls[0])
    first = OrderChange(lines=lines_of(container=15), first_mention=True)
    both = first.model_copy(update={"lines": lines_of(container=15, lid=15)})
    dated = both.model_copy(update={"needed_by": date(2027, 1, 20)})
    assert gw.changes == [first, both, dated]  # the fourth call names nothing new
    assert "15 units of line 1; 15 units of line 2; delivery by 2027-01-20" in last


async def test_two_lines_saved_side_by_side_are_one_change() -> None:
    """As the model really did it: both saves in one step, run at the same time."""
    deal = quoted_two()
    gw = FakeCrmGateway(deal)
    saves = [
        tool_call(
            "update_requirement",
            {"requirement": {"requirement_id": str(r.requirement_id), "units": 15}},
            f"save-{n}",
        ).tool_calls[0]
        for n, r in enumerate(deal.requirements)
    ]
    model = ScriptedChatModel(script=[AIMessage(content="", tool_calls=saves), "Shall we revise it?"])
    await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("15 for both")]}, context=ctx_for(gw, AiRole.COMMUNICATION)
    )
    assert len(gw.changes) == 2 and all(c.first_mention and not c.confirmed for c in gw.changes)
    assert OrderChange(lines=lines_of(container=15, lid=15), first_mention=True) in gw.changes


async def test_the_save_tool_can_carry_the_buyers_yes() -> None:
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))  # read back in an earlier message
    ours = AIMessage("That would be 120 units (60,000 pcs). Shall we revise your quotation?")
    save = ("update_requirement", {"requirement": {"units": 120}})
    await _tools(gw, "so 120 units", save, before=(HumanMessage("120 units?"), ours))
    assert gw.changes == [OrderChange(quantity=D(120))]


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


@pytest.mark.parametrize(
    ("kind", "again"),
    [("ask", True), ("bad_date", True), ("same", False), ("revision", False), ("person", False)],
)
async def test_a_change_that_waits_for_the_buyer_keeps_its_question(kind: Any, again: bool) -> None:
    """27 Dec: the read-back of a second change looks like the first one's question; it is never swapped (#375)."""
    gw = FakeCrmGateway(quoted())
    gw.change_results = [OrderChangeResult(kind=kind, text="120 units")]
    ctx = ctx_for(gw, AiRole.COMMUNICATION)
    patch = RequirementPatch(requirement_id=gw.deal.requirements[0].requirement_id, units=D(120))
    assert await change_quotation(ctx, patch, "120 units please")
    assert ctx.log.ask_again is again


# ---------------------------------------------------------------- what the AI is told, so it never asks again
def test_the_details_already_given_are_in_the_facts() -> None:
    """The live check of 27 Dec: "Which city?" to a buyer who had said Sharjah two messages before."""
    deal = quoted()
    known = {"delivery_city": "Sharjah", "application": "takeaway meals", "spec": {"printing": "one colour"}}
    line = deal.requirements[0].model_copy(update=known)
    told = deal_facts(ctx_for(FakeCrmGateway(deal.model_copy(update={"requirements": (line,)}))))
    assert "to Sharjah, AE." in told
    assert "Used for: takeaway meals." in told and "Details they gave: printing one colour." in told
