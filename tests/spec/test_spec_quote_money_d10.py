"""D72 (WP-D10; OPEN_QUESTIONS #6, #8, #114): the quote's currency, line totals that add up, whole cartons."""

from __future__ import annotations

from decimal import ROUND_HALF_UP
from decimal import Decimal as D

from hypothesis import given
from hypothesis import strategies as st

from kx.core.currencies import COUNTRY_CURRENCY, currency_of
from kx.crm._shared.settings import parse_settings
from kx.crm.pricing.price_list import TierPrice, list_line
from kx.crm.pricing.service import cartons_up


def test_the_country_sets_the_currency_and_the_manager_may_override_one() -> None:
    """#6: the delivery country's own currency; AED with no country."""
    assert (currency_of("sa"), currency_of("DE"), currency_of("IN"), currency_of(None)) == (
        "SAR",
        "EUR",
        "INR",
        None,
    )
    assert len(COUNTRY_CURRENCY) >= 240 and all(
        len(c) == 3 and c.isupper() for c in COUNTRY_CURRENCY.values()
    )
    s = parse_settings({"quote.currency_by_country": {"SA": "USD"}})
    assert (s.quote_currency("SA"), s.quote_currency("QA"), s.quote_currency(None)) == ("USD", "QAR", "AED")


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
def test_quantities_round_up_to_whole_cartons(pieces: int, per: int) -> None:
    """#114: '50,200 pcs' with 500 per carton is quoted as 101 cartons = 50,500 pcs."""
    q = cartons_up(D(pieces), per)
    assert q % per == 0 and D(pieces) <= q < D(pieces) + per
    assert cartons_up(D(pieces), None) == D(pieces)
