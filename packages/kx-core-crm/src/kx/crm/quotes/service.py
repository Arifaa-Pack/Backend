"""Quotes: build a priced version from the deal's requirements, freeze it, and open approval 1.

A deal has one quote (one number, Q-YYYY-NNNNN) with numbered versions. Each new version supersedes
the open ones (their approvals are cancelled and their grants revoked) so only one version can ever be
approved and sent. Lines are inserted while the version is 'draft'; the DB freezes them the moment
the version moves to 'pending_approval'.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import ChangeField, DealStage
from kx.core.currencies import QUOTE_CURRENCIES, STANDARD
from kx.core.errors import RuleViolation
from kx.core.event_payloads import StaffNotice
from kx.core.identity import new_id
from kx.core.logging import content, get_logger
from kx.core.money import MONEY_PLACES, UNIT_PRICE_PLACES, display, plain, q
from kx.core.units import per_words
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.quote_edits import BUYER_CHANGED, CHECK_DATE, LineEdit, QuoteEdits
from kx.crm._shared.settings import BusinessSettings
from kx.crm.approvals import api as approvals
from kx.crm.catalogue import api as catalogue
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Approval,
    ChangeRequest,
    Deal,
    DealRequirement,
    Product,
    ProductPriceTier,
    Quote,
    QuoteLine,
    QuoteLineCost,
    QuoteLineTier,
    QuoteSendGrant,
    QuoteVersion,
    Task,
)
from kx.crm.pricing.api import (
    ListPricingInputs,
    PricedLine,
    PriceMissing,
    PricingInputs,
    PricingNeeded,
    QuantityOutsideTiers,
    TierPrice,
    build_delivery_estimate,
    category_min_pct,
    convert_tier,
    current_tiers,
    fx_to_aed,
    fx_with_date,
    lead_time_text,
    list_pricing_inputs,
    min_price_for,
    pieces_per_unit_of,
    price_in_unit,
    price_line,
    pricing_inputs,
    quantity_in_unit,
    quote_totals,
    resolve_tier,
    tier_in_unit,
    units_label,
    vat_pct,
)
from kx.crm.quotes import grants
from kx.crm.quotes.delivery import Delivery, delivery_for, wanted_by
from kx.crm.quotes.issuing import lines_of, local_today
from kx.crm.quotes.order_lines import save_on_deal
from kx.crm.quotes.terms import clauses_for, terms_language
from kx.crm.rules import QUOTABLE_STAGES

if TYPE_CHECKING:
    from kx.crm.quotes.order import Order, OrderLine

log = get_logger(__name__)

VersionKind = Literal["initial", "revision", "counter", "final"]
ISSUED: Final = ("approved", "sent")
LIVE: Final = ("draft", "pending_approval", "overdue", "approved", "sent", "correction_requested")
_BEFORE_APPROVAL: Final = ("draft", "pending_approval", "overdue", "correction_requested")
# WP-E28: never after the final quote. #319 / #320 (16 Dec): a quote in progress (drafted, the deal still
# QUALIFIED until it is sent) can be corrected before Approval 1, as it could in QUOTATION before
_REVISABLE: Final = frozenset({DealStage.QUALIFIED, DealStage.QUOTATION, DealStage.NEGOTIATION})

# #7 (1 Dec): no payment or advance on the quote: the salesperson discusses payment (bank details stay as
# company information on the PDF)


@dataclass(frozen=True, slots=True)
class LineValues:
    """The buyer-visible values of one quote line (price-list mode has no cost or markup)."""

    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal
    product_id: uuid.UUID | None = None
    line_type: str = "product"  # #322: or "freight", the transport line the salesperson prices
    # #362 (26 Dec): `quantity` counts units of this many pieces and `unit_price` is per unit (1 = pieces)
    pieces_per_unit: int = 1


@dataclass(frozen=True, slots=True)
class DraftLine:
    """A priced line plus its staff-only snapshot, ready to insert: the cost snapshot (v2 cost mode) or
    the price-list snapshot (v1: list price, minimum, steps)."""

    priced: PricedLine | LineValues
    cost: QuoteLineCost | None = None
    tier: QuoteLineTier | None = None


@dataclass(frozen=True, slots=True)
class VersionTerms:
    """§11.2 delivery and terms, D10 default delivery time, D11 signature, §10 printed FX line."""

    delivery_time_text: str | None = None
    delivery_place: str | None = None
    payment_terms_text: str | None = None
    fx_rate: Decimal | None = None
    fx_rate_date: date | None = None
    signed_by_user_id: uuid.UUID | None = None
    # #368 (26 Dec): the buyer's own date taken into account, and whether the text is that date, unapproved
    delivery_requested_date: date | None = None
    delivery_from_buyer: bool = False


@dataclass(frozen=True, slots=True)
class KeptPrice:
    """#368 (26 Dec, Q3): the price a revision the buyer asked for keeps while the quantity stays in the same
    price tier: the quotation's own price, or the last one our system offered or a manager approved for at
    least that quantity. Never the buyer's own counter-price. Per `pieces_per_unit` pieces, in the quotation's
    currency; `offer_quantity` counts the same units. `before`: what the buyer was quoted before this one, for
    a quantity that goes back to its tier."""

    product_id: uuid.UUID | None
    tier_id: uuid.UUID | None
    unit_price: Decimal
    pieces_per_unit: int
    currency: str
    offer: Decimal | None = None
    offer_quantity: Decimal | None = None
    before: KeptPrice | None = None


@dataclass(frozen=True, slots=True)
class DraftPlan:
    """#368: how a version that follows an earlier one is drafted. `into`: rewrite this version, which still
    waits for approval, instead of adding another one; `keep`: the prices the buyer has, per product line, in
    order; `change`: what the buyer changed (for the approver); `currency` and `incoterm`: those of the
    quotation it follows (before, a revision fell back to the country's currency and the standard delivery
    terms, whatever the salesperson had quoted)."""

    into: QuoteVersion | None = None
    keep: tuple[KeptPrice, ...] = ()
    change: str | None = None
    currency: str | None = None
    incoterm: str | None = None


def _cost_snapshot(inp: PricingInputs, pl: PricedLine) -> QuoteLineCost:
    c = inp.line.cost
    return QuoteLineCost(
        material_rate_id=inp.rate.id,
        material_rate=c.material_rate_per_kg,
        kg_per_1000=c.kg_per_1000,
        yield_pct=c.yield_pct,
        production_per_1000=c.production_per_1000,
        packaging_per_1000=c.packaging_per_1000,
        freight_per_1000=c.freight_per_1000,
        unit_cost=pl.unit_cost,
        markup_pct=pl.markup_pct,
        margin_rule_id=inp.band.rule_id,
        markup_min_pct=inp.band.markup_min_pct,
        markup_max_pct=inp.band.markup_max_pct,
    )


def _approver_summary(
    inputs: Sequence[PricingInputs],
    drafts: Sequence[DraftLine],
    currency: str,
    total: Decimal,
    estimate: object,
) -> str:
    """Internal summary for the approver (manager/MD may see markup; the buyer and AI never do)."""
    parts = []
    for inp, d in zip(inputs, drafts, strict=True):
        p = d.priced
        assert isinstance(p, PricedLine)  # cost mode only
        warn = " — PRICE REVIEW DUE" if inp.staleness == "warn" else ""
        parts.append(
            f"{p.quantity:,.0f} x {inp.product.sku} @ {currency} {p.unit_price} (markup {p.markup_pct}% "
            f"of {inp.band.markup_min_pct}-{inp.band.markup_max_pct}%); {inp.rate.material_code} rate "
            f"approved {inp.rate_age_days} d ago{warn}; {'lane ' + inp.lane.code if inp.lane else 'EXW'}"
        )
    parts.append(f"Total {currency} {display(total, currency):,}; delivery est. {estimate}")
    return "\n".join(parts)


async def quote_for(session: AsyncSession, deal: Deal) -> Quote:
    """The deal's quote, created on first use."""
    quote = (
        await session.execute(select(Quote).where(Quote.deal_id == deal.id).limit(1))
    ).scalar_one_or_none()
    if quote is None:
        quote = Quote(id=new_id(), deal_id=deal.id)
        session.add(quote)
        await session.flush()
    return quote


