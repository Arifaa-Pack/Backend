"""#368 (26 Dec, Hamthan): the quotation follows what the buyer changes in the chat.

"Before the quotation is sent the changes go into the waiting draft; after it is sent, ONE new revision filled
with the price, the quantity and the delivery date, only after the customer confirms it in the chat, never one
per mention; the salesperson reviews and just approves."

* `follow_order`: the version that still waits for approval is rewritten with the buyer's order (same number:
  they never saw it) and a fresh approval opens. Before, a change after the draft stayed on the deal only, and
  the salesperson approved the old figures.
* `revise_for_buyer`: the one revision after the buyer's yes (`negotiation/order_changes.py` asks for it).

The price is only ever ours (Q3): the tier's list price, or in the same tier the last price our system offered
or a manager approved; the buyer's own figure is never used. What the CRM may not price goes to a person.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import ChangeField
from kx.core.logging import get_logger
from kx.core.texts import TEXTS
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, DealRequirement, Product, Quote, QuoteLine, QuoteSendGrant, QuoteVersion
from kx.crm.pricing.api import (
    PricingNeeded,
    QuantityOutsideTiers,
    current_tiers,
    pieces_per_unit_of,
    quantity_in_unit,
    resolve_tier,
    units_label,
    wants_printing,
)
from kx.crm.quotes.delivery import day_words, wanted_by
from kx.crm.quotes.expiry import PRICES_UPDATED, REPRICED
from kx.crm.quotes.service import (
    DraftPlan,
    KeptPrice,
    draft_first_quote,
    latest_version,
    request_quote,
    retire_live,
    revise_quote,
    tiers_of,
)

log = get_logger(__name__)

WAITING: Final = ("draft", "pending_approval", "overdue")
_PRICE_NOTES: Final = (PRICES_UPDATED, REPRICED)


@dataclass(frozen=True, slots=True)
class LineFacts:
    """What the price of one line depends on; `label` is only how it reads to the approver."""

    id: uuid.UUID
    product_id: uuid.UUID | None
    quantity: Decimal | None
    pieces_per_unit: int
    unit: str
    printed: bool
    country: str | None
    label: str = field(default="", compare=False)

    @property
    def amount(self) -> str:
        if self.quantity is None:
            return "no quantity"
        return units_label(self.quantity, self.pieces_per_unit, self.unit)


@dataclass(frozen=True, slots=True)
class OrderFacts:
    """The buyer's order as the quotation needs it, read before and after a change."""

    lines: tuple[LineFacts, ...]
    needed_by: date | None


@dataclass(frozen=True, slots=True)
class Offer:
    """The newest price our side offered on the main line (a ladder step or the manager's price) and the
    quantity it was made for, both in the quotation line's own units."""

    unit_price: Decimal
    quantity: Decimal


def _facts(r: DealRequirement) -> LineFacts:
    return LineFacts(
        id=r.id,
        product_id=r.product_id,
        quantity=r.quantity,
        pieces_per_unit=r.pieces_per_unit or 1,
        unit=r.unit or "pcs",
        printed=wants_printing(r.spec or {}),
        country=r.delivery_country,
        label=r.product_text or "the product",
    )


async def order_facts(session: AsyncSession, deal_id: uuid.UUID) -> OrderFacts:
    reqs = await deal_svc.requirements_of(session, deal_id)
    return OrderFacts(tuple(_facts(r) for r in reqs), wanted_by(reqs))


def what_changed(before: OrderFacts, after: OrderFacts) -> str:
    """The change in one line, for the approver ("quantity 10 units (10,000 pcs) instead of 6 units (6,000
    pcs); delivery by 20 January 2027")."""
    was = {ln.id: ln for ln in before.lines}
    several = len(after.lines) > 1
    parts: list[str] = []
    for ln in after.lines:
        old = was.pop(ln.id, None)
        of = f" of {ln.label}" if several else ""
        if old is None:
            parts.append(f"added {ln.amount} of {ln.label}")
            continue
        if ln.product_id != old.product_id and ln.label != old.label:
            parts.append(f"product {ln.label} instead of {old.label}")
        if (ln.quantity, ln.pieces_per_unit) != (old.quantity, old.pieces_per_unit):
            parts.append(f"quantity {ln.amount}{of} instead of {old.amount}")
        if ln.printed != old.printed:
            parts.append("with printing" if ln.printed else "without printing")
        if ln.country != old.country and ln.country:
            parts.append(f"delivery to {ln.country}")
    parts.extend(f"removed {ln.label}" for ln in was.values())
    if after.needed_by != before.needed_by and after.needed_by is not None:
        was_by = f" instead of {day_words(before.needed_by)}" if before.needed_by else ""
        parts.append(f"delivery by {day_words(after.needed_by)}{was_by}")
    return "; ".join(parts) or "the details of the order"


