"""§24 quote expiry and price-list changes (D64; OPEN_QUESTIONS #100 decided 1 Dec, reworked 2 Dec; #129,
#130, #131 decided 3 Dec, "rule A").

* **A quote at list prices has no end date** (`valid_until` is empty). It expires only when a catalogue price
  of one of its products changes: the price change (event `price_list.changed`, and the daily check as a
  backstop for a price scheduled ahead) expires it at once, cancels its remaining follow-ups and drafts the
  re-quote at today's prices for the salesperson (approval 1 and its reminders: 30 / 60 call / 120 manager);
  once approved the buyer gets the updated quotation ("prices updated") with its own follow-ups. A rise is
  handled like a drop (#131).
* **A quote with a negotiated step or an approved special price** lasts `validity_days` (7) and is never
  re-priced in one click (#130). At its end the catalogue price of every line is checked: changed, a re-quote
  at today's prices is drafted as above (one per deal, unless the manager or MD switched "keep refreshing this
  quote" on); unchanged, it simply expires and the salesperson is told (no silent extension any more).
* **The manager's one click** re-prices every sent quotation still at an outdated price (rises and drops,
  never a negotiated one, never another item) and approves the re-quotes the price change drafted, so every
  buyer gets the updated quotation at once (the click is the approval, with MFA).
* The PDF of a list-price quote prints the day of its prices and "check with our team" (#125) instead of an
  end date. Nothing is deleted: an expired or replaced quote stays as AI context (#100 point 6, #73).

A line's price is "changed" when today's tier for its quantity, converted at the line's own FX rate, differs
from the list price frozen on the line. The same rate on both sides keeps the comparison exact. #362 (26 Dec):
today's tiers are read in the line's own unit (units since then, pieces on a line issued before), so a
price list now kept per unit still compares like for like.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.auth import Principal
from kx.core.contracts import DealStage
from kx.core.errors import DomainError, RuleViolation
from kx.core.event_payloads import StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.approvals import api as approvals
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Approval, Deal, Product, Quote, QuoteLine, QuoteLineTier, QuoteVersion
from kx.crm.pricing.api import (
    PriceTier,
    PricingNeeded,
    QuantityOutsideTiers,
    TierPrice,
    category_min_pct,
    convert_tier,
    current_tiers,
    in_pieces,
    min_price_for,
    resolve_tier,
    tier_in_unit,
)
from kx.crm.quotes import grants
from kx.crm.quotes import service as quotes
from kx.crm.quotes.issuing import has_negotiated_price, lines_of, local_today

AWAITING: Final = frozenset({DealStage.QUOTATION, DealStage.NEGOTIATION})
PRICES_UPDATED: Final = "Prices updated: the earlier quotation expired and the catalogue prices have changed."
REPRICED: Final = "Prices updated: our catalogue prices changed."
PRICE_CHANGED: Final = REPRICED  # #131: the re-quote a price change drafts (the one click approves them)


@dataclass(frozen=True, slots=True)
class Outdated:
    """A sent quotation whose catalogue price changed (the manager's "quotes with outdated prices" list)."""

    deal_id: uuid.UUID
    deal_number: str
    version_id: uuid.UUID
    version_no: int
    changed_lines: tuple[str, ...]  # line descriptions whose price changed
    direction: Direction  # every changed price went down, up, or both
    negotiated: bool  # a line carries a negotiated step or an approved special price


Direction = Literal["down", "up", "mixed"]


@dataclass(frozen=True, slots=True)
class LineChange:
    description: str
    was: Decimal  # the list price frozen on the line (quote currency)
    now: Decimal  # today's list price at the line's own FX rate


async def changed_lines(session: AsyncSession, version: QuoteVersion, now: datetime) -> tuple[str, ...]:
    return tuple(c.description for c in await line_changes(session, version, now))


async def line_changes(session: AsyncSession, version: QuoteVersion, now: datetime) -> tuple[LineChange, ...]:
    """The lines of `version` whose current catalogue list price differs from the price frozen on them. A
    product priced by hand (no tier snapshot) or no longer on the list counts as unchanged: the salesperson
    owns those prices."""
    rows = (
        await session.execute(
            select(QuoteLine, QuoteLineTier, Product)
            .join(QuoteLineTier, QuoteLineTier.quote_line_id == QuoteLine.id)
            .join(Product, Product.id == QuoteLine.product_id)
            .where(QuoteLine.quote_version_id == version.id)
            .order_by(QuoteLine.line_no)
        )
    ).tuples()
    changed: list[LineChange] = []
    for line, tier, product in rows:
        listed = await current_tiers(session, product.id, now)
        tiers = [tier_in_unit(t, line.pieces_per_unit) for t in listed]
        if not tiers:
            continue
        try:
            today = resolve_tier(tiers, line.quantity)
        except LookupError:
            continue
        floor = min_price_for(today, await category_min_pct(session, product.category_code))
        now_list = convert_tier(
            TierPrice(today.list_price, floor, today.tier_id, today.pieces_per_unit), tier.fx_rate_to_aed
        ).list_price
        source = next(t for t in listed if t.tier_id == today.tier_id)
        if now_list != tier.list_price and _really_changed(tier, line.pieces_per_unit, source):
            changed.append(LineChange(line.description, tier.list_price, now_list))
    return tuple(changed)


def _really_changed(frozen: QuoteLineTier, pieces_per_unit: int, listed: PriceTier) -> bool:
    """#362 (27 Dec): a price list moved from pieces to units is rounded to the fils (0.056350 a piece is
    28.175, so 28.18 per unit of 500), and a rounding is no price change: it expired the open quotations. The
    two are compared in the list's own unit, and only a difference beyond the rounding counts."""
    if listed.pieces_per_unit == pieces_per_unit:
        return True
    per = Decimal(listed.pieces_per_unit) / pieces_per_unit * frozen.fx_rate_to_aed
    rounding = _HALF_FILS if listed.pieces_per_unit > 1 else _HALF_PLACE
    return abs(frozen.list_price * per - listed.list_price) > rounding + _HALF_PLACE * per


_HALF_FILS: Final = Decimal("0.005")  # prices per unit have 2 decimals
_HALF_PLACE: Final = Decimal("0.0000005")  # prices per piece have 6


is_negotiated = has_negotiated_price  # #130: the name the outdated-quotes list has used since 2 Dec


def direction_of(changes: tuple[LineChange, ...]) -> Direction:
    down, up = any(c.now < c.was for c in changes), any(c.now > c.was for c in changes)
    return "mixed" if down and up else "down" if down else "up"


async def expire_quotes(session: AsyncSession, deps: CrmDeps) -> int:
    """Daily (§24): a negotiated quote past its `valid_until` expires (rule A, 3 Dec), and, as a backstop
    for a price scheduled ahead, every list-price quote whose catalogue price changed since it was sent.
    Returns how many expired."""
    now = deps.now()
    s = await deps.settings.get(session)
    today = local_today(now, s)
    due = (
        await session.execute(
            select(QuoteVersion, Deal)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .join(Deal, Deal.id == Quote.deal_id)
            .where(QuoteVersion.status.in_(quotes.ISSUED), QuoteVersion.valid_until < today)
            .order_by(QuoteVersion.valid_until)
            .with_for_update(of=(Deal, QuoteVersion), skip_locked=True)
        )
    ).tuples()
    expired = 0
    for version, deal in list(due):
        follow = deal.stage in AWAITING and version.status == "sent" and version.kind != "final"
        lines = await changed_lines(session, version, now) if follow else ()
        await _expire(session, version, now)
        expired += 1
        if not follow:
            continue
        if not lines:  # #129 (3 Dec): no silent extension; the salesperson decides what the buyer gets next
            await _tell_lapsed(session, deal, version)
            continue
        await deal_svc.stop_followups(session, deal, "quote_expired")
        if deal.expiry_requoted_at is None or deal.auto_refresh_quote:
            await _requote(session, deps, deal, version, lines, now=now)
    return expired + await expire_outdated(session, deps)


async def expire_outdated(
    session: AsyncSession, deps: CrmDeps, products: frozenset[uuid.UUID] | None = None
) -> int:
    """#131 (decided 3 Dec): a catalogue price changed, so every sent list-price quotation with that price
    expires now (a rise like a drop), its remaining follow-ups stop and the re-quote at today's prices is
    drafted for approval. A negotiated quote keeps its own 7 days (#130). `products`: only quotes with one of
    these products (the price change event); None checks every open quote (the daily backstop)."""
    now = deps.now()
    stmt = (
        select(QuoteVersion, Deal)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .join(Deal, Deal.id == Quote.deal_id)
        .where(
            QuoteVersion.status == "sent",
            QuoteVersion.kind != "final",
            QuoteVersion.valid_until.is_(None),
            Deal.stage.in_(AWAITING),
        )
        .order_by(Deal.number)
        .with_for_update(of=(Deal, QuoteVersion), skip_locked=True)
    )
    if products is not None:
        stmt = stmt.where(
            select(QuoteLine.id)
            .where(QuoteLine.quote_version_id == QuoteVersion.id, QuoteLine.product_id.in_(products))
            .exists()
        )
    expired = 0
    for version, deal in list((await session.execute(stmt)).tuples()):
        lines = await changed_lines(session, version, now)
        if not lines or await is_negotiated(session, version):
            continue
        await _expire(session, version, now)
        expired += 1
        await deal_svc.stop_followups(session, deal, "quote_expired")
        await _requote(session, deps, deal, version, lines, now=now, summary=PRICE_CHANGED)
    return expired


async def _tell_lapsed(session: AsyncSession, deal: Deal, version: QuoteVersion) -> None:
    """A negotiated quote reached its 7 days with the catalogue prices unchanged (#129, #130): it expired;
    the salesperson decides whether the buyer gets a new one (its follow-ups go on as before)."""
    owner = await staff.approver_for(session, deal)
    text = (
        f"Deal {deal.number}: quote version {version.version_no} reached its {version.validity_days}-day "
        "validity and expired. Re-quote it if the buyer still wants it."
    )
    await record(
        session,
        Actor.system("quote_expiry"),
        "quote.negotiated_expired",
        "quote_version",
        version.id,
        timeline=Timeline("quote_expired", text, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=text,
                key=f"quote-lapsed:{version.id}",
            ),
        ),
    )


