"""27 Dec (the live-test list, #5-#7): inside the list and minimum prices the AI answers alone, in one to six
price moves worked out from the conversation (they replace the three equal steps of §12.1). Counter once, then
agree when the buyer holds firm; a person decides only below the minimum. D67 (#9): a bigger quantity, a repeat
order, a firm order today or another pitch earns a bigger move.
"""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.contracts import CounterVerdictKind as K
from kx.crm.pricing.engine import CONCESSION_BASES, MAX_MOVES, evaluate_range_counter, lowest_price
from kx.crm.pricing.types import RangeState

TOP, FLOOR, BASE = D("125.00"), D("115.00"), D(100)


def state(
    offer: D = TOP, *, moves: int = 0, answered: D | None = None, low: int = 0, floor: D = FLOOR
) -> RangeState:
    return RangeState(
        floor=floor,
        max_moves=MAX_MOVES,
        moves_used=moves,
        current_offer=offer,
        base_quantity=BASE,
        answered_ask=answered,
        low_ask_count=low,
    )


def test_the_first_ask_inside_the_range_is_countered_and_the_second_agreed() -> None:
    """Live test, D-2026-00084: "40,000" was inside the range and still went to the team."""
    first = evaluate_range_counter(state(), D("119.00"), None)
    assert (first.kind, first.offer_unit_price, first.traded_for) == (K.COUNTER, D("123.00"), "goodwill")
    firm = evaluate_range_counter(state(D("123.00"), moves=1, answered=D("119.00")), D("119.00"), None)
    assert (firm.kind, firm.offer_unit_price) == (K.ACCEPT, D("119.00"))


def test_a_buyer_who_comes_up_to_us_is_agreed_and_one_who_goes_down_is_countered() -> None:
    s = state(D("123.00"), moves=1, answered=D("119.00"))
    assert evaluate_range_counter(s, D("121.00"), None).kind is K.ACCEPT
    lower = evaluate_range_counter(s, D("117.00"), None)
    assert (lower.kind, lower.offer_unit_price) == (K.COUNTER, D("121.00"))


@pytest.mark.parametrize("basis", [*sorted(CONCESSION_BASES), "quantity"])
def test_what_the_buyer_gives_earns_half_of_the_gap(basis: str) -> None:
    more = basis == "quantity"
    v = evaluate_range_counter(state(), D("119.00"), D(140) if more else None, basis=None if more else basis)
    assert (v.kind, v.offer_unit_price) == (K.COUNTER, D("122.00"))
    assert v.traded_for == ("quantity_increase" if more else basis)


def test_an_unknown_basis_is_goodwill() -> None:
    v = evaluate_range_counter(state(), D("119.00"), None, basis="longer_delivery")
    assert (v.offer_unit_price, v.traded_for) == (D("123.00"), "goodwill")


def test_below_the_minimum_one_move_then_a_person() -> None:
    first = evaluate_range_counter(state(), D("100.00"), None)
    assert (first.kind, first.offer_unit_price, first.reason) == (K.COUNTER, D("121.67"), "ask_for_quantity")
    again = evaluate_range_counter(state(D("121.67"), moves=1, low=1), D("105.00"), None)
    assert (again.kind, again.offer_unit_price, again.reason) == (K.NEEDS_MANAGER, None, "below_range")
    at_floor = evaluate_range_counter(state(FLOOR, moves=2), D("105.00"), None)
    assert (at_floor.kind, at_floor.reason) == (K.NEEDS_MANAGER, "concessions_exhausted")


def test_no_figure_gets_one_small_move_then_our_offer_stands() -> None:
    first = evaluate_range_counter(state(), None, None)
    assert (first.kind, first.offer_unit_price, first.reason) == (K.COUNTER, D("123.00"), "ask_for_target")
    s = state(D("123.00"), moves=1)
    again = evaluate_range_counter(s, None, None)
    assert (again.kind, again.offer_unit_price, again.traded_for) == (K.COUNTER, D("123.00"), None)
    traded = evaluate_range_counter(s, None, None, basis="firm_order")
    assert (traded.offer_unit_price, traded.traded_for) == (D("120.33"), "firm_order")


def test_no_move_left_inside_the_range_is_agreed_never_handed_over() -> None:
    v = evaluate_range_counter(state(D("118.00"), moves=MAX_MOVES), D("116.00"), None)
    assert (v.kind, v.offer_unit_price, v.concessions_left) == (K.ACCEPT, D("116.00"), 0)


def test_an_agreed_price_has_two_decimals() -> None:
    """Live test: "9064.51898" in the read-back; a total the buyer names divides into six decimals."""
    v = evaluate_range_counter(state(D("123.00"), moves=1, answered=D(119)), D("119.123456"), None)
    assert v.offer_unit_price == D("119.12")


def test_an_item_priced_below_one_moves_in_whole_fils() -> None:
    """#151: two decimals, also where the whole range is two fils: one fils a move, then their price."""
    v = evaluate_range_counter(state(D("0.25"), floor=D("0.23")), D("0.235"), None)
    assert (v.kind, v.offer_unit_price) == (K.COUNTER, D("0.24"))
    firm = evaluate_range_counter(state(D("0.24"), floor=D("0.23"), moves=1), D("0.235"), None)
    assert (firm.kind, firm.offer_unit_price) == (K.ACCEPT, D("0.23"))  # never more than they asked


def test_the_lowest_price_is_rounded_up() -> None:
    assert lowest_price(D("115.001"), TOP) == D("115.01")
    assert lowest_price(D("0.23001"), D("0.25")) == D("0.24")
    assert lowest_price(D(130), TOP) == TOP


@given(
    offer=st.decimals(min_value=FLOOR, max_value=TOP, places=2),
    ask=st.none() | st.decimals(min_value=D("0.01"), max_value=D(150), places=4),
    moves=st.integers(min_value=0, max_value=8),
    basis=st.sampled_from([None, *sorted(CONCESSION_BASES)]),
    qty=st.sampled_from([None, BASE, D(140)]),
    low=st.integers(min_value=0, max_value=2),
    answered=st.none() | st.decimals(min_value=FLOOR, max_value=TOP, places=2),
)
def test_never_below_the_minimum_never_up_and_a_person_only_below_it(
    offer: D, ask: D | None, moves: int, basis: str | None, qty: D | None, low: int, answered: D | None
) -> None:
    v = evaluate_range_counter(state(offer, moves=moves, low=low, answered=answered), ask, qty, basis=basis)
    assert 0 <= v.concessions_left <= MAX_MOVES
    if v.offer_unit_price is None:
        assert v.kind is K.NEEDS_MANAGER
        assert ask is not None and ask < FLOOR
        return
    assert v.offer_unit_price >= FLOOR
    assert v.offer_unit_price <= offer


@given(ask=st.decimals(min_value=FLOOR, max_value=TOP, places=2), qty=st.sampled_from([None, D(140)]))
def test_a_firm_buyer_inside_the_range_always_gets_their_price(ask: D, qty: D | None) -> None:
    """Whatever they ask inside the range: at most one offer of ours, then theirs, never a person."""
    first = evaluate_range_counter(state(), ask, qty)
    assert first.offer_unit_price is not None
    assert first.kind in (K.ACCEPT, K.COUNTER)
    if first.kind is K.COUNTER:
        second = evaluate_range_counter(state(first.offer_unit_price, moves=1, answered=ask), ask, qty)
        assert (second.kind, second.offer_unit_price) == (K.ACCEPT, ask)
