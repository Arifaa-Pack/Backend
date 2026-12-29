"""28 Dec (Hamthan, fix.md 13, 28): the order as it is discussed now, worked out in one place.

The enquiry's lines say what the buyer wants now; the lines of the quotation they have say what was quoted. A
change the buyer says is saved on the enquiry at once, so this is the one reading for the AI, the summary the
buyer confirms, the negotiation, the staff's alerts and the final quotation. Before, each of them had its own:
the AI went back to 40 kg after the buyer said 60 kg.

The price of a line for the quantity discussed now is only ever ours (§11.1, Q3), the lowest of:

* what the price list says today for that quantity;
* the quotation's own price, when they take at least the quoted quantity or stay in its step of the list;
* our lowest offer (a price move, or the manager's price), when it was made for that quantity or less.

Whatever the list does not cover goes to a person first (`why`): below the minimum order, outside the steps of
the list, a price a person set for another quantity, a quotation with its own freight line. A price the
manager set for exactly that quantity settles it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import Changed
from kx.core.errors import DomainError
from kx.core.identity import sha256_hex
from kx.core.logging import get_logger
from kx.core.money import MONEY_PLACES, q
from kx.crm._shared.settings import BusinessSettings
from kx.crm.approvals import api as approvals
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Approval,
    Deal,
    DealRequirement,
    NegotiationRound,
    Product,
    ProductPriceTier,
    QuoteLine,
    QuoteLineTier,
    QuoteVersion,
)
from kx.crm.pricing.api import (
    list_pricing_inputs,
    pieces_per_unit_of,
    quantity_in_unit,
    units_label,
)
from kx.crm.quotes.delivery import day_words, delivery_for, time_words, wanted_by
from kx.crm.quotes.issuing import local_today
from kx.crm.quotes.offers import approved_for, offer_for, rounds_of
from kx.crm.quotes.order_lines import match_lines
from kx.crm.quotes.service import (
    ISSUED,
    costs_of,
    in_band,
    last_sent,
    latest_version,
    tier_snapshot,
    tiers_of,
)

log = get_logger(__name__)

# Why a line has no price yet: what a person has to do first (staff words: `WHY`)
Why = Literal[
    "priced_by_hand", "not_for_sale", "below_moq", "outside_list", "below_minimum", "no_price", "freight"
]
WHY: Final[dict[Why, str]] = {
    "priced_by_hand": "a person set this price for another quantity",
    "not_for_sale": "this item is not for sale in the catalogue",
    "below_moq": "the quantity is below the minimum order",
    "outside_list": "the price list has no price for this quantity",
    "below_minimum": "the approved special price is below the minimum for this quantity",
    "no_price": "this product has no catalogue price",
    "freight": "the freight on the quotation has to be priced again",
}


@dataclass(frozen=True, slots=True)
class OrderLine:
    """One product of the order; the quantity counts the quotation line's own units (#362)."""

    description: str
    quantity: Decimal | None
    unit: str = "pcs"
    pieces_per_unit: int = 1
    unit_price: Decimal | None = None
    why: Why | None = None
    line_no: int | None = None  # its line on the quotation; None: not on it yet
    requirement_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    quoted: QuoteLine | None = field(default=None, compare=False)
    base_price: Decimal | None = (
        None  # before our offers: the quoted price, or the list price for this quantity
    )
    # the price list's range for this quantity, in the quotation's currency (staff only, like
    # `quote_line_tiers`)
    tier: QuoteLineTier | None = field(default=None, compare=False)

    @property
    def total(self) -> Decimal | None:
        if self.unit_price is None or self.quantity is None:
            return None
        return q(self.unit_price * self.quantity, MONEY_PLACES)

    @property
    def replaced(self) -> bool:
        """The buyer took another product instead of the quoted one."""
        return self.quoted is not None and self.product_id != self.quoted.product_id

    @property
    def amount(self) -> str:
        return "" if self.quantity is None else units_label(self.quantity, self.pieces_per_unit, self.unit)