async def _expire(session: AsyncSession, version: QuoteVersion, now: datetime) -> None:
    version.status = "expired"
    await session.flush()
    await grants.revoke_open(session, [version.id], "expired", now)
    await record(session, Actor.system("quote_expiry"), "quote.expired", "quote_version", version.id)


async def _requote(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    expired: QuoteVersion,
    lines: tuple[str, ...],
    *,
    now: datetime,
    summary: str = PRICES_UPDATED,
) -> None:
    """Draft the re-quote at today's prices for the salesperson (approval 1 and its reminders), in the
    currency and on the delivery terms of the quotation that expired. If the deal
    can no longer be priced automatically, the salesperson gets a "Pricing needed" task instead. A re-quote
    at a negotiated quote's end counts for "one re-quote on expiry per deal"; one after a price change does
    not (every change is re-quoted)."""
    actor = Actor.system("quote_expiry")
    if summary == PRICES_UPDATED:
        deal.expiry_requoted_at = now
    try:
        async with session.begin_nested():
            version = await quotes.request_quote(session, deps, deal.id, actor, plan=_same_terms(expired))
            version.change_summary = summary
    except RuleViolation as exc:
        await quotes.pricing_needed(session, deps, deal.id, f"quote expired, prices changed: {exc}", actor)
        if isinstance(exc, PricingNeeded | QuantityOutsideTiers):  # #126 / #206: a catalogue gap
            await quotes.warn_catalogue_gap(session, deps, deal.id, exc, actor)
        return
    await record(
        session,
        actor,
        "quote.requoted_on_expiry",
        "deal",
        deal.id,
        after={"version_id": version.id, "changed": list(lines)},
        timeline=Timeline(
            "quote_requoted",
            (
                "Catalogue prices changed, so the quote expired: re-quote drafted for approval ("
                if summary == PRICE_CHANGED
                else "Quote expired and catalogue prices changed: re-quote drafted for approval ("
            )
            + ", ".join(lines)[:300]
            + ")",
            deal.id,
            deal.primary_contact_id,
        ),
    )


