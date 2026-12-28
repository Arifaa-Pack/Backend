"""The buyer changes the quotation they have. 28 Dec (Hamthan, fix.md 28): "if the buyer changes any field, the AI
updates it and shows the full summary again. This repeats until the buyer says yes."

It replaces #368 (26 Dec), a yes / no question about the change alone, after which a revised quotation went out.
The CRM decides what a change means (its own tests: test_buyer_changes_db); here: what the AI reads, saves and
writes above the summary the system shows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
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
from kx.agents.runtime.context import AgentContext, RunLog
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.service import RECURSION_LIMIT, GraphRunner
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, order_of, tool_call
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
JAN_20 = date(2027, 1, 20)
CHANGED = "Done, Omar! I changed the quantity from 100 to 120 units. Here are the updated terms:"
CARD = "Sure! I've passed this to Sara from our sales team. You'll get an updated quotation within 4 working hours."
SURE = "Of course!"  # the AI's own line, without what changed: ours stands there instead
UNITS_120 = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(120), quantity_in="unit")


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
    main = {"latest_offer": lines[0].unit_price, "latest_offer_quantity": lines[0].quantity}
    quoted_ = {"latest_quote": quote, "requirements": tuple(reqs), "order": order_of(quote), **main}
    return deal.model_copy(update={**quoted_, **update})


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


@dataclass(frozen=True, slots=True)
class Said:
    """What the AI wrote for one message, what it was told, and what goes under the reply."""

    reply: str
    told: str
    log: RunLog
    calls: list[list[BaseMessage]]


async def say(gw: FakeCrmGateway, text: str, *script: Any, history: list[BaseMessage] | None = None) -> Said:
    model = ScriptedChatModel(script=list(script))
    ctx = ctx_for(gw)
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": text, "history": history or []}, context=ctx
    )
    return Said(out["reply"], str(model.calls[-1][0].content), ctx.log, model.calls)


def names(gw: FakeCrmGateway) -> list[str]:
    return [c[0] for c in gw.calls]


# ---------------------------------------------------------------- a change is saved, then the whole order shown
async def test_a_new_quantity_is_saved_at_once_and_the_whole_order_shown_again() -> None:
    """No "shall I revise it?" any more, also when they only ask for it ("what about 120 units?")."""
    gw = FakeCrmGateway(quoted())
    said = await say(gw, "what about 120 units?", UNITS_120, "Lovely, Omar, 120 units it is!")
    assert gw.changes == [OrderChange(quantity=D(120))] and gw.heard == ["what about 120 units?"]
    assert said.reply == "Lovely, Omar, 120 units it is!" and said.log.show_order == "confirm"
    assert said.log.order_line == CHANGED and said.log.order_values == ("120 units (60,000 pcs)",)
    assert CHANGED in said.told and "State no price and no total" in said.told and "ask nothing" in said.told
    assert "raise_change_request" not in names(gw)  # no card for the salesperson


@pytest.mark.parametrize(
    "written",
    [
        ("Great, I have updated that for you!",),  # fix.md 29: which change? the buyer has to read it
        ("Done:\n- 120 units\n- to Dubai\n- by January",),  # the rows are the system's
        ("120 units, that is AED 15,000.00.", "120 units, so AED 15,000.00."),  # no amount of the AI's own
        ("", ""),
    ],
)
async def test_our_own_line_stands_above_the_summary_when_the_ais_misses_what_changed(
    written: tuple[str, ...],
) -> None:
    said = await say(FakeCrmGateway(quoted()), "make it 120 units", UNITS_120, *written)
    assert said.reply == CHANGED


async def test_pieces_become_the_quotations_units() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(60_200), quantity_in="piece")
    await say(gw, "what about 60,200 pieces?", ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(121))]  # whole units, rounded up


async def test_a_new_date_is_named_with_its_day_month_and_year() -> None:
    """fix.md 29 / 31: "Noted for next Saturday" left open which Saturday we had saved."""
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="change", change_type="delivery", needed_by=JAN_20, change_is_firm=True)
    said = await say(gw, "please change the delivery to 20 January", ask, "All set for that Wednesday!")
    assert gw.changes == [OrderChange(needed_by=JAN_20, confirmed=True)]
    assert said.reply == (
        "Done, Omar! I changed the delivery date to 20 January 2027. Here are the updated terms:"
    )


async def test_no_keeps_the_quotation() -> None:
    gw = FakeCrmGateway(quoted())
    await say(gw, "120 units?", UNITS_120, SURE)
    said = await say(gw, "no, leave it as it is", BuyerAsk(intent="change", keep_as_sent=True))
    assert names(gw) == ["change_order", "drop_change"] and said.log.show_order == "confirm"
    assert said.reply == "Of course, Omar, we keep the quotation as it was sent. Here are the terms:"


async def test_agreeing_to_fewer_units_is_a_change_not_an_agreement() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="accept", ask_quantity=D(80), quantity_in="unit")
    said = await say(gw, "ok deal, but 80 units", ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(80), confirmed=True)]
    assert "evaluate_counter" not in names(gw) and said.log.show_order == "confirm"


async def test_a_yes_to_the_summary_with_another_quantity_is_no_yes() -> None:
    """Only a clear yes to the latest summary counts: "yes, but 80" shows the new one."""
    gw = FakeCrmGateway(quoted(agreement="to_confirm"))
    ask = BuyerAsk(intent="accept", ask_quantity=D(80), quantity_in="unit")
    said = await say(gw, "yes, but only 80 units", ask, SURE)
    assert names(gw) == ["change_order"] and said.log.show_order == "confirm"
    assert gw.deal.agreement is None


async def test_the_place_is_saved_like_the_quantity_and_the_date() -> None:
    """fix.md 34: "murzuk city" got only the waiting line. Before, a place was a card for the salesperson."""
    gw = FakeCrmGateway(quoted())
    ask = UNITS_120.model_copy(update={"to_city": "Sharjah", "to_country": "AE", "change_is_firm": True})
    said = await say(gw, "make it 120 units and deliver to Sharjah", ask, SURE)
    assert gw.changes == [
        OrderChange(quantity=D(120), city="Sharjah", country="AE", collect=False, confirmed=True)
    ]
    assert names(gw) == ["change_order"] and "the delivery place to Sharjah" in said.reply


async def test_what_only_a_person_decides_goes_with_the_change() -> None:
    """An Incoterm is the salesperson's; the quantity beside it is saved all the same, and no yes is asked
    while they price it."""
    gw = FakeCrmGateway(quoted())
    ask = UNITS_120.model_copy(update={"change_is_firm": True, "change_else": "quote it CIF Jebel Ali"})
    said = await say(gw, "make it 120 units and quote it CIF Jebel Ali", ask)
    assert names(gw) == ["raise_change_request", "change_order"]
    assert gw.calls[0][1][0] == "other" and gw.calls[0][1][2][0].requested == "quote it CIF Jebel Ali"
    noted = "Noted, Omar: 120 units (60,000 pcs) instead of 100 units (50,000 pcs)."
    assert said.reply == f"{noted} {CARD}" and said.log.show_order is None


# ---------------------------------------------------------------- with a price
async def test_a_price_with_a_date_is_answered_together() -> None:
    verdict = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("121.67"),
        pieces_per_unit=500,
        currency="AED",
        concessions_left=2,
        traded_for="goodwill",
    )
    gw = FakeCrmGateway(quoted(), [verdict])
    ask = BuyerAsk(intent="counter", ask_unit_price=D(115), price_per="unit", needed_by=JAN_20)
    offer = "We can do AED 121.67 per unit of 500 pcs. Shall we go ahead at this price?"
    said = await say(gw, "AED 115 and delivery by 20 January", ask, offer)
    assert gw.changes == [OrderChange(needed_by=JAN_20)]
    noted = "Noted, Omar: delivery by Wednesday 20 January 2027."
    assert said.reply == f"{noted} {offer}"
    assert f'Our message begins with "{noted}": do not repeat it' in said.told


@pytest.mark.parametrize("intent", ["counter", "accept"])
async def test_no_price_talk_while_the_revision_waits(intent: Any) -> None:
    gw = FakeCrmGateway(quoted(allowed_prices=(), revision_waiting="120 units of lids"))
    ask = BuyerAsk(intent=intent, ask_unit_price=D(110), price_per="unit")
    said = await say(gw, "ok, but 110 per unit", ask)
    assert said.reply == (
        "Your revised quotation is with Sara from our sales team for approval; you'll get it shortly, with "
        "its price."
    )


async def test_a_new_quantity_follows_into_the_revision_that_waits() -> None:
    gw = FakeCrmGateway(quoted())
    gw.change_results = [OrderChangeResult(kind="revision", text="120 units (60,000 pcs)")]
    said = await say(gw, "make it 120 units", UNITS_120)
    assert said.reply.startswith("Sara from our sales team is updating your quotation with this")
    assert said.log.show_order is None


# ---------------------------------------------------------------- what the CRM does not take
@pytest.mark.parametrize(
    ("result", "said"),
    [
        (OrderChangeResult(kind="bad_date", text="5 January 2024", reason="past_date"), "already passed"),
        (
            OrderChangeResult(kind="which_line", text="1. 12 units of A; 2. 12 units of B"),
            "which one they mean",
        ),
        (OrderChangeResult(kind="locked", text="100 units (50,000 pcs)"), "ONE clear yes / no question"),
    ],
)
async def test_what_the_crm_does_not_take_is_asked_once(result: OrderChangeResult, said: str) -> None:
    gw = FakeCrmGateway(quoted())
    gw.change_results = [result]
    ask = BuyerAsk(intent="change", change_type="delivery", needed_by=date(2024, 1, 5))
    out = await say(gw, "by 5 January please", ask, "By which date do you need it?")
    assert said in out.told and result.text in out.told
    assert out.reply == "By which date do you need it?" and out.log.ask_again and out.log.show_order is None


async def test_what_the_order_says_already_is_shown_once() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(100), quantity_in="unit")
    said = await say(gw, "100 units", ask)
    assert said.reply == "Here is your order as it stands now, Omar:" and said.log.show_order == "confirm"
    shown = gw.deal.order.model_copy(update={"state": "shown", "asks": 1})  # type: ignore[union-attr]
    gw = FakeCrmGateway(quoted(order=shown, agreement="to_confirm"))
    said = await say(gw, "100 units", ask, "That is what we have, Omar.")
    assert "already says this: 100 units (50,000 pcs)" in said.told  # they read it a message ago
    assert said.reply == "That is what we have, Omar." and said.log.show_order is None


async def test_another_quantity_without_a_figure_is_asked_for() -> None:
    ask = BuyerAsk(intent="change", change_type="quantity")
    said = await say(FakeCrmGateway(quoted()), "I want to change the quantity", ask)
    assert said.reply == "How many units of the PET bottle 500 ml do you need?" and said.log.ask_again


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
    said = await say(gw, "15 units for both?", ask, SURE)
    assert gw.changes == [OrderChange(lines=lines_of(container=15, lid=15))]
    assert "1. 8325 container: 12 units (12,000 pcs)" in str(said.calls[0][0].content)
    assert said.reply == (
        "Done, Omar! I changed the quantity of 8325 container from 12 to 15 units and the quantity of 8325 "
        "lid from 12 to 15 units. Here are the updated terms:"
    )


async def test_no_only_the_lid_drops_the_rest() -> None:
    gw = FakeCrmGateway(quoted_two())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        keep_as_sent=True,
        change_is_firm=True,
        change_lines=[LineAsk(line=2, quantity=D(15))],
    )
    await say(gw, "no, only the lid", ask, SURE)
    assert names(gw) == ["drop_change", "change_order"]
    assert gw.changes == [OrderChange(lines=lines_of(lid=15), confirmed=True)]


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
    said = await say(gw, words, ask.model_copy(update={"change_is_firm": True}))
    assert gw.changes == [] and said.reply == CARD
    ((name, card),) = gw.calls
    assert name == "raise_change_request" and card[0] == "quantity" and card[1] == words


async def test_a_date_beside_such_a_quantity_is_still_saved() -> None:
    gw = FakeCrmGateway(quoted_two())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(20_000),
        quantity_in="piece",
        needed_by=JAN_20,
        change_is_firm=True,
    )
    said = await say(gw, "make it 20,000 pieces by 20 January", ask)
    assert names(gw) == ["raise_change_request", "change_order"]
    assert gw.changes == [OrderChange(needed_by=JAN_20, confirmed=True)]
    assert said.reply == f"Noted, Omar: delivery by Wednesday 20 January 2027. {CARD}"


async def test_pieces_count_when_every_line_has_the_same_pack() -> None:
    gw = FakeCrmGateway(quoted_two(lid_pack=1000))
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(20_000), quantity_in="piece")
    said = await say(gw, "make it 20,000 pieces", ask, "Is that for the container or the lid?")
    assert gw.changes == [OrderChange(quantity=D(20))]  # which line: asked, never guessed
    assert said.reply == "Is that for the container or the lid?" and said.log.ask_again


@pytest.mark.parametrize(
    ("words", "ask", "changes"),
    [
        (  # what every line has already: an agreement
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
    said = await say(gw, words, ask, SURE)
    assert gw.changes == changes and said.log.show_order == "confirm"
    if not changes:
        assert said.log.order_line == "Great, Omar! Here are the agreed terms:"


async def test_a_quotation_of_one_line_never_needs_its_number() -> None:
    gw = FakeCrmGateway(quoted())
    line = LineAsk(line=1, quantity=D(60_000), quantity_in="piece")
    ask = BuyerAsk(intent="change", change_type="quantity", change_lines=[line])
    await say(gw, "what about 60,000 pieces?", ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(120))]


# ---------------------------------------------------------------- after their yes the order is locked
@pytest.mark.parametrize(
    ("words", "quantity", "firm", "opened"),
    [
        ("add 5 more units of the lid", 17, True, False),  # the model worked it out: no clear request yet
        ("what about 17 lids?", 17, False, False),  # they only wonder
        ("make the lid \u0661\u0667 units", 17, True, True),  # 17 in Arabic digits: their own figure
    ],
)
async def test_only_a_clear_request_opens_an_order_they_agreed_to(
    words: str, quantity: int, firm: bool, opened: bool
) -> None:
    """Decision 14 (28 Dec): the lock opens "when the buyer requests the changes for that deal"."""
    gw = FakeCrmGateway(quoted_two(agreement="locked"))
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        change_is_firm=firm,
        change_lines=[LineAsk(line=2, quantity=D(quantity), quantity_in="unit")],
    )
    said = await say(gw, words, ask, "Your order stands as agreed. Shall I change the lid to 17 units?")
    assert gw.changes == [OrderChange(lines=lines_of(lid=quantity), confirmed=opened)]
    assert gw.deal.agreement == (None if opened else "locked")
    assert said.log.show_order == ("confirm" if opened else None) and said.log.ask_again is not opened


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
    await say(gw, "make it 20 units for both", EMPTY, both, SURE)
    assert gw.changes == [OrderChange(lines=lines_of(container=20, lid=20), confirmed=True)]
    assert "raise_change_request" not in names(gw)


async def test_an_empty_change_read_twice_goes_to_the_salesperson() -> None:
    gw = FakeCrmGateway(quoted_two())
    words = "please adapt it the way we said"
    said = await say(gw, words, EMPTY, EMPTY)
    (card,) = [c[1] for c in gw.calls if c[0] == "raise_change_request"]
    assert (card[0], card[1]) == ("other", words) and said.reply == CARD and gw.changes == []


# ---------------------------------------------------------------- a question in the same message (27 Dec)
FSC = "Do you have FSC certificates?"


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
    """The answer first, then our line right above the summary; the summary's question is the only one."""
    gw = FakeCrmGateway(quoted())
    ask = UNITS_120.model_copy(update={"other_question": FSC})
    reply, model = await answered(
        gw, f"make it 120 units. {FSC}", ask, SURE, "We deliver across the UAE. Which city is it for?"
    )
    assert reply == f"We deliver across the UAE. {CHANGED}"
    told = "\n".join(str(m.content) for m in model.calls[-1])
    assert FSC in told and "Do not save, repeat, confirm or question that part" in told
    assert "Do not answer their question" in str(model.calls[0][0].content)


