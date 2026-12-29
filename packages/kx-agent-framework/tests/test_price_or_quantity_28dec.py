"""28 Dec (fix.md 41, 43): a price is never read, saved or said as a quantity, and what one unit of a product
holds is said only as the catalogue gives it.

41: the buyer asked "can u do this for 21 aed" and our answer spoke of "those 21 units". 43: the AI told a
buyer "one unit is 1,000 pieces" about a cling film that is sold by the kg; the figure was an example in our own
instructions.
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from test_graphs import _converse
from test_graphs import ctx_for as graph_ctx
from test_message_read import read
from test_quotation_changes import quoted

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.specs import prices_as_counts, unsupported, without_specs
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.middleware import order_facts, unit_words
from kx.agents.runtime.next_step import by_weight, needed
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.enquiries import line_words
from kx.agents.tools.site import describe_variants
from kx.core.contracts import AiRole, DealStage, RequirementView, VariantView
from kx.core.price_guard import only_money
from kx.core.units import counted_in, pack_of

FILM = "30CMFILM-01-NJM-1X1.000-KG"


# ---------------------------------------------------------------- numbers in a buyer's words
@pytest.mark.parametrize(
    ("words", "money"),
    [
        ("can u do this for 21 aed or b elow that", {21}),  # the chat of 28 Dec, as it was typed
        ("$21", {21}),
        ("21 per unit", {21}),
        ("300/kg for 60 kg", {300}),
        ("21 dirhams a unit, I take 60", {21}),
        ("AED 1,444 per unit for 541", {1444}),
        # these may count units: no code decides it
        ("can you do 21?", set()),
        ("what is the price for 21?", set()),
        ("12 each", set()),
        ("60 kg for 60 aed", set()),  # the same number twice, once as each
        ("I need 21 units", set()),
        ("10% off", set()),
    ],
)
def test_a_number_is_money_only_when_it_is_written_as_money(words: str, money: set[int]) -> None:
    assert only_money(words) == {D(n) for n in money}


def test_what_a_text_counts_and_what_a_pack_holds() -> None:
    assert counted_in("21 units, 60 kg and 1,000 pcs for AED 5 on 3 May") == {D(21), D(60), D(1000)}
    assert counted_in("quote Q-2026-00012, 8325 container") == frozenset()
    assert pack_of("4*50 PCS") == (D(200), "pcs")
    assert pack_of("1*1.000 KG") == (D(1), "kg")  # one kg, never a thousand of anything
    assert pack_of("1*1.300KG") == (D("1.3"), "kg")
    assert [pack_of(p) for p in ("KILO GRAM", "PIECES", "CARTON", "", None)] == [None] * 5


# ---------------------------------------------------------------- the reading of a message with our quotation
@pytest.mark.parametrize(
    ("words", "ask", "price", "quantity"),
    [
        # the model took one number for both
        ("can you do 21?", {"ask_unit_price": 21, "ask_quantity": 21}, 21, None),
        ("could you do 21 units?", {"ask_unit_price": 21, "ask_quantity": 21}, None, 21),
        # or took the price for a quantity
        ("can u do this for 21 aed", {"ask_quantity": 21}, None, None),
        # two numbers, two meanings
        ("200 units at 110 aed", {"ask_unit_price": 110, "ask_quantity": 200}, 110, 200),
        ("110 units at 110 aed", {"ask_unit_price": 110, "ask_quantity": 110}, 110, 110),
        ("make it 60", {"ask_quantity": 60}, None, 60),
    ],
)
def test_one_number_has_one_meaning(
    words: str, ask: dict[str, int], price: int | None, quantity: int | None
) -> None:
    asked = {key: D(value) for key, value in ask.items()} | (
        {"quantity_in": "unit"} if "ask_quantity" in ask else {}
    )
    got = read(words, intent="counter", **asked).ask
    assert got.ask_unit_price == (None if price is None else D(price))
    assert got.ask_quantity == (None if quantity is None else D(quantity))


# ---------------------------------------------------------------- saving
async def _save(words: str, name: str, args: dict[str, Any]) -> tuple[FakeCrmGateway, str]:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    ctx = graph_ctx(gw.deal, AiRole.LEAD_QUALIFICATION, gw)
    model = ScriptedChatModel(script=[tool_call(name, args), "Noted."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(words)]}, context=ctx
    )
    return gw, next(str(m.content) for m in out["messages"] if isinstance(m, ToolMessage))


async def test_a_price_is_not_saved_as_a_quantity() -> None:
    line = {"product_text": "8325 container", "units": 21, "delivery_city": "Dubai"}
    gw, told = await _save("8325 container to Dubai, for 21 aed", "update_requirement", {"requirement": line})
    patches = [arg for call, arg in gw.calls if call == "update_requirement"]
    assert [(p.product_text, p.delivery_city, p.units, p.quantity) for p in patches] == [
        ("8325 container", "Dubai", None, None)  # the rest of what they said is saved
    ]
    assert "21 is the price they named, not a quantity" in told and "Never say 21 units" in told


async def test_only_a_price_saves_nothing() -> None:
    gw, told = await _save(
        "can u do this for 21 aed", "update_requirement", {"requirement": {"quantity": 21, "unit": "pcs"}}
    )
    assert not [c for c in gw.calls if c[0] == "update_requirement"]
    assert told.startswith("21 is the price they named")


async def test_a_list_keeps_its_real_quantities() -> None:
    products = [{"product_text": "8325 container", "units": 60}, {"product_text": "cling film", "units": 21}]
    gw, told = await _save(
        "60 units of the 8325, and cling film for 21 aed", "save_products", {"products": products}
    )
    saved = [
        (arg.product_text, arg.units)
        for call, arg in gw.calls
        if call in {"update_requirement", "open_deal"} and arg.product_text
    ]
    assert sorted(saved, key=str) == [("8325 container", D(60)), ("cling film", None)]
    assert "21 is the price they named" in told


# ---------------------------------------------------------------- our reply
ORDER_60 = "Qty 60 units (60,000 pcs), 1 unit = 1*1000 PCS (1,000 pcs)"


def test_the_price_they_named_is_never_counted_in_our_reply() -> None:
    asked = "can u do this for 21 aed or b elow that"
    assert prices_as_counts("For those 21 units, let me check with our manager.", asked, ORDER_60) == [
        "21 units"
    ]
    assert prices_as_counts("I have asked our manager about AED 21 for your 60 units.", asked, ORDER_60) == []
    assert (
        prices_as_counts("For your 21 units:", asked, "qty 21 units (21,000 pcs)") == []
    )  # they do order 21
    assert prices_as_counts("For those 21 units:", "I need 21 units", ORDER_60) == []


async def test_a_reply_that_counts_the_price_is_written_again() -> None:
    deal = quoted()
    ctx = graph_ctx(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(
        script=["For those 21 units, I will ask our manager.", "I will ask our manager about your price."]
    )
    reply = await _converse(model, ctx, "can u do this for 21 aed")
    assert reply == "I will ask our manager about your price."
    assert "is the price the buyer named, not a quantity" in str(model.calls[1][0].content)
    event = ctx.log.guard_events[0]
    assert (event.guard, event.action, event.detail["price_as_count"]) == (
        "citation",
        "rewritten",
        ["21 units"],
    )


async def test_a_reply_that_still_counts_it_loses_that_sentence() -> None:
    deal = quoted()
    ctx = graph_ctx(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(
        script=["Thanks! For those 21 units I will ask.", "Thank you! For the 21 units I will ask."]
    )
    assert await _converse(model, ctx, "can u do this for 21 aed") == "Thanks!"


# ---------------------------------------------------------------- what one unit is
def _line(**fields: Any) -> RequirementView:
    base: dict[str, Any] = {
        "requirement_id": uuid.uuid4(),
        "product_sku": None,
        "product_text": "Cling film 30 cm",
        "spec": {},
        "quantity": None,
        "unit": "pcs",
        "application": None,
        "delivery_country": None,
        "delivery_city": None,
        "needed_by": None,
    }
    return RequirementView(**(base | fields))


@pytest.mark.parametrize(
    ("line", "words"),
    [
        ({"product_sku": FILM, "unit": "kg", "unit_label": "1*1.000 KG"}, "sold by the kg: 1 unit is 1 kg"),
        ({"product_sku": "F", "unit": "kg", "unit_label": "KILO GRAM"}, "sold by the kg: 1 unit is 1 kg"),
        (
            {"product_sku": "F", "unit": "kg", "unit_label": "1*1.300KG"},
            "sold by weight (for a buyer who counts in rolls: 1 roll = 1.3 kg; say kg)",
        ),
        (
            {"product_sku": "C", "unit_label": "1*1000 PCS", "pieces_per_unit": 1000},
            "1 unit = 1*1000 PCS (1,000 pcs)",
        ),
        ({"product_sku": "C", "unit_label": "4*50 PCS"}, "1 unit = 4*50 PCS (200 pcs)"),
        ({"product_sku": "C"}, "sold by the piece"),
        ({}, ""),  # the exact item is not known yet: nothing is claimed
    ],
)
def test_what_one_unit_is_for_every_kind_of_item(line: dict[str, Any], words: str) -> None:
    assert unit_words(_line(**line)) == words


def test_the_film_is_known_as_sold_by_the_kg_before_a_quantity() -> None:
    film = _line(product_sku=FILM, unit="kg", unit_label="1*1.000 KG")
    assert line_words(film) == "Cling film 30 cm: no quantity yet, sold by the kg: 1 unit is 1 kg"
    text = describe_variants(
        (
            VariantView(
                sku=FILM,
                description="CLING FILM 30 CM",
                packing="1*1.000 KG",
                unit="kg",
                availability="in_stock",
                moq=None,
                unit_size=D(1),
            ),
        )
    )
    assert "sold by the kg (1*1.000 KG): 1 unit is 1 kg" in text and "1,000 pieces" not in text


def test_cling_film_is_asked_for_in_kg_also_before_its_item_is_matched() -> None:
    named = _line(spec={"website_product": "cling-film-30"})
    assert by_weight(named)
    deal = make_deal(DealStage.NEW).model_copy(update={"requirements": (named,)})
    asked = [n.question for n in needed(deal, "web_chat", DefaultPromptStore(), "en")]
    assert asked[0] == "How many kg of the Cling film 30 cm do you need?"


def test_no_instruction_names_a_size_the_ai_could_repeat() -> None:
    for role in (AiRole.CONCIERGE, AiRole.LEAD_QUALIFICATION, AiRole.COMMUNICATION):
        rules = DefaultPromptStore().system_prompt(AgentRegistry().get(role), "en").text
        assert "1 unit = 1,000" not in rules and "1 unit is 1,000" not in rules
        assert "differs per product" in rules


def test_what_one_unit_holds_is_a_fact_or_is_not_said() -> None:
    film = "Cling film 30 cm: sold by the kg (1*1.000 KG): 1 unit is 1 kg"
    said = "The cling film comes in units. One unit is 1,000 pieces. How many do you need?"
    assert unsupported(said, film) == ["One unit is 1,000 pieces"]
    assert "1,000" not in without_specs(said, film, "en")
    assert unsupported("Each unit holds 200 pieces.", "1 unit = 4*50 PCS") == []
    assert unsupported("Each unit holds 50 pieces.", "1 unit = 4*50 PCS") == ["Each unit holds 50 pieces"]
    assert unsupported("1 unit is 1,000 pcs.", "on file: 6 units (6,000 pcs)") == []
    assert unsupported("We sell it by the kg: 1 unit is 1 kg.", film) == []
    # what we said before in this chat was checked then; it may be repeated
    assert unsupported("One unit is 1,000 pieces.", "", ours="1 unit = 1,000 pcs, as a pack") == []


async def test_the_film_is_never_sold_in_pieces() -> None:
    film = _line(product_sku=FILM, unit="kg", unit_label="1*1.000 KG")
    deal = make_deal(DealStage.NEW).model_copy(update={"requirements": (film,)})
    assert "sold by the kg: 1 unit is 1 kg" in order_facts(deal)
    ctx = graph_ctx(deal, AiRole.LEAD_QUALIFICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(
        script=["One unit is 1,000 pieces. How many units?", "It is sold by the kg. How many kg do you need?"]
    )
    reply = await _converse(model, ctx, "how much is in one unit of the cling film?")
    assert reply == "It is sold by the kg. How many kg do you need?"
    assert ctx.log.guard_events[0].detail == {"spec": ["One unit is 1,000 pieces"]}
