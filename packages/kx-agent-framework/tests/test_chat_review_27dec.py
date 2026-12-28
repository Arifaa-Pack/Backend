"""27 Dec (the review of #362-#382): seven faults in the chat about a quotation the buyer has.

Foil rolls taken as kg, a quantity saved on the wrong product, a "yes" that locked the old quantity, a "no" that
swallowed the question after it, a quantity that counted as a product number, a repeat that counted as a yes to
a question nobody read, and a yes to a change taken as an agreement to the old quotation. 28 Dec (fix.md 28): a
change is saved at once and the whole order shown again, so there is no yes to the change alone any more."""

from __future__ import annotations

from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from test_quotation_changes import (
    CARD,
    CHANGED,
    SURE,
    UNITS_120,
    _tools,
    answered,
    ctx_for,
    lines_of,
    names,
    quoted,
    quoted_two,
    say,
)

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.graphs.deal import BuyerAsk, LineAsk, build_deal_graph
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, order_of, tool_call
from kx.agents.tools.choice import only_chosen
from kx.agents.tools.order_change import in_line_units
from kx.core.contracts import (
    AiRole,
    CounterVerdict,
    CounterVerdictKind,
    DealContext,
    DealStage,
    OrderChange,
    QuoteLineView,
    RequirementPatch,
)


# ---------------------------------------------------------------- foil: rolls and kg (#363)
def foil(*, rolls: D | None = D(50), carton_units: D | None = None, **update: Any) -> DealContext:
    """50 rolls of foil, 1.5 kg each: 75 kg at AED 20.00 per kg, sent."""
    deal = quoted()
    assert deal.latest_quote is not None
    line = QuoteLineView(
        description="Aluminium foil 30 cm",
        quantity=D(75),
        unit="kg",
        unit_price=D("20.00"),
        line_total=D("1500.00"),
        pieces_per_unit=1,
    )
    want = deal.requirements[0].model_copy(
        update={
            "product_text": "Aluminium foil 30 cm",
            "quantity": D(75),
            "unit": "kg",
            "units": rolls,
            "pieces_per_unit": 1,
            "carton_units": carton_units,
        }
    )
    quote = deal.latest_quote.model_copy(update={"lines": (line,), "total": D("1575.00")})
    main = {"order": order_of(quote), "latest_offer": line.unit_price, "latest_offer_quantity": line.quantity}
    return deal.model_copy(update={"latest_quote": quote, "requirements": (want,), **main, **update})


@pytest.mark.parametrize(
    ("words", "quantity", "counted", "kg"),
    [
        ("make it 60 rolls", 60, "roll", 90),
        ("make it 100 kg", 100, "kg", 100),
    ],
)
async def test_rolls_of_foil_become_the_kg_they_weigh(
    words: str, quantity: int, counted: Any, kg: int
) -> None:
    gw = FakeCrmGateway(foil())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(quantity),
        quantity_in=counted,
        change_is_firm=True,
    )
    said = await say(gw, words, ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(kg), confirmed=True)]
    assert f"from 75 to {kg} kg" in said.reply  # what we made of their rolls, in the unit we sell
    # so "5 rolls more" can be counted
    assert "75 kg (50 rolls) at AED 20.00 per kg" in str(said.calls[0][0].content)


@pytest.mark.parametrize("counted", [None, "unit"])
async def test_a_bare_number_for_foil_counts_kg_and_opens_no_confirmed_order(counted: Any) -> None:
    """27 Dec: foil is sold by the kg only, so its "unit" is a kg. The summary says so; on an order they
    confirmed already it is asked first, because they may have meant rolls."""
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(60),
        quantity_in=counted,
        change_is_firm=True,
    )
    gw = FakeCrmGateway(foil())
    said = await say(gw, "make it 60", ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(60), confirmed=True)] and "from 75 to 60 kg" in said.reply
    gw = FakeCrmGateway(foil(agreement="locked"))
    said = await say(gw, "make it 60", ask, "Your order stands. Shall I change it to 60 kg?")
    assert gw.changes == [OrderChange(quantity=D(60))] and gw.deal.agreement == "locked"
    assert said.log.ask_again and said.log.show_order is None