async def test_the_question_of_our_offer_stays_the_last_one() -> None:
    verdict = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("121.67"),
        pieces_per_unit=500,
        currency="AED",
        concessions_left=2,
    )
    gw = FakeCrmGateway(quoted(), [verdict])
    ask = BuyerAsk(intent="counter", ask_unit_price=D(115), price_per="unit", other_question=FSC)
    offer = "We can do AED 121.67 per unit of 500 pcs. Shall we go ahead at this price?"
    reply, _ = await answered(
        gw, f"AED 115? {FSC}", ask, offer, "We deliver across the UAE. Which city is it for?"
    )
    assert reply == f"We deliver across the UAE. {offer}"


async def test_a_question_nobody_answered_goes_to_the_salesperson() -> None:
    gw = FakeCrmGateway(quoted())
    words = f"make it 120 units. {FSC}"
    reply, _ = await answered(gw, words, UNITS_120.model_copy(update={"other_question": FSC}), SURE, "")
    assert reply == (
        "I've passed your question to Sara from our sales team, who will answer you within 4 working hours. "
        + CHANGED
    )
    (card,) = [c[1] for c in gw.calls if c[0] == "raise_change_request"]
    assert (card[0], card[1], card[2][0].requested) == ("question", words, FSC)


# ---------------------------------------------------------------- the tool of a conversation role
async def _tools(
    gw: FakeCrmGateway, words: str, *calls: tuple[str, dict[str, Any]]
) -> tuple[list[str], RunLog]:
    model = ScriptedChatModel(script=[*(tool_call(n, a) for n, a in calls), "Noted, thank you."])
    ctx = ctx_for(gw, AiRole.COMMUNICATION)
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(words)]}, context=ctx
    )
    return [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)], ctx.log


