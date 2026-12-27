"""D72 (WP-D10; OPEN_QUESTIONS #6, #8, #114): the quote's currency, line totals that add up, whole cartons."""

from __future__ import annotations

from decimal import ROUND_HALF_UP
from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.errors import RuleViolation
from kx.crm._shared.settings import parse_settings
from kx.crm.pricing.price_list import TierPrice, list_line
from kx.crm.pricing.units import in_pieces, quantity_in_unit, units_label


def test_quotations_are_in_aed_and_dollars_only_when_asked() -> None:
    """27 Dec (replaces #6): AED for every country; US dollars when the buyer asked for another currency, or
    for a country the manager maps to them. Nothing is ever quoted in a third currency."""
    s = parse_settings({"quote.currency_by_country": {"US": "USD"}})
    assert [s.quote_currency(c) for c in ("IN", "SA", "US", None)] == ["AED", "AED", "USD", "AED"]
    assert (s.quote_currency("IN", "USD"), s.quote_currency("IN", "INR")) == ("USD", "AED")
    with pytest.raises(RuleViolation):
        parse_settings({"quote.currency_by_country": {"IN": "INR"}})


def test_the_worked_example_of_8() -> None:
    """AED 0.25 x 50,000 at 3.6725: USD 0.068074 / pc, line USD 3,403.70, AED 12,500.09 for reference."""
    line = list_line(TierPrice(D("0.25"), D("0.23"), None), D(50_000), D("3.6725"))
    assert (line.unit_price, line.line_total) == (D("0.068074"), D("3403.7000"))
    assert line.line_total_aed.quantize(D("0.01")) == D("12500.09")


@given(
    unit=st.decimals(min_value=D("0.01"), max_value=D("50"), places=4),
    qty=st.integers(min_value=1, max_value=2_000_000),
    fx=st.sampled_from([D(1), D("3.6725"), D("0.97956"), D("0.04412"), D("9.5523")]),
)
def test_the_line_total_is_always_the_printed_unit_price_times_the_quantity(unit: D, qty: int, fx: D) -> None:
    line = list_line(TierPrice(unit, unit, None), D(qty), fx)
    assert line.line_total == (line.unit_price * qty).quantize(D("0.0001"), rounding=ROUND_HALF_UP)


@given(pieces=st.integers(min_value=1, max_value=10_000_000), per=st.integers(min_value=1, max_value=5_000))
def test_quantities_round_up_to_whole_units(pieces: int, per: int) -> None:
    """#114 / #362 (26 Dec): '50,200 pcs' of an item sold in units of 500 is quoted as 101 units (50,500
    pcs); an item sold loose keeps its pieces."""
    units = quantity_in_unit(D(pieces), 1, per)
    assert units == units.to_integral_value()
    assert D(pieces) <= in_pieces(units, per) < D(pieces) + per
    assert quantity_in_unit(D(pieces), 1, 1) == D(pieces)
    assert quantity_in_unit(units, per, 1) == in_pieces(units, per)  # back to pieces: exact


def test_a_line_in_units_shows_the_pieces_beside() -> None:
    """#362 Q3: "6 units (6,000 pcs)"; an item sold loose shows its pieces only."""
    assert units_label(D(6), 1000) == "6 units (6,000 pcs)"
    assert units_label(D(6000), 1) == "6,000 pcs"
    assert quantity_in_unit(D(50_200), 1, 500) == 101 and quantity_in_unit(D(3), 1000, 500) == 6
