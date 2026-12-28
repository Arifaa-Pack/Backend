"""#368 (27 Dec): which line of the enquiry a quotation line is about. A wrong pair writes one product's
quantity on another, so what is not certain is left out."""

from __future__ import annotations

import uuid

import pytest

from kx.crm.models import DealRequirement, QuoteLine
from kx.crm.quotes.order_lines import match_lines

A, B, C = (uuid.uuid4() for _ in range(3))


def _reqs(*products: uuid.UUID | None) -> list[DealRequirement]:
    return [DealRequirement(id=uuid.uuid4(), product_id=p) for p in products]


def _lines(*products: uuid.UUID | None) -> list[QuoteLine]:
    return [QuoteLine(line_no=n, product_id=p) for n, p in enumerate(products, start=1)]


@pytest.mark.parametrize(
    ("on_deal", "quoted", "pairs"),
    [
        ([A], [A], {1: 0}),
        ([A, B], [B, A], {1: 1, 2: 0}),  # by product, whatever the order
        ([A, B], [A], {1: 0}),
        ([A, A], [A, A], {1: 0, 2: 1}),  # twice the same product: in the draft's order
        ([A, A], [A], {}),  # which of the two?
        ([None], [None], {1: 0}),  # a custom item, the only line
        ([A, None], [A, None], {1: 0, 2: 1}),
        ([None], [A], {1: 0}),  # priced by hand for a product the enquiry only has as text
        ([None, None], [None, None], {}),  # two custom items: not certain
        ([A], [B], {1: 0}),  # the only line of both: the same item of another brand (#109, 28 Dec)
        ([A, B], [A, C], {1: 0, 2: 1}),  # the only one left
        ([A, B], [C, uuid.uuid4()], {}),  # two other products: which is which?
        ([], [A], {}),
    ],
)
def test_the_enquiry_line_behind_a_quotation_line(
    on_deal: list[uuid.UUID | None], quoted: list[uuid.UUID | None], pairs: dict[int, int]
) -> None:
    reqs = _reqs(*on_deal)
    assert match_lines(reqs, _lines(*quoted)) == {line_no: reqs[n] for line_no, n in pairs.items()}
