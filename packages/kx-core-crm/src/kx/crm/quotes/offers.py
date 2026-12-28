"""§12 / #368 (27 Dec): the newest price our side offered on a quotation, a ladder step or the manager's.

One reading for everyone who needs it: the order as it is discussed now (`quotes/order.py`), the negotiation
(`negotiation/service.py`) and the revision that follows the buyer's change (`quotes/buyer_changes.py`). The
buyer's own figure is never in it (Q3)."""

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


async def asks_and_moves(
    session: AsyncSession, deal_id: uuid.UUID, currency: str
) -> tuple[Decimal | None, int]:
    """27 Dec: the last price the buyer named that we answered with an offer of our own, and the price moves
    made so far, over every version of the deal in this currency: a revised quotation never starts the
    bargaining again."""
    stmt = (
        select(NegotiationRound)
        .join(QuoteVersion, QuoteVersion.id == NegotiationRound.quote_version_id)
        .where(NegotiationRound.deal_id == deal_id, QuoteVersion.currency == currency)
        .order_by(NegotiationRound.round_no)
    )
    rounds = list((await session.execute(stmt)).scalars())
    asks = [
        r.buyer_ask_unit_price
        for r in rounds
        if r.verdict in ("concession", "within_range") and r.buyer_ask_unit_price is not None
    ]
    return (asks[-1] if asks else None), sum(1 for r in rounds if r.traded_for is not None)


def offers_in(
    rounds: Sequence[NegotiationRound], line: QuoteLine | None, product_id: uuid.UUID | None = None
) -> list[Offer]:
    """Every price we offered in these rounds, oldest first, with the quantity it was made for. `product_id`:
    the product the buyer took instead of the quoted one (28 Dec); None: the quotation's own. A round from
    before 28 Dec does not say its quantity: the quotation's, or more once the buyer traded or accepted
    more."""
    out: list[Offer] = []
    traded = line.quantity if line is not None else Decimal(0)
    for r in rounds:
        if r.product_id != product_id:
            continue
        grew = r.traded_for == "quantity_increase" or r.verdict == "accepted"
        if grew and r.buyer_ask_quantity is not None:
            traded = max(traded, r.buyer_ask_quantity)
        if r.offered_unit_price is not None:
            out.append(
                Offer(r.offered_unit_price, traded if r.offered_quantity is None else r.offered_quantity)
            )
    return out


def offer_for(
    rounds: Sequence[NegotiationRound],
    line: QuoteLine | None,
    quantity: Decimal,
    *,
    product_id: uuid.UUID | None = None,
) -> Decimal | None:
    """Our lowest price that holds for this quantity: one made for more units does not (27 Dec: "yes, but only
    100 units" to a price for 140)."""
    held = [o.unit_price for o in offers_in(rounds, line, product_id) if o.quantity <= quantity]
    return min(held, default=None)


def approved_for(
    rounds: Sequence[NegotiationRound], quantity: Decimal, *, product_id: uuid.UUID | None = None
) -> Decimal | None:
    """The price the manager or the MD set for exactly this quantity (28 Dec): it holds where the price list
    has none (below the minimum order, a price given by hand), and below the minimum of its step."""
    made = [
        r.offered_unit_price
        for r in rounds
        if r.verdict == "exception" and r.product_id == product_id and r.offered_quantity == quantity
    ]
    return made[-1] if made else None


def offer_in(rounds: Sequence[NegotiationRound], line: QuoteLine) -> Offer | None:
    """Our newest offer in these rounds; None while nothing was offered below the quotation's own price."""
    made = offers_in(rounds, line)
    return made[-1] if made else None


async def newest_offer(session: AsyncSession, version: QuoteVersion) -> Offer | None:
    """`offer_in` for a version the buyer has; the negotiation is about its first line."""
    first = await session.scalar(
        select(QuoteLine)
        .where(QuoteLine.quote_version_id == version.id, QuoteLine.line_type == "product")
        .order_by(QuoteLine.line_no)
        .limit(1)
    )
    return None if first is None else offer_in(await rounds_of(session, version.id), first)