async def test_the_save_tool_changes_a_sent_quotation_at_once() -> None:
    gw = FakeCrmGateway(quoted())
    save = ("update_requirement", {"requirement": {"units": 120}})
    (first, second), log = await _tools(gw, "I need 120 units", save, save)
    assert gw.changes[0] == OrderChange(quantity=D(120)) and gw.heard[0] == "I need 120 units"
    assert first == second  # saved twice in one turn: told the same, never "nothing to change"
    assert "Our system shows the buyer the whole order under your reply" in first and CHANGED in first
    assert log.show_order == "confirm" and log.order_line == CHANGED
    assert "update_requirement" not in names(gw)


async def test_the_save_tool_counts_pieces_in_units_and_keeps_the_rest() -> None:
    gw = FakeCrmGateway(quoted())
    patch = {
        "quantity": 60_000,
        "unit": "pcs",
        "delivery_city": "Sharjah",
        "needed_by": "2027-01-20",
        "application": "takeaway meals",
    }
    await _tools(gw, "60,000 pcs to Sharjah by 20 January", ("update_requirement", {"requirement": patch}))
    assert gw.changes == [
        OrderChange(quantity=D(120), needed_by=JAN_20, city="Sharjah", collect=False)  # a place: we deliver
    ]
    ((_, saved),) = [c for c in gw.calls if c[0] == "update_requirement"]
    assert saved.model_dump(exclude_none=True) == {"application": "takeaway meals"}