async def priced_by_hand(session: AsyncSession, version_id: uuid.UUID) -> bool:
    """A person set the price of a product line (custom, printed, unpriced: no price-list snapshot)."""
    return any(
        snap is None for line, snap in await tiers_of(session, version_id) if line.line_type == "product"
    )


async def _kept(
    session: AsyncSession, version: QuoteVersion, offer: Offer | None = None
) -> tuple[KeptPrice, ...]:
    rows = [(ln, s) for ln, s in await tiers_of(session, version.id) if ln.line_type == "product"]
    return tuple(
        KeptPrice(
            product_id=line.product_id,
            tier_id=None if snap is None else snap.price_tier_id,
            unit_price=line.unit_price,
            pieces_per_unit=line.pieces_per_unit,
            currency=version.currency,
            offer=offer.unit_price if offer is not None and n == 0 else None,
            offer_quantity=offer.quantity if offer is not None and n == 0 else None,
        )
        for n, (line, snap) in enumerate(rows)
    )


async def can_price(session: AsyncSession, line: QuoteLine, quantity: Decimal, deps: CrmDeps) -> bool:
    """The price list covers this quantity of the line's product (minimum order and tiers), so a revision can
    be drafted without a person. `quantity` counts the line's own units."""
    product = await session.get(Product, line.product_id) if line.product_id is not None else None
    if product is None or not product.is_active or not product.is_quotable:
        return False
    units = quantity_in_unit(quantity, line.pieces_per_unit, pieces_per_unit_of(product.carton_qty))
    if product.moq is not None and units < product.moq:
        return False
    tiers = await current_tiers(session, product.id, deps.now())
    if not tiers:
        return False
    try:
        resolve_tier(tiers, quantity_in_unit(quantity, line.pieces_per_unit, tiers[0].pieces_per_unit))
    except LookupError:
        return False
    return True


