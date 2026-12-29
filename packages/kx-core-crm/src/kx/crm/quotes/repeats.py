"""28 Dec (Hamthan, fix.md 18, 19): a quotation form sent twice, or from an old copy.

Every submit made a new version and new alerts: four versions in two minutes, and one of them from an old copy
of the form, so it showed AED 312 and saved 301. Now, in this order:

1. the version that waits for approval says exactly this already: nothing new is made, nobody is alerted again
   (a double click, the same form sent once more);
2. it is what the buyer has, or what was sent back or refused, with nothing different: refused (`no_changes`);
3. the form showed a version that is not the newest any more, or (29 Dec) an order the buyer has changed
   since: refused (`old_version`), so nobody saves over a change they did not see.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import Conflict, RuleViolation
from kx.crm.models import Quote, QuoteLine, QuoteVersion

WAITING: Final = ("draft", "pending_approval", "overdue")  # drafted, not approved yet
_ANSWERED: Final = {
    "sent": "the buyer has",
    "correction_requested": "was sent back",
    "rejected": "was refused",
}

# product, its text, unit, pieces in one unit, quantity, unit price
LineSays = tuple[uuid.UUID | None, str, str, int, Decimal, Decimal]


@dataclass(frozen=True, slots=True)
class Content:
    """What a quotation says: two with the same content are one quotation."""

    lines: tuple[LineSays, ...]
    currency: str
    vat_rate: Decimal
    incoterm: str
    delivery_time: str
    delivery_place: str


def content_of(version: QuoteVersion, lines: Sequence[QuoteLine]) -> Content:
    return Content(
        lines=tuple(
            (ln.product_id, ln.description, ln.unit, ln.pieces_per_unit, ln.quantity, ln.unit_price)
            for ln in lines
        ),
        currency=version.currency,
        vat_rate=version.vat_rate,
        incoterm=version.incoterm,
        delivery_time=(version.delivery_time_text or "").strip(),
        delivery_place=(version.delivery_place or "").strip(),
    )


async def newest_version(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """The version the deal page shows and its forms start from: the newest one that was not replaced by a
    later one or stopped (then the quotation the buyer has counts again)."""
    stmt = (
        select(QuoteVersion)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.deal_id == deal_id, QuoteVersion.status != "superseded")
        .order_by(QuoteVersion.version_no.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def says_the_same(
    session: AsyncSession, version: QuoteVersion, says: Content, words: Mapping[str, str | None] | None = None
) -> bool:
    rows = await session.scalars(
        select(QuoteLine).where(QuoteLine.quote_version_id == version.id).order_by(QuoteLine.line_no)
    )
    said = {name: text.strip() for name, text in (words or {}).items() if text is not None}
    return says == content_of(version, list(rows)) and all(
        text == (getattr(version, name) or "").strip() for name, text in said.items()
    )


async def waiting_already(
    session: AsyncSession,
    newest: QuoteVersion | None,
    says: Content,
    *,
    seen: uuid.UUID | None,
    words: Mapping[str, str | None],
    note: str | None = None,
) -> QuoteVersion | None:
    """The waiting version when it says exactly this already (rule 1: the caller makes nothing), else None for
    a new version. `words`: what the form wrote for the buyer, by the version's own column (None: nothing
    said about it). `note`: for our team; with one, what was sent back may be sent again as it is."""
    if (
        newest is not None
        and newest.status in (*WAITING, *_ANSWERED)
        and await says_the_same(session, newest, says, words)
    ):
        if newest.status in WAITING:
            return newest
        if newest.status == "sent" or not (note or "").strip():
            raise RuleViolation(
                f"nothing is different from version {newest.version_no}, which {_ANSWERED[newest.status]}: "
                "change a price, a quantity or the terms first",
                reason="no_changes",
                version_no=newest.version_no,
            )
    ensure_newest(newest, seen)
    return None


def ensure_same_order(now: str, seen: str | None) -> None:
    """Rule 3 for the order itself. A quotation that waits for approval is rewritten in place when the buyer
    changes something, and one already sent is not touched, so the version alone does not tell: Sara typed the
    freight while the buyer wrote "make it 60 kg", and her form saved 40 again."""
    if seen is None or seen == now:
        return
    raise Conflict(
        "the order was changed while this form was open (a quantity, a price, the date or the place). Open "
        "the form again and check it",
        reason="old_version",
    )


def ensure_newest(newest: QuoteVersion | None, seen: uuid.UUID | None) -> None:
    """Rule 3. `seen`: the version the form showed (None: a caller without a form)."""
    if seen is None or (newest is not None and newest.id == seen):
        return
    now = "there is no quotation any more" if newest is None else f"version {newest.version_no} is the newest"
    raise Conflict(
        f"the quotation was changed while this form was open: {now}. Open the form again and check it",
        reason="old_version",
        version_no=None if newest is None else newest.version_no,
    )