@dataclass(frozen=True, slots=True)
class Order:
    """The order now. `version`: the quotation the buyer has (None before the first one)."""

    version: QuoteVersion | None
    lines: tuple[OrderLine, ...]
    currency: str
    needed_by: date | None = None
    delivery_time: str | None = None  # as the next quotation prints it
    from_buyer: bool = False  # that time is the buyer's own date and nobody approved it yet
    city: str | None = None
    country: str | None = None
    collect: bool | None = None  # True: collects from our factory; False: delivered; None: not said
    incoterm: str | None = None
    freight: QuoteLine | None = None
    # 29 Dec: the buyer's quotation is no longer valid (marked by the nightly check, or past its last day)
    expired: bool = False

    @property
    def main(self) -> OrderLine | None:
        """The line the price is negotiated on: the quotation's first product."""
        return self.lines[0] if self.lines else None

    @property
    def why(self) -> Why | None:
        """The first thing a person has to settle before this order has a price."""
        return next((ln.why for ln in self.lines if ln.why is not None), None)

    @property
    def subtotal(self) -> Decimal | None:
        """The total before VAT, with the freight line; None while a line has no price."""
        totals = [ln.total for ln in self.lines]
        if not totals or any(t is None for t in totals):
            return None
        return sum((t for t in totals if t is not None), Decimal(0)) + (
            self.freight.line_total if self.freight is not None else Decimal(0)
        )

    @property
    def key(self) -> str:
        """What the buyer says yes to: any change of it asks for a new yes."""
        said = [
            *(
                f"{ln.product_id or ln.description}|{_plain(ln.quantity)}|{ln.pieces_per_unit}|{ln.unit}"
                f"|{_plain(ln.unit_price)}"
                for ln in self.lines
            ),
            self.currency if self.version is not None else "",  # no price before the first quotation
            self.delivery_time or "",
            "" if self.needed_by is None else self.needed_by.isoformat(),
            (self.city or "").casefold(),
            self.country or "",
            str(self.collect),
            self.incoterm or "",
            "" if self.freight is None else _plain(self.freight.line_total),
        ]
        return sha256_hex("\n".join(said).encode())[:32]

    @property
    def differences(self) -> tuple[Changed, ...]:
        """What is not as on the quotation the buyer has. The place and collecting are only on the enquiry
        (`change_requests`): the quotation does not print them."""
        v = self.version
        if v is None:
            return ()
        out: list[Changed] = []
        for ln in self.lines:
            old, no = ln.quoted, ln.line_no if len(self.lines) > 1 else None
            if old is None:
                out.append(Changed(field="added", now=f"{ln.amount} of {ln.description}".strip()))
                continue
            if ln.replaced:
                out.append(Changed(field="product", now=ln.description, was=old.description, line_no=no))
            was = units_label(old.quantity, old.pieces_per_unit, old.unit)
            if ln.quantity is not None and ln.amount != was:
                out.append(Changed(field="quantity", now=ln.amount, was=was, line_no=no))
            if ln.unit_price is not None and ln.unit_price != old.unit_price:
                now, before = (f"{v.currency} {_plain(p)}" for p in (ln.unit_price, old.unit_price))
                out.append(Changed(field="unit_price", now=now, was=before, line_no=no))
        day = self.needed_by
        if day is not None and day != v.delivery_requested_date and self.from_buyer:
            known = time_words(v.delivery_time_text, v.delivery_requested_date)
            out.append(Changed(field="delivery_date", now=day_words(day), was=known, day=day))
        return tuple(out)


def _plain(amount: Decimal | None) -> str:
    return "" if amount is None else format(amount.normalize(), "f")