async def test_a_price_per_roll_is_judged_per_kg() -> None:
    offer = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("19.00"),
        currency="AED",
        concessions_left=1,
        unit="kg",
    )
    gw = FakeCrmGateway(foil(), [offer])
    ask = BuyerAsk(intent="counter", ask_unit_price=D(27), price_per="roll")
    await say(gw, "can you do 27 dirhams per roll?", ask, "Our offer is AED 19.00 per kg. Shall we go ahead?")
    assert gw.asks == [(D(18), None)]  # 27 / 1.5 kg


@pytest.mark.parametrize(
    "ask",
    [
        BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(60), quantity_in="roll"),
        BuyerAsk(intent="accept", ask_quantity=D(4), quantity_in="carton"),
        BuyerAsk(intent="counter", ask_unit_price=D(27), price_per="roll"),
    ],
)
async def test_what_our_figures_do_not_say_is_the_salespersons(ask: BuyerAsk) -> None:
    gw = FakeCrmGateway(foil(rolls=None))
    said = await say(gw, "60 rolls, or 4 cartons, 27 per roll", ask)
    assert names(gw) == ["raise_change_request"] and gw.changes == []
    assert said.reply == CARD


def test_cartons_become_the_units_in_them() -> None:
    line = quoted().requirements[0].model_copy(update={"carton_units": D(20)})
    assert in_line_units(quoted(requirements=(line,)), None, D(6), "carton") == D(120)
    assert in_line_units(quoted(), None, D(6), "carton") is None  # nobody said what a carton holds
    assert in_line_units(quoted(), None, D(6), "kg") is None
    assert in_line_units(foil(carton_units=D(10)), None, D(6), "carton") == D(90)


async def test_the_save_tool_counts_rolls_too_and_asks_when_it_cannot() -> None:
    gw = FakeCrmGateway(foil())
    await _tools(gw, "60 rolls", ("update_requirement", {"requirement": {"units": 60}}))
    assert [c.quantity for c in gw.changes] == [D(60)]  # 27 Dec: foil in kg only
    rolls = {"requirement": {"quantity": 60, "unit": "rolls"}}
    gw = FakeCrmGateway(foil(rolls=None))
    (told,), _ = await _tools(gw, "60 rolls", ("update_requirement", rolls))
    assert gw.calls == [] and told.startswith("not saved") and "how many kg" in told
    gw = FakeCrmGateway(quoted())
    four = {"requirement": {"quantity": 4, "unit": "cartons"}}
    (told,), _ = await _tools(gw, "4 cartons", ("update_requirement", four))
    assert gw.calls == [] and "how many units" in told  # it was saved as 4 units


# ---------------------------------------------------------------- the product the buyer has not chosen (#380)
def _offered() -> list[BaseMessage]:
    return [HumanMessage("I also need a bigger one"), AIMessage("The 83120 or the 83185: which one?")]


@pytest.mark.parametrize("stage", [DealStage.NEW, DealStage.NEGOTIATION])
async def test_a_quantity_for_a_product_they_have_not_chosen_changes_no_other_line(stage: DealStage) -> None:
    deal = quoted() if stage is DealStage.NEGOTIATION else make_deal(stage)
    line = quoted().requirements[0]
    gw = FakeCrmGateway(deal.model_copy(update={"requirements": (line,)}))
    patch = {"product_sku": "83120-ARF-1X1000-PCS", "product_text": "83120 container", "units": 5}
    model = ScriptedChatModel(script=[tool_call("update_requirement", {"requirement": patch}), "Which one?"])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [*_offered(), HumanMessage("5 units please")]}, context=ctx_for(gw, AiRole.COMMUNICATION)
    )
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    assert gw.calls == [] and gw.changes == []
    assert "has not chosen it" in told and "Nothing else was saved" in told


