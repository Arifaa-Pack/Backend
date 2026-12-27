"""27 Dec (the review of #362-#382): seven faults in the chat about a quotation the buyer has.

Foil rolls taken as kg, a quantity saved on the wrong product, a "yes" that locked the old quantity, a "no" that
swallowed the question after it, a quantity that counted as a product number, a repeat that counted as a yes to
a question nobody read, and a yes to a change taken as an agreement to the old quotation."""

from __future__ import annotations

from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from test_quotation_changes import CHANGE, QUESTION, _tools, ctx_for, lines_of, quoted, quoted_two, say

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.graphs.deal import BuyerAsk, LineAsk, build_deal_graph
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import DefaultPromptStore, Phrase
from kx.agents.runtime.context import AgentContext, read_back_line
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.choice import only_chosen
from kx.agents.tools.order_change import in_line_units, read_back_heard
from kx.core.contracts import (
    AiRole,
    CounterVerdict,
    CounterVerdictKind,
    DealContext,
    DealStage,
    OrderChange,
    OrderChangeResult,
    QuoteLineView,
    RequirementPatch,
)

PROMPTS = DefaultPromptStore()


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
    return deal.model_copy(update={"latest_quote": quote, "requirements": (want,), **update})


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
    _, model = await say(gw, words, ask, QUESTION)
    assert gw.changes == [OrderChange(quantity=D(kg), confirmed=True)]
    assert "75 kg (50 rolls) at AED 20.00 per kg" in str(model.calls[0][0].content)  # "5 rolls more" counts


@pytest.mark.parametrize("counted", [None, "unit"])
async def test_a_bare_number_for_foil_is_read_back_before_it_changes_anything(counted: Any) -> None:
    """27 Dec: foil is sold by the kg only, so its "unit" is a kg, said back before it counts."""
    gw = FakeCrmGateway(foil())
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(60),
        quantity_in=counted,
        change_is_firm=True,
    )
    await say(gw, "make it 60", ask, "60 kg instead of 75 kg: shall we revise it?")
    assert gw.changes == [OrderChange(quantity=D(60))]  # kg or rolls? not confirmed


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
    reply, _ = await say(gw, "60 rolls, or 4 cartons, 27 per roll", ask, QUESTION)
    assert [c[0] for c in gw.calls] == ["raise_change_request"] and gw.changes == []
    assert "Sara" in reply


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
    (told,) = await _tools(gw, "60 rolls", ("update_requirement", rolls))
    assert gw.calls == [] and told.startswith("not saved") and "how many kg" in told
    gw = FakeCrmGateway(quoted())
    four = {"requirement": {"quantity": 4, "unit": "cartons"}}
    (told,) = await _tools(gw, "4 cartons", ("update_requirement", four))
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
def _agreed(**update: Any) -> DealContext:
    """100 units quoted; 140 units at AED 121.67 agreed and read back to the buyer."""
    terms = {"agreement": "to_confirm", "latest_offer": D("121.67"), "latest_offer_quantity": D(140)}
    return quoted(**{**terms, **update})


@pytest.mark.parametrize("quantity", [None, D(140)])
async def test_a_plain_yes_to_the_terms_read_back_still_confirms(quantity: D | None) -> None:
    gw = FakeCrmGateway(_agreed())
    await say(gw, "yes, confirmed, 140", BuyerAsk(intent="accept", ask_quantity=quantity), "Thank you!")
    assert [c[0] for c in gw.calls] == ["mark_agreed"]


async def test_a_yes_with_more_units_is_judged_again_not_locked() -> None:
    accepted = CounterVerdict(
        kind=CounterVerdictKind.ACCEPT,
        offer_unit_price=D("121.67"),
        currency="AED",
        concessions_left=1,
        quantity=D(160),
        pieces_per_unit=500,
    )
    gw = FakeCrmGateway(_agreed(), [accepted])
    ask = BuyerAsk(intent="accept", ask_quantity=D(160), quantity_in="unit")
    _, model = await say(gw, "yes, but make it 160 units", ask, "160 units at AED 121.67: do you confirm?")
    assert [c[0] for c in gw.calls] == ["evaluate_counter", "read_back_terms"]  # never mark_agreed
    assert "160 units (80,000 pcs)" in str(model.calls[1][0].content)


@pytest.mark.parametrize("quantity", [D(120), D(100)])
async def test_a_yes_with_fewer_units_is_a_change(quantity: D) -> None:
    gw = FakeCrmGateway(_agreed())
    ask = BuyerAsk(intent="accept", ask_quantity=quantity, quantity_in="unit")
    await say(gw, f"yes, but {quantity} units", ask, QUESTION)
    assert gw.changes == [OrderChange(quantity=quantity, confirmed=True)]
    assert "mark_agreed" not in [c[0] for c in gw.calls]


async def test_a_no_with_a_price_gets_the_offer_too() -> None:
    offer = CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=D("121.67"),
        currency="AED",
        concessions_left=1,
        pieces_per_unit=500,
        traded_for="goodwill",
    )
    gw = FakeCrmGateway(quoted(pending_change=CHANGE), [offer])
    ask = BuyerAsk(intent="counter", ask_unit_price=D(115), price_per="unit", change_answer="no")
    ours = "We can offer AED 121.67 per unit of 500 pcs. Shall we go ahead?"
    reply, model = await say(gw, "no, keep 100 units, but can you do AED 115?", ask, ours)
    assert [c[0] for c in gw.calls] == ["evaluate_counter", "drop_change"]
    assert "121.67" in reply and "Offer exactly AED 121.67" in str(model.calls[1][0].content)


