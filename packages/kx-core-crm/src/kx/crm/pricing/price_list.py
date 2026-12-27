"""v1 price-list pricing (pure, no I/O). Business rules: the SRS §10 and §11.1, D6.

In v1 the manager enters prices: per product and quantity tier a **list price** (the AI always quotes it
first) and a **minimum** (the AI never goes below it). #362 (26 Dec): a tier of an item sold in packs is in
units (its `pieces_per_unit`): the quantities count units and the prices are per unit. A category may set
a minimum % below list instead; a per-tier minimum overrides it. Prices are entered in AED; quotes in another
currency convert at the day's FX rate, and the negotiation range converts at the same rate (§10).

Rounding: unit prices 6 dp (numeric(14,6)), money 4 dp (numeric(14,4)), ROUND_HALF_UP, except a
*minimum*, which is always rounded UP so a rounded floor can never sit below the true one.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal
from typing import Final

from kx.core.money import plain

__all__ = [
    "ListLine",
    "PriceTier",
    "TierPrice",
    "convert_tier",
    "discount_from_list_pct",
    "list_line",
    "min_price_for",
    "resolve_tier",
    "tier_in_unit",
    "tier_warnings",
]

_CTX: Final = Context(prec=34, rounding=ROUND_HALF_UP)
_UP: Final = Context(prec=34, rounding=ROUND_CEILING)
_Q2: Final = Decimal("0.01")
_Q4: Final = Decimal("0.0001")
_Q6: Final = Decimal("0.000001")
_HUNDRED: Final = Decimal(100)
_ONE: Final = Decimal(1)


@dataclass(frozen=True, slots=True)
class PriceTier:
    """One row of crm.product_price_tiers (AED). `max_qty` None = no upper limit ("50+"). #362: quantities in
    units of `pieces_per_unit` pieces, prices per unit."""

    tier_id: uuid.UUID | None
    min_qty: Decimal
    max_qty: Decimal | None
    list_price: Decimal
    min_price: Decimal | None = None  # None: the category minimum % applies
    pieces_per_unit: int = 1


@dataclass(frozen=True, slots=True)
class TierPrice:
    """The prices of the tier that contains a quantity; `min_price` None until `min_price_for` resolves it."""

    list_price: Decimal
    min_price: Decimal | None
    tier_id: uuid.UUID | None
    pieces_per_unit: int = 1  # #362: the prices are per unit of this many pieces


@dataclass(frozen=True, slots=True)
class ListLine:
    """A quote line priced from the list (§11.1 steps 2-3), in the quote currency and in AED."""

    quantity: Decimal
    unit_price: Decimal  # 6 dp, quote currency
    line_total: Decimal  # 4 dp, quote currency
    unit_price_aed: Decimal
    line_total_aed: Decimal


def resolve_tier(tiers: Iterable[PriceTier], qty: Decimal) -> TierPrice:
    """§11.1 step 1: the tier that contains `qty` (bounds inclusive; `qty` in the tiers' units, #362).

    Raises LookupError when no tier fits: below the lowest tier (MOQ) or in a gap between tiers. That is
    not the AI's call: the caller raises a change request for the salesperson (§13 "Quantity", D12)."""
    for t in tiers:
        if t.min_qty <= qty and (t.max_qty is None or qty <= t.max_qty):
            return TierPrice(t.list_price, t.min_price, t.tier_id, t.pieces_per_unit)
    raise LookupError(f"no price tier for quantity {qty}")


def tier_in_unit(t: PriceTier, to_pieces: int) -> PriceTier:
    """#362 (26 Dec): a tier read in another unit, e.g. for a quote line issued in pieces before 26 Dec
    against a price list now in units: the whole quantities of that unit the tier holds (a quantity of units
    rounds up, so "1 - 9 units of 500" holds 1 - 4,500 pcs) and its prices per that unit (6 dp; the minimum
    rounded up)."""
    a, b = t.pieces_per_unit, max(to_pieces, 1)
    if a == b:
        return t
    lo = (((t.min_qty - 1) * a + 1) / b).to_integral_value(rounding=ROUND_CEILING) if a > 1 else t.min_qty / b
    hi = None if t.max_qty is None else t.max_qty * a / b
    if b > 1:
        lo = lo.to_integral_value(rounding=ROUND_CEILING)
        hi = None if hi is None else hi.to_integral_value(rounding=ROUND_FLOOR)
    return PriceTier(
        tier_id=t.tier_id,
        min_qty=lo,
        max_qty=hi,
        list_price=_CTX.quantize(t.list_price * b / a, _Q6),
        min_price=None if t.min_price is None else _UP.quantize(t.min_price * b / a, _Q6),
        pieces_per_unit=b,
    )


def min_price_for(tier: TierPrice, category_min_pct: Decimal | None) -> Decimal:
    """D6: the tier's own minimum wins; else list less the category %; else the list price itself.

    The last case is not written down in the business flow: with no minimum anywhere there is no range to
    negotiate in, so the floor is the list price and the AI cannot discount (docs/OPEN_QUESTIONS.md)."""
    if tier.min_price is not None:
        return min(tier.min_price, tier.list_price)
    if category_min_pct is None:
        return tier.list_price
    floor = tier.list_price * (_HUNDRED - category_min_pct) / _HUNDRED
    return _UP.quantize(floor, _Q6)


def _priced(amount: Decimal, ctx: Context) -> Decimal:
    return ctx.quantize(amount, _Q2 if amount >= _ONE else _Q6)


def convert_tier(tier: TierPrice, fx_to_aed: Decimal) -> TierPrice:
    """AED tier -> quote currency at `fx_to_aed` (AED per 1 unit). §10: "the negotiation range converts at
    the same rate". The list price rounds half-up (it is what the quote prints); the minimum rounds up. 27
    Dec: a price of 1 or more is in whole cents ("USD 381.21", not 381.211709); a price per piece below 1
    keeps its six places."""
    if fx_to_aed <= 0:
        raise ValueError("fx_to_aed must be positive")
    if fx_to_aed == _ONE:
        return tier
    listed = _priced(_CTX.divide(tier.list_price, fx_to_aed), _CTX)
    return TierPrice(
        list_price=listed,
        min_price=None
        if tier.min_price is None
        else min(listed, _priced(_UP.divide(tier.min_price, fx_to_aed), _UP)),
        tier_id=tier.tier_id,
        pieces_per_unit=tier.pieces_per_unit,
    )


def list_line(tier: TierPrice, qty: Decimal, fx_to_aed: Decimal = _ONE) -> ListLine:
    """§11.1 step 3 / #8 (1 Dec): unit price = the tier's list price; line total = the PRINTED unit price x
    quantity, so everything the buyer sees adds up. In another currency the AED figure is the quote-currency
    total at the printed rate (shown once, under the total, for reference); it may differ by cents from the
    AED list total, which only the approval screen shows (an internal warning)."""
    unit_aed = tier.list_price
    if fx_to_aed == _ONE:
        total = _CTX.quantize(unit_aed * qty, _Q4)
        return ListLine(qty, unit_aed, total, unit_aed, total)
    unit = _priced(_CTX.divide(unit_aed, fx_to_aed), _CTX)
    total = _CTX.quantize(unit * qty, _Q4)
    return ListLine(
        quantity=qty,
        unit_price=unit,
        line_total=total,
        unit_price_aed=unit_aed,
        line_total_aed=_CTX.quantize(total * fx_to_aed, _Q4),
    )


def tier_warnings(
    tiers: Sequence[PriceTier], *, moq: Decimal | None = None, unit: str = "units"
) -> dict[uuid.UUID | None, str]:
    """27 Dec (live test: foil at AED 40 a kg for 500 kg and AED 5,555 a kg for more; and no price at all for
    some quantities): what looks wrong in one price list, by tier. A warning only: the manager may mean it.

    * a bigger quantity that costs more per unit than the smaller one before it (list price or minimum);
    * quantities between two tiers, below the first (from the minimum order) or above the last with no price:
      the AI cannot quote them, they go to the salesperson."""
    out: dict[uuid.UUID | None, list[str]] = {}
    rows = sorted(tiers, key=lambda t: t.min_qty)
    said = {"pcs": "piece", "kg": "kg"}.get(unit, "unit")
    if rows and moq is not None and moq < rows[0].min_qty:
        out.setdefault(rows[0].tier_id, []).append(
            f"no price for {moq:,.0f} to {rows[0].min_qty - 1:,.0f} {unit}, which the minimum order allows"
        )
    for small, big in itertools.pairwise(rows):
        notes = out.setdefault(big.tier_id, [])
        if big.list_price > small.list_price:
            notes.append(
                f"a bigger order costs more: AED {plain(big.list_price)} per {said}, against AED "
                f"{plain(small.list_price)} for {small.min_qty:,.0f} {unit}"
            )
        elif big.min_price is not None and small.min_price is not None and big.min_price > small.min_price:
            notes.append("the minimum is higher than the minimum of the smaller quantity before it")
        if small.max_qty is not None and big.min_qty - small.max_qty > _ONE:
            notes.append(f"no price for {small.max_qty + 1:,.0f} to {big.min_qty - 1:,.0f} {unit}")
    if rows and (top := rows[-1].max_qty) is not None:
        out.setdefault(rows[-1].tier_id, []).append(
            f"no price above {top:,.0f} {unit}: a bigger order waits for the salesperson and the manager"
        )
    return {tier: "; ".join(notes) for tier, notes in out.items() if notes}


def discount_from_list_pct(list_price: Decimal, agreed: Decimal) -> Decimal:
    """Discount from list in % (§21 MD dashboard "average discount from list"; §23 scenario 2: 5.3 %)."""
    if list_price <= 0:
        raise ValueError("list_price must be positive")
    return _CTX.divide((list_price - agreed) * _HUNDRED, list_price)
