"""SPEC for v1 price-list pricing (the SRS §10, §11.1, §12, §23; V1_CHANGE_PLAN D6, D7, WP2).

Expected values are the worked examples of the business flow, verbatim:
* §11.1   50,000 pcs at AED 0.25 = 12,500.00; VAT 5% = 625.00; total 13,125.00; export in USD at 3.6725
          = 3,403.68
* §12.2   the quantity rules on every buyer counter-offer (27 Dec: the price moves themselves are in
          test_spec_price_moves_27dec.py)
* §23     scenario 2 (the SRS moved in 4 decimals to 0.2367; whole fils since #151: 70,000 x 0.23 =
          16,100.00; 2 moves; 8.0 % discount; quantity +40 %)
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest

from kx.core.contracts import CounterVerdictKind
from kx.core.money import display
from kx.crm.pricing.engine import evaluate_range_counter, quote_totals
from kx.crm.pricing.price_list import (
    PriceTier,
    TierPrice,
    convert_tier,
    discount_from_list_pct,
    list_line,
    min_price_for,
    resolve_tier,
)
from kx.crm.pricing.types import RangeState

T1, T2, T3 = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=3)
# §23 price list: ALC-750-L
TIERS = (
    PriceTier(T1, D(5_000), D(9_999), D("0.32"), D("0.29")),
    PriceTier(T2, D(10_000), D(49_999), D("0.28"), D("0.255")),
    PriceTier(T3, D(50_000), None, D("0.25"), D("0.23")),
)


def state(used: int, offer: D, qty: D = D(50_000), low: int = 0, tier: uuid.UUID | None = T3) -> RangeState:
    return RangeState(
        floor=D("0.23"),
        max_moves=6,
        moves_used=used,
        current_offer=offer,
        base_quantity=qty,
        low_ask_count=low,
        tier_id=tier,
    )


# ---------------------------------------------------------------- §10 tiers and minimum
@pytest.mark.parametrize(
    ("qty", "tier", "list_price"),
    [
        (5_000, T1, "0.32"),
        (9_999, T1, "0.32"),
        (10_000, T2, "0.28"),
        (49_999, T2, "0.28"),
        (50_000, T3, "0.25"),
        (1_000_000, T3, "0.25"),
    ],
)
def test_resolve_tier_picks_the_tier_containing_the_quantity(
    qty: int, tier: uuid.UUID, list_price: str
) -> None:
    got = resolve_tier(TIERS, D(qty))
    assert (got.tier_id, got.list_price) == (tier, D(list_price))


@pytest.mark.parametrize("qty", ["4999", "9999.5", "0"])
def test_quantity_outside_the_tiers_raises_lookup_error(qty: str) -> None:
    """Below the MOQ or between tiers: the caller turns this into a change request (D12)."""
    with pytest.raises(LookupError):
        resolve_tier(TIERS, D(qty))


def test_min_price_per_product_wins_over_the_category_percentage() -> None:
    tier = resolve_tier(TIERS, D(50_000))
    assert min_price_for(tier, D(8)) == D("0.23")
    no_floor = TierPrice(list_price=D("0.25"), min_price=None, tier_id=T3)
    assert min_price_for(no_floor, D(8)) == D("0.23")  # "Aluminium: 8 % below list" (§10)
    assert min_price_for(no_floor, D("7.5")) == D("0.23125")


def test_no_minimum_anywhere_means_no_room_to_negotiate() -> None:
    """Not written down: with neither a tier minimum nor a category % the floor is the list price, so the AI
    can never discount (safe default, docs/OPEN_QUESTIONS.md)."""
    assert min_price_for(TierPrice(D("0.25"), None, None), None) == D("0.25")


def test_category_minimum_is_rounded_up_never_below_the_true_floor() -> None:
    assert min_price_for(TierPrice(D("0.333333"), None, None), D(10)) == D("0.300000")
    assert min_price_for(TierPrice(D("0.123457"), None, None), D(10)) == D("0.111112")  # 0.1111113 -> up


# ---------------------------------------------------------------- §11.1 the quote
def test_example_dubai_with_vat() -> None:
    line = list_line(resolve_tier(TIERS, D(50_000)), D(50_000))
    assert (line.unit_price, line.line_total) == (D("0.25"), D("12500.0000"))
    totals = quote_totals([line.line_total], D(5))
    assert (
        display(totals.subtotal, "AED"),
        display(totals.vat_amount, "AED"),
        display(totals.total, "AED"),
    ) == (
        D("12500.00"),
        D("625.00"),
        D("13125.00"),
    )


def test_example_riyadh_export_in_usd_at_the_printed_rate() -> None:
    line = list_line(resolve_tier(TIERS, D(50_000)), D(50_000), fx_to_aed=D("3.6725"))
    totals = quote_totals([line.line_total], D(0))
    # #8 (1 Dec): the line is the printed unit price x quantity, so the buyer's figures add up
    assert display(totals.total, "USD") == D("3403.70")
    assert line.unit_price == D("0.068074")  # 0.25 / 3.6725 at 6 dp
    assert line.line_total_aed.quantize(D("0.01")) == D("12500.09")  # the AED reference at the printed rate


def test_negotiation_range_converts_at_the_same_rate_and_the_floor_rounds_up() -> None:
    usd = convert_tier(resolve_tier(TIERS, D(50_000)), D("3.6725"))
    assert usd.list_price == D("0.068074")
    assert usd.min_price == D("0.062628")  # 0.23 / 3.6725 = 0.0626276... rounded UP
    assert usd.min_price * D("3.6725") >= D("0.23")


# ---------------------------------------------------------------- §12.2 rules 1-5
def test_rule1_ask_at_or_above_the_offer_is_accepted_at_the_offer() -> None:
    v = evaluate_range_counter(state(1, D("0.2433")), D("0.26"), None)
    assert (v.kind, v.offer_unit_price, v.concessions_left) == (CounterVerdictKind.ACCEPT, D("0.2433"), 5)


# rules 2-4 (27 Dec: one to six moves, counter once, then agree): test_spec_price_moves_27dec.py
def test_rule5_quantity_into_another_tier_requotes_for_approval() -> None:
    s = state(0, D("0.28"), qty=D(20_000), tier=T2)
    v = evaluate_range_counter(s, D("0.24"), D(50_000), tiers=TIERS)
    assert (v.kind, v.offer_unit_price, v.requires_approval, v.reason) == (
        CounterVerdictKind.REQUOTE,
        D("0.25"),
        True,
        "tier_change",
    )


def test_quantity_outside_the_tiers_becomes_a_change_request() -> None:
    v = evaluate_range_counter(state(0, D("0.25")), D("0.24"), D(3_000), tiers=TIERS)
    assert (v.kind, v.offer_unit_price, v.reason) == (
        CounterVerdictKind.CHANGE_REQUEST,
        None,
        "quantity_outside_tiers",
    )


def test_same_tier_quantity_change_stays_in_the_negotiation() -> None:
    v = evaluate_range_counter(state(0, D("0.25")), D("0.23"), D(70_000), tiers=TIERS)
    assert (v.kind, v.offer_unit_price) == (CounterVerdictKind.COUNTER, D("0.24"))  # half of the gap


# ---------------------------------------------------------------- §23 scenario 2, end to end on the engine
def test_scenario_2_riyadh_distributor() -> None:
    s = state(0, D("0.25"))
    v1 = evaluate_range_counter(s, D("0.21"), None, tiers=TIERS)  # "Too high, 0.21?" (below min, 1st time)
    assert (v1.kind, v1.offer_unit_price, v1.reason) == (
        CounterVerdictKind.COUNTER,
        D("0.24"),
        "ask_for_quantity",
    )
    s = state(1, D("0.24"), low=1)
    v2 = evaluate_range_counter(s, D("0.23"), D(70_000), tiers=TIERS)  # "70,000 at 0.23"
    assert (v2.kind, v2.offer_unit_price, v2.traded_for) == (
        CounterVerdictKind.ACCEPT,  # one fils lower is their price: agreed, no further round
        D("0.23"),
        "quantity_increase",
    )
    final = list_line(TierPrice(D("0.23"), None, T3), D(70_000))
    assert display(final.line_total, "AED") == D("16100.00")
    assert discount_from_list_pct(D("0.25"), D("0.23")).quantize(D("0.1")) == D("8.0")
    assert (D(70_000) - D(50_000)) / D(50_000) * 100 == 40


# ---------------------------------------------------------------- speed
@pytest.mark.bench
def test_bench_evaluate_range_counter(benchmark) -> None:  # type: ignore[no-untyped-def]
    benchmark(evaluate_range_counter, state(1, D("0.2433")), D("0.23"), D(70_000), tiers=TIERS)


@pytest.mark.bench
def test_bench_resolve_tier(benchmark) -> None:  # type: ignore[no-untyped-def]
    benchmark(resolve_tier, TIERS, D(70_000))