def _same_terms(quoted: QuoteVersion) -> quotes.DraftPlan:
    return quotes.DraftPlan(currency=quoted.currency, incoterm=quoted.incoterm)


# ---------------------------------------------------------------- price change while quotes are open
async def outdated_quotes(session: AsyncSession, now: datetime) -> list[Outdated]:
    """Every sent quotation of a deal still waiting for the buyer whose catalogue price changed since."""
    rows = (
        await session.execute(
            select(QuoteVersion, Deal)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .join(Deal, Deal.id == Quote.deal_id)
            .where(
                QuoteVersion.status == "sent",
                QuoteVersion.kind != "final",
                Deal.stage.in_(AWAITING),
            )
            .order_by(Deal.number)
        )
    ).tuples()
    out: list[Outdated] = []
    for version, deal in rows:
        if changes := await line_changes(session, version, now):
            out.append(
                Outdated(
                    deal.id,
                    deal.number,
                    version.id,
                    version.version_no,
                    tuple(c.description for c in changes),
                    direction_of(changes),
                    await is_negotiated(session, version),
                )
            )
    return out


@dataclass(frozen=True, slots=True)
class RepriceResult:
    repriced: tuple[uuid.UUID, ...]  # deal ids whose updated quotation was approved (and goes to the buyer)
    skipped: dict[uuid.UUID, str]  # deal id -> why (left for the salesperson)