@pytest.mark.parametrize(
    ("said", "chosen"),
    [
        ("1000 pieces", False),  # the packing in the item code is no product number
        ("1,000 pcs", False),
        ("120 units", False),
        ("the 83120, 1000 pieces", True),
        ("83120", True),
    ],
)
async def test_a_quantity_is_no_product_number(said: str, chosen: bool) -> None:
    patch = RequirementPatch(
        product_sku="83120-ARF-1X1000-PCS", product_text="83120 container 1*1000 PCS", quantity=D(1000)
    )
    ctx = ctx_for(FakeCrmGateway(make_deal(DealStage.NEW).model_copy(update={"requirements": ()})))
    kept, asks = await only_chosen(ctx, patch, {"messages": [*_offered(), HumanMessage(said)]})
    assert (kept.product_sku is not None) is chosen and (asks is None) is chosen


async def test_a_size_the_buyer_wrote_is_their_choice() -> None:
    patch = RequirementPatch(product_sku="ALC-750-L", product_text="750 ml container")
    ctx = ctx_for(FakeCrmGateway(make_deal(DealStage.NEW).model_copy(update={"requirements": ()})))
    said = [HumanMessage("the 750 ml one, 20 units")]
    assert await only_chosen(ctx, patch, {"messages": said}) == (patch, None)


# ---------------------------------------------------------------- the buyer's yes, and what else they said
def _shown(**update: Any) -> DealContext:
    """100 units quoted; 140 units at AED 121.67 in the summary the buyer read last."""
    deal = quoted(agreement="to_confirm", latest_offer=D("121.67"), latest_offer_quantity=D(140), **update)
    assert deal.order is not None
    line = deal.order.lines[0].model_copy(
        update={"quantity": D(140), "unit_price": D("121.67"), "line_total": D("17033.80")}
    )
    seen = {"lines": (line,), "subtotal": line.line_total, "state": "shown", "asks": 1}
    return deal.model_copy(update={"order": deal.order.model_copy(update=seen)})


@pytest.mark.parametrize(("quantity", "price"), [(None, None), (D(140), None), (None, D("121.67"))])
async def test_a_plain_yes_to_the_terms_shown_confirms_them(quantity: D | None, price: D | None) -> None:
    """Also when they say our own figure again. The final quotation is made from exactly that order."""
    gw = FakeCrmGateway(_shown())
    ask = BuyerAsk(intent="accept", ask_quantity=quantity, ask_unit_price=price, price_per="unit")
    said = await say(gw, "yes, confirmed, 140 at 121.67", ask)
    assert names(gw)[-1] == "mark_agreed"
    assert gw.changes == ([] if quantity is None else [OrderChange(quantity=quantity, confirmed=True)])
    assert gw.deal.agreement == "locked" and "Your final quotation for" in said.reply


@pytest.mark.parametrize("quantity", [160, 120, 100])
async def test_a_yes_with_another_quantity_is_a_change(quantity: int) -> None:
    """More units too: before, "yes, but make it 160" was judged as a price talk."""
    gw = FakeCrmGateway(_shown())
    ask = BuyerAsk(intent="accept", ask_quantity=D(quantity), quantity_in="unit")
    said = await say(gw, f"yes, but {quantity} units", ask, SURE)
    assert gw.changes == [OrderChange(quantity=D(quantity), confirmed=True)]
    assert names(gw) == ["change_order"] and said.log.show_order == "confirm"
    assert gw.deal.agreement is None  # only a yes to the new summary counts


async def test_a_yes_to_the_changed_order_is_a_yes_to_the_change() -> None:
    """Before, the yes was an agreement to the old quotation, or only to a revised one that took a day."""
    gw = FakeCrmGateway(quoted())
    await say(gw, "what about 120 units?", UNITS_120, SURE)
    await gw.read_back_terms(
        gw.deal.deal_id, AiRole.DEAL_CLOSER
    )  # as the turn does when the summary goes out
    ask = BuyerAsk(intent="accept", ask_unit_price=D("125.00"), price_per="unit")
    await say(gw, "yes ok, 125 is fine, go ahead", ask)
    assert names(gw) == ["change_order", "read_back_terms", "mark_agreed"]
    assert gw.deal.order is not None and gw.deal.order.lines[0].quantity == D(120)
    assert gw.deal.order.state == "confirmed"


