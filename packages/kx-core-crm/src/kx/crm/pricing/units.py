"""#362 (26 Dec, Hamthan; SRS §10 "Units everywhere", #282): the one rule for quantities and prices.

An item sold in packs of N pieces (the ERP's `1*1000 PCS`; `products.carton_qty`, "Pieces per unit") is
counted in UNITS and priced PER UNIT everywhere: the price tiers, the deal's quantity, the quotation, the
negotiation and the MOQ. The pieces are only shown beside ("6 units (6,000 pcs)"). An item sold by the piece,
kg, roll or carton has one piece per unit, so nothing changes for it.

Every stored row says its own unit (`pieces_per_unit` on the price tier, the quote line and the deal line), so
a quote issued before 26 Dec (counted in pieces) keeps what it said, and a quantity or price moves from one
unit to another only through these functions. Pure (no I/O); Decimal only.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

__all__ = [
    "in_pieces",
    "pieces_per_unit_of",
    "price_in_unit",
    "quantity_in_unit",
    "units_label",
    "whole_units",
]


def pieces_per_unit_of(carton_qty: int | None) -> int:
    """The pieces in one unit of an item: its "Pieces per unit" when above 1, else 1 (sold by the piece)."""
    return carton_qty if carton_qty is not None and carton_qty > 1 else 1


def quantity_in_unit(quantity: Decimal, from_pieces: int, to_pieces: int) -> Decimal:
    """A quantity counted in units of `from_pieces` pieces, counted in units of `to_pieces` pieces. Into a
    unit of several pieces the result is WHOLE units, rounded up (#362 Q4: 5.5 units are quoted as 6; 5,500
    pcs of 1,000 = 6 units); into pieces it is exact."""
    if from_pieces == to_pieces:
        return whole_units(quantity, to_pieces)
    pieces = quantity * max(from_pieces, 1)
    if to_pieces <= 1:
        return pieces
    return whole_units(pieces / to_pieces, to_pieces)


def whole_units(quantity: Decimal, pieces_per_unit: int) -> Decimal:
    """Whole units for an item sold in packs (rounded up); a quantity of pieces or kg as it is."""
    if pieces_per_unit <= 1 or quantity == quantity.to_integral_value():
        return quantity
    return quantity.to_integral_value(rounding=ROUND_CEILING)


def in_pieces(quantity: Decimal, pieces_per_unit: int) -> Decimal:
    """The pieces in `quantity` units (shown beside the units; the stock check compares pieces)."""
    return quantity * max(pieces_per_unit, 1)


def price_in_unit(price: Decimal, from_pieces: int, to_pieces: int) -> Decimal:
    """A price per unit of `from_pieces` pieces as a price per unit of `to_pieces` pieces (unrounded: the
    caller rounds to what it prints)."""
    if from_pieces == to_pieces:
        return price
    return price * max(to_pieces, 1) / max(from_pieces, 1)


def units_label(quantity: Decimal, pieces_per_unit: int, unit: str = "pcs") -> str:
    """How a quantity reads to people: "6 units (6,000 pcs)" for an item sold in packs, "6,000 pcs" else."""
    if pieces_per_unit <= 1:
        return f"{_num(quantity)} {unit}"
    word = "unit" if quantity == 1 else "units"
    return f"{_num(quantity)} {word} ({_num(in_pieces(quantity, pieces_per_unit))} {unit})"


def _num(value: Decimal) -> str:
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value.normalize():,f}"