async def test_two_lines_saved_from_one_message_are_told_together() -> None:
    """The live check of 27 Dec: "15 units for both" was saved line by line, and only the last one was said."""
    deal = quoted_two()
    gw = FakeCrmGateway(deal)
    calls = [
        ("update_requirement", {"requirement": {"requirement_id": str(r.requirement_id), "units": 15}})
        for r in deal.requirements
    ]
    by_date = ("update_requirement", {"requirement": {"needed_by": "2027-01-20"}})
    (*_, last), log = await _tools(gw, "15 units for both, by 20 January", *calls, by_date)
    assert gw.changes == [
        OrderChange(lines=lines_of(container=15)),
        OrderChange(lines=lines_of(lid=15)),
        OrderChange(needed_by=JAN_20),
    ]
    everything = (
        "Done, Omar! I changed the quantity of 8325 container from 12 to 15 units, the quantity of 8325 lid "
        "from 12 to 15 units and the delivery date to 20 January 2027. Here are the updated terms:"
    )
    assert log.order_line == everything and everything in last


async def test_two_lines_saved_side_by_side_are_both_kept() -> None:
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
    model = ScriptedChatModel(script=[AIMessage(content="", tool_calls=saves), "Noted."])
    ctx = ctx_for(gw, AiRole.COMMUNICATION)
    await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("15 for both")]}, context=ctx
    )
    assert gw.deal.order is not None and [ln.quantity for ln in gw.deal.order.lines] == [D(15), D(15)]
    assert ctx.log.order_line is not None and ctx.log.order_line.count("from 12 to 15 units") == 2


