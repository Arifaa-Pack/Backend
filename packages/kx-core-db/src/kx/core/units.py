"""How a quantity and a unit price read to people (#362, #363): the same words from the AI, on the approval
card and on the deal's timeline. An item sold in packs is counted in units and priced per unit, with the
pieces beside; an item sold by the piece, kg or roll in that. The rule that moves a figure from one unit to
another is the CRM's (`kx.crm.pricing.units`). Pure (no I/O); Decimal only.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Final

__all__ = ["measure_word", "per_words", "quantity_words"]

_PIECE: Final = frozenset({"", "pc", "pcs", "piece", "pieces", "units"})
_SINGULAR: Final[dict[str, str]] = {"kgs": "kg", "rolls": "roll", "cartons": "carton", "packets": "packet"}


def measure_word(unit: str | None) -> str:
    """The one thing a price of a line in `unit` is for: "piece", "kg", "roll", "carton"."""
    word = (unit or "").strip().lower()
    return "piece" if word in _PIECE else _SINGULAR.get(word, word)


def per_words(pieces_per_unit: int = 1, unit: str | None = "pcs", *, short: bool = False) -> str:
    """ "per unit of 1,000 pcs" for an item sold in packs (`short`: "per unit", beside a quantity that says
    the pieces), else "per piece", "per kg", "per roll"."""
    if pieces_per_unit <= 1:
        return f"per {measure_word(unit)}"
    return "per unit" if short else f"per unit of {pieces_per_unit:,} pcs"


def quantity_words(quantity: Decimal, pieces_per_unit: int = 1, unit: str | None = "pcs") -> str:
    """ "6 units (6,000 pcs)" for an item sold in packs, else "6,000 pcs" or "7.5 kg"."""
    if pieces_per_unit <= 1:
        return f"{_num(quantity)} {unit or 'pcs'}"
    word = "unit" if quantity == 1 else "units"
    base = "pcs" if unit in (None, "", "units") else unit  # the AI's view of a line in packs says "units"
    return f"{_num(quantity)} {word} ({_num(quantity * pieces_per_unit)} {base})"


def _num(value: Decimal) -> str:
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value.normalize():,f}"
