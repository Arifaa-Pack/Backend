"""How a quantity and a unit price read to people (#362, #363): the same words from the AI, on the approval
card and on the deal's timeline. An item sold in packs is counted in units and priced per unit, with the
pieces beside; an item sold by the piece, kg or roll in that. The rule that moves a figure from one unit to
another is the CRM's (`kx.crm.pricing.units`). Pure (no I/O); Decimal only.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Final

__all__ = ["COUNTED", "counted_in", "measure_word", "pack_of", "per_words", "quantity_words"]

_PIECE: Final = frozenset({"", "pc", "pcs", "piece", "pieces"})
# "21 units", "60 kg", "1,000 pcs": a number with what it counts right after it, as buyers write it
COUNTED: Final = re.compile(
    r"(\d[\d,.]*)\s*-?\s*(?:pcs|pieces?|units?|rolls?|cartons?|kgs?|قطعة|قطع|وحدة|وحدات|كرتون|كراتين|رول|كيلو|كجم)\b",
    re.IGNORECASE,
)
_PACK: Final = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*[*x\u00d7]\s*(\d+(?:\.\d+)?)\s*(PCS|PIECES|PC|KGS?)\b", re.I
)
_SINGULAR: Final[dict[str, str]] = {
    "kgs": "kg",
    "rolls": "roll",
    "cartons": "carton",
    "packets": "packet",
    "units": "unit",  # a line not matched to an item yet counts the buyer's units, never pieces (30 Dec)
}


def counted_in(text: str) -> frozenset[Decimal]:
    """The numbers a text gives as a count of something ("21 units", "60 kg")."""
    written = (m.group(1).replace(",", "").rstrip(".") for m in COUNTED.finditer(text))
    return frozenset(Decimal(n) for n in written if n.count(".") <= 1)


def pack_of(packing: str | None) -> tuple[Decimal, str] | None:
    """What one unit of the ERP packing holds: `4*50 PCS` -> (200, "pcs"), `1*1.000 KG` -> (1, "kg"), never
    1,000 (28 Dec, fix.md 43); None when it names no pack (PIECES, KILO GRAM, CARTON)."""
    if (m := _PACK.search(packing or "")) is None:
        return None
    size = Decimal(m.group(1)) * Decimal(m.group(2))
    return size, "kg" if m.group(3).upper().startswith("K") else "pcs"


def measure_word(unit: str | None) -> str:
    """The one thing a price of a line in `unit` is for: "piece", "unit", "kg", "roll", "carton"."""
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
        word = "unit" if unit == "units" and quantity == 1 else unit or "pcs"
        return f"{_num(quantity)} {word}"
    word = "unit" if quantity == 1 else "units"
    base = "pcs" if unit in (None, "", "units") else unit  # the AI's view of a line in packs says "units"
    return f"{_num(quantity)} {word} ({_num(quantity * pieces_per_unit)} {base})"


def _num(value: Decimal) -> str:
    return f"{value:,.0f}" if value == value.to_integral_value() else f"{value.normalize():,f}"