async def test_another_product_instead_is_the_same_change() -> None:
    """fix.md 28: also another product goes into the order, once the exact item is known."""
    gw = FakeCrmGateway(quoted())
    swap = {"product_sku": "ALC-1000-L", "corrects": True}
    await _tools(gw, "the 1 litre one instead", ("update_requirement", {"requirement": swap}))
    assert gw.changes == [OrderChange(product_sku="ALC-1000-L", product_line=1)]
    gw = FakeCrmGateway(quoted())
    words = {"product_text": "1 litre container", "corrects": True}
    (told,), _ = await _tools(gw, "the 1 litre one instead", ("update_requirement", {"requirement": words}))
    assert told.startswith("not saved: find the exact item first") and gw.changes == []


async def test_another_product_as_well_is_its_own_order() -> None:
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
    (told,), _ = await _tools(gw, "120 units please", ("raise_change_request", args))
    assert told.startswith("not raised") and "update_requirement" in told and gw.calls == []


async def test_the_save_tool_opens_an_agreed_order_only_when_the_buyer_is_sure() -> None:
    gw = FakeCrmGateway(quoted(agreement="locked"))
    save = {"requirement": {"units": 120}}
    (told,), log = await _tools(gw, "could it be 120 units?", ("update_requirement", save))
    assert told.startswith("not changed: the buyer confirmed this order already") and log.ask_again
    assert gw.changes == [OrderChange(quantity=D(120))] and gw.deal.agreement == "locked"
    (told,), log = await _tools(gw, "yes, change it", ("update_requirement", {**save, "sure": True}))
    assert gw.changes[-1] == OrderChange(quantity=D(120), confirmed=True)
    assert told.startswith("saved.") and gw.deal.agreement is None and log.show_order == "confirm"


