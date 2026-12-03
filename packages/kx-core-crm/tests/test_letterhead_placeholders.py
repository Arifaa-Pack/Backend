"""CRM-18 (WP-E9): which printed letterhead fields still hold a placeholder."""

from __future__ import annotations

import dataclasses
from decimal import Decimal as D

from kx.crm.quotes.pdf import Letterhead, carton_figures, placeholder_fields

COMPLETE = Letterhead(
    name="Arifa Packing & Packaging LLC",
    address="Ajman, UAE",
    trn="100000000000003",
    phone="+971 6 000 0000",
    email="sales@arifapack.com",
)


def test_a_complete_letterhead_has_no_placeholder() -> None:
    assert placeholder_fields(COMPLETE) == []


def test_empty_required_fields_and_replace_markers_are_placeholders() -> None:
    lh = Letterhead(name="Arifa", address="REPLACE with the address", iban="REPLACE")
    assert placeholder_fields(lh) == ["address", "email", "iban", "phone", "trn"]


def test_optional_fields_are_printed_only_when_set() -> None:
    """No bank details and no team mobile (COMPLETE) is fine; real ones are fine too."""
    with_bank = dataclasses.replace(
        COMPLETE, iban="AE07 0331 2345 6789 0123 456", team_mobile="+971 50 000 0000"
    )
    assert placeholder_fields(with_bank) == []


def test_carton_figures_match_what_the_pdf_prints() -> None:
    assert carton_figures(D(50_000), D("0.25"), 500, "AED") == (D(100), D("125.00"))
    assert carton_figures(D(50_000), D("0.25"), None, "AED") == (None, None)