async def latest_version(
    session: AsyncSession, deal_id: uuid.UUID, statuses: Sequence[str] | None = None
) -> QuoteVersion | None:
    stmt = (
        select(QuoteVersion)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.deal_id == deal_id)
        .order_by(QuoteVersion.version_no.desc())
        .limit(1)
    )
    if statuses:
        stmt = stmt.where(QuoteVersion.status.in_(statuses))
    return (await session.execute(stmt)).scalar_one_or_none()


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


async def costs_of(session: AsyncSession, version_id: uuid.UUID) -> list[tuple[QuoteLine, QuoteLineCost]]:
    """MD-only: lines with their cost snapshot."""
    stmt = (
        select(QuoteLine, QuoteLineCost)
        .join(QuoteLineCost, QuoteLineCost.quote_line_id == QuoteLine.id)
        .where(QuoteLine.quote_version_id == version_id)
        .order_by(QuoteLine.line_no)
    )
    return [r.tuple() for r in (await session.execute(stmt)).all()]


async def tiers_of(
    session: AsyncSession, version_id: uuid.UUID
) -> list[tuple[QuoteLine, QuoteLineTier | None]]:
    """Staff-only: lines with their price-list snapshot (None for a line the salesperson priced by hand)."""
    stmt = (
        select(QuoteLine, QuoteLineTier)
        .outerjoin(QuoteLineTier, QuoteLineTier.quote_line_id == QuoteLine.id)
        .where(QuoteLine.quote_version_id == version_id)
        .order_by(QuoteLine.line_no)
    )
    return [(r[0], r[1]) for r in (await session.execute(stmt)).all()]


async def retire_live(session: AsyncSession, quote: Quote, now: datetime) -> str | None:
    """Retire every live version of the quote; returns the correction note of the latest, if any."""
    live = list(
        (
            await session.execute(
                select(QuoteVersion)
                .where(QuoteVersion.quote_id == quote.id, QuoteVersion.status.in_(LIVE))
                .order_by(QuoteVersion.version_no.desc())
            )
        ).scalars()
    )
    if not live:
        return None
    ids = [v.id for v in live]
    note = (
        (
            await session.scalar(
                select(Approval.decision_note)
                .where(Approval.quote_version_id == ids[0], Approval.status == "correction_requested")
                .order_by(Approval.decided_at.desc())
                .limit(1)
            )
        )
        if live[0].status == "correction_requested"
        else None
    )
    await _cancel_approvals(session, ids)
    await grants.revoke_open(session, ids, "superseded", now)
    for v in live:
        v.status = "superseded"
    await session.flush()
    return note


async def _cancel_approvals(session: AsyncSession, version_ids: Sequence[uuid.UUID]) -> None:
    await session.execute(
        update(Approval)
        .where(Approval.quote_version_id.in_(version_ids), Approval.status.in_(approvals.OPEN))
        .values(status="cancelled")
    )


