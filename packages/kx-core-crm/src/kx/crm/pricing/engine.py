"""Pricing engine (candidate A): pure ``decimal.Decimal`` maths with a fixed module-level context.

v1 (5 Nov flow) negotiates on the manager's price list, between list price and minimum:
``evaluate_range_counter``.
The cost/markup functions (``unit_cost_per_1000`` ... ``evaluate_counter``) are kept unchanged for v2
(D14) and are only reached when ``pricing.mode = 'cost'``.

All functions are pure. Every rounding to money places is ROUND_HALF_UP through ``_CTX`` (prec 34),
and every inexact division runs in ``_CTX`` too. Additions and multiplications use the plain operators:
they are exact for money-sized operands, and the operators are about twice as fast as Context methods.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal
from functools import lru_cache
from typing import Final

from kx.core.contracts import CounterVerdict, CounterVerdictKind
from kx.crm.pricing.price_list import PriceTier, resolve_tier
from kx.crm.pricing.types import (
    CostInputs,
    DeliveryEstimate,
    DeliveryInputs,
    FreightInputs,
    MarginBand,
    MarginRule,
    NegotiationState,
    PricedLine,
    QuoteLineInput,
    QuoteTotals,
    RangeState,
)

__all__ = [
    "concession_ladder",
    "estimate_delivery",
    "evaluate_counter",
    "evaluate_range_counter",
    "freight_per_1000",
    "lowest_price",
    "price_line",
    "quote_totals",
    "resolve_band",
    "tidy_price",
    "unit_cost_per_1000",
]

_CTX: Final = Context(prec=34, rounding=ROUND_HALF_UP)
_Q4: Final = Decimal("0.0001")
_FILS: Final = Decimal("0.01")  # #151: every offered price per unit has 2 decimals
_Q6: Final = Decimal("0.000001")
_ZERO: Final = Decimal(0)
_TEN: Final = Decimal(10)
_HUNDRED: Final = Decimal(100)
# Exact powers of ten: multiplying by these is cheaper than Decimal.scaleb.
_E2: Final = Decimal("1E-2")
_E3: Final = Decimal("1E-3")
_E5: Final = Decimal("1E-5")

_div = _CTX.divide
_quant = _CTX.quantize

_ACCEPT: Final = CounterVerdictKind.ACCEPT
_COUNTER: Final = CounterVerdictKind.COUNTER
_MANAGER: Final = CounterVerdictKind.NEEDS_MANAGER
_REQUOTE: Final = CounterVerdictKind.REQUOTE
_CHANGE: Final = CounterVerdictKind.CHANGE_REQUEST
_CEIL: Final = Context(prec=34, rounding=ROUND_CEILING)
_DOWN: Final = Context(prec=34, rounding=ROUND_FLOOR)
# The model's compiled validator, fed a dict: the fastest validated way to build a CounterVerdict.
_validate_verdict: Callable[[dict[str, object]], CounterVerdict] = (
    CounterVerdict.__pydantic_validator__.validate_python
)

_ISO_DAYS: Final = frozenset(range(1, 8))
_ONE_DAY: Final = timedelta(days=1)


# ---------------------------------------------------------------- cost & price
def unit_cost_per_1000(c: CostInputs) -> Decimal:
    """Cost of 1,000 pieces: material grossed up for yield + production + packaging + freight (4 dp)."""
    if c.yield_pct <= _ZERO:
        raise ValueError("yield_pct must be positive")
    # kg / (yield/100) * rate == kg * rate * 100 / yield, with a single inexact step.
    material = _div(c.kg_per_1000 * c.material_rate_per_kg * _HUNDRED, c.yield_pct)
    return _quant(material + c.production_per_1000 + c.packaging_per_1000 + c.freight_per_1000, _Q4)


def freight_per_1000(f: FreightInputs) -> Decimal:
    """Container freight spread over the pieces that fit in a 40HC, per 1,000 pieces (4 dp)."""
    pcs = f.pcs_per_40hc
    if pcs is None or pcs <= 0:
        raise ValueError("pcs_per_40hc must be a positive integer")
    # (cost + surcharge) * (1 + buffer/100) / pcs * 1000 == (cost + surcharge) * (100 + buffer) * 10 / pcs
    gross = (f.container_cost + f.surcharge) * (_HUNDRED + f.buffer_pct) * _TEN
    return _quant(_div(gross, pcs), _Q4)


def price_line(line: QuoteLineInput, band: MarginBand, markup_pct: Decimal | None = None) -> PricedLine:
    """Price one quote line at ``markup_pct`` on cost (default: top of the band)."""
    m = band.markup_max_pct if markup_pct is None else markup_pct
    if not band.markup_min_pct <= m <= band.markup_max_pct:
        raise ValueError("markup_pct is outside the margin band")
    c = line.cost  # unit_cost_per_1000 inlined: this is the hot path
    if c.yield_pct <= _ZERO:
        raise ValueError("yield_pct must be positive")
    material = _div(c.kg_per_1000 * c.material_rate_per_kg * _HUNDRED, c.yield_pct)
    cost1000 = _quant(material + c.production_per_1000 + c.packaging_per_1000 + c.freight_per_1000, _Q4)
    # cost1000 * (1 + m/100) / 1000 == cost1000 * (100 + m) * 10^-5 (exact before rounding)
    unit_price = _quant(cost1000 * (_HUNDRED + m) * _E5, _Q6)
    return PricedLine(
        description=line.description,
        quantity=line.quantity,
        unit=line.unit,
        unit_cost=_quant(cost1000 * _E3, _Q6),
        markup_pct=m,
        unit_price=unit_price,
        line_total=_quant(unit_price * line.quantity, _Q4),
        product_id=line.product_id,
    )


def quote_totals(line_totals: Iterable[Decimal], vat_rate_pct: Decimal) -> QuoteTotals:
    """Subtotal, VAT and grand total, each at 4 dp."""
    subtotal = _quant(sum(line_totals, _ZERO), _Q4)
    vat = _quant(subtotal * vat_rate_pct * _E2, _Q4)
    return QuoteTotals(subtotal=subtotal, vat_amount=vat, total=subtotal + vat)


# ---------------------------------------------------------------- margin band resolution
def resolve_band(
    rules: Iterable[MarginRule], category_code: str, customer_type: str | None, quantity: Decimal
) -> MarginBand:
    """Pick the matching rule with the lowest priority number; ties go to the most specific rule."""
    best: MarginRule | None = None
    best_key = (0, 0)
    for r in rules:
        if r.category_code != category_code:
            continue
        if r.customer_type is not None and r.customer_type != customer_type:
            continue
        if r.min_qty is not None and quantity < r.min_qty:
            continue
        if r.max_qty is not None and quantity > r.max_qty:
            continue
        spec = (r.customer_type is not None) + (r.min_qty is not None) + (r.max_qty is not None)
        key = (r.priority, -spec)
        if best is None or key < best_key:
            best, best_key = r, key
    if best is None:
        raise LookupError(f"no margin rule for category {category_code!r}")
    return MarginBand(
        markup_min_pct=best.markup_min_pct,
        markup_max_pct=best.markup_max_pct,
        max_concessions=best.max_concessions,
        rule_id=best.rule_id,
    )


# ---------------------------------------------------------------- negotiation
@lru_cache(maxsize=4096)
def concession_ladder(unit_cost: Decimal, band: MarginBand) -> tuple[Decimal, ...]:
    """Per-piece prices from the top of the band down to the floor in ``max_concessions`` equal steps."""
    n = band.max_concessions
    top, bottom = band.markup_max_pct, band.markup_min_pct
    if n <= 0:
        return (_quant(_div(unit_cost * (_HUNDRED + top), _HUNDRED), _Q6),)
    # price_i = unit_cost * (1 + (top - i*(top-bottom)/n)/100)
    #         = unit_cost * (100n + top*n - i*(top-bottom)) / (100n)   -> one inexact division per step
    span = top - bottom
    head = (_HUNDRED + top) * n
    denom = _HUNDRED * n
    return tuple(_quant(_div(unit_cost * (head - span * i), denom), _Q6) for i in range(n + 1))


def evaluate_counter(
    state: NegotiationState, ask_unit_price: Decimal, ask_quantity: Decimal | None
) -> CounterVerdict:
    """Decide how to answer a buyer's counter-offer. Never reveals cost or floor in ``reason``."""
    band = state.band
    maxc = band.max_concessions
    used = state.concessions_used
    current = state.current_offer_unit_price
    left = max(maxc - used, 0)

    if ask_unit_price >= current:
        return _validate_verdict(
            {
                "kind": _ACCEPT,
                "offer_unit_price": current,
                "currency": state.currency,
                "concessions_left": left,
            }
        )

    ladder = concession_ladder(state.unit_cost, band)
    if ask_unit_price < ladder[-1]:
        return _validate_verdict(
            {
                "kind": _MANAGER,
                "offer_unit_price": None,
                "currency": state.currency,
                "concessions_left": left,
                "reason": "below_range",
            }
        )
    if used >= maxc:
        return _validate_verdict(
            {
                "kind": _MANAGER,
                "offer_unit_price": None,
                "currency": state.currency,
                "concessions_left": 0,
                "reason": "concessions_exhausted",
            }
        )

    qty_up = ask_quantity is not None and ask_quantity > state.base_quantity
    if used >= 1 and not qty_up:
        return _validate_verdict(
            {
                "kind": _COUNTER,
                "offer_unit_price": current,
                "currency": state.currency,
                "concessions_left": left,
                "reason": "ask_for_quantity",
            }
        )

    step = ladder[used + 1]
    if ask_unit_price >= step:
        kind, offer = _ACCEPT, ask_unit_price
    else:
        kind, offer = _COUNTER, step
    return _validate_verdict(
        {
            "kind": kind,
            "offer_unit_price": offer,
            "currency": state.currency,
            "concessions_left": left - 1,
            "traded_for": "quantity_increase" if qty_up else "goodwill",
        }
    )


