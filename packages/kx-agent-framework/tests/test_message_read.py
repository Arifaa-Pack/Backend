"""28 Dec (Hamthan, fix.md 13, 16, 31, 34, 35, 37, 42): what one message of a buyer with our quotation means.

One model reads it with the conversation; what it read is checked here against the buyer's own words and turned
into the quotation's units and money (`reading.settled`), so a slip of the model never becomes a saved figure.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_quotation_changes import ctx_for, quoted, quoted_two

from kx.agents.graphs.deal import BuyerAsk, LineAsk
from kx.agents.graphs.reading import Reading, settled
from kx.agents.roles.registry import Phrase
from kx.agents.runtime.middleware import buyer_zone
from kx.agents.testing import FakeCrmGateway
from kx.core.contracts import DealContext

CHANGE: dict[str, Any] = {"intent": "change"}


def read(
    text: str, *before: str, deal: DealContext | None = None, ctx: dict[str, Any] | None = None, **ask: Any
) -> Reading:
    """`before`: what the buyer wrote earlier in this conversation."""
    context = ctx_for(FakeCrmGateway(deal or quoted()))
    for field, value in (ctx or {}).items():
        setattr(context, field, value)
    history = [m for said in before for m in (HumanMessage(said), AIMessage("Our price is AED 125.00."))]
    return settled(BuyerAsk(**{"intent": "change", **ask}), text, context, history)


# ---------------------------------------------------------------- the place (fix.md 34, 42)
@pytest.mark.parametrize(
    ("words", "ask", "place"),
    [
        # a city means we deliver there
        ("murzuk city", {"to_city": "Murzuk", "to_country": "LY"}, ("Murzuk", "LY", "deliver")),
        ("ship it to Doha", {"to_city": "Doha", "to_country": "Qatar"}, ("Doha", "QA", "deliver")),
        # only the country: they want it delivered, the city is asked next
        ("to Qatar please", {"to_country": "QA"}, (None, "QA", "deliver")),
        # collecting needs no city, whatever the model filled in beside it
        ("I will pick it up", {"how_delivered": "collect", "to_city": "Ajman"}, (None, None, "collect")),
        # two places: nothing is saved, the AI asks which one
        (
            "dubai abudhabi",
            {"place_unclear": True, "to_city": "Dubai", "to_country": "AE"},
            (None, None, None),
        ),
        # a country nobody knows is no country
        ("to Murzuk", {"to_city": "Murzuk", "to_country": "Fezzan"}, ("Murzuk", None, "deliver")),
    ],
)
def test_one_place_or_none(words: str, ask: dict[str, Any], place: tuple[str | None, ...]) -> None:
    got = read(words, **ask).ask
    assert (got.to_city, got.to_country, got.how_delivered) == place


def test_only_ajman_can_mean_both_and_is_asked_once() -> None:
    """Our factory is there: "Ajman" may mean collecting it, or a delivery."""
    ajman = {"to_city": "Ajman", "to_country": "AE"}
    assert read("Ajman", **ajman).ask.how_delivered is None  # which of the two is asked
    asked = {"asked_once": frozenset({Phrase.NEXT_AJMAN})}
    assert read("Ajman", ctx=asked, **ajman).ask.how_delivered == "deliver"  # asked once, never again
    order = quoted().order
    assert order is not None
    delivered = quoted(order=order.model_copy(update={"collect": False, "city": "Dubai"}))
    assert read("Ajman", deal=delivered, **ajman).ask.how_delivered == "deliver"  # it is delivered anyway
    assert read("deliver it to Ajman", how_delivered="deliver", **ajman).ask.how_delivered == "deliver"


# ---------------------------------------------------------------- the date (fix.md 29)
def test_a_date_without_a_year_is_the_next_one() -> None:
    today = datetime.now(buyer_zone(quoted())).date()
    past = today - timedelta(days=40)
    if past.year == today.year:
        got = read("change the date", needed_by=past).ask.needed_by
        assert got is not None and got.year == today.year + 1
    assert read(f"by {past.isoformat()}", needed_by=past).ask.needed_by == past  # their own year stays
    assert read("20 january", needed_by=date(2031, 1, 20)).ask.needed_by == date(2031, 1, 20)


# ---------------------------------------------------------------- the price
def test_a_price_nobody_wrote_never_reaches_the_crm() -> None:
    assert read("too expensive", intent="counter", ask_unit_price=D(110)).ask.ask_unit_price is None
    assert read("AED 110 please", intent="counter", ask_unit_price=D(110)).ask.ask_unit_price == D(110)
    # they insist on what they wrote before
    insists = read("no, that is my final price", "110 or nothing", intent="counter", ask_unit_price=D(110))
    assert insists.ask.ask_unit_price == D(110)


def test_a_price_in_other_money_is_never_compared_with_ours() -> None:
    got = read("1400 inr", intent="counter", ask_unit_price=D(1400), currency="INR")
    assert got.other_money == "INR" and got.ask.ask_unit_price is None
    assert read("110 aed", intent="counter", ask_unit_price=D(110)).other_money is None


def test_a_total_becomes_the_price_of_one_unit() -> None:
    """For the quantity they name, else for the one discussed now."""
    assert read("11000 for all", intent="counter", ask_total=D(11_000)).ask.ask_unit_price == D(110)
    both = read("200 units for 20000", intent="counter", ask_total=D(20_000), ask_quantity=D(200))
    assert both.ask.ask_unit_price == D(100)
    two = read("2000 for all", deal=quoted_two(), intent="counter", ask_total=D(2000))
    assert two.ask.ask_unit_price is None  # nobody guesses how it splits over the lines


def test_a_price_per_piece_is_our_price_per_unit() -> None:
    got = read("0.20 per piece", intent="counter", ask_unit_price=D("0.20"), price_per="piece")
    assert got.ask.ask_unit_price == D(100)  # 500 pcs a unit


# ---------------------------------------------------------------- the quantity
def test_a_quantity_the_buyer_did_not_write_is_marked() -> None:
    """ "5 more" was worked out by the model: on a locked order it is no clear request to open it."""
    assert read("5 more units", ask_quantity=D(105), quantity_in="unit").worked_out
    assert not read("make it 105 units", ask_quantity=D(105), quantity_in="unit").worked_out
    assert not read("yes, all of it", intent="accept", ask_quantity=D(100)).worked_out  # our own figure


def test_the_same_quantity_on_every_line_changes_nothing() -> None:
    same = read("ok for 12 units each", deal=quoted_two(), intent="accept", ask_quantity=D(12))
    assert same.ask.ask_quantity is None and same.by_hand is None
    other = read("20 units", deal=quoted_two(), ask_quantity=D(20), quantity_in="unit")
    assert other.ask.ask_quantity == D(20)  # which line is asked, never guessed


@pytest.mark.parametrize(
    ("words", "deal", "ask"),
    [
        ("no lids", quoted_two(), {"change_lines": [LineAsk(line=2, quantity=D(0))]}),
        ("20000 pcs", quoted_two(), {"ask_quantity": D(20_000), "quantity_in": "piece"}),  # which unit?
        ("5 cartons", quoted(), {"ask_quantity": D(5), "quantity_in": "carton"}),  # nobody counted a carton
    ],
)
def test_a_quantity_only_a_person_may_take_keeps_the_rest(
    words: str, deal: DealContext, ask: dict[str, Any]
) -> None:
    got = read(words, deal=deal, needed_by=date(2031, 1, 20), to_city="Dubai", **ask)
    assert got.by_hand == "quantity" and not got.ask.names_quantity
    assert got.ask.needed_by == date(2031, 1, 20) and got.ask.to_city == "Dubai"  # these are saved at once


# ---------------------------------------------------------------- what else the message says
def test_a_payment_filed_as_a_change_is_the_payment_part() -> None:
    alone = read("can I pay half later", change_type="payment", requested="pay half later").ask
    assert (alone.intent, alone.payment, alone.change_type) == ("other", "pay half later", None)
    both = read(
        "make it 120 and I pay half later", change_type="payment", payment="half later", ask_quantity=D(120)
    )
    assert (both.ask.intent, both.ask.payment, both.ask.ask_quantity) == ("change", "half later", D(120))


@pytest.mark.parametrize(
    ("intent", "question", "answered"),
    [
        ("question", None, "no, leave it. When do you deliver?"),  # the whole message goes to the answer
        ("question", "When do you deliver?", "When do you deliver?"),
        ("other", None, "no, leave it. When do you deliver?"),
        ("closing", None, None),  # "no, keep it. Thanks!"
        ("overview", None, None),
    ],
)
def test_a_change_taken_back_beside_something_else_counts(
    intent: Any, question: str | None, answered: str | None
) -> None:
    text = "no, leave it. When do you deliver?"
    got = read(text, intent=intent, keep_as_sent=True, other_question=question).ask
    assert (got.intent, got.keep_as_sent, got.other_question) == ("change", True, answered)


def test_a_stop_stays_a_stop() -> None:
    """§8.1: "no, leave it, and stop writing to me"."""
    assert read("no, and stop writing to me", intent="stop", keep_as_sent=True).ask.intent == "stop"
