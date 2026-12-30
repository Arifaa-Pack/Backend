"""28 Dec (Hamthan, fix.md 28, 37): "one fixed summary layout, filled by the system. The AI writes only the
friendly first line."

The same rows before the first quotation (no price), before the final one and in an overview; every line above
them names exactly what changed, a date with its day, month and year (29, 31).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest

from kx.agents.roles.registry import DefaultPromptStore
from kx.agents.runtime.order_summary import (
    Summary,
    above,
    asked_for_yes,
    first_name,
    in_words,
    names_all,
    new_values,
    with_line,
)
from kx.agents.testing import make_deal
from kx.core.contracts import Changed, DealContext, DealStage, OrderChangeResult, OrderLineView, OrderView

PROMPTS = DefaultPromptStore()
JAN_9 = date(2027, 1, 9)
POTS = OrderLineView(
    description="6586 Aluminium Platter (6586-01-ARF-1X100-PCS)",
    quantity=D(3),
    unit="units",
    pieces_per_unit=100,
    unit_price=D("21.000000"),
    line_total=D("63.00"),
    line_no=1,
)
FILM = OrderLineView(
    description="Cling film",
    quantity=D(60),
    unit="kg",
    unit_price=D("322.50"),
    line_total=D("19350.00"),
    line_no=2,
)
UNITS = Changed(field="quantity", now="3 units (300 pcs)", was="2 units (200 pcs)", line_no=1)
DATE = Changed(field="delivery_date", now="9 January 2027", was="20 January 2027", day=JAN_9)
PLACE = Changed(field="delivery_place", now="Salem, India")
ASKED = "the price they asked for: AED 18.00 per unit of 100 pcs for 3 units (300 pcs)"


def order(*lines: OrderLineView, **update: Any) -> OrderView:
    """The platters to Salem by 9 January, as agreed for the final quotation."""
    mine = lines or (POTS,)
    return OrderView(
        kind="final",
        lines=mine,
        currency="AED",
        subtotal=sum((ln.line_total or D(0) for ln in mine), D(0)),
        needed_by=JAN_9,
        delivery_time="by 9 January 2027",
        from_buyer=True,
        city="Salem",
        country="IN",
        collect=False,
        incoterm="EXW",
        complete=True,
    ).model_copy(update=update)


def deal(**update: Any) -> DealContext:
    return make_deal(DealStage.NEGOTIATION).model_copy(update={"salesperson_name": "Sara", **update})


def summary(language: str = "en", channel: str = "telegram") -> Summary:
    return Summary.of(PROMPTS, language, deal(), channel)


# ---------------------------------------------------------------- the rows
def test_the_agreed_terms_before_the_final_quotation() -> None:
    assert summary().block(order(), ask=True) == (
        "3 units (300 pcs) of 6586 Aluminium Platter (6586-01-ARF-1X100-PCS)\n"
        "Unit price: AED 21.00 per unit of 100 pcs\n"
        "Total before VAT: AED 63.00\n"
        "Delivery by 9 January 2027\n"
        "Price ex-works our Ajman factory (EXW). Delivery to Salem, India is arranged and quoted separately by "
        "our salesperson.\n\n"
        "Can you confirm these terms with a clear yes, so I can get your final quotation ready?"
    )


def test_the_summary_before_the_first_quotation_has_no_price() -> None:
    bare = POTS.model_copy(update={"unit_price": None, "line_total": None})
    first = order(bare, kind="first", subtotal=None, delivery_time=None, incoterm=None)
    assert summary().block(first, ask=True) == (
        "3 units (300 pcs) of 6586 Aluminium Platter (6586-01-ARF-1X100-PCS)\n"
        "Delivery to: Salem, India\n"
        "Needed by: 9 January 2027\n\n"
        "Is everything correct, so our team can prepare your quotation?"
    )
    collected = summary().rows(first.model_copy(update={"collect": True, "city": None, "country": None}))
    assert collected[1] == "You collect the order from our Ajman factory."


def test_several_products_are_numbered_and_a_price_that_waits_is_said_below() -> None:
    unpriced = FILM.model_copy(update={"unit_price": None, "line_total": None})
    open_ = order(
        POTS, unpriced, subtotal=None, complete=False, waiting=("our price for 60 kg of Cling film",)
    )
    shown = summary().block(open_, ask=False).splitlines()
    assert shown[0].startswith("1. 3 units (300 pcs) of") and shown[2] == "2. 60 kg of Cling film"
    assert shown[-1] == "Waiting for our team: our price for 60 kg of Cling film" and "?" not in shown[-1]
    assert not any("Total" in row for row in shown)  # not known yet


@pytest.mark.parametrize(
    ("update", "rows"),
    [
        (
            {"incoterm": "CIF", "collect": None, "delivery_time": "4-6 weeks", "needed_by": None},
            ["Delivery: 4-6 weeks", "Price terms: CIF", "Delivery to: Salem, India"],
        ),
        (
            {"collect": True, "city": None, "country": None},
            [
                "Delivery by 9 January 2027",
                "Price ex-works our Ajman factory (EXW). You collect the order from our Ajman factory.",
            ],
        ),
        (  # #322: our salesperson priced the freight, so nothing is quoted separately any more
            {"freight": D(120), "subtotal": D(183)},
            [
                "Freight: AED 120.00",
                "Total before VAT: AED 183.00",
                "Delivery by 9 January 2027",
                "Price ex-works our Ajman factory (EXW).",
                "Delivery to: Salem, India",
            ],
        ),
        ({"city": None, "country": None}, ["Price ex-works our Ajman factory (EXW)."]),
    ],
)
def test_how_the_order_gets_to_them(update: dict[str, Any], rows: list[str]) -> None:
    assert summary().rows(order(**update))[-len(rows) :] == rows


def test_on_a_call_it_is_spoken_in_sentences_without_the_codes() -> None:
    said = summary(channel="phone").block(order(), ask=True)
    assert "\n" not in said and "6586-01-ARF" not in said
    assert said.startswith("3 units (300 pcs) of 6586 Aluminium Platter. Unit price: AED 21.00 per unit of")


def test_the_contact_details_stand_under_the_rows_with_the_one_question() -> None:
    parts = summary().block(order(), ask=True, beside=("Name: Rizu", "Email: r@example.com")).split("\n\n")
    assert parts[1] == "Name: Rizu\nEmail: r@example.com" and parts[2].endswith("?") and len(parts) == 3


def test_arabic_has_its_own_words_and_every_other_language_its_figures() -> None:
    arabic = summary("ar").block(order(), ask=True)
    assert "3 وحدات (300 قطعة) من 6586" in arabic and "21.00 AED للوحدة (100 قطعة)" in arabic
    assert "9 يناير 2027" in arabic and "units" not in arabic and "pcs)" not in arabic.replace("PCS)", "")
    for language in ("hi", "ta", "zh", "si"):
        shown = summary(language).block(order(), ask=True)
        assert "AED 21.00" in shown and "AED 63.00" in shown and "Total before VAT" not in shown


# ---------------------------------------------------------------- the line above it
def test_our_line_names_everything_that_changed() -> None:
    assert summary().changed((UNITS, DATE, PLACE), order()) == (
        "Done, Omar! I changed the quantity from 2 to 3 units, the delivery date to 9 January 2027 and the "
        "delivery place to Salem, India. Here are the updated terms:"
    )
    several = summary().changed((UNITS,), order(POTS, FILM))
    assert "the quantity of 6586 Aluminium Platter from 2 to 3 units" in several  # which of them
    assert summary().changed((), order()) == "Great, Omar! Here are the agreed terms:"


def test_a_change_that_goes_to_a_person_is_noted_with_the_full_date() -> None:
    """fix.md 29, 31: "Noted for next Saturday" left open which Saturday we had saved."""
    assert summary().noted((UNITS, DATE), order()) == (
        "Noted, Omar: 3 units (300 pcs) instead of 2 units (200 pcs), delivery by Saturday 9 January 2027."
    )
    collect = Changed(field="collection", now="collection from our factory")
    assert summary().noted((collect,), order()) == "Noted, Omar: you collect it from our Ajman factory."
    deliver = Changed(field="collection", now="delivery")
    assert summary().noted((PLACE, deliver), order()) == "Noted, Omar: delivery to Salem, India."  # said once
    price = Changed(field="unit_price", now="AED 354.00 per unit", was="AED 365.00 per unit")
    dearer = summary("ar").changed((price,), order())
    assert "354.00 AED لكل وحدة" in dearer and "AED 354.00" not in dearer  # as every row says it
    arabic = summary("ar").changed((UNITS, DATE, PLACE), order())
    assert "الكمية من 2 إلى 3 وحدات، تاريخ التسليم إلى 9 يناير 2027 ومكان التسليم إلى" in arabic


@pytest.mark.parametrize(
    ("kind", "then"),
    [
        ("revision", "Sara from our sales team is updating your quotation with this and will send it to you"),
        (
            "person",
            "Sara from our sales team will check the price for this and send you an updated quotation",
        ),
        (
            "noted",
            "You asked for AED 18.00 per unit of 100 pcs for 3 units (300 pcs), and our price for that",
        ),
    ],
)
def test_who_has_the_change_now(kind: Any, then: str) -> None:
    result = OrderChangeResult(kind=kind, text="", changed=(UNITS,))
    told = summary().told(result, deal(order=order(waiting=(ASKED,), complete=False)))
    assert told.startswith(f"Noted, Omar: 3 units (300 pcs) instead of 2 units (200 pcs). {then}")


def test_what_they_asked_beside_our_own_price() -> None:
    """fix.md 16: "why 301, I asked for 300" got only the waiting line."""
    asked = summary().price_asked(order(waiting=(ASKED,)))
    assert asked == (
        "You asked for AED 18.00 per unit of 100 pcs for 3 units (300 pcs), and our price for that is AED 21.00 "
        "per unit of 100 pcs. Our team is checking your price now and will get back to you as soon as possible."
    )
    assert summary().price_asked(order(waiting=("a better price",))) is None  # they named no figure
    bare = POTS.model_copy(update={"unit_price": None})
    assert summary().price_asked(order(bare, waiting=(ASKED,))) is None  # our price is not known


def test_the_thank_you_after_their_yes() -> None:
    assert summary().confirmed([POTS.description, FILM.description], "Sara", "D-1001") == (
        "Thank you, Omar! Your final quotation for 6586 Aluminium Platter and Cling film is being prepared, and "
        "Sara from our sales team will send it to you shortly. Your enquiry reference ID is D-1001."
    )


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("Rohi Kumar", "Rohi"),
        ("rizu", "rizu"),
        ("Abdul Rahman", "Abdul Rahman"),
        ("Dr. Khan", "Dr. Khan"),
        ("", None),
        (None, None),
    ],
)
def test_the_buyer_is_called_by_their_first_name(name: str | None, said: str | None) -> None:
    assert first_name(name) == said


# ---------------------------------------------------------------- the AI's own words above it
def test_the_ais_own_line_stands_when_it_names_every_new_value() -> None:
    ours, values = "Done, Omar! I changed ...", new_values((UNITS, DATE, PLACE))
    assert values == ("3 units (300 pcs)", "9 January 2027")  # a place has no figure to look for
    good = "All set, 3 units for you by 9 January! Shall I go on?"
    assert above(good, ours, values) == "All set, 3 units for you by 9 January!"  # the summary asks
    assert above("I have updated that.", ours, values) == ours
    answer = (
        "Yes, our platters are oven safe and come in packs of 100. The lid fits tightly, and the platter keeps "
        "its shape when it is hot, so your guests can take the food home in it without any trouble."
    )
    assert above(answer, ours, values) == f"{answer}\n\n{ours}"  # an answer to something else is not lost
    assert with_line("They are oven safe. Anything else?", ours) == f"They are oven safe.\n\n{ours}"


def test_a_figure_counts_however_it_is_written() -> None:
    assert names_all("60,000 pieces it is", ("60000 pcs",))
    assert not names_all("6 units", ("60 units",))


# ---------------------------------------------------------------- for the AI
def test_the_order_in_words_never_shows_a_price_where_none_belongs() -> None:
    open_ = order(POTS, FILM, waiting=(ASKED,), complete=False)
    told = in_words(open_)
    assert "1. 3 units (300 pcs) of 6586" in told and "2. 60 kg of Cling film at AED 322.50 per kg" in told
    assert "needed by Saturday 9 January 2027; delivery to Salem, India" in told and "AED 18.00" in told
    quiet = in_words(open_, prices=False)
    assert "AED" not in quiet and quiet.endswith("waiting for our team: the price they asked for")


@pytest.mark.parametrize("language", ["en", "ar", "hi", "ta", "zh", "si"])
@pytest.mark.parametrize("kind", ["first", "final"])
def test_our_question_is_known_again_in_every_language(language: str, kind: Any) -> None:
    text = f"Hi!\n\n{summary(language).block(order(kind=kind), ask=True)}"
    assert asked_for_yes(text, PROMPTS, first=kind == "first")
    assert not asked_for_yes(text, PROMPTS, first=kind != "first")
