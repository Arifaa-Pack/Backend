"""Step 11 of the 16 Dec build plan (WP-H12b), the pure parts: the quotation's terms (#219), the plain-words
Requirement Summary (#286), the price-list preview's comparison (#212) and the mock bank details (#219)."""

from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from kx.crm._shared.settings import BusinessSettings
from kx.crm.pricing.price_list import PriceTier
from kx.crm.pricing.price_list_service import TierRow, tier_move
from kx.crm.quotes.pdf import (
    Letterhead,
    QuoteRenderer,
    SummaryDocument,
    SummaryLine,
    placeholder_fields,
    plain_spec,
)
from kx.crm.quotes.terms import clauses_for, terms_language


# ---------------------------------------------------------------- #219 the quotation's terms
def test_the_validity_line_prints_only_on_a_quotation_with_an_end_date() -> None:
    """#129-#131 / #219: a list-price quotation has no end date, so no "valid for 7 days" line."""
    listed = clauses_for("en", 7, True, dated=False)
    assert not any("valid for" in c for c in listed)
    assert listed == [
        "Delivery dates are estimates and are confirmed by our team when the order is placed.",
        "Ex works (EXW) factory; freight can be quoted separately.",
    ]
    negotiated = clauses_for("en", 7, False, dated=True, extra="Goods remain ours until paid in full.")
    assert negotiated[0] == "Prices are valid for 7 days from the quotation date."
    assert negotiated[-1] == "Goods remain ours until paid in full." and len(negotiated) == 3
    assert clauses_for("ar", 7, False, dated=True)[0] == "الأسعار صالحة لمدة 7 أيام من تاريخ عرض السعر."


def test_the_quotation_prints_in_english_or_arabic() -> None:
    assert [terms_language(x) for x in ("ar", "ar-AE", "en", "hi", None)] == ["ar", "ar", "en", "en", "en"]


def test_the_extra_terms_are_english_and_arabic_without_amounts() -> None:
    s = BusinessSettings.model_validate({"quote.extra_terms": {"en": "Subject to stock.", "ar": ""}})
    assert (s.extra_terms("en"), s.extra_terms("ar")) == ("Subject to stock.", "Subject to stock.")
    assert BusinessSettings().extra_terms("en") is None  # empty: nothing printed
    with pytest.raises(ValidationError, match="amount"):
        BusinessSettings.model_validate({"quote.extra_terms": {"en": "A deposit of AED 500 is required."}})
    with pytest.raises(ValidationError, match="English"):
        BusinessSettings.model_validate({"quote.extra_terms": {"fr": "Sous réserve."}})


def test_mock_bank_details_are_placeholders_in_production() -> None:
    """#219: company.yaml's mock bank details say REPLACE; production refuses a quote until they are real."""
    lh = Letterhead(
        name="Arifa Packing & Packaging LLC",
        address="Ajman, UAE",
        trn="100000000000003",
        phone="+971 6 000 0000",
        email="sales@arifapack.com",
        bank_account_name="ARIFA PACKING & PACKAGING LLC",
        bank_name="REPLACE: Arifa's bank (mock until Arifa sends it)",
        iban="REPLACE: IBAN (mock until Arifa sends it)",
        swift="REPLACE",
    )
    assert placeholder_fields(lh) == ["bank_name", "iban", "swift"]


# ---------------------------------------------------------------- #286 the summary in plain words
def test_the_summary_shows_units_packing_and_plain_specifications() -> None:
    spec = {"printing": "2-colour logo", "carton_pcs": 320, "cartons": 25, "carton_plan": "suggested"}
    assert plain_spec({**spec, "erp_units": "8", "website_product": "8342"}) == (
        ("Printing", "2-colour logo"),
    )
    doc = SummaryDocument(
        reference="D-1",
        issued_on=date(2026, 12, 16),
        language="en",
        buyer_name="Ahmed",
        buyer_company=None,
        lines=(
            SummaryLine(
                "8342 Aluminium container",
                "8342",
                D(8000),
                "pcs",
                plain_spec(spec),
                units=D(8),
                cartons=25,
                carton_pcs=320,
            ),
        ),
        delivery_country="SA",
        delivery_city="Riyadh",
        needed_by=None,
        letterhead=Letterhead(),
    )
    html = QuoteRenderer().summary_html(doc)
    assert "8 units (8,000 pcs)" in html and "Packing: 25 cartons of 320 pcs" in html
    for key in ("carton_pcs", "carton_plan", "erp_units", "carton_source"):
        assert key not in html
    arabic = QuoteRenderer().summary_html(dataclasses.replace(doc, language="ar"))
    assert "التعبئة: 25 كرتونة" in arabic


# ---------------------------------------------------------------- #212 the preview's comparison
def test_each_uploaded_tier_is_compared_with_todays_price_for_the_same_quantity() -> None:
    today = (
        PriceTier(None, D(5_000), D(9_999), D("0.32"), D("0.29")),
        PriceTier(None, D(10_000), None, D("0.28"), D("0.255")),
    )
    rise = tier_move(TierRow(2, "ALC", D(10_000), None, D("0.29"), D("0.26")), today, D(30))
    assert (rise.old_price, rise.new_price, rise.move_pct, rise.big) == (
        D("0.28"),
        D("0.29"),
        D("3.6"),
        False,
    )
    jump = tier_move(TierRow(3, "ALC", D(5_000), D(9_999), D("0.45"), None), today, D(30))
    assert (jump.move_pct, jump.big) == (D("40.6"), True)
    new = tier_move(TierRow(4, "ALC", D(1_000), D(4_999), D("0.40"), None), today, D(30))
    assert (new.old_price, new.move_pct, new.big) == (None, None, False)  # a new band: nothing to compare


def test_the_summary_packing_is_counted_in_units() -> None:
    """#284 (16 Dec): "Packing: 25 cartons of 20 units" once the carton plan is in units."""
    line = SummaryLine(
        "8342 Aluminium container",
        "8342",
        D(500_000),
        "pcs",
        (),
        units=D(500),
        cartons=25,
        carton_pcs=20_000,
        carton_units=D(20),
    )
    doc = SummaryDocument(
        reference="D-2",
        issued_on=date(2026, 12, 16),
        language="en",
        buyer_name="Ahmed",
        buyer_company=None,
        lines=(line,),
        delivery_country="AE",
        delivery_city=None,
        needed_by=None,
        letterhead=Letterhead(),
    )
    html = QuoteRenderer().summary_html(doc)
    assert "500 units (500,000 pcs)" in html and "Packing: 25 cartons of 20 units" in html
