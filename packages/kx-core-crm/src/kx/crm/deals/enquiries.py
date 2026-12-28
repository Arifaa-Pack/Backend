"""26 Dec (Hamthan, #365): the buyer's own enquiries, listed when they open the website's Telegram link.

The enquiry the conversation is on in full, and up to five earlier ones (open or closed, never a deleted one)
in one line each. An enquiry without a product yet is not listed: there is nothing to show. A price is shown
only from a quotation that already went out to this buyer (its send grant was used), never from a draft or one
that still waits for approval."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.crm.models import Deal, DealRequirement, Quote, QuoteLine, QuoteSendGrant, QuoteVersion

EARLIER_SHOWN: Final = 5


@dataclass(frozen=True, slots=True)
class SentQuote:
    number: str
    version: QuoteVersion
    lines: list[QuoteLine]


@dataclass(frozen=True, slots=True)
class Enquiry:
    deal: Deal
    requirements: list[DealRequirement]
    quote: SentQuote | None

    @property
    def stage(self) -> DealStage:
        return DealStage(self.deal.stage)


async def buyer_enquiries(session: AsyncSession, deal: Deal) -> tuple[Enquiry | None, list[Enquiry], int]:
    """(the enquiry the buyer is on, up to five earlier ones the newest first, how many more there are). 28
    Dec (fix.md 2): the enquiry they are on is only ever their own one, never another in its place: a visitor
    who had asked for cups on the website read "your latest enquiry: foil, AED 301" of a saved buyer."""
    deals = list(
        (
            await session.execute(
                select(Deal)
                .where(Deal.primary_contact_id == deal.primary_contact_id, Deal.deleted_at.is_(None))
                .order_by(Deal.created_at.desc(), Deal.number.desc())
            )
        ).scalars()
    )
    lines = await _requirements(session, [d.id for d in deals])
    listed = [d for d in deals if lines.get(d.id)]
    earlier = [d for d in listed if d.id != deal.id]
    found = {
        d.id: Enquiry(d, lines[d.id], await _sent_quote(session, d.id))
        for d in listed
        if d.id == deal.id or d in earlier[:EARLIER_SHOWN]
    }
    return (
        found.get(deal.id),
        [found[d.id] for d in earlier[:EARLIER_SHOWN]],
        max(0, len(earlier) - EARLIER_SHOWN),
    )


async def _requirements(
    session: AsyncSession, deal_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[DealRequirement]]:
    stmt = (
        select(DealRequirement)
        .where(DealRequirement.deal_id.in_(deal_ids), DealRequirement.deleted_at.is_(None))
        .order_by(DealRequirement.created_at, DealRequirement.id)
    )
    out: dict[uuid.UUID, list[DealRequirement]] = {}
    for row in (await session.execute(stmt)).scalars():
        if row.product_id is not None or row.product_text:
            out.setdefault(row.deal_id, []).append(row)
    return out


async def _sent_quote(session: AsyncSession, deal_id: uuid.UUID) -> SentQuote | None:
    """The newest quotation version that really went to the buyer."""
    stmt = (
        select(Quote.number, QuoteVersion)
        .join(QuoteVersion, QuoteVersion.quote_id == Quote.id)
        .join(QuoteSendGrant, QuoteSendGrant.quote_version_id == QuoteVersion.id)
        .where(Quote.deal_id == deal_id, QuoteSendGrant.consumed_at.is_not(None))
        .order_by(QuoteSendGrant.consumed_at.desc(), QuoteVersion.version_no.desc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None
    number, version = row.tuple()
    lines = select(QuoteLine).where(QuoteLine.quote_version_id == version.id).order_by(QuoteLine.line_no)
    return SentQuote(number, version, list((await session.execute(lines)).scalars()))
