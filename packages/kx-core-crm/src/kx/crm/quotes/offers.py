"""§12 / #368 (27 Dec): the newest price our side offered on a quotation, a ladder step or the manager's.

One reading for everyone who needs it: the negotiation and the agreed terms (`negotiation/service.py`) and
the revision that follows the buyer's change (`quotes/buyer_changes.py`). The buyer's own figure is never in
it (Q3)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.models import NegotiationRound, QuoteLine, QuoteVersion


@dataclass(frozen=True, slots=True)
class Offer:
    """A price we offered on the main line and the quantity it was made for, both in the quotation line's own
    units (#362)."""

    unit_price: Decimal
    quantity: Decimal


async def rounds_of(session: AsyncSession, version_id: uuid.UUID) -> list[NegotiationRound]:
    """The price rounds on this version, oldest first."""
    stmt = (
        select(NegotiationRound)
        .where(NegotiationRound.quote_version_id == version_id)
        .order_by(NegotiationRound.round_no)
    )
    return list((await session.execute(stmt)).scalars())


def quantity_traded(rounds: Sequence[NegotiationRound], line: QuoteLine) -> Decimal:
    """The quantity the terms are for: the quotation's, or more when the buyer traded or accepted more (an
    accepted larger quantity in the same tier is the buyer's order, 4 Dec audit)."""
    more = [
        r.buyer_ask_quantity
        for r in rounds
        if (r.traded_for == "quantity_increase" or r.verdict == "accepted")
        and r.buyer_ask_quantity is not None
    ]
    return max([line.quantity, *more])


def offer_in(rounds: Sequence[NegotiationRound], line: QuoteLine) -> Offer | None:
    """Our newest offer in these rounds; None while nothing was offered below the quotation's own price."""
    prices = [r.offered_unit_price for r in rounds if r.offered_unit_price is not None]
    return Offer(prices[-1], quantity_traded(rounds, line)) if prices else None


async def newest_offer(session: AsyncSession, version: QuoteVersion) -> Offer | None:
    """`offer_in` for a version the buyer has; the negotiation is about its first line."""
    first = await session.scalar(
        select(QuoteLine)
        .where(QuoteLine.quote_version_id == version.id, QuoteLine.line_type == "product")
        .order_by(QuoteLine.line_no)
        .limit(1)
    )
    return None if first is None else offer_in(await rounds_of(session, version.id), first)
