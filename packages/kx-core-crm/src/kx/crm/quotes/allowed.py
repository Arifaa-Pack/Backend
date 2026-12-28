"""The closed list of amounts that may be stated to a buyer on a deal (§11.1): the figures of the quotation
they have, the unit prices offered on it in negotiation and (28 Dec, fix.md 28) our price for the order as it
is discussed now, all in the quote currency.

One definition for both checks: the AI's `DealContext.allowed_prices` (built by `kx.crm.gateway`) and a
salesperson's own reply to the buyer (`kx.crm.handover`). Moved from the gateway (19 Nov).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import AllowedPrice
from kx.core.money import MONEY_PLACES, q
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, NegotiationRound, Product, Quote, QuoteLine, QuoteVersion
from kx.crm.quotes.issuing import lines_of
from kx.crm.quotes.offers import rounds_of
from kx.crm.quotes.order import Order, order_now, with_buyer


@dataclass(frozen=True, slots=True)
class IssuedOffer:
    """The quotation the buyer has, with its lines, and the amounts that may be stated."""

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
        if (n := r.offered_quantity or r.buyer_ask_quantity or qty) is not None:
            out.append(
                AllowedPrice(
                    amount=q(r.offered_unit_price * n, MONEY_PLACES),
                    currency=cur,
                    label=f"offer round {r.round_no} total",
                )
            )
    return _once(out)


def _once(prices: Iterable[AllowedPrice]) -> tuple[AllowedPrice, ...]:
    unique: dict[tuple[Decimal, str], AllowedPrice] = {}
    for p in prices:
        unique.setdefault((p.amount.normalize(), p.currency), p)
    return tuple(unique.values())


def with_order(prices: Iterable[AllowedPrice], order: Order) -> tuple[AllowedPrice, ...]:
    """28 Dec (fix.md 13, 28): and our price for the order as it is discussed now, as the summary shows it
    before the final quotation. A line a person prices first has none; nothing before the first quotation."""
    out = list(prices)
    if order.version is None:
        return _once(out)
    for n, ln in enumerate(order.lines, start=1):
        for amount, what in ((ln.unit_price, "unit price"), (ln.total, "total")):
            if amount is not None:
                out.append(
                    AllowedPrice(amount=amount, currency=order.currency, label=f"order now, line {n} {what}")
                )
    if order.subtotal is not None:
        out.append(
            AllowedPrice(amount=order.subtotal, currency=order.currency, label="order now, total before VAT")
        )
    return _once(out)


async def issued_offer(s: AsyncSession, deal_id: uuid.UUID) -> IssuedOffer | None:
    """The quotation the buyer has; None until one was issued: then nothing may be stated. 28 Dec (fix.md 34):
    while a newer version waits for approval it is still the one they read, so the AI may go on talking about
    its prices."""
    issued = await with_buyer(s, deal_id)
    if issued is None:
        return None
    number = await s.scalar(select(Quote.number).where(Quote.id == issued.quote_id))
    lines = await lines_of(s, issued.id)
    offers = await rounds_of(s, issued.id)
    packs = {ln.line_no: await pieces_per_unit(s, ln) for ln in lines}
    return IssuedOffer(number or "", issued, lines, allowed_prices(issued, lines, offers, packs))


def per_unit(price_per_piece: Decimal, pieces: int) -> Decimal:
    """#151: a piece price (a line issued before #362) as the price of one ERP unit, in fils (the way the
    ladder counts it)."""
    return q(price_per_piece * pieces, MONEY_PLACES)


async def allowed_prices_for(s: AsyncSession, deps: CrmDeps, deal: Deal) -> tuple[AllowedPrice, ...]:
    offer = await issued_offer(s, deal.id)
    return () if offer is None else with_order(offer.prices, await order_now(s, deps, deal))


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