async def _insert_version(
    session: AsyncSession,
    *,
    quote: Quote,
    deal: Deal,
    kind: VersionKind,
    currency: str,
    fx: Decimal,
    drafts: Sequence[DraftLine],
    vat: Decimal,
    incoterm: str,
    lane_id: uuid.UUID | None,
    s: BusinessSettings,
    language: str,
    summary: str,
    estimate_id: uuid.UUID | None,
    actor: Actor,
    correction_note: str | None,
    terms: VersionTerms | None = None,
    plan: DraftPlan | None = None,
) -> QuoteVersion:
    """Store a priced version, frozen and ready for its approval. #368 (26 Dec): with `plan.into` the version
    that still waits for approval is rewritten instead (same number: the buyer never saw it); its approval is
    cancelled and the caller opens a new one, so nobody can approve figures they did not see."""
    terms = terms or VersionTerms()
    plan = plan or DraftPlan()
    totals = quote_totals((d.priced.line_total for d in drafts), vat)
    values: dict[str, Any] = {
        "currency": currency,
        "fx_rate_to_aed": fx,
        "subtotal": totals.subtotal,
        "vat_rate": vat,
        "vat_amount": totals.vat_amount,
        "total": totals.total,
        "total_aed": q(totals.total * fx, MONEY_PLACES),
        "incoterm": incoterm,
        "freight_lane_id": lane_id,
        "validity_days": s.quote_validity_days,
        "clauses": clauses_for(
            language, s.quote_validity_days, incoterm == "EXW", extra=s.extra_terms(terms_language(language))
        ),
        "approver_summary": _for_approver(summary, plan, terms),
        "delivery_estimate_id": estimate_id,
        "correction_note": correction_note,
        "delivery_time_text": terms.delivery_time_text,
        "delivery_place": terms.delivery_place,
        # #7 (1 Dec, CRM-17): no payment terms on a v1 quote, whatever the setting, the edits or the base
        # version say; the salesperson agrees payment with the buyer after READY_TO_CLOSE (SRS §11.2)
        "payment_terms_text": None,
        "fx_rate": terms.fx_rate,
        "fx_rate_date": terms.fx_rate_date,
        "signed_by_user_id": terms.signed_by_user_id,
        "delivery_requested_date": terms.delivery_requested_date,
        "delivery_from_buyer": terms.delivery_from_buyer,
        "buyer_confirmed_at": None,  # their yes was to what it said before
    }
    before: dict[str, Any] | None = None
    if (version := plan.into) is None:
        next_no = (
            await session.scalar(
                select(func.coalesce(func.max(QuoteVersion.version_no), 0)).where(
                    QuoteVersion.quote_id == quote.id
                )
            )
            or 0
        ) + 1
        version = QuoteVersion(
            id=new_id(),
            quote_id=quote.id,
            version_no=next_no,
            kind=kind,
            status="draft",
            created_by_type="ai" if actor.type == "ai" else "user",
            created_by=actor.id,
            **values,
        )
        session.add(version)
        await session.flush()
    else:
        before = {"total": version.total, "delivery_time_text": version.delivery_time_text}
        await _cancel_approvals(session, [version.id])
        version.status = "draft"  # the DB lets the lines of a draft be written again
        await session.flush()
        await session.execute(delete(QuoteLine).where(QuoteLine.quote_version_id == version.id))
        for name, value in values.items():
            setattr(version, name, value)
        await session.flush()
    for no, d in enumerate(drafts, start=1):
        p = d.priced
        line = QuoteLine(
            id=new_id(),
            quote_version_id=version.id,
            line_no=no,
            product_id=p.product_id,
            description=p.description,
            quantity=p.quantity,
            unit=p.unit,
            unit_price=p.unit_price,
            line_total=p.line_total,
            line_type=getattr(p, "line_type", "product"),
            pieces_per_unit=getattr(p, "pieces_per_unit", 1),
        )
        session.add(line)
        await session.flush()
        for snap in (d.cost, d.tier):
            if snap is not None:
                snap.quote_line_id = line.id
                session.add(snap)
    await session.flush()
    version.status = "pending_approval"  # from here the DB freezes prices and lines
    quote.current_version_id = version.id
    await session.flush()
    did = f"({version.kind}) drafted" if before is None else "updated before approval"
    why = f" ({plan.change})" if plan.change else ""
    await record(
        session,
        actor,
        "quote.version_created" if before is None else "quote.version_updated",
        "quote_version",
        version.id,
        before=before,
        after={
            "kind": version.kind,
            "version_no": version.version_no,
            "total": version.total,
            "currency": currency,
        },
        timeline=Timeline(
            "quote",
            f"Quote {quote.number} v{version.version_no} {did}{why}: {currency} "
            f"{display(version.total, currency):,}",
            deal.id,
            deal.primary_contact_id,
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
    )
    await _check_erp_cost(session, quote, version, deal, drafts=drafts, actor=actor)
    return version


def _for_approver(summary: str, plan: DraftPlan, terms: VersionTerms) -> str:
    """The approval card's text: what is quoted, what the buyer changed (#368) and, when the delivery time is
    the buyer's own date, the warning to verify it."""
    parts = [summary]
    if plan.change:
        parts.append(f"{BUYER_CHANGED}{plan.change}")
    if terms.delivery_from_buyer:
        parts.append(f"Delivery '{terms.delivery_time_text}'. {CHECK_DATE}")
    return "\n".join(parts)


async def _check_erp_cost(
    session: AsyncSession,
    quote: Quote,
    version: QuoteVersion,
    deal: Deal,
    *,
    drafts: Sequence[DraftLine],
    actor: Actor,
) -> None:
    """#112 (27 Nov): a line priced below the item's ERP cost per piece (the cost per pack / pieces per pack)
    alerts the manager and the MD before anyone approves it. The figures stay in their cost view: the
    salesperson's approval card never shows a cost. #362: the line's price is per its unit."""
    fx = version.fx_rate_to_aed
    lines = [
        (d.priced.product_id, d.priced.unit_price * fx, getattr(d.priced, "pieces_per_unit", 1))
        for d in drafts
        if d.priced.product_id is not None
    ]
    below = set(await catalogue.below_cost(session, lines))
    if not below:
        return
    numbers = [no for no, d in enumerate(drafts, start=1) if d.priced.product_id in below]
    heads = [await staff.manager_user(session), await staff.first_active(session, "md")]
    notify = tuple({u.id: staff.staff_contact(u) for u in heads if u is not None}.values())
    which = ", ".join(str(n) for n in numbers)
    await record(
        session,
        actor,
        "quote.below_erp_cost",
        "quote_version",
        version.id,
        after={"lines": numbers},
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=notify,
                text=f"Deal {deal.number}: quote {quote.number} v{version.version_no} prices line {which} "
                "below the ERP cost. Check it before it is approved (ERP costs).",
                key=f"below-erp-cost:{version.id}",
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class _ListLine:
    """One line of a list-price draft: its inputs and the unit price it is quoted at."""

    inputs: ListPricingInputs
    unit_price: Decimal

    @property
    def kept(self) -> bool:
        return self.unit_price != self.inputs.line.unit_price

    @property
    def total(self) -> Decimal:
        return q(self.unit_price * self.inputs.line.quantity, MONEY_PLACES)


def _kept_for(keep: Sequence[KeptPrice], n: int, product_id: uuid.UUID | None) -> KeptPrice | None:
    """The price held for the n-th product line: the one in its place when it is the same product, else the
    only one of that product (a line was added or taken away)."""
    if n < len(keep) and keep[n].product_id == product_id:
        return keep[n]
    same = [k for k in keep if k.product_id == product_id]
    return same[0] if len(same) == 1 else None


async def _price_held(
    session: AsyncSession,
    kept: KeptPrice | None,
    *,
    quantity: Decimal,
    pieces_per_unit: int,
    currency: str,
    listed: Decimal,
) -> Decimal | None:
    """#368 (Q3): the price the buyer already has from us, while the quantity stays in the same price tier:
    never above `listed`, today's list price. An offer made for a larger quantity is not kept for a smaller
    one. None when no earlier price covers this quantity: the list price counts."""
    while kept is not None:
        band = await session.get(ProductPriceTier, kept.tier_id) if kept.tier_id is not None else None
        if band is None or kept.currency != currency or not in_band(band, quantity, pieces_per_unit):
            kept = kept.before
            continue
        price = kept.unit_price
        if kept.offer is not None and kept.offer_quantity is not None:
            asked = quantity_in_unit(quantity, pieces_per_unit, kept.pieces_per_unit)
            price = kept.offer if asked >= kept.offer_quantity else price
        return min(q(price_in_unit(price, kept.pieces_per_unit, pieces_per_unit), UNIT_PRICE_PLACES), listed)
    return None


def in_band(band: ProductPriceTier, quantity: Decimal, pieces_per_unit: int) -> bool:
    held = quantity_in_unit(quantity, pieces_per_unit, band.pieces_per_unit)
    return band.min_qty <= held and (band.max_qty is None or held <= band.max_qty)


def _aed_warning(inputs: Sequence[ListPricingInputs], fx: Decimal, total: Decimal) -> str:
    """#8: the approver sees both AED figures when they differ by rounding (never printed on the PDF)."""
    if fx == 1:
        return ""
    listed = sum((i.line.quantity * i.tier.list_price for i in inputs), Decimal(0))
    reference = q(total * fx, MONEY_PLACES)
    if q(listed, MONEY_PLACES) == reference:
        return ""
    return f" AED reference {reference:,.2f} vs AED list {q(listed, MONEY_PLACES):,.2f} (rounding, #8)."


async def _list_summary(
    session: AsyncSession, drafts: Sequence[DraftLine], currency: str, total: Decimal
) -> str:
    """Approval-card summary for the salesperson (staff-only: may name the minimum, §11.3). #362: in the
    item's units, prices per unit ("6 units (6,000 pcs) x ALC-750 @ AED 320.00 per unit")."""
    parts = []
    for d in drafts:
        p, listed = d.priced, d.tier
        if getattr(p, "line_type", "product") != "product":
            continue
        product = await session.get(Product, p.product_id) if p.product_id is not None else None
        pieces = getattr(p, "pieces_per_unit", 1)
        if listed is None:
            source = "priced by hand"
        else:
            source = f"list price; minimum {currency} {plain(listed.min_price)}"
            if p.unit_price != listed.list_price:
                source = f"kept from the earlier quotation; list price {currency} {plain(listed.list_price)}"
                source += f"; minimum {currency} {plain(listed.min_price)}"
        parts.append(
            f"{units_label(p.quantity, pieces, p.unit)} x {p.description if product is None else product.sku}"
            f" @ {currency} {plain(p.unit_price)} {per_words(pieces, p.unit, short=True)} ({source})"
        )
    parts.append(f"Total {currency} {display(total, currency):,}")
    return "\n".join(parts)


async def _request_list_quote(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    reqs: Sequence[DealRequirement],
    s: BusinessSettings,
    actor: Actor,
    now: datetime,
    plan: DraftPlan,
) -> tuple[QuoteVersion, bool]:
    """v1 (D6, §11.1): every line at its tier's list price, converted at the day's FX, VAT by country. #368:
    a change the buyer confirmed keeps the price they already have in the same tier. Returns the version and
    whether a kept price is below the minimum (the manager approves it first, D3)."""
    currency = plan.currency or s.quote_currency(reqs[0].delivery_country, deal.currency)
    try:
        fx, fx_date = await fx_with_date(session, currency, now.date())
    except RuleViolation:  # no stored rate yet: AED, never a guess
        currency, (fx, fx_date) = "AED", (Decimal(1), None)
    deal.currency = currency
    inputs = [await list_pricing_inputs(session, r, quote_fx=fx, now=now) for r in reqs]
    lines: list[_ListLine] = []
    for n, i in enumerate(inputs):
        price = await _price_held(
            session,
            _kept_for(plan.keep, n, i.product.id),
            quantity=i.line.quantity,
            pieces_per_unit=i.pieces_per_unit,
            currency=currency,
            listed=i.line.unit_price,
        )
        lines.append(_ListLine(i, i.line.unit_price if price is None else price))
    special = any(ln.kept and ln.unit_price < ln.inputs.snapshot_min for ln in lines)
    drafts = [
        DraftLine(
            LineValues(
                i.description,
                i.line.quantity,
                i.product.unit,
                ln.unit_price,
                ln.total if ln.kept else i.line.line_total,
                i.product.id,
                pieces_per_unit=i.pieces_per_unit,
            ),
            tier=QuoteLineTier(
                price_tier_id=i.tier.tier_id,
                list_price=i.snapshot_list,
                min_price=i.snapshot_min,
                max_steps=s.max_steps,
                fx_rate_to_aed=fx,
            ),
        )
        for ln in lines
        for i in (ln.inputs,)
    ]
    # #322: a re-quote (a price change, #131) keeps the freight line the salesperson added before
    if (prior := await latest_version(session, deal.id, (*LIVE, "expired"))) is not None and (
        freight := _freight_line(await lines_of(session, prior.id), QuoteEdits(), prior.fx_rate_to_aed, fx)
    ) is not None:
        drafts.append(freight)
    contact = await deal_svc.contact_of(session, deal)
    quote = await quote_for(session, deal)
    note = plan.into.correction_note if plan.into else await retire_live(session, quote, now)
    has_versions = bool(await session.scalar(select(func.count()).where(QuoteVersion.quote_id == quote.id)))
    vat = vat_pct(reqs[0], s)
    total = quote_totals((d.priced.line_total for d in drafts), vat).total
    delivery = await delivery_for(
        session, quote.id, reqs, default=lead_time_text(inputs[0].product), today=local_today(now, s)
    )
    version = await _insert_version(
        session,
        quote=quote,
        deal=deal,
        kind="revision" if has_versions else "initial",
        currency=currency,
        fx=fx,
        drafts=drafts,
        vat=vat,
        incoterm=plan.incoterm or s.default_incoterm,
        lane_id=None,
        s=s,
        language=contact.language,
        summary=await _list_summary(session, drafts, currency, total)
        + ("" if any(ln.kept for ln in lines) else _aed_warning(inputs, fx, total)),
        estimate_id=None,
        actor=actor,
        correction_note=note,
        terms=VersionTerms(
            delivery_time_text=delivery.text,
            delivery_place=delivery.place,
            payment_terms_text=s.payment_terms_text,
            fx_rate=None if fx == 1 else fx,
            fx_rate_date=fx_date,
            signed_by_user_id=deal.owner_user_id,
            delivery_requested_date=delivery.requested,
            delivery_from_buyer=delivery.from_buyer,
        ),
        plan=plan,
    )
    return version, special


async def request_quote(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    actor: Actor,
    *,
    plan: DraftPlan | None = None,
) -> QuoteVersion:
    """Price every requirement, freeze a new version, open approval 1 (#368: `plan` for a version that follows
    the buyer's change, `quotes/buyer_changes.py`).

    v1 (`pricing.mode = 'price_list'`): the tier's list price (§11.1). v2 (`'cost'`): the top of the MD's
    markup band on cost, with the delivery estimate."""
    now = deps.now()
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    stage = DealStage(deal.stage)
    if stage not in QUOTABLE_STAGES:
        raise RuleViolation(f"a quote can be requested only when the deal is qualified (stage is {stage})")
    s = await deps.settings.get(session)
    reqs = await deal_svc.requirements_of(session, deal.id)
    if not reqs:
        raise RuleViolation("deal has no requirements to quote")
    if s.pricing_mode == "price_list":
        version, special = await _request_list_quote(
            session, deps, deal, reqs=reqs, s=s, actor=actor, now=now, plan=plan or DraftPlan()
        )
        return await _after_draft(
            session, deps, s, deal=deal, version=version, stage=stage, actor=actor, now=now, special=special
        )
    fx = await fx_to_aed(session, deal.currency, now.date())
    inputs = [await pricing_inputs(session, deal, r, s=s, quote_fx=fx, now=now) for r in reqs]
    drafts = [
        DraftLine(pl, _cost_snapshot(inp, pl)) for inp in inputs for pl in (price_line(inp.line, inp.band),)
    ]
    first = inputs[0]
    estimate = await build_delivery_estimate(
        session, deal, first.requirement, costing=first.costing, lane=first.lane, now=now
    )
    contact = await deal_svc.contact_of(session, deal)
    quote = await quote_for(session, deal)
    note = await retire_live(session, quote, now)
    has_versions = bool(await session.scalar(select(func.count()).where(QuoteVersion.quote_id == quote.id)))
    vat = vat_pct(reqs[0], s)
    total = quote_totals((d.priced.line_total for d in drafts), vat).total
    delivery = await delivery_for(
        session, quote.id, reqs, default=lead_time_text(first.product), today=local_today(now, s)
    )
    version = await _insert_version(
        session,
        quote=quote,
        deal=deal,
        kind="revision" if has_versions else "initial",
        currency=deal.currency,
        fx=fx,
        drafts=drafts,
        vat=vat,
        incoterm=inputs[0].incoterm,
        lane_id=inputs[0].lane.id if inputs[0].lane else None,
        s=s,
        language=contact.language,
        summary=_approver_summary(inputs, drafts, deal.currency, total, estimate.estimated_delivery),
        estimate_id=estimate.id,
        actor=actor,
        correction_note=note,
        terms=VersionTerms(  # #335 / #368
            delivery_time_text=delivery.text,
            delivery_place=delivery.place,
            delivery_requested_date=delivery.requested,
            delivery_from_buyer=delivery.from_buyer,
        ),
    )
    return await _after_draft(session, deps, s, deal=deal, version=version, stage=stage, actor=actor, now=now)


async def _after_draft(
    session: AsyncSession,
    deps: CrmDeps,
    s: BusinessSettings,
    *,
    deal: Deal,
    version: QuoteVersion,
    stage: DealStage,
    actor: Actor,
    now: datetime,
    special: bool = False,
) -> QuoteVersion:
    """Open approval 1. #319 / #320 (16 Dec): the stage does not move here: the deal stays QUALIFIED (or
    NEGOTIATION for a revised quote, #327) with the "Quotation in progress" badge, and reaches QUOTATION only
    when the approved quote is sent (`grants.consume_grant`). `special` (D7): a catalogue product priced by
    hand has no minimum to check, so the manager approves the price first (special_price), then the
    salesperson's approval follows as for a price below the minimum."""
    quote = await session.get(Quote, version.quote_id)
    assert quote is not None
    await approvals.open_approval(
        session,
        deps,
        s,
        deal=deal,
        quote=quote,
        version=version,
        kind="special_price" if special else ("revision" if version.kind == "revision" else "initial"),
        role=approvals.initial_role(version.total_aed, s),
        actor=actor,
        now=now,
    )
    return version


def _agreed_summary(order: Order, confirmed: bool) -> str:
    """The approver's lines for an agreement (staff only). 19 Dec (#355): an item sold per unit of N pieces
    reads as the buyer heard it, "120 units (60,000 pcs) @ AED 56.35 per unit" (#151, #282; #362: the line
    counts units and its price is per unit); foil "75 kg @ AED 12.50 per kg" (#363). 28 Dec (fix.md 28): every
    line, the total and whether the buyer said yes to exactly this order."""
    said = []
    for ln in order.lines:
        pieces = ln.pieces_per_unit
        assert ln.unit_price is not None
        price = display(ln.unit_price, order.currency) if pieces > 1 else plain(ln.unit_price)
        of = f" of {ln.description}" if len(order.lines) > 1 else ""
        said.append(f"{ln.amount}{of} @ {order.currency} {price} {per_words(pieces, ln.unit, short=True)}")
    parts = [f"Agreed with buyer: {'; '.join(said)}"]
    if confirmed:
        parts.append("The buyer confirmed this order summary in the chat")
    return "\n".join(parts)


async def create_final_version(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    *,
    actor: Actor,
    change: str | None = None,
    confirmed_at: datetime | None = None,
) -> QuoteVersion:
    """§14.3: the buyer agreed: a 'final' version of the order as it was discussed (28 Dec, `quotes/order.py`:
    every line with its quantity and our price, the date they named), sent to Approval 2 by the deal's
    salesperson (§14.4, D1). `change`: what differs from the quotation the buyer has, for the approver;
    `confirmed_at`: the buyer's yes to the summary of exactly this order."""
    now = deps.now()
    s = await deps.settings.get(session)
    issued = order.version
    if issued is None:
        raise RuleViolation("no approved quote to agree on")
    if order.why is not None or not order.lines or any(ln.total is None for ln in order.lines):
        raise RuleViolation(
            "this order has no price yet: the salesperson prices it first", reason="order_not_priced"
        )
    quote = await session.get(Quote, issued.quote_id)
    assert quote is not None
    costs = {line.id: cost for line, cost in await costs_of(session, issued.id)}
    drafts = [_agreed_line(ln, costs) for ln in order.lines]
    if (freight := order.freight) is not None:
        drafts.append(
            DraftLine(
                LineValues(
                    freight.description,
                    freight.quantity,
                    freight.unit,
                    freight.unit_price,
                    freight.line_total,
                    freight.product_id,
                    freight.line_type,
                    freight.pieces_per_unit,
                )
            )
        )
    contact = await deal_svc.contact_of(session, deal)
    await retire_live(session, quote, now)
    version = await _insert_version(
        session,
        quote=quote,
        deal=deal,
        kind="final",
        currency=issued.currency,
        fx=issued.fx_rate_to_aed,
        drafts=drafts,
        vat=issued.vat_rate if order.country is None else s.vat_for(order.country),
        incoterm=issued.incoterm,
        lane_id=issued.freight_lane_id,
        s=s,
        language=contact.language,
        summary=_agreed_summary(order, confirmed_at is not None),
        estimate_id=issued.delivery_estimate_id,
        actor=actor,
        correction_note=None,
        terms=VersionTerms(  # §14.3: the agreed price and the terms of the issued quote
            delivery_time_text=order.delivery_time,
            delivery_place=issued.delivery_place,
            payment_terms_text=issued.payment_terms_text,
            fx_rate=issued.fx_rate,
            fx_rate_date=issued.fx_rate_date,
            signed_by_user_id=deal.owner_user_id or issued.signed_by_user_id,
            delivery_requested_date=order.needed_by or issued.delivery_requested_date,
            delivery_from_buyer=order.from_buyer,
        ),
        plan=DraftPlan(change=change),
    )
    version.buyer_confirmed_at = confirmed_at
    await approvals.open_approval(
        session,
        deps,
        s,
        deal=deal,
        quote=quote,
        version=version,
        kind="final",
        role=approvals.initial_role(version.total_aed, s),
        actor=actor,
        now=now,
    )
    return version


def _agreed_line(ln: OrderLine, costs: Mapping[uuid.UUID, QuoteLineCost]) -> DraftLine:
    assert ln.unit_price is not None and ln.quantity is not None and ln.total is not None
    cost = costs.get(ln.quoted.id) if ln.quoted is not None else None
    if cost is not None:  # v2 cost mode: MD cost snapshot at the agreed markup
        price, unit_cost = ln.unit_price, cost.unit_cost
        markup = q((price / unit_cost - 1) * 100, Decimal("0.01")) if unit_cost else cost.markup_pct
        pl = PricedLine(
            ln.description, ln.quantity, ln.unit, unit_cost, markup, price, ln.total, ln.product_id
        )
        snap = QuoteLineCost(**{c: getattr(cost, c) for c in _COST_COLS}, markup_pct=markup)
        return DraftLine(pl, cost=snap)
    return DraftLine(
        LineValues(
            ln.description,
            ln.quantity,
            ln.unit,
            ln.unit_price,
            ln.total,
            ln.product_id,
            pieces_per_unit=ln.pieces_per_unit,
        ),
        tier=None if ln.tier is None else QuoteLineTier(**{c: getattr(ln.tier, c) for c in _TIER_COLS}),
    )


async def take_back(
    session: AsyncSession, deps: CrmDeps, deal: Deal, version: QuoteVersion, *, actor: Actor, why: str
) -> QuoteVersion | None:
    """28 Dec (fix.md 28): the version that waits for approval is stopped (the buyer changed the order, or the
    request it was made for was declined), and the quotation the buyer has counts again. Returns that one."""
    quote = await session.get(Quote, version.quote_id)
    assert quote is not None
    await retire_live(session, quote, deps.now())
    sent = await last_sent(session, quote.id)
    if sent is not None and sent.status == "superseded":
        sent.status, quote.current_version_id = "sent", sent.id
    await session.flush()
    back = f"; quotation v{sent.version_no} counts again" if sent is not None else ""
    await record(
        session,
        actor,
        "quote.version_stopped",
        "quote_version",
        version.id,
        after={"status": version.status, "why": why},
        timeline=Timeline(
            "quote",
            f"Quote {quote.number} v{version.version_no} stopped before approval: {why}{back}",
            deal.id,
            deal.primary_contact_id,
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
    )
    return sent if sent is not None and sent.status == "sent" else None


# ---------------------------------------------------------------- §11.3 "Edit then approve"
@dataclass(frozen=True, slots=True)
class ManualLine:
    """A line the salesperson prices by hand (custom, printed or unpriced product, D8). #362 (26 Dec): for a
    catalogue item sold in packs the quantity is in its units and the price per unit, unless
    `pieces_per_unit` says otherwise (1 = counted in pieces)."""

    description: str
    quantity: Decimal
    unit_price: Decimal
    unit: str = "pcs"
    product_id: uuid.UUID | None = None
    pieces_per_unit: int | None = None  # None: the item's own pieces per unit


async def manual_quote(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    lines: Sequence[ManualLine],
    *,
    delivery_time_text: str | None,
    actor: Actor,
    buyer_note: str | None = None,
) -> QuoteVersion:
    """§10 / D8 / §23 scenario 5: the salesperson builds the quote by hand (unit price and delivery time).
    #209 (16 Dec, Hamthan; changes D-5 of 18 Nov): the manager approves the hand price first
    (special_price) only when it is below the item's minimum price, or when no minimum is known (no catalogue
    item, or no price tier for the quantity, e.g. custom printing); at or above the minimum it goes to the
    salesperson's Approval 1 like any quote. The lines carry no price-list snapshot, so the AI never
    negotiates them. Closes the open "Pricing needed" tasks of the deal."""
    if not lines:
        raise RuleViolation("a quote needs at least one line")
    now = deps.now()
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    stage = DealStage(deal.stage)
    if stage not in QUOTABLE_STAGES:
        raise RuleViolation(f"a quote can be built only for a qualified deal (stage is {stage})")
    s = await deps.settings.get(session)
    reqs = await deal_svc.requirements_of(session, deal.id)
    country = reqs[0].delivery_country if reqs else None
    currency = s.quote_currency(country, deal.currency)
    deal.currency = currency
    fx, fx_date = await fx_with_date(session, currency, now.date())
    drafts = []
    special = False
    for ln in lines:
        if ln.quantity <= 0 or ln.unit_price <= 0:
            raise RuleViolation("quantity and unit price must be positive")
        total = q(ln.unit_price * ln.quantity, MONEY_PLACES)
        per = await _manual_unit(session, ln)
        drafts.append(
            DraftLine(
                LineValues(
                    ln.description,
                    ln.quantity,
                    ln.unit,
                    ln.unit_price,
                    total,
                    ln.product_id,
                    pieces_per_unit=per,
                )
            )
        )
        special = special or await _below_minimum(session, ln, per, fx=fx, s=s, now=now)
    contact = await deal_svc.contact_of(session, deal)
    quote = await quote_for(session, deal)
    await retire_live(session, quote, now)
    has_versions = bool(await session.scalar(select(func.count()).where(QuoteVersion.quote_id == quote.id)))
    delivery = _typed_or(  # #368: no delivery time typed: the buyer's date, else the earlier wording
        delivery_time_text,
        None,
        await delivery_for(session, quote.id, reqs, default=None, today=local_today(now, s)),
        reqs,
    )
    version = await _insert_version(
        session,
        quote=quote,
        deal=deal,
        kind="revision" if has_versions else "initial",
        currency=currency,
        fx=fx,
        drafts=drafts,
        vat=s.vat_for(country),
        incoterm=s.default_incoterm,
        lane_id=None,
        s=s,
        language=contact.language,
        summary="Priced by hand by the salesperson (custom / unpriced item)",
        estimate_id=None,
        actor=actor,
        correction_note=None,
        terms=VersionTerms(
            delivery_time_text=delivery.text,
            payment_terms_text=s.payment_terms_text,
            fx_rate=None if fx == 1 else fx,
            fx_rate_date=fx_date,
            signed_by_user_id=deal.owner_user_id,
            delivery_requested_date=delivery.requested,
            delivery_from_buyer=delivery.from_buyer,
        ),
    )
    version.change_summary = buyer_note
    # 28 Dec: the enquiry says what the salesperson typed, so the order and its changes are read from one
    # place
    typed = await lines_of(session, version.id)
    await save_on_deal(session, deal, typed, {ln.line_no: ln.quantity for ln in typed}, actor)
    await pricing_done(session, deal.id, now=now, by=actor.user_id)
    await session.flush()
    # #209 (16 Dec): the manager first only below the minimum or without one (was D-5: every hand price)
    return await _after_draft(
        session, deps, s, deal=deal, version=version, stage=stage, actor=actor, now=now, special=special
    )


async def _manual_unit(session: AsyncSession, line: ManualLine) -> int:
    """#362: the pieces in one counted unit of a hand-priced line: as sent, else the catalogue item's own
    pieces per unit when its quantity is in pieces (or units), else 1."""
    if line.pieces_per_unit is not None:
        return max(line.pieces_per_unit, 1)
    if line.product_id is None or line.unit not in _PIECE_WORDS:
        return 1
    return pieces_per_unit_of(
        await session.scalar(select(Product.carton_qty).where(Product.id == line.product_id))
    )


_PIECE_WORDS: Final = frozenset({"pcs", "pc", "piece", "pieces", "unit", "units"})


async def _below_minimum(
    session: AsyncSession, line: ManualLine, per: int, *, fx: Decimal, s: BusinessSettings, now: datetime
) -> bool:
    """#209: a hand price needs the manager when it is below the item's minimum for that quantity (in the
    quote currency), or when no minimum is known: no catalogue item, or no price tier holds the quantity.
    #362: the quantity and price are in units of `per` pieces."""
    if line.product_id is None:
        return True
    snap = await tier_snapshot(session, line.product_id, line.quantity, per, fx=fx, s=s, now=now)
    return snap is None or line.unit_price < snap.min_price


async def pricing_needed(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, why: str, actor: Actor
) -> Task:
    """§10 / D8 / §23 scenario 5: a "Pricing needed" task for the salesperson, who prices it by hand. One
    open task per deal: a buyer who asks again in a later turn adds nothing (live test 2 Dec: two tasks)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)  # the lock serialises two requests at once
    open_task = select(Task).where(
        Task.deal_id == deal.id, Task.kind == "pricing_needed", Task.status == "open"
    )
    if (existing := (await session.execute(open_task.limit(1))).scalar_one_or_none()) is not None:
        return existing
    owner = await staff.approver_for(session, deal)
    s = await deps.settings.get(session)
    task = Task(
        deal_id=deal.id,
        kind="pricing_needed",
        assigned_user_id=owner.id,
        due_at=s.alert_window().add_open_minutes(deps.now(), s.change_request_sla_working_hours * 60),
        payload={"reason": why[:500]},
    )
    session.add(task)
    await session.flush()
    await record(
        session,
        actor,
        "quote.pricing_needed",
        "deal",
        deal.id,
        after={"reason": why[:500], "task_id": task.id},
        timeline=Timeline(
            "pricing_needed",
            f"Pricing needed for {owner.full_name}: {why[:300]}",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return task


async def pricing_done(
    session: AsyncSession, deal_id: uuid.UUID, *, now: datetime, by: uuid.UUID | None = None
) -> None:
    """The deal has its price: the "Pricing needed" task is closed."""
    await session.execute(
        update(Task)
        .where(Task.deal_id == deal_id, Task.kind == "pricing_needed", Task.status == "open")
        .values(status="done", done_at=now, done_by=by)
    )


async def warn_catalogue_gap(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    exc: PricingNeeded | QuantityOutsideTiers,
    actor: Actor,
) -> bool:
    """#126 (decided 3 Dec) / #206 (16 Dec): when the catalogue stopped a quote (an item with no price, or
    price tiers that do not cover the quantity) the manager and the MD are warned which product and what is
    missing (once a day per product and gap, the notice key), so the catalogue gets fixed and not only this
    deal. False when the cause is not a catalogue gap (an item priced by hand by design, a quantity below the
    minimum order, a deal line not matched yet)."""
    if isinstance(exc, PriceMissing):
        gap, what, todo = "price-missing", "has no price", "Every product needs a price: add its price tiers"
    elif isinstance(exc, QuantityOutsideTiers) and exc.extra.get("reason") == "outside_tiers":
        gap, what, todo = "tiers-gap", "has no price tier for the quantity asked", "Add a tier that covers it"
    else:
        return False
    deal = await deal_svc.get_deal(session, deal_id)
    people = {
        u.id: staff.staff_contact(u)
        for u in (await staff.manager_user(session), await staff.md_user(session))
    }
    await record(
        session,
        actor,
        "catalogue.price_missing" if gap == "price-missing" else "catalogue.tiers_gap",
        "product",
        exc.product_id,
        after={"sku": exc.sku, "deal_id": deal.id, "cause": str(exc.extra.get("reason") or gap)},
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=tuple(people.values()),
                text=f"{exc.sku} ({exc.name}) {what}, so deal {deal.number} could not be quoted "
                f"automatically. {todo} in Catalogue > Products.",
                key=f"{gap}:{exc.product_id}:{deps.now().date().isoformat()}",
            ),
        ),
    )
    return True


async def _already_asked(session: AsyncSession, deal_id: uuid.UUID, why: str) -> bool:
    """One open card per reason, as for the "Pricing needed" task. Live check 27 Dec: the AI asked for the
    quotation, the step after "qualified" asked for it again two seconds later, and the salesperson got the
    same card and the same alert twice. The deal lock serialises the two. 28 Dec: the card may hold more than
    this by now, so each of its rows says its own reason."""
    await deal_svc.get_deal(session, deal_id, lock=True)
    if any(r.get("why") == why for r in await change_requests.open_changes(session, deal_id)):
        return True
    same = select(ChangeRequest.id).where(
        ChangeRequest.deal_id == deal_id,
        ChangeRequest.type == "quantity",
        ChangeRequest.buyer_text == why[:4000],
        ChangeRequest.status.in_(change_requests.OPEN),
    )
    return await session.scalar(same.limit(1)) is not None


async def draft_first_quote(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor
) -> QuoteVersion | None:
    """Draft the quote, or hand it to a person when the backend may not price it. One path for the AI's
    quotation tool and for a deal a salesperson enters by hand (#103, CRM-10), so both behave the same: a
    product the backend may not price (custom, printed, unpriced: D8) becomes the "Pricing needed" task; a
    quantity below the MOQ or outside the tiers becomes a quantity change request (D12). The AI never guesses
    a price either way. The draft runs in a savepoint: a refused draft leaves no half-written rows and the
    caller's transaction goes on. Returns the new version, or None when a person prices it."""
    try:
        async with session.begin_nested():
            return await request_quote(session, deps, deal_id, actor)
    except PricingNeeded as exc:
        # WP-G4c: no draft; a person prices it (the "Pricing needed" task)
        log.info("quote.needs_person", why=type(exc).__name__, **content(detail=str(exc)))
        await pricing_needed(session, deps, deal_id, str(exc), actor)
        await warn_catalogue_gap(session, deps, deal_id, exc, actor)
    except QuantityOutsideTiers as exc:
        log.info("quote.needs_person", why=str(exc.extra.get("reason") or "quantity_outside_tiers"))
        await warn_catalogue_gap(session, deps, deal_id, exc, actor)  # #206: tiers that do not cover it
        if await _already_asked(session, deal_id, str(exc)):
            return None
        reqs = await deal_svc.requirements_of(session, deal_id)
        req = reqs[0] if reqs else None
        # #362: the line counts units for an item sold in packs: "6 units (3,000 pcs)", else "3,000 pcs"
        asked = (
            units_label(req.quantity, req.pieces_per_unit or 1, req.unit or "pcs")
            if req is not None and req.quantity
            else "?"
        )
        await change_requests.raise_change_request(
            session,
            deps,
            deal_id,
            type="quantity",
            buyer_text=str(exc),
            fields=(ChangeField(field="quantity", requested=asked),),
            by_system=True,
            actor=actor,
        )
    return None


async def set_cover_note(session: AsyncSession, deal_id: uuid.UUID, note: str, actor: Actor) -> None:
    """Store the AI's cover line on the version waiting for approval (the salesperson sees it there; the
    send grant hashes it with the rest of the message at approval). #246 (16 Dec): written once per version,
    from quote.submitted: a line already there (a redelivered event, a revised version that kept its base's
    line, a staff edit) is never replaced."""
    version = await latest_version(session, deal_id, ("pending_approval", "overdue"))
    if version is None or not note.strip() or version.cover_note:
        return
    version.cover_note = note.strip()[:500]
    await session.flush()
    await record(
        session,
        actor,
        "quote.cover_note",
        "quote_version",
        version.id,
        after={"cover_note": version.cover_note},
    )


async def _revised_line(
    session: AsyncSession,
    line: QuoteLine,
    old_snap: QuoteLineTier | None,
    e: LineEdit,
    *,
    held: KeptPrice | None,
    buyers_change: bool,
    currency: str,
    old_fx: Decimal,
    fx: Decimal,
    s: BusinessSettings,
    now: datetime,
) -> tuple[DraftLine, bool]:
    """One product line of a revision with the salesperson's edit, and whether its price needs the manager
    (below the minimum, or a catalogue product with no tier, D7). #368: another quantity the buyer asked for
    keeps the price they have from us (`held`) in its tier, else the list price counts."""
    rebased = fx != old_fx
    snap = old_snap
    old_price = q(line.unit_price * old_fx / fx, Decimal("0.000001")) if rebased else line.unit_price
    price = old_price if e.unit_price is None else e.unit_price
    qty = line.quantity if e.quantity is None else e.quantity
    if price <= 0 or qty <= 0:
        raise RuleViolation(f"line {line.line_no}: price and quantity must be positive")
    if snap is not None and (rebased or qty != line.quantity) and line.product_id is not None:
        # a new quantity may sit in another tier (or outside them: then it is priced by hand, D12)
        snap = await tier_snapshot(session, line.product_id, qty, line.pieces_per_unit, fx=fx, s=s, now=now)
    new_tier, price = _tier_price(old_snap, snap, price, edited=e.unit_price is not None)
    if buyers_change and qty != line.quantity and e.unit_price is None:
        if snap is None:
            raise PricingNeeded(
                f"line {line.line_no}: the price list has no price for this quantity", reason="outside_tiers"
            )
        kept = await _price_held(
            session,
            held,
            quantity=qty,
            pieces_per_unit=line.pieces_per_unit,
            currency=currency,
            listed=snap.list_price,
        )
        new_tier, price = True, snap.list_price if kept is None else kept
    total = (
        line.line_total
        if not rebased and (price, qty) == (line.unit_price, line.quantity)
        else q(price * qty, MONEY_PLACES)
    )
    new_snap: QuoteLineTier | None = None
    special = False
    if snap is not None:
        # in another tier its list price is the ceiling; in the same tier a price already above it stays
        ceiling = snap.list_price if new_tier else max(snap.list_price, old_price)
        if price > ceiling:
            raise RuleViolation(f"line {line.line_no}: the unit price may not exceed the list price")
        special = price < snap.min_price
        new_snap = QuoteLineTier(**{c: getattr(snap, c) for c in _TIER_COLS})
    elif line.product_id is not None:
        special = True  # D7: a catalogue product with no tier is priced by hand -> the manager approves
    values = LineValues(
        line.description, qty, line.unit, price, total, line.product_id, pieces_per_unit=line.pieces_per_unit
    )
    return DraftLine(values, tier=new_snap), special


FREIGHT_TEXT: Final = "Freight"


def _freight_line(
    lines: Sequence[QuoteLine], edits: QuoteEdits, old_fx: Decimal, fx: Decimal
) -> DraftLine | None:
    """#322 (16 Dec): the freight as its own line, priced by the salesperson in the quote currency (never
    inside a product price): an amount in the edit adds or changes it, 0 removes it, no amount keeps the base
    version's line (converted when the currency changed)."""
    old = next((ln for ln in lines if ln.line_type == "freight"), None)
    if edits.freight is not None:
        amount = edits.freight
    elif old is not None:
        amount = old.line_total if old_fx == fx else q(old.line_total * old_fx / fx, MONEY_PLACES)
    else:
        return None
    if amount <= 0:
        return None
    text = (edits.freight_description or (old.description if old else "") or FREIGHT_TEXT).strip()
    return DraftLine(LineValues(text, Decimal(1), "lot", amount, amount, None, "freight"))


async def tier_snapshot(
    session: AsyncSession,
    product_id: uuid.UUID,
    qty: Decimal,
    pieces_per_unit: int,
    *,
    fx: Decimal,
    s: BusinessSettings,
    now: datetime,
) -> QuoteLineTier | None:
    """Price-list snapshot for `qty` in the quote currency, or None when no tier contains it. #362: `qty`
    counts units of `pieces_per_unit` pieces (the line's unit); the snapshot's prices are per that unit."""
    product = await session.get(Product, product_id)
    tiers = tuple(tier_in_unit(t, pieces_per_unit) for t in await current_tiers(session, product_id, now))
    try:
        tier = resolve_tier(tiers, qty)
    except LookupError:
        return None
    assert product is not None
    floor = min_price_for(tier, await category_min_pct(session, product.category_code))
    conv = convert_tier(TierPrice(tier.list_price, floor, tier.tier_id, tier.pieces_per_unit), fx)
    assert conv.min_price is not None
    return QuoteLineTier(
        price_tier_id=tier.tier_id,
        list_price=conv.list_price,
        min_price=min(conv.min_price, conv.list_price),
        max_steps=s.max_steps,
        fx_rate_to_aed=fx,
    )


def _ensure_revisable(stage: DealStage) -> None:
    """D10: a closed deal gets no new priced version. WP-E28 (§5 stage rules, §7A.1): a quote is revised only
    while it is being discussed; after the final quote the buyer first reopens the price (back to
    NEGOTIATION), and PAYMENT / WON deals keep the quote their order was made from."""
    if stage is DealStage.LOST:
        raise RuleViolation("this deal is LOST: reopen it before revising the quote", reason="deal_lost")
    if stage not in _REVISABLE:
        hint = " (move it back to NEGOTIATION if the buyer reopens the price)" * (
            stage is DealStage.READY_TO_CLOSE
        )
        raise RuleViolation(
            f"the quote is revised while it is prepared or discussed (QUALIFIED with a quote in progress, "
            f"QUOTATION or NEGOTIATION); the deal is {stage}{hint}",
            reason="stage",
        )


def _tier_price(
    old: QuoteLineTier | None, new: QuoteLineTier | None, price: Decimal, *, edited: bool
) -> tuple[bool, Decimal]:
    """§12.2 rule 5 (4 Dec audit): a quantity that moves the line into another tier gets that tier's list
    price unless the salesperson typed one; before, the old price stayed (10,000 x 0.28 -> 50,000 x 0.28
    instead of the 50,000 tier's 0.25). Returns (moved to another tier, the price)."""
    moved = new is not None and old is not None and new.price_tier_id != old.price_tier_id
    return moved, (new.list_price if moved and new is not None and not edited else price)


@dataclass(frozen=True, slots=True)
class _RevisedLines:
    drafts: list[DraftLine]
    recounted: dict[int, Decimal]  # the lines with another quantity, by the base version's line number
    repriced: bool
    special: bool  # a price the manager approves first


async def _revised_lines(
    session: AsyncSession,
    base: QuoteVersion,
    products: Sequence[tuple[QuoteLine, QuoteLineTier | None]],
    edits: QuoteEdits,
    plan: DraftPlan,
    *,
    currency: str,
    fx: Decimal,
    s: BusinessSettings,
    now: datetime,
) -> _RevisedLines:
    """The product lines of `base` with the edits. In place, a line that did not change keeps the approval it
    already had for its price."""
    by_no = {e.line_no: e for e in edits.lines}
    drafts: list[DraftLine] = []
    recounted: dict[int, Decimal] = {}
    repriced = special = False
    for n, (line, old_snap) in enumerate(products):
        draft, below = await _revised_line(
            session,
            line,
            old_snap,
            by_no.get(line.line_no, LineEdit(line.line_no)),
            held=_kept_for(plan.keep, n, line.product_id),
            buyers_change=plan.change is not None,
            currency=currency,
            old_fx=base.fx_rate_to_aed,
            fx=fx,
            s=s,
            now=now,
        )
        drafts.append(draft)
        if draft.priced.quantity != line.quantity:
            recounted[line.line_no] = draft.priced.quantity
        repriced = repriced or draft.priced.unit_price != line.unit_price
        special = special or (below and (plan.into is None or line.line_no in recounted))
    return _RevisedLines(drafts, recounted, repriced, special)


async def revise_quote(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    edits: QuoteEdits,
    actor: Actor,
    *,
    plan: DraftPlan | None = None,
) -> QuoteVersion:
    """A new version from the latest one with the salesperson's edits (§11.3.3: approval locks a version,
    any change creates a new one). A unit price must stay between the tier minimum and the list price; a
    price below the minimum first goes to the manager as a special price (§11.3, §12.2 rule 4, D3). #368: with
    `plan` it follows the buyer's change instead (the same lines, a new delivery date), in place while the
    version still waits for approval."""
    now = deps.now()
    plan = plan or DraftPlan()
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    _ensure_revisable(DealStage(deal.stage))
    s = await deps.settings.get(session)
    base = plan.into or await latest_version(session, deal.id, (*LIVE, "expired"))
    if base is None:
        raise RuleViolation("there is no quote to revise yet")
    quote = await session.get(Quote, base.quote_id)
    assert quote is not None
    waiting_for_manager = plan.into is not None and await _open_kind(session, plan.into.id) == "special_price"
    currency, fx, fx_date = base.currency, base.fx_rate_to_aed, base.fx_rate_date
    if base.currency not in QUOTE_CURRENCIES and not edits.currency:  # issued before 27 Dec
        edits = replace(edits, currency=STANDARD)
    if edits.currency and edits.currency.upper() != base.currency:
        # The buyer asked for another currency (live test 18 Nov: "can you share me in the usd"). Before,
        # the quote currency followed the delivery country only, so staff could not do it. Prices typed
        # with the edit are in the new currency; the others convert at today's rate; tiers are re-read.
        currency = edits.currency.upper()
        if currency not in QUOTE_CURRENCIES:
            raise RuleViolation(
                f"a quotation is in AED or USD; {currency} is not one of them", reason="currency"
            )
        fx, fx_date = await fx_with_date(session, currency, now.date())
        deal.currency = currency
    based = await tiers_of(session, base.id)
    products = [(line, snap) for line, snap in based if line.line_type != "freight"]  # #322: carried below
    revised = await _revised_lines(
        session, base, products, edits, plan, currency=currency, fx=fx, s=s, now=now
    )
    drafts = revised.drafts
    if (freight := _freight_line([ln for ln, _ in based], edits, base.fx_rate_to_aed, fx)) is not None:
        drafts.append(freight)
    incoterm = edits.incoterm or base.incoterm
    contact = await deal_svc.contact_of(session, deal)
    reqs = await deal_svc.requirements_of(session, deal.id)
    delivery = _typed_or(
        edits.delivery_time_text,
        base,
        await delivery_for(session, quote.id, reqs, default=None, today=local_today(now, s)),
        reqs,
    )
    cover_note = edits.cover_note or base.cover_note
    await save_on_deal(session, deal, [line for line, _ in products], revised.recounted, actor)
    if plan.into is None:
        await retire_live(session, quote, now)
    special = revised.special or waiting_for_manager  # not approved yet: the manager's step starts again
    if plan.change is None:
        summary = edits.note or "Revised by the salesperson"
    elif revised.recounted or revised.repriced:
        total = quote_totals((d.priced.line_total for d in drafts), base.vat_rate).total
        summary = await _list_summary(session, drafts, currency, total)
    else:
        summary = _SAME_LINES
    version = await _insert_version(
        session,
        quote=quote,
        deal=deal,
        # §14 "edit then approve" keeps a final quote that still waits for Approval 2 final; a final quote
        # already sent, which the buyer reopened (READY_TO_CLOSE -> NEGOTIATION), is revised like any other
        # quote: Approval 1, and the final quote comes again only when the buyer agrees (§5 step 9, §14.1)
        kind="final" if base.kind == "final" and base.status in _BEFORE_APPROVAL else "revision",
        currency=currency,
        fx=fx,
        drafts=drafts,
        vat=base.vat_rate,
        incoterm=incoterm,
        lane_id=base.freight_lane_id,
        s=s,
        language=contact.language,
        summary=summary + (" — special price below the minimum" if special else ""),
        estimate_id=base.delivery_estimate_id,
        actor=actor,
        correction_note=edits.note if plan.into is None else plan.into.correction_note,
        terms=VersionTerms(
            delivery_time_text=delivery.text,
            delivery_requested_date=delivery.requested,
            delivery_from_buyer=delivery.from_buyer,
            delivery_place=edits.delivery_place or base.delivery_place,
            payment_terms_text=edits.payment_terms_text or base.payment_terms_text,
            fx_rate=(None if fx == 1 else fx) if fx != base.fx_rate_to_aed else base.fx_rate,
            fx_rate_date=fx_date,
            signed_by_user_id=deal.owner_user_id or base.signed_by_user_id,
        ),
        plan=plan,
    )
    if plan.into is None:  # in place, `tell_buyer_what_changed` words it again
        version.change_summary = edits.buyer_note
    version.cover_note = cover_note
    await session.flush()
    # #327 (16 Dec): a revised quote keeps the deal in NEGOTIATION, with the "Quotation in progress" badge
    await approvals.open_approval(
        session,
        deps,
        s,
        deal=deal,
        quote=quote,
        version=version,
        kind="special_price" if special else _approval_kind(version),
        role=approvals.initial_role(version.total_aed, s),
        actor=actor,
        now=now,
    )
    return version


_SAME_LINES: Final = "The same products, quantities and prices as before"


def _approval_kind(version: QuoteVersion) -> Literal["initial", "revision", "final"]:
    return "final" if version.kind == "final" else "initial" if version.kind == "initial" else "revision"


async def _open_kind(session: AsyncSession, version_id: uuid.UUID) -> str | None:
    return await session.scalar(
        select(Approval.kind).where(
            Approval.quote_version_id == version_id, Approval.status.in_(approvals.OPEN)
        )
    )


def _typed_or(
    typed: str | None, base: QuoteVersion | None, filled: Delivery, reqs: Sequence[DealRequirement]
) -> Delivery:
    """#368: the delivery time the salesperson typed is their word on the buyer's date (no warning, and the
    date is not filled in again); a form sent with the wording it was opened with changed nothing, so the
    buyer's newer date, if there is one, still comes in."""
    text = (typed or "").strip()
    if not text or (base is not None and text == (base.delivery_time_text or "").strip()):
        return filled
    return Delivery(text, filled.place, wanted_by(reqs) or filled.requested)


_COST_COLS: Final = (
    "material_rate_id",
    "material_rate",
    "kg_per_1000",
    "yield_pct",
    "production_per_1000",
    "packaging_per_1000",
    "freight_per_1000",
    "unit_cost",
    "margin_rule_id",
    "markup_min_pct",
    "markup_max_pct",
)
_TIER_COLS: Final = ("price_tier_id", "list_price", "min_price", "max_steps", "fx_rate_to_aed")


__all__ = [
    "ISSUED",
    "DraftLine",
    "costs_of",
    "create_final_version",
    "latest_version",
    "lines_of",
    "quote_for",
    "request_quote",
]