@pytest.mark.parametrize(
    ("ask", "calls", "status"),
    [
        (BuyerAsk(intent="question", change_answer="no"), ["drop_change"], "ok"),
        # a stop is never lost behind a "no" (§8.1): the conversation agent asks the one question
        (BuyerAsk(intent="stop", change_answer="no"), ["drop_change"], "conversation"),
        (
            BuyerAsk(intent="change", change_answer="no", change_type="printing", requested="our logo"),
            ["drop_change", "raise_change_request"],
            "ok",
        ),
    ],
)
async def test_a_no_with_something_else_is_answered_in_full(
    ask: BuyerAsk, calls: list[str], status: str
) -> None:
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    model = ScriptedChatModel(script=[ask, "It says by 20 January. Shall we go ahead?"])
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": "no, but ..."}, context=ctx_for(gw))
    assert [c[0] for c in gw.calls] == calls and out["status"] == status


@pytest.mark.parametrize("price", [None, D("125.00")])
@pytest.mark.parametrize("intent", ["accept", "change"])
async def test_a_yes_to_the_change_is_never_a_yes_to_the_old_quotation(intent: Any, price: D | None) -> None:
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    ask = BuyerAsk(intent=intent, change_answer="yes", ask_unit_price=price)
    reply, _ = await say(gw, "yes ok, 125 is fine, go ahead", ask, QUESTION)
    assert gw.changes == [OrderChange(confirmed=True)]
    assert "evaluate_counter" not in [c[0] for c in gw.calls]
    assert reply.startswith("Thank you — I'm having your quotation revised")


# ---------------------------------------------------------------- a question nobody read (#368)
@pytest.mark.parametrize(
    ("change", "ours", "heard"),
    [
        (CHANGE, "So 120 units instead of 100. Shall we revise it?", True),
        (CHANGE, "Das wären 60,000 pcs. Shall we?", True),
        (CHANGE, "نعدّل العرض إلى ١٢٠ وحدة؟", True),
        (CHANGE, "Let me check that for you.", False),
        (CHANGE, "Your quotation is for 100 units (50,000 pcs).", False),
        ("delivery by 20 January 2027", "You need it by 20 January 2027: shall we revise it?", True),
        (
            "120 units (60,000 pcs) instead of 100 units (50,000 pcs); delivery by 20 January 2027",
            "120?",
            False,
        ),
        ("15 units (6,000 pcs) of 8325 lid instead of 12 units (4,800 pcs)", "The 8325 lid?", False),
        (None, "120 units?", False),
    ],
)
def test_whether_the_buyer_read_our_question(change: str | None, ours: str, heard: bool) -> None:
    assert read_back_heard(change, [HumanMessage("120 units?"), AIMessage(ours)]) is heard


@pytest.mark.parametrize(("ours", "first"), [("Let me check.", True), ("120 units: shall we?", False)])
async def test_the_same_words_again_are_a_yes_only_after_our_question(ours: str, first: bool) -> None:
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(120), quantity_in="unit")
    history: list[BaseMessage] = [HumanMessage("what about 120 units?"), AIMessage(ours)]
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    await say(gw, "what about 120 units?", ask, "Shall we revise it?", history=history)
    assert gw.changes == [OrderChange(quantity=D(120), first_mention=first)]
    gw = FakeCrmGateway(quoted(pending_change=CHANGE))
    save = ("update_requirement", {"requirement": {"units": 120}})
    await _tools(gw, "what about 120 units?", save, before=tuple(history))
    assert gw.changes == [OrderChange(quantity=D(120), first_mention=first)]


def _service(gw: FakeCrmGateway, language: str = "en") -> tuple[AgentService, AgentContext]:
    models = ModelRouter.static(ScriptedChatModel(script=[]))
    service = AgentService(databases=None, gateway=gw, models=models, company_name="Arifa Pack")  # type: ignore[arg-type]
    context = ctx_for(gw, AiRole.COMMUNICATION)
    context.language = language
    return service, context


async def test_a_turn_that_is_cut_off_still_asks_the_question() -> None:
    svc, ctx = _service(FakeCrmGateway(quoted()))
    ctx.log.read_back = CHANGE
    line = svc._too_slow(ctx)
    assert line == f"You would like to change your quotation: {CHANGE}. Shall we revise it for you?"
    assert read_back_heard(CHANGE, [AIMessage(line)])  # so their next "120 units" is a yes


def test_the_question_in_arabic_words() -> None:
    line = read_back_line(PROMPTS, "ar", f"{CHANGE}; delivery by 20 January 2027")
    assert "120 وحدة (60,000 قطعة) بدلاً من 100 وحدة" in line and "units" not in line and "instead" not in line
    assert PROMPTS.phrase(Phrase.CHANGE_READ_BACK, "ar") != PROMPTS.phrase(Phrase.CHANGE_READ_BACK, "en")


async def test_the_graph_and_the_tool_note_the_question() -> None:
    gw = FakeCrmGateway(quoted())
    ctx = ctx_for(gw)
    ask = BuyerAsk(intent="change", change_type="quantity", ask_quantity=D(120), quantity_in="unit")
    gw.change_results = [OrderChangeResult(kind="ask", text=CHANGE)]
    model = ScriptedChatModel(script=[ask, "Shall we revise it?"])
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "what about 120 units?"}, context=ctx)
    assert ctx.log.read_back == CHANGE


async def test_several_lines_keep_their_own_count() -> None:
    gw = FakeCrmGateway(quoted_two())
    lines = [LineAsk(line=1, quantity=D(20_000), quantity_in="piece"), LineAsk(line=2, quantity=D(20))]
    ask = BuyerAsk(intent="change", change_type="quantity", change_lines=lines, change_is_firm=True)
    await say(gw, "20,000 pieces of the container and 20 lids", ask, QUESTION)
    assert gw.changes == [OrderChange(lines=lines_of(container=20, lid=20), confirmed=True)]
