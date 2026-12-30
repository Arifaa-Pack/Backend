"""What a salesperson changes on a quote (the approval screen, the change-request card): plain data.

The quotes slice applies it (`quotes/service.py`); the API schema builds it from the request body
(`_shared/schemas.py`), so it lives in `_shared/` and the schemas need no slice.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

# #368 (26 Dec, Hamthan): shown to the salesperson while the delivery time on a version that waits for
# approval is the date the buyer asked for
CHECK_DATE: Final = (
    "Customer-requested timing: verify it, and update it if we can't meet the delivery date the customer "
    "asked for."
)
# 28 Dec (fix.md 34): what the buyer changed, on the approval card and in the approver's alert
BUYER_CHANGED: Final = "The buyer changed: "
# 30 Dec: the same on the final quotation, made from the order as it is discussed: a colleague may have
# changed it too ("the buyer changed: 15 units" stood there after our salesperson had made it 15)
SINCE_QUOTED: Final = "Different from the last quotation: "
# 29 Dec: the salesperson's own words for the approver, on the card and in the alert
NOTE: Final = "Note: "
# D8: the approval card of a quotation built by hand (fix.md 44: how its box and alerts name it)
BY_HAND: Final = "Priced by hand by the salesperson"

# 28 Dec (fix.md 38): why the manager approves the price before the salesperson approves the quotation (#209)
ManagerWhy = Literal["below_minimum", "no_catalogue_price"]
MANAGER_WHY: Final[dict[ManagerWhy, str]] = {
    "below_minimum": "the price is below the minimum",
    "no_catalogue_price": "no catalogue price for this item",
}
Made = Literal["manual", "revised", "final", "first"]
MADE: Final[dict[Made, str]] = {
    "manual": "manual quotation",
    "revised": "revised quotation",
    "final": "final quotation",
    "first": "quotation",
}


def first_why(reasons: Iterable[ManagerWhy | None]) -> ManagerWhy | None:
    """One reason for a quotation with several lines: a price below a known minimum counts most."""
    found = set(reasons)
    return next((why for why in MANAGER_WHY if why in found), None)


def made_as(kind: str, approver_summary: str | None) -> Made:
    """How people name this version: built by hand, revised, final or the first quotation."""
    if kind == "final":
        return "final"
    if (approver_summary or "").startswith(BY_HAND):
        return "manual"
    return "first" if kind == "initial" else "revised"


_WHEN: Final = re.compile(
    r"\d|\b(?:today|tomorrow|immediate(?:ly)?|(?:same|next|one|two|three|four|five|six|seven|eight|nine|ten|twelve)"
    r"(?:\s+(?:working|business|calendar))?\s+(?:day|week|month)s?)\b",
    re.IGNORECASE,
)


def says_when(text: str) -> bool:
    """28 Dec (fix.md 33): a delivery time names a date or a number of days ("By 9 January 2027", "10-12
    working days"); "send to Qatar" is a place."""
    return _WHEN.search(text) is not None


def to_look_at(approver_summary: str | None) -> list[str]:
    """The lines of the approval card the approver's alert repeats: the salesperson's note, what the buyer
    changed, a delivery date to verify."""
    lines = (approver_summary or "").splitlines()
    return [ln for ln in lines if ln.startswith((NOTE, BUYER_CHANGED, SINCE_QUOTED)) or CHECK_DATE in ln]


@dataclass(frozen=True, slots=True)
class LineEdit:
    line_no: int
    unit_price: Decimal | None = None
    quantity: Decimal | None = None


@dataclass(frozen=True, slots=True)
class QuoteEdits:
    """What the salesperson changed on the approval screen or the change-request card (§11.3, §13.3). None
    keeps what the quotation says; an empty delivery place or cover note takes it away (28 Dec)."""

    lines: tuple[LineEdit, ...] = ()
    delivery_time_text: str | None = None
    delivery_place: str | None = None
    incoterm: str | None = None
    payment_terms_text: str | None = None
    note: str | None = None  # internal (approval card, timeline)
    answers: str | None = None  # the request it answers: the internal note when the salesperson wrote none
    buyer_note: str | None = None  # §13.3: what changed, sent to the buyer with the new version
    cover_note: str | None = None  # D9: the "open to discuss" line, message only
    currency: str | None = None  # the buyer asked for another currency; prices given are in it
    # #322 (16 Dec): the freight line (quote currency): an amount adds or changes it, 0 removes it, None
    # keeps it
    freight: Decimal | None = None
    freight_description: str | None = None
    # 28 Dec (fix.md 18): the version the form showed; an old copy is refused (None: not checked)
    seen_version_id: uuid.UUID | None = None
    seen_order: str | None = None  # 29 Dec: and the order it showed (`quotes.order.form_key`)
