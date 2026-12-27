"""27 Dec: which words of a staff answer are item codes (`catalogue/named_items.py`)."""

from __future__ import annotations

import pytest

from kx.crm.catalogue.named_items import _key, _same, item_codes


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("Yes, we have 30CMINNER-01-ALFAS-PIECES in stock", ("30CMINNER-01-ALFAS-PIECES",)),
        ("The 83190 container with the lid", ("83190",)),
        ("Take item no. 73365, it fits better", ("73365",)),
        ("We suggest the 8325R or the 83190-BLACK", ("8325R", "83190-BLACK")),
        ("ac-73365 is the right one", ("ac-73365",)),
        # none of these is an item
        ("Yes, 10,000 containers in 5 days", ()),
        ("10000 containers, 500ml, 30 cm x 100m, 18mic, 1.400KG", ()),
        ("Delivery on 05-Jan-2027 or 2027-01-05, order D-2026-00084, quote Q-2026-00012", ()),
        ("We hold ISO22000 and ISO 9001:2015, HACCP, EN13432", ()),
        ("Call +971509069207 or mail sales@arifa2.com, see https://arifa.com/p/8325R", ()),
        ("A 1000-piece carton, 3-compartment tray, A4 size", ()),
        ("12 working days after advance payment", ()),
    ],
)
def test_only_item_codes_are_read(text: str, codes: tuple[str, ...]) -> None:
    assert item_codes(text) == codes


def test_a_plain_number_is_the_start_of_an_item_code() -> None:
    assert _same(_key("8325"), _key("8325-01-ARF")) and _same(_key("73365"), _key("ac-73365"))
    assert not _same(_key("8325R"), _key("8325-01")) and not _same(_key("99999"), _key("8325-01"))