# ---------------------------------------------------------------- v1: price-list negotiation (§12)
MAX_MOVES: Final = 6  # 27 Dec: never more than six price moves in one negotiation, whatever the setting says
_SHARE_GOODWILL: Final = Decimal(3)  # a third of the gap when the buyer gives nothing in return
_SHARE_TRADE: Final = Decimal(2)  # half of it for a bigger quantity, a repeat order, a firm order
_SHARE_OPENING: Final = Decimal(5)  # a fifth of the range when they name no figure ("your best price?")


def tidy_price(amount: Decimal) -> Decimal:
    """A price the way it is said and printed: 2 decimals (whole fils, #151)."""
    return _CTX.quantize(amount, _FILS)


def lowest_price(minimum: Decimal, top: Decimal) -> Decimal:
    """The minimum as a price that can be said: rounded UP, so it never sits below the true one; the
    quotation's own price when there is no room under it."""
    return min(_CEIL.quantize(minimum, _FILS), top)


def _verdict(
    kind: CounterVerdictKind,
    offer: Decimal | None,
    s: RangeState,
    left: int,
    *,
    traded_for: str | None = None,
    reason: str = "",
    requires_approval: bool = False,
) -> CounterVerdict:
    return _validate_verdict(
        {
            "kind": kind,
            "offer_unit_price": offer,
            "pieces_per_unit": s.pieces_per_unit if s.pieces_per_unit > 1 else None,
            "unit": s.unit,
            "currency": s.currency,
            "concessions_left": left,
            "traded_for": traded_for,
            "reason": reason,
            "requires_approval": requires_approval,
        }
    )


