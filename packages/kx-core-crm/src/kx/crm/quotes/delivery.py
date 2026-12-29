"""#368 (26 Dec, Hamthan): the delivery time of a quotation is filled from the date the buyer gave.

"The delivery date is auto-filled in the quotation and in every revision, so the salesperson can review and
just approve"; "give a warning that this is customer-requested timing: verify it and update it if it can't be
met". In this order:

1. the buyer named a date no version of this quotation was drafted with yet: "By 20 January 2027", marked as
   the buyer's date until somebody approves it (the approval card carries `quote_edits.CHECK_DATE`);
2. else the wording of the newest version, the salesperson's last word (#335: it is asked once);
3. else the product's default lead time (D10).

A date that has passed is never printed.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.models import Approval, DealRequirement, QuoteSendGrant, QuoteVersion


@dataclass(frozen=True, slots=True)
class Delivery:
    """The delivery time and place a new version is drafted with. `requested`: the buyer's own date it takes
    into account; `from_buyer`: the text IS that date and nobody has approved it yet."""

    text: str | None
    place: str | None
    requested: date | None = None
    from_buyer: bool = False


def day_words(day: date) -> str:
    return f"{day.day} {day:%B %Y}"


def by_date(day: date) -> str:
    """ "By 20 January 2027", as printed on the quotation."""
    return f"By {day_words(day)}"


def time_words(text: str | None, day: date | None) -> str | None:
    """A delivery time as one says it: "20 January 2027" when it is that date, else its own wording."""
    return day_words(day) if day is not None and text == by_date(day) else text


def _passed(version: QuoteVersion, today: date) -> bool:
    """The delivery time on this version is a day that is behind us: the buyer's own, or one a salesperson
    typed as we write it ("By 28 December 2026")."""
    known = version.delivery_requested_date
    if version.delivery_from_buyer and known is not None:
        return known < today
    try:
        day = datetime.strptime((version.delivery_time_text or "").strip(), "By %d %B %Y").date()  # noqa: DTZ007
    except ValueError:
        return False
    return day < today


def wanted_by(reqs: Sequence[DealRequirement]) -> date | None:
    """The date the buyer needs the order: the earliest of its lines, so the one delivery time on the
    quotation suits them all."""
    return min((r.needed_by for r in reqs if r.needed_by is not None), default=None)


async def _approved(session: AsyncSession, version_id: uuid.UUID) -> bool:
    """A person approved this version for the buyer (the manager's special price alone is not that)."""
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Approval.quote_version_id == version_id,
                    Approval.status == "approved",
                    Approval.kind != "special_price",
                )
            )
        )
    )


async def our_time(session: AsyncSession, version: QuoteVersion | None) -> str | None:
    """The delivery time of this quotation when it is OURS to say. Live check, 27 Dec: the draft carried the
    date the buyer had asked for, and the AI told them "our usual delivery time is by 20 January". Their own
    date counts once a salesperson approved it on a quotation."""
    if version is None or (version.delivery_from_buyer and not await _approved(session, version.id)):
        return None
    return version.delivery_time_text


async def delivery_for(
    session: AsyncSession,
    quote_id: uuid.UUID,
    reqs: Sequence[DealRequirement],
    *,
    default: str | None,
    today: date,
    base: uuid.UUID | None = None,
) -> Delivery:
    """The delivery time and place for the next version of this quotation (see the module's order). 29 Dec: a
    version that was stopped or refused before it reached the buyer says nothing any more, unless the next one
    starts from it (`base`): a declined change left its date in the summary and on the final quotation."""
    received = select(QuoteSendGrant.quote_version_id).where(QuoteSendGrant.consumed_at.is_not(None))
    versions = list(
        (
            await session.execute(
                select(QuoteVersion)
                .where(
                    QuoteVersion.quote_id == quote_id,
                    or_(
                        QuoteVersion.status.not_in(("superseded", "rejected")),
                        QuoteVersion.id.in_(received),
                        QuoteVersion.id == base,
                    ),
                )
                .order_by(QuoteVersion.version_no.desc())
            )
        ).scalars()
    )
    last = next((v for v in versions if (v.delivery_time_text or "").strip()), None)
    place = next((v.delivery_place for v in versions if (v.delivery_place or "").strip()), None)
    wanted = wanted_by(reqs)
    if wanted is not None and wanted >= today and (last is None or last.delivery_requested_date != wanted):
        return Delivery(by_date(wanted), place, wanted, True)
    if last is None:
        return Delivery(default, place, wanted)
    known = last.delivery_requested_date
    if _passed(last, today):  # never printed again; `default` is often that same wording (29 Dec)
        return Delivery(None if default == last.delivery_time_text else default, place, known)
    still_theirs = last.delivery_from_buyer and not await _approved(session, last.id)
    return Delivery(last.delivery_time_text, place, known, still_theirs)
