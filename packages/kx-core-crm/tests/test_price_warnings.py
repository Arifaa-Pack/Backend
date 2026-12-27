"""27 Dec (live test): a price list that makes a bigger order dearer, or leaves quantities without a price, says
so beside the tier; dollars are in whole cents."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

from kx.crm.pricing.price_list import PriceTier, TierPrice, convert_tier, list_line, tier_warnings

A, B, C = (uuid.UUID(int=i) for i in (1, 2, 3))


def _tier(i: uuid.UUID, lo: str, hi: str | None, price: str, least: str | None = None) -> PriceTier:
    return PriceTier(i, D(lo), None if hi is None else D(hi), D(price), None if least is None else D(least))


def test_a_good_price_list_has_no_warning() -> None:
    rows = [_tier(B, "51", None, "90", "80"), _tier(A, "10", "50", "100", "90")]
    assert tier_warnings(rows, moq=D(10)) == {}
    assert tier_warnings([]) == {}


def test_a_bigger_quantity_that_costs_more_is_said_beside_its_tier() -> None:
    foil = [_tier(A, "1", "500", "40", "35"), _tier(B, "501", None, "5555", "5000")]
    assert tier_warnings(foil, unit="kg") == {
        B: "a bigger order costs more: AED 5555.00 per kg, against AED 40.00 for 1 kg"
    }
    least = [_tier(A, "1", "500", "40", "35"), _tier(B, "501", None, "39", "36")]
    assert "minimum is higher" in tier_warnings(least)[B]


def test_quantities_without_a_price_are_named() -> None:
    rows = [_tier(A, "10", "50", "100"), _tier(B, "100", "200", "90"), _tier(C, "201", "500", "80")]
    assert tier_warnings(rows, moq=D(5)) == {
        A: "no price for 5 to 9 units, which the minimum order allows",
        B: "no price for 51 to 99 units",
        C: "no price above 500 units: a bigger order waits for the salesperson and the manager",
    }


def test_a_dollar_price_is_in_whole_cents_and_a_price_per_piece_keeps_its_places() -> None:
    rate = D("3.6725")
    unit = convert_tier(TierPrice(D("1400"), D("1399.99"), A), rate)
    assert unit.list_price == D("381.21") and unit.min_price == D("381.21")  # never above the list price
    assert list_line(TierPrice(D("1400"), None, A), D(12), rate).line_total == D("4574.52")
    piece = convert_tier(TierPrice(D("0.2278"), D("0.2"), A), rate)
    assert piece.list_price == D("0.062029") and piece.min_price == D("0.054459")