async def last_sent(session: AsyncSession, quote_id: uuid.UUID) -> QuoteVersion | None:
    """The newest version the buyer received: its send grant was used."""
    return (
        await session.execute(
            select(QuoteVersion)
            .join(QuoteSendGrant, QuoteSendGrant.quote_version_id == QuoteVersion.id)
            .where(QuoteVersion.quote_id == quote_id, QuoteSendGrant.consumed_at.is_not(None))
            .order_by(QuoteVersion.version_no.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _products(lines: Sequence[QuoteLine]) -> list[QuoteLine]:
    return [ln for ln in lines if ln.line_type == "product"]


async def tell_buyer_what_changed(session: AsyncSession, deal: Deal, version: QuoteVersion) -> None:
    """§13.3: the message with a revised quotation says what is new against the one the buyer has. The new
    date itself stays out of the message: the quotation says it, as the salesperson approves it. A re-quote
    after a price change keeps its own sentence first (#131)."""
    kept = next((t for t in _PRICE_NOTES if (version.change_summary or "").startswith(t)), None)
    sent = await last_sent(session, version.quote_id)
    if sent is None or sent.id == version.id:
        version.change_summary = kept
        return
    old = _products([ln for ln, _ in await tiers_of(session, sent.id)])
    new = _products([ln for ln, _ in await tiers_of(session, version.id)])
    lang = (await deal_svc.contact_of(session, deal)).language
    parts = []
    for n, line in enumerate(new):
        same = n < len(old) and (old[n].product_id, old[n].quantity, old[n].pieces_per_unit) == (
            line.product_id,
            line.quantity,
            line.pieces_per_unit,
        )
        if not same:
            said = units_label(line.quantity, line.pieces_per_unit, line.unit)
            which = "buyer.quote_changed_line" if len(new) > 1 else "buyer.quote_changed_quantity"
            parts.append(TEXTS.raw(which, lang).format(quantity=said, product=line.description))
    if version.delivery_time_text != sent.delivery_time_text:
        parts.append(TEXTS.raw("buyer.quote_changed_delivery", lang))
    news = TEXTS.raw("buyer.quote_changed", lang).format(what=", ".join(parts)) if parts else None
    version.change_summary = " ".join(x for x in (kept, news) if x) or None


async def follow_order(
    session: AsyncSession, deps: CrmDeps, deal: Deal, before: OrderFacts, actor: Actor
) -> QuoteVersion | None:
    """The version waiting for approval now says what the buyer's order says. None when nothing waits, when
    the change does not touch the quotation, or when a person has to price it. The caller holds the deal row,
    so an approval given in the same second either comes first (then the change is a revision) or finds its
    approval replaced."""
    after = await order_facts(session, deal.id)
    if after == before:
        return None
    version = await latest_version(session, deal.id)
    if version is None or version.status not in WAITING or version.kind == "final":
        return None  # nothing waits, or the buyer already agreed these terms (Approval 2)
    change = what_changed(before, after)
    if not after.lines:  # the only product was deleted: nobody may approve a quotation for it
        await _withdraw(session, deps, version)
        return None
    if after.lines == before.lines:
        redrafted = await revise_quote(
            session, deps, deal.id, QuoteEdits(), actor, plan=DraftPlan(into=version, change=change)
        )
    elif await priced_by_hand(session, version.id):
        await _to_person(session, deps, deal, change, actor)
        return None
    else:
        plan = DraftPlan(into=version, keep=await _kept(session, version), change=change)
        try:
            async with session.begin_nested():
                redrafted = await request_quote(session, deps, deal.id, actor, plan=plan)
        except (PricingNeeded, QuantityOutsideTiers) as exc:
            # the order can no longer be priced from the list: the old figures must not be approved either
            log.info("quote.draft_withdrawn", why=type(exc).__name__)
            await session.refresh(version)  # the refused redraft was undone: read both rows again
            await session.refresh(deal)
            await _withdraw(session, deps, version)
            await draft_first_quote(session, deps, deal.id, actor)  # gives the same cause to a person
            return None
    await tell_buyer_what_changed(session, deal, redrafted)
    log.info("quote.followed_order", version_no=redrafted.version_no, actor=actor.type)
    return redrafted


async def _withdraw(session: AsyncSession, deps: CrmDeps, version: QuoteVersion) -> None:
    quote = await session.get(Quote, version.quote_id)
    assert quote is not None
    await retire_live(session, quote, deps.now())


async def _to_person(session: AsyncSession, deps: CrmDeps, deal: Deal, change: str, actor: Actor) -> None:
    """A hand-priced quotation: only the person who priced it can price the change (D8). Staff who make the
    change themselves need no card about it."""
    if actor.type != "ai":
        return
    await change_requests.raise_change_request(
        session,
        deps,
        deal.id,
        type="quantity",
        buyer_text=f"The buyer changed the order while the quotation waits for approval: {change}",
        fields=(ChangeField(field="quantity", requested=change[:500]),),
        actor=actor,
    )


async def revise_for_buyer(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    base: QuoteVersion,
    *,
    before: OrderFacts,
    offer: Offer | None,
    actor: Actor,
) -> QuoteVersion:
    """The ONE revision after the buyer confirmed the change (already saved on the deal): Approval 1, then it
    replaces the quotation they have. Raises PricingNeeded / QuantityOutsideTiers when only a person can
    price it."""
    after = await order_facts(session, deal.id)
    change = f"{what_changed(before, after)} (confirmed in the chat)"
    if base.status == "expired":  # the earlier prices ended with it: today's list prices (#129)
        version = await request_quote(session, deps, deal.id, actor, plan=DraftPlan(change=change))
    elif after.lines == before.lines:
        edits = QuoteEdits()
        if offer is not None:
            edits = QuoteEdits(lines=(LineEdit(1, unit_price=offer.unit_price),))
        version = await revise_quote(session, deps, deal.id, edits, actor, plan=DraftPlan(change=change))
    else:
        plan = DraftPlan(keep=await _kept(session, base, offer), change=change)
        version = await request_quote(session, deps, deal.id, actor, plan=plan)
    await tell_buyer_what_changed(session, deal, version)
    return version
