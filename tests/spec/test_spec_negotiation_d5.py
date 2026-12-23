"""D67 (WP-D5; OPEN_QUESTIONS #9, decided 1 Dec, confirmed 2 Dec): inside the list and minimum prices the AI
decides how to negotiate. Steps 2 and 3 are tied to something from the conversation (a bigger quantity, a
repeat order, a firm order today, another pitch); one step at a time, never a jump to the minimum.

Ladder of the business flow's worked example (§12.1): 0.2500 -> 0.2433 -> 0.2367 -> 0.2300 (the minimum).
"""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.contracts import CounterVerdictKind as K
from kx.crm.pricing.engine import CONCESSION_BASES, evaluate_ladder_counter
from kx.crm.pricing.types import LadderState

LADDER = (D("0.2500"), D("0.2433"), D("0.2367"), D("0.2300"))
BASE = D(50_000)


def state(used: int, low: int = 0) -> LadderState:
    return LadderState(
        ladder=LADDER, steps_used=used, current_offer=LADDER[used], base_quantity=BASE, low_ask_count=low
    )


def test_step_one_is_goodwill_and_step_two_needs_a_basis() -> None:
    first = evaluate_ladder_counter(state(0), D("0.20"), None)
    assert (first.kind, first.offer_unit_price, first.traded_for) == (K.COUNTER, LADDER[1], "goodwill")
    bare = evaluate_ladder_counter(state(1), D("0.20"), None)
    assert (bare.kind, bare.offer_unit_price, bare.reason) == (K.COUNTER, LADDER[1], "ask_for_quantity")


@pytest.mark.parametrize("basis", sorted(CONCESSION_BASES))
def test_the_ai_may_tie_steps_two_and_three_to_the_conversation(basis: str) -> None:
    """#9: no longer "more quantity or nothing": a repeat order, a firm order today or another pitch count."""
    v = evaluate_ladder_counter(state(1), D("0.20"), None, basis=basis)
    assert (v.kind, v.offer_unit_price, v.traded_for) == (K.COUNTER, LADDER[2], basis)  # the NEXT step only


def test_an_unknown_basis_is_ignored_and_quantity_still_counts() -> None:
    assert (
        evaluate_ladder_counter(state(1), D("0.20"), None, basis="longer_delivery").reason
        == "ask_for_quantity"
    )
    more = evaluate_ladder_counter(state(1), D("0.20"), D(70_000), basis=None)
    assert (more.offer_unit_price, more.traded_for) == (LADDER[2], "quantity_increase")


@given(
    used=st.integers(min_value=0, max_value=3),
    ask=st.decimals(min_value=D("0.01"), max_value=D("0.30"), places=4),
    basis=st.sampled_from([None, *sorted(CONCESSION_BASES)]),
    qty=st.sampled_from([None, BASE, D(80_000)]),
    low=st.integers(min_value=0, max_value=2),
)
def test_never_a_jump_and_never_below_the_minimum(
    used: int, ask: D, basis: str | None, qty: D | None, low: int
) -> None:
    """Whatever the buyer asks and whatever basis the AI gives: an offer is the current price, the buyer's own
    ask (accepted, never below the next step) or exactly the next step; never below the minimum."""
    v = evaluate_ladder_counter(state(used, low), ask, qty, basis=basis)
    if v.offer_unit_price is None:
        assert v.kind is K.NEEDS_MANAGER
        return
    allowed_next = LADDER[min(used + 1, len(LADDER) - 1)]
    assert v.offer_unit_price >= LADDER[-1]
    assert v.offer_unit_price in (LADDER[used], allowed_next) or (
        v.kind is K.ACCEPT and allowed_next <= v.offer_unit_price <= LADDER[used]
    )