# D67 (#9): what a move may be tied to, besides a bigger quantity (the AI judges it from the conversation; it
# is recorded on the round as `traded_for`)
CONCESSION_BASES: Final = frozenset({"repeat_order", "firm_order", "other_pitch"})


def evaluate_range_counter(
    state: RangeState,
    ask_unit_price: Decimal | None,
    ask_quantity: Decimal | None,
    *,
    tiers: Sequence[PriceTier] = (),
    basis: str | None = None,
) -> CounterVerdict:
    """Answer one buyer counter-offer inside the catalogue range (27 Dec, the user; it replaces the three
    equal steps of §12.1). ``tiers`` are the line's price-list tiers in the quote currency; without them the
    tier checks are skipped. ``reason`` never names the minimum.

    1. Quantity outside every tier -> CHANGE_REQUEST (D12); in another tier than ``state`` -> REQUOTE.
    2. ask >= current offer -> ACCEPT at the current offer (never raise the price).
    3. ask inside the range: we counter once, between our price and theirs; when they hold firm (the same ask
       or a higher one) or no move is left -> ACCEPT their ask. No person is involved.
    4. ask below the minimum: one move and a request for more quantity; when they insist, or nothing is left
       to give -> NEEDS_MANAGER.
    5. no figure ("your best price?"): one small move, once; after that our offer stands until they name a
       price or give something in return.

    A move is a share of the gap to what they ask (never past the minimum): half of it when they give
    something (a bigger quantity or a `basis` the AI judged, D67), else a third."""
    current, floor = state.current_offer, state.floor
    left = max(state.max_moves - state.moves_used, 0)
    if tiers and ask_quantity is not None:
        try:
            tier = resolve_tier(tiers, ask_quantity)
        except LookupError:
            return _verdict(_CHANGE, None, state, left, reason="quantity_outside_tiers")
        if tier.tier_id != state.tier_id:
            return _verdict(
                _REQUOTE, tier.list_price, state, left, reason="tier_change", requires_approval=True
            )

    qty_up = ask_quantity is not None and ask_quantity > state.base_quantity
    judged = basis if basis in CONCESSION_BASES else None
    trade = "quantity_increase" if qty_up else judged
    if ask_unit_price is None:
        return _no_figure(state, trade, left)
    if ask_unit_price >= current:
        return _verdict(_ACCEPT, current, state, left)

    below = ask_unit_price < floor
    if below and (state.low_ask_count >= 1 or left == 0 or current <= floor):
        reason = "below_range" if state.low_ask_count >= 1 else "concessions_exhausted"
        return _verdict(_MANAGER, None, state, left, reason=reason)
    firm = state.answered_ask is not None and ask_unit_price >= state.answered_ask
    if not below and (left == 0 or firm):
        return _agreed(state, ask_unit_price, trade, left)
    step = _move(current, max(ask_unit_price, floor), _SHARE_TRADE if trade else _SHARE_GOODWILL)
    if step >= current or (step <= ask_unit_price and not below):  # too close for another round
        if below:
            return _verdict(_MANAGER, None, state, left, reason="concessions_exhausted")
        return _agreed(state, ask_unit_price, trade, left)
    reason = "ask_for_quantity" if below else "meet_halfway"
    return _verdict(_COUNTER, step, state, left - 1, traded_for=trade or "goodwill", reason=reason)