async def reprice_outdated(
    session: AsyncSession, deps: CrmDeps, principal: Principal, deal_ids: frozenset[uuid.UUID] | None = None
) -> RepriceResult:
    """The manager's one click (#100 point 5): every buyer gets the updated quotation now, approved by that
    click (MFA is checked by the route and again by `approvals.decide`):

    * a sent quotation still at an outdated price gets its re-quote at today's prices, a rise like a drop
      (#131, decided 3 Dec);
    * a re-quote a price change already drafted (waiting for the salesperson's approval) is approved.

    Never a quote with a negotiated step or a special price: it keeps its own 7 days (#130). Never another
    item: when today's stock would switch the brand, the deal is skipped for a person to re-quote. A deal
    that cannot be re-priced is skipped with the reason; nothing else is touched."""
    now = deps.now()
    done: list[uuid.UUID] = []
    skipped: dict[uuid.UUID, str] = {}
    for item in await outdated_quotes(session, now):
        if deal_ids is not None and item.deal_id not in deal_ids:
            continue
        if item.negotiated:
            skipped[item.deal_id] = (
                "negotiated price (a step or a special price): it keeps its own 7 days; decide it on the "
                "deal (#130)"
            )
            continue
        try:
            async with session.begin_nested():
                sent = await session.get(QuoteVersion, item.version_id)
                assert sent is not None  # read by outdated_quotes in this transaction
                version = await quotes.request_quote(
                    session, deps, item.deal_id, Actor.user(principal), plan=_same_terms(sent)
                )
                await _same_items(session, sent, version)
                version.change_summary = REPRICED
                await _approve(session, deps, version, principal)
        except DomainError as exc:  # a rule, a permission (e.g. above the MD value limit), a conflict
            skipped[item.deal_id] = str(exc)[:300]
            continue
        done.append(item.deal_id)
    for version, deal_id in await _drafted_after_price_change(session):
        if (deal_ids is not None and deal_id not in deal_ids) or deal_id in done:
            continue
        try:
            async with session.begin_nested():
                await _approve(session, deps, version, principal)
        except DomainError as exc:
            skipped[deal_id] = str(exc)[:300]
            continue
        done.append(deal_id)
    return RepriceResult(tuple(done), skipped)


async def _approve(session: AsyncSession, deps: CrmDeps, version: QuoteVersion, principal: Principal) -> None:
    approval = (
        await session.execute(
            select(Approval).where(Approval.quote_version_id == version.id, Approval.status == "pending")
        )
    ).scalar_one()
    await approvals.decide(session, deps, approval.id, principal, decision="approve")


async def _drafted_after_price_change(session: AsyncSession) -> list[tuple[QuoteVersion, uuid.UUID]]:
    """The re-quotes a price change drafted (#131) that still wait for approval."""
    rows = await session.execute(
        select(QuoteVersion, Quote.deal_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .join(Deal, Deal.id == Quote.deal_id)
        .where(
            QuoteVersion.status.in_(("pending_approval", "overdue")),
            QuoteVersion.change_summary == PRICE_CHANGED,
            Deal.stage.in_(AWAITING),
        )
        .order_by(Deal.number)
    )
    return list(rows.tuples())


async def _same_items(session: AsyncSession, sent: QuoteVersion, new: QuoteVersion) -> None:
    """#109: the one click never switches the item. The re-quote must keep every line of the sent quotation
    (the same item, so the same brand chosen when it was sent, the same quantity and currency); otherwise it
    is rolled back and the deal skipped, for a person to re-quote (the brand is chosen from today's stock
    again, which could change the item). The price itself may go up or down (#131, 3 Dec)."""
    old, now_lines = await lines_of(session, sent.id), await lines_of(session, new.id)
    same = (
        sent.currency == new.currency
        and len(old) == len(now_lines)
        and all(  # #362: 60 units of 1,000 are the 120 units of 500 quoted before the pack was corrected
            a.product_id == b.product_id
            and in_pieces(a.quantity, a.pieces_per_unit) == in_pieces(b.quantity, b.pieces_per_unit)
            for a, b in zip(old, now_lines, strict=True)
        )
    )
    if not same:
        raise RuleViolation(
            "the re-quote would change an item (another brand): re-quote it on the deal",
            reason="reprice_changed",
        )


async def set_auto_refresh(session: AsyncSession, deal: Deal, enabled: bool, actor: Actor) -> None:
    """ "Keep refreshing this quote" (manager / MD): every expiry with changed prices re-quotes again."""
    if deal.auto_refresh_quote == enabled:
        return
    deal.auto_refresh_quote = enabled
    await session.flush()
    await record(
        session,
        actor,
        "deal.auto_refresh_quote",
        "deal",
        deal.id,
        before={"auto_refresh_quote": not enabled},
        after={"auto_refresh_quote": enabled},
    )