async def test_before_a_quotation_is_sent_it_is_saved_as_usual() -> None:
    gw = FakeCrmGateway(quoted(stage=DealStage.QUOTATION, latest_quote=None, allowed_prices=(), order=None))
    await _tools(gw, "120 units", ("update_requirement", {"requirement": {"units": 120}}))
    assert gw.changes == [] and gw.calls[0][0] == "update_requirement"


@pytest.mark.parametrize(
    ("kind", "again"),
    [
        ("bad_date", True),
        ("which_line", True),
        ("locked", True),
        ("same", False),
        ("noted", False),
        ("revision", False),
        ("person", False),
    ],
)
async def test_a_change_that_waits_for_the_buyer_keeps_its_question(kind: Any, again: bool) -> None:
    """27 Dec: a question a tool needs answered is never swapped for another one (#375)."""
    gw = FakeCrmGateway(quoted())
    gw.change_results = [OrderChangeResult(kind=kind, text="120 units")]
    ctx = ctx_for(gw, AiRole.COMMUNICATION)
    patch = RequirementPatch(requirement_id=gw.deal.requirements[0].requirement_id, units=D(120))
    assert await change_quotation(ctx, patch, "120 units please")
    assert ctx.log.ask_again is again and ctx.log.show_order is None


# ---------------------------------------------------------------- what the AI is told, so it never asks again
def test_the_details_already_given_are_in_the_facts() -> None:
    """The live check of 27 Dec: "Which city?" to a buyer who had said Sharjah two messages before."""
    deal = quoted()
    known = {"delivery_city": "Sharjah", "application": "takeaway meals", "spec": {"printing": "one colour"}}
    line = deal.requirements[0].model_copy(update=known)
    told = deal_facts(ctx_for(FakeCrmGateway(deal.model_copy(update={"requirements": (line,)}))))
    assert "to Sharjah, AE." in told
    assert "Used for: takeaway meals." in told and "Details they gave: printing one colour." in told