async def test_a_no_with_a_price_gets_the_offer_too() -> None:
    offer = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("121.67"),
        currency="AED",
        concessions_left=1,
        pieces_per_unit=500,
        traded_for="goodwill",
    )
    gw = FakeCrmGateway(quoted(), [offer])
    await say(gw, "what about 120 units?", UNITS_120, SURE)
    ask = BuyerAsk(intent="counter", ask_unit_price=D(115), price_per="unit", keep_as_sent=True)
    ours = "We can offer AED 121.67 per unit of 500 pcs. Shall we go ahead?"
    said = await say(gw, "no, keep 100 units, but can you do AED 115?", ask, ours)
    assert names(gw) == ["change_order", "drop_change", "evaluate_counter"]  # the price is for the 100
    assert "121.67" in said.reply and "Offer exactly AED 121.67" in said.told


KEPT = "Of course, Omar, we keep the quotation as it was sent. Here are the terms:"


async def test_a_no_with_a_question_is_answered_in_full() -> None:
    """However the reading files it: the change goes, and the question is answered in the same message."""
    asked = "What is the delivery time?"
    for ask in (
        BuyerAsk(intent="question", keep_as_sent=True),
        BuyerAsk(intent="change", keep_as_sent=True, other_question=asked),
    ):
        gw = FakeCrmGateway(quoted())
        await say(gw, "what about 120 units?", UNITS_120, SURE)
        reply, _ = await answered(gw, f"no, keep it. {asked}", ask, "We deliver within two weeks.")
        assert names(gw) == ["change_order", "drop_change"]
        assert reply == f"We deliver within two weeks. {KEPT}"


async def test_a_no_with_thanks_shows_the_quotation_as_it_was() -> None:
    gw = FakeCrmGateway(quoted())
    await say(gw, "what about 120 units?", UNITS_120, SURE)
    said = await say(gw, "no leave it, thanks", BuyerAsk(intent="closing", keep_as_sent=True))
    assert names(gw) == ["change_order", "drop_change"] and said.reply == KEPT
    assert gw.deal.order is not None and gw.deal.order.lines[0].quantity == D(100)


async def test_a_no_with_a_stop_is_still_a_stop() -> None:
    """§8.1: a stop is never lost behind a "no": the conversation agent asks the one question."""
    gw = FakeCrmGateway(quoted())
    model = ScriptedChatModel(script=[BuyerAsk(intent="stop", keep_as_sent=True)])
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "no, and stop messaging me"}, context=ctx_for(gw)
    )
    assert names(gw) == ["drop_change"] and out["status"] == "conversation"


async def test_a_no_with_another_wish_does_both() -> None:
    gw = FakeCrmGateway(quoted())
    wish = {"change_type": "printing", "change_else": "print our logo"}
    ask = BuyerAsk(intent="change", keep_as_sent=True, **wish)
    said = await say(gw, "no, keep 100, but print our logo", ask)
    assert names(gw) == ["raise_change_request", "drop_change"] and said.reply == f"{CARD} {KEPT}"


# ---------------------------------------------------------------- a turn that is cut off (#243)
def _service(gw: FakeCrmGateway) -> tuple[AgentService, AgentContext]:
    models = ModelRouter.static(ScriptedChatModel(script=[]))
    service = AgentService(databases=None, gateway=gw, models=models, company_name="Arifa Pack")  # type: ignore[arg-type]
    return service, ctx_for(gw, AiRole.COMMUNICATION)


async def test_a_turn_that_is_cut_off_still_says_what_was_changed() -> None:
    """The change is saved, so the buyer reads it and the summary goes right below, never "let me check"."""
    svc, ctx = _service(FakeCrmGateway(quoted()))
    ctx.log.order_line, ctx.log.show_order = CHANGED, "confirm"
    assert svc._too_slow(ctx) == CHANGED


async def test_several_lines_keep_their_own_count() -> None:
    gw = FakeCrmGateway(quoted_two())
    lines = [LineAsk(line=1, quantity=D(20_000), quantity_in="piece"), LineAsk(line=2, quantity=D(20))]
    ask = BuyerAsk(intent="change", change_type="quantity", change_lines=lines, change_is_firm=True)
    await say(gw, "20,000 pieces of the container and 20 lids", ask, SURE)
    assert gw.changes == [OrderChange(lines=lines_of(container=20, lid=20), confirmed=True)]
