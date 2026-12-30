"""#362 / #363: how a quantity and a unit price read to people (`kx.core.units`), the same words from the AI,
on the approval card and on the timeline. An item sold in packs is counted in units and priced per unit with
the pieces beside; an item sold by the piece, kg or roll in that."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from kx.core.units import measure_word, per_words, quantity_words


@pytest.mark.parametrize(
    ("quantity", "pieces", "unit", "words"),
    [
        (D(6), 1000, "pcs", "6 units (6,000 pcs)"),
        (D("1.00"), 500, "pcs", "1 unit (500 pcs)"),
        (D("120.00"), 500, "units", "120 units (60,000 pcs)"),  # the AI's view of the line says "units"
        (D(1), 1, "units", "1 unit"),
        (D(4), 1, "units", "4 units"),
        (D("50000.00"), 1, "pcs", "50,000 pcs"),
        (D("7.50"), 1, "kg", "7.5 kg"),  # was rounded to "8 kg"
        (D(3), 1, None, "3 pcs"),
    ],
)
def test_a_quantity_reads_in_units_with_its_pieces(
    quantity: D, pieces: int, unit: str | None, words: str
) -> None:
    assert quantity_words(quantity, pieces, unit) == words


@pytest.mark.parametrize(
    ("pieces", "unit", "words", "short"),
    [
        (1000, "pcs", "per unit of 1,000 pcs", "per unit"),
        (1, "pcs", "per piece", "per piece"),
        (1, "units", "per unit", "per unit"),  # 30 Dec: "AED 27.00 per piece" for 10 units of 76
        (1, "kg", "per kg", "per kg"),
        (1, "KGS", "per kg", "per kg"),
        (1, "rolls", "per roll", "per roll"),
    ],
)
def test_a_price_says_what_it_is_for(pieces: int, unit: str, words: str, short: str) -> None:
    assert per_words(pieces, unit) == words
    assert per_words(pieces, unit, short=True) == short


def test_an_unknown_unit_keeps_its_own_word() -> None:
    assert measure_word("bundle") == "bundle" and measure_word(None) == "piece"
