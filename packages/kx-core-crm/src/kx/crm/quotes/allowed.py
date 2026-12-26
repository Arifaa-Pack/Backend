"""The closed list of amounts that may be stated to a buyer on a deal (§11.1): the figures of the issued
quote and the unit prices offered on it in negotiation, all in the quote currency.

One definition for both checks: the AI's `DealContext.allowed_prices` (built by `kx.crm.gateway`) and a
salesperson's own reply to the buyer (`kx.crm.handover`). Moved unchanged from the gateway (19 Nov).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import AllowedPrice
from kx.core.money import MONEY_PLACES, q
from kx.crm.models import NegotiationRound, Product, Quote, QuoteLine, QuoteVersion
from kx.crm.quotes import service as quotes
from kx.crm.quotes.issuing import lines_of


@dataclass(frozen=True, slots=True)
class IssuedOffer:
    """The deal's latest issued quote version with its lines, and the amounts that may be stated."""

    number: str
    version: QuoteVersion
    lines: list[QuoteLine]
    prices: tuple[AllowedPrice, ...]


def allowed_prices(
    v: QuoteVersion,
    lines: list[QuoteLine],
    offers: list[NegotiationRound],
    packs: Mapping[int, int] | None = None,
) -> tuple[AllowedPrice, ...]:
    """Closed list of amounts the AI may state, all in the quote currency. A line issued since #362 (26 Dec)
    is already priced per unit, so its own figures are the per-unit ones. #151 (17 Dec live test): a line
    issued before then priced per piece (`packs`, by line number, the pieces per ERP unit) may also be stated
    per unit (2 decimals), the way the negotiation counts it."""
    cur = v.currency
    packs = packs or {}
    out = [
        AllowedPrice(amount=v.subtotal, currency=cur, label="subtotal"),
        AllowedPrice(amount=v.total, currency=cur, label="total"),
    ]
    if v.vat_amount:
        out.append(AllowedPrice(amount=v.vat_amount, currency=cur, label="vat"))
    for ln in lines:
        out += [
            AllowedPrice(amount=ln.unit_price, currency=cur, label=f"line {ln.line_no} unit price"),
            AllowedPrice(amount=ln.line_total, currency=cur, label=f"line {ln.line_no} total"),
        ]
        if (k := packs.get(ln.line_no, 1)) > 1:
            out.append(
                AllowedPrice(
                    amount=per_unit(ln.unit_price, k),
                    currency=cur,
                    label=f"line {ln.line_no} price per unit of {k} pcs",
                )
            )
    qty = lines[0].quantity if lines else None
    first_pack = packs.get(lines[0].line_no, 1) if lines else 1
    for r in offers:
        if r.offered_unit_price is None:
            continue
        out.append(AllowedPrice(amount=r.offered_unit_price, currency=cur, label=f"offer round {r.round_no}"))
        if first_pack > 1:
            out.append(
                AllowedPrice(
                    amount=per_unit(r.offered_unit_price, first_pack),
                    currency=cur,
                    label=f"offer round {r.round_no} per unit of {first_pack} pcs",
                )
            )
        if (n := r.buyer_ask_quantity or qty) is not None:
            out.append(
                AllowedPrice(
                    amount=q(r.offered_unit_price * n, MONEY_PLACES),
                    currency=cur,
                    label=f"offer round {r.round_no} total",
                )
            )
    unique: dict[tuple[Decimal, str], AllowedPrice] = {}
    for p in out:
        unique.setdefault((p.amount.normalize(), p.currency), p)
    return tuple(unique.values())


async def issued_offer(s: AsyncSession, deal_id: uuid.UUID) -> IssuedOffer | None:
    """None until a quote was issued: then nothing may be stated."""
    issued = await quotes.latest_version(s, deal_id, quotes.ISSUED)
    if issued is None:
        return None
    number = await s.scalar(select(Quote.number).where(Quote.id == issued.quote_id))
    lines = await lines_of(s, issued.id)
    offers = list(
        (
            await s.execute(
                select(NegotiationRound)
                .where(NegotiationRound.quote_version_id == issued.id)
                .order_by(NegotiationRound.round_no)
            )
        ).scalars()
    )
    packs = {ln.line_no: await pieces_per_unit(s, ln) for ln in lines}
    return IssuedOffer(number or "", issued, lines, allowed_prices(issued, lines, offers, packs))


def per_unit(price_per_piece: Decimal, pieces: int) -> Decimal:
    """#151: a piece price (a line issued before #362) as the price of one ERP unit, in fils (the way the
    ladder counts it)."""
    return q(price_per_piece * pieces, MONEY_PLACES)


async def allowed_prices_for(s: AsyncSession, deal_id: uuid.UUID) -> tuple[AllowedPrice, ...]:
    offer = await issued_offer(s, deal_id)
    return offer.prices if offer is not None else ()


async def pieces_per_unit(s: AsyncSession, line: QuoteLine) -> int:
    """#151 / #282: the pieces in one ERP unit of the line's product when the line is priced per piece (a
    line issued before #362). 1 for a line in units (#362: its price is already per unit) or sold loose."""
    if (
        line.pieces_per_unit > 1
        or line.product_id is None
        or line.unit not in ("pcs", "pc", "piece", "pieces")
    ):
        return 1
    pack = await s.scalar(select(Product.carton_qty).where(Product.id == line.product_id))
    return int(pack) if pack and pack > 1 else 1