async def with_buyer(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """The quotation the buyer has: the newest one issued to them. While a newer version waits for approval or
    was sent back, it is still the one before (a revision superseded it in the database only); an expired one
    counts no more."""
    if (issued := await latest_version(session, deal_id, ISSUED)) is not None:
        return issued
    latest = await latest_version(session, deal_id)
    if latest is None or latest.status == "expired":
        return None
    sent = await last_sent(session, latest.quote_id)
    return sent if sent is not None and sent.status == "superseded" else None


async def order_now(
    session: AsyncSession, deps: CrmDeps, deal: Deal, version: QuoteVersion | None = None
) -> Order:
    """The order as it is discussed now, with our price for every line (none before the first quotation)."""
    reqs = await deal_svc.requirements_of(session, deal.id)
    version = version or await with_buyer(session, deal.id)
    s = await deps.settings.get(session)
    now = deps.now()
    order = Order(
        version=version,
        lines=(),
        currency=deal.currency if version is None else version.currency,
        needed_by=wanted_by(reqs),
        city=next((r.delivery_city for r in reqs if r.delivery_city), None),
        country=next((r.delivery_country for r in reqs if r.delivery_country), None),
        collect=next((r.delivery_terms == "collect" for r in reqs if r.delivery_terms), None),
    )
    if version is None:
        latest = await latest_version(session, deal.id)
        ended = latest is not None and latest.status == "expired"
        return replace(order, lines=tuple([await _not_quoted(session, r) for r in reqs]), expired=ended)
    rows = await tiers_of(session, version.id)
    products = [(ln, snap) for ln, snap in rows if ln.line_type == "product"]
    freight = next((ln for ln, _ in rows if ln.line_type != "product"), None)
    expired = version.status == "expired" or (
        version.valid_until is not None and version.valid_until < local_today(now, s)
    )
    pricing = _Pricing(
        session=session,
        version=version,
        s=s,
        now=now,
        expired=expired,
        costs=frozenset(ln.id for ln, _ in await costs_of(session, version.id)),
        rounds=tuple(await rounds_of(session, version.id)),
    )
    behind = _behind(reqs, [ln for ln, _ in products], version)
    lines_now = []
    for n, (line, snap) in enumerate(products):
        if (other := behind.instead.get(line.line_no)) is not None:
            lines_now.append(await pricing.from_list(other, quoted=line, main=n == 0))
        else:
            lines_now.append(await pricing.quoted(line, snap, behind.same.get(line.line_no), main=n == 0))
    lines_now += [await pricing.from_list(r) for r in behind.added if r.product_id or r.product_text]
    delivery = await delivery_for(
        session, version.quote_id, reqs, default=version.delivery_time_text, today=local_today(now, s)
    )
    if freight is not None:
        lines_now = [replace(ln, why=ln.why or "freight") if _moved(ln) else ln for ln in lines_now]
    return replace(
        order,
        lines=tuple(lines_now),
        delivery_time=delivery.text,
        from_buyer=delivery.from_buyer,
        incoterm=version.incoterm,
        freight=freight,
        expired=expired,
    )


async def form_key(session: AsyncSession, deps: CrmDeps, deal: Deal, newest: QuoteVersion | None) -> str:
    """29 Dec: what a quotation form shows, in one word: the order as it is discussed now, and the approval
    that waits (every rewrite of a waiting version opens a new one). The form sends it back
    (`repeats.ensure_same_order`)."""
    order = await order_now(session, deps, deal, newest)
    step = None
    if newest is not None:
        open_ = select(Approval.id).where(
            Approval.quote_version_id == newest.id, Approval.status.in_(approvals.OPEN)
        )
        step = await session.scalar(open_.limit(1))
    return sha256_hex(f"{order.key}|{step or ''}".encode())[:32]


async def note_first_yes(session: AsyncSession, deps: CrmDeps, deal: Deal, version: QuoteVersion) -> None:
    """28 Dec (fix.md 28): the buyer said yes to the summary before the first quotation, and this one is made
    from exactly that order: its approver reads so."""
    check = deal.order_check or {}
    if version.kind == "final" or check.get("kind") != "first" or not check.get("confirmed_at"):
        return
    order = await order_now(session, deps, deal)
    if order.version is None and order.key == check.get("key"):
        version.buyer_confirmed_at = datetime.fromisoformat(str(check["confirmed_at"]))
        await session.flush()


def _moved(line: OrderLine) -> bool:
    return line.quoted is None or line.replaced or line.quantity != line.quoted.quantity


@dataclass(frozen=True, slots=True)
class _Behind:
    """The enquiry's lines beside the quotation's: the same product, another one the buyer took instead since
    the quotation, and products they added."""

    same: dict[int, DealRequirement]
    instead: dict[int, DealRequirement]
    added: list[DealRequirement]


def _behind(reqs: Sequence[DealRequirement], lines: Sequence[QuoteLine], version: QuoteVersion) -> _Behind:
    """A product that is not the quoted one counts as the buyer's wish only when it came after the quotation:
    before it, our salesperson knew and offered this one (#109)."""
    quoted = {ln.product_id for ln in lines if ln.product_id is not None}
    news = [r for r in reqs if r.product_id is None or r.product_id not in quoted]
    changed = [
        r for r in news if r.product_changed_at is not None and r.product_changed_at > version.created_at
    ]
    added = [r for r in news if r not in changed and r.created_at > version.created_at]
    same = match_lines([r for r in reqs if r not in changed and r not in added], lines)
    free = [ln.line_no for ln in lines if ln.line_no not in same]
    instead = dict(zip(free, changed, strict=False))
    return _Behind(same, instead, [*added, *changed[len(free) :]])


async def _not_quoted(session: AsyncSession, r: DealRequirement) -> OrderLine:
    product = await session.get(Product, r.product_id) if r.product_id is not None else None
    return OrderLine(
        description=(product.name if product is not None else r.product_text) or "",
        quantity=r.quantity,
        unit=r.unit or "pcs",
        pieces_per_unit=r.pieces_per_unit or 1,
        requirement_id=r.id,
        product_id=r.product_id,
    )


@dataclass(frozen=True, slots=True)
class _Pricing:
    """What the price of every line of one quotation is worked out from."""

    session: AsyncSession
    version: QuoteVersion
    s: BusinessSettings
    now: datetime
    expired: bool  # none of the quotation's prices counts any more: today's list does (29 Dec)
    costs: frozenset[uuid.UUID]  # v2 cost mode: lines priced from a cost snapshot (no price list)
    rounds: tuple[NegotiationRound, ...]

    async def quoted(
        self, line: QuoteLine, snap: QuoteLineTier | None, req: DealRequirement | None, *, main: bool
    ) -> OrderLine:
        """A line of the quotation with the quantity discussed now."""
        quantity = _wanted(line, req)
        base, tier, why = await self._base(line, snap, quantity)
        offers = offer_for(self.rounds, line, quantity) if main and not self.expired else None
        price = base if base is None or offers is None else min(base, offers)
        approved = approved_for(self.rounds, quantity) if main and not self.expired else None
        if approved is not None:
            price, why = approved if price is None else min(price, approved), None
        elif price is not None and tier is not None and tier is not snap and price < tier.min_price:
            same_step = snap is not None and tier.price_tier_id == snap.price_tier_id
            if not same_step:  # a special price given for another step of the list
                price, why = None, "below_minimum"
        return OrderLine(
            description=line.description,
            quantity=quantity,
            unit=line.unit,
            pieces_per_unit=line.pieces_per_unit,
            unit_price=price,
            why=why,
            line_no=line.line_no,
            requirement_id=None if req is None else req.id,
            product_id=line.product_id,
            quoted=line,
            base_price=base,
            tier=tier,
        )

    async def _base(
        self, line: QuoteLine, snap: QuoteLineTier | None, quantity: Decimal
    ) -> tuple[Decimal | None, QuoteLineTier | None, Why | None]:
        listed = self.expired and snap is not None and line.product_id is not None
        if quantity == line.quantity and not listed:
            return line.unit_price, snap, None
        if line.id in self.costs:
            return (
                (line.unit_price, None, None) if quantity > line.quantity else (None, None, "priced_by_hand")
            )
        product = await self.session.get(Product, line.product_id) if line.product_id is not None else None
        if snap is None or product is None:
            return None, None, "priced_by_hand"
        if not product.is_active or not product.is_quotable:
            return None, None, "not_for_sale"
        units = quantity_in_unit(quantity, line.pieces_per_unit, pieces_per_unit_of(product.carton_qty))
        if product.moq is not None and units < product.moq:
            return None, None, "below_moq"
        tier = await self._tier(product.id, quantity, line.pieces_per_unit)
        if tier is None:
            return None, None, "outside_list"
        base = tier.list_price
        if self.expired:
            return base, tier, None
        band = await self.session.get(ProductPriceTier, snap.price_tier_id) if snap.price_tier_id else None
        if quantity > line.quantity or (band is not None and in_band(band, quantity, line.pieces_per_unit)):
            base = min(base, line.unit_price)
        return base, tier, None

    async def _tier(self, product_id: uuid.UUID, quantity: Decimal, per: int) -> QuoteLineTier | None:
        fx = self.version.fx_rate_to_aed
        return await tier_snapshot(self.session, product_id, quantity, per, fx=fx, s=self.s, now=self.now)

    async def from_list(
        self, req: DealRequirement, *, quoted: QuoteLine | None = None, main: bool = False
    ) -> OrderLine:
        """A product the quotation does not have: at its catalogue price, or for a person to price."""
        plain = await _not_quoted(self.session, req)
        plain = replace(plain, quoted=quoted, line_no=None if quoted is None else quoted.line_no)
        try:
            found = await list_pricing_inputs(
                self.session, req, quote_fx=self.version.fx_rate_to_aed, now=self.now
            )
        except DomainError as exc:  # each refusal of the price list has its own reason (#206)
            log.info("order.no_price", reason=exc.extra.get("reason"))
            if main and req.product_id is not None and plain.quantity is not None:
                by_us = approved_for(self.rounds, plain.quantity, product_id=req.product_id)
                if by_us is not None:
                    return replace(plain, unit_price=by_us)
            return replace(plain, why=_REFUSED.get(str(exc.extra.get("reason")), "no_price"))
        assert found.product.id is not None
        tier = await self._tier(found.product.id, found.line.quantity, found.pieces_per_unit)
        base = found.line.unit_price
        rounds = [r for r in self.rounds if r.product_id == found.product.id]
        offers = offer_for(rounds, None, found.line.quantity, product_id=found.product.id) if main else None
        return replace(
            plain,
            description=found.description,
            quantity=found.line.quantity,
            unit=found.product.unit,
            pieces_per_unit=found.pieces_per_unit,
            unit_price=base if offers is None else min(base, offers),
            base_price=base,
            product_id=found.product.id,
            tier=tier,
        )


_REFUSED: Final[dict[str, Why]] = {
    "priced_by_hand": "no_price",
    "below_moq": "below_moq",
    "outside_tiers": "outside_list",
    "price_missing": "no_price",
}


def _wanted(line: QuoteLine, req: DealRequirement | None) -> Decimal:
    """The quantity the enquiry says now, in the quotation line's own units; the quoted one when the enquiry
    does not say it, or counts something else (kg beside a line in rolls)."""
    if req is None or req.quantity is None or _measure(req.unit) != _measure(line.unit):
        return line.quantity
    return quantity_in_unit(req.quantity, req.pieces_per_unit or 1, line.pieces_per_unit)


def _measure(unit: str | None) -> str:
    word = (unit or "pcs").strip().lower().rstrip("s") or "pc"
    return "pc" if word in ("pc", "piece", "unit") else word


_SAID: Final[dict[str, str]] = {
    "delivery_date": "delivery by ",
    "delivery_place": "delivery to ",
    "collection": "",
    "unit_price": "price ",
}


def in_words(changes: Sequence[Changed], *, several: bool = False) -> str:
    """The changes in one line, for staff ("quantity 60 kg instead of 40 kg; delivery by 9 January 2027
    instead of 28 December 2026")."""
    said = []
    for c in changes:
        of = f" (line {c.line_no})" if several and c.line_no is not None else ""
        instead = f" instead of {c.was}" if c.was else ""
        said.append(f"{_SAID.get(c.field, f'{c.field} ')}{c.now}{instead}{of}")
    return "; ".join(said)