def _move(current: Decimal, target: Decimal, share: Decimal) -> Decimal:
    """Our price moved towards ``target`` by one part in ``share`` of the gap, at least one fils, never past
    it."""
    return max(min(tidy_price(current - _div(current - target, share)), current - _FILS), target)


def _agreed(state: RangeState, ask: Decimal, trade: str | None, left: int) -> CounterVerdict:
    """Their price inside the range, as a price that can be printed: whole fils rounded DOWN (never more than
    they asked; a total they named divides into six decimals), never below the minimum."""
    offer = min(max(_DOWN.quantize(ask, _FILS), state.floor), state.current_offer)
    return _verdict(_ACCEPT, offer, state, max(left - 1, 0), traded_for=trade or "goodwill")


def _no_figure(state: RangeState, trade: str | None, left: int) -> CounterVerdict:
    """Rule 5. The offer stands (no move counted) once one was made and they still give nothing."""
    current = state.current_offer
    share = _SHARE_GOODWILL if trade else _SHARE_OPENING
    step = _move(current, state.floor, share) if left and (trade or not state.moves_used) else current
    if step >= current:
        return _verdict(_COUNTER, current, state, left, reason="ask_for_target")
    return _verdict(_COUNTER, step, state, left - 1, traded_for=trade or "goodwill", reason="ask_for_target")


# ---------------------------------------------------------------- delivery estimate
def _add_working_days(start: date, days: int, weekend: frozenset[int], per_week: int) -> date:
    """``start`` plus ``days`` working days (days whose ISO weekday is not in ``weekend``)."""
    if days <= 0:
        return start
    weeks, rest = divmod(days, per_week)
    if rest == 0:  # land on the last working day of the final week, not on the same weekday
        weeks, rest = weeks - 1, per_week
    cur = start + timedelta(days=7 * weeks)
    while rest:
        cur += _ONE_DAY
        if cur.isoweekday() not in weekend:
            rest -= 1
    return cur


def estimate_delivery(i: DeliveryInputs) -> DeliveryEstimate:
    """Ready and delivery dates from stock, material wait, backlog, production and packing."""
    if i.pieces_per_day <= 0:
        raise ValueError("pieces_per_day must be positive")
    weekend = i.weekend
    per_week = 7 - len(weekend & _ISO_DAYS)
    if per_week <= 0:
        raise ValueError("weekend leaves no working days")

    need = i.quantity - i.finished_stock
    if need <= 0:
        production_days = material_wait = 0
        ready = _add_working_days(i.today, i.packing_days, weekend, per_week)
    else:
        whole, part = divmod(need, i.pieces_per_day)
        production_days = int(whole) + (1 if part else 0)
        material_wait = i.supplier_lead_days if i.material_shortfall else 0
        start = i.today + timedelta(days=material_wait)
        ready = _add_working_days(start, i.backlog_days + production_days + i.packing_days, weekend, per_week)
    delivery = ready + timedelta(days=i.transit_days + i.buffer_days)
    return DeliveryEstimate(
        production_days=production_days,
        material_wait_days=material_wait,
        ready_date=ready,
        delivery_date=delivery,
    )
