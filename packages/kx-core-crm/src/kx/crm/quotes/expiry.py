"""§24 quote expiry and price-list changes (D64; OPEN_QUESTIONS #100, decided 1 Dec, reworked 2 Dec).

* On expiry the catalogue price of every line is checked. **Unchanged:** no new quotation, the same quote
  stays in force (its validity runs again) and its follow-ups go on. **Changed:** the quote expires, its
  remaining follow-ups are cancelled and a re-quote at the current prices is drafted for the salesperson; the
  approval reminders (30 / 60 call / 120 manager) run as for any quote; once approved the buyer gets the
  updated quotation ("prices updated") with its own follow-ups. One re-quote on expiry per deal, unless the
  manager or MD switched "keep refreshing this quote" on for the deal.
* **A price change while quotes are open:** the manager sees every sent quotation whose price is outdated and
  re-prices them all with one click (the click is the approval, with MFA); the buyers get the updated ones.
* Nothing is deleted: an expired or replaced quote stays as AI context (#100 point 6, #73).

A line's price is "changed" when today's tier for its quantity, converted at the line's own FX rate, differs
from the list price frozen on the line. The same rate on both sides keeps the comparison exact.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal
from kx.core.contracts import DealStage
from kx.core.errors import DomainError, RuleViolation
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.approvals import api as approvals
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Approval, Deal, Product, Quote, QuoteLine, QuoteLineTier, QuoteVersion
from kx.crm.pricing.api import (
    TierPrice,
    category_min_pct,
    convert_tier,
    current_tiers,
    min_price_for,
    resolve_tier,
)
from kx.crm.quotes import grants
from kx.crm.quotes import service as quotes
from kx.crm.quotes.issuing import lines_of, local_today

AWAITING: Final = frozenset({DealStage.QUOTATION, DealStage.NEGOTIATION})
PRICES_UPDATED: Final = "Prices updated: the earlier quotation expired and the catalogue prices have changed."
REPRICED: Final = "Prices updated: our catalogue prices changed."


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
        tiers = await current_tiers(session, product.id, now)
        if not tiers:
            continue
        try:
            today = resolve_tier(tiers, line.quantity)
        except LookupError:
            continue
        floor = min_price_for(today, await category_min_pct(session, product.category_code))
        now_list = convert_tier(
            TierPrice(today.list_price, floor, today.tier_id), tier.fx_rate_to_aed
        ).list_price
        if now_list != tier.list_price:
            changed.append(LineChange(line.description, tier.list_price, now_list))
    return tuple(changed)


async def is_negotiated(session: AsyncSession, version: QuoteVersion) -> bool:
    """A line sold below its frozen list price: a negotiated step or an approved special price (#130)."""
    rows = await session.execute(
        select(QuoteLine.unit_price, QuoteLineTier.list_price)
        .join(QuoteLineTier, QuoteLineTier.quote_line_id == QuoteLine.id)
        .where(QuoteLine.quote_version_id == version.id)
    )
    return any(price < listed for price, listed in rows.tuples())


def direction_of(changes: tuple[LineChange, ...]) -> Direction:
    down, up = any(c.now < c.was for c in changes), any(c.now > c.was for c in changes)
    return "mixed" if down and up else "down" if down else "up"


async def expire_quotes(session: AsyncSession, deps: CrmDeps) -> int:
    """Daily (§24): issued quotes past `valid_until`. Returns how many expired (an unchanged one does not)."""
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
            .with_for_update(of=QuoteVersion, skip_locked=True)
        )
    ).tuples()
    expired = 0
    for version, deal in list(due):
        follow = deal.stage in AWAITING and version.status == "sent" and version.kind != "final"
        lines = await changed_lines(session, version, now) if follow else ()
        if follow and not lines:
            await _extend(session, deal, version, now)
            continue
        await _expire(session, version, now)
        expired += 1
        if follow:
            await deal_svc.stop_followups(session, deal, "quote_expired")
            if deal.expiry_requoted_at is None or deal.auto_refresh_quote:
                await _requote(session, deps, deal, lines, now)
    return expired


async def _extend(session: AsyncSession, deal: Deal, version: QuoteVersion, now: datetime) -> None:
    """Prices unchanged: the same quotation stays in force for another validity period; its follow-ups go
    on (the daily check runs again when it ends)."""
    assert version.valid_until is not None
    before = version.valid_until
    version.valid_until = before + timedelta(days=version.validity_days)
    await record(
        session,
        Actor.system("quote_expiry"),
        "quote.validity_extended",
        "quote_version",
        version.id,
        before={"valid_until": before},
        after={"valid_until": version.valid_until},
        timeline=Timeline(
            "quote_validity_extended",
            f"Quote version {version.version_no} still in force: catalogue prices unchanged on expiry",
            deal.id,
            deal.primary_contact_id,
        ),
    )


async def _expire(session: AsyncSession, version: QuoteVersion, now: datetime) -> None:
    version.status = "expired"
    await session.flush()
    await grants.revoke_open(session, [version.id], "expired", now)
    await record(session, Actor.system("quote_expiry"), "quote.expired", "quote_version", version.id)


async def _requote(
    session: AsyncSession, deps: CrmDeps, deal: Deal, lines: tuple[str, ...], now: datetime
) -> None:
    """Draft the re-quote at today's prices for the salesperson (approval 1 and its reminders). If the deal
    can no longer be priced automatically, the salesperson gets a "Pricing needed" task instead."""
    actor = Actor.system("quote_expiry")
    deal.expiry_requoted_at = now
    try:
        async with session.begin_nested():
            version = await quotes.request_quote(session, deps, deal.id, actor)
            version.change_summary = PRICES_UPDATED
    except RuleViolation as exc:
        await quotes.pricing_needed(session, deps, deal.id, f"quote expired, prices changed: {exc}", actor)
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
            "Quote expired and catalogue prices changed: re-quote drafted for approval ("
            + ", ".join(lines)[:300]
            + ")",
            deal.id,
            deal.primary_contact_id,
        ),
    )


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
    """The manager's one click: a re-quote at today's prices for every outdated quotation (or the chosen
    deals), approved by that click (MFA is checked by the route and again by `approvals.decide`), so each
    buyer gets the updated quotation with its own follow-ups. A deal that cannot be re-priced is skipped
    with the reason; nothing else is touched.

    Interim until Hamthan answers (OPEN_QUESTIONS #130, #131; the plan's rule: never the option that sends
    or discounts on its own): only price **drops** are re-priced, and never a quote with a negotiated step
    or a special price. A rise waits for the quote to expire (its "valid until" holds); a negotiated quote is
    left for the manager to decide on the deal."""
    now = deps.now()
    done: list[uuid.UUID] = []
    skipped: dict[uuid.UUID, str] = {}
    for item in await outdated_quotes(session, now):
        if deal_ids is not None and item.deal_id not in deal_ids:
            continue
        if item.negotiated:
            skipped[item.deal_id] = (
                "negotiated price (a step or a special price): decide it on the deal (#130)"
            )
            continue
        if item.direction != "down":
            skipped[item.deal_id] = "the price went up: it waits for the quote to expire (#131)"
            continue
        try:
            async with session.begin_nested():
                version = await quotes.request_quote(session, deps, item.deal_id, Actor.user(principal))
                await _only_lower(session, item.version_id, version)
                version.change_summary = REPRICED
                approval = (
                    await session.execute(
                        select(Approval).where(
                            Approval.quote_version_id == version.id, Approval.status == "pending"
                        )
                    )
                ).scalar_one()
                await approvals.decide(session, deps, approval.id, principal, decision="approve")
        except DomainError as exc:  # a rule, a permission (e.g. above the MD value limit), a conflict
            skipped[item.deal_id] = str(exc)[:300]
            continue
        done.append(item.deal_id)
    return RepriceResult(tuple(done), skipped)


async def _only_lower(session: AsyncSession, sent_id: uuid.UUID, new: QuoteVersion) -> None:
    """#131 / #109: the one click only lowers prices. The re-quote must keep every line of the sent quotation
    (the same item, so the same brand chosen when it was sent, the same quantity and currency) with no unit
    price above it; otherwise it is rolled back and the deal skipped, for a person to re-quote (the brand is
    chosen from today's stock again, which could change the item and raise the price)."""
    sent = await session.get(QuoteVersion, sent_id)
    old, now_lines = await lines_of(session, sent_id), await lines_of(session, new.id)
    same = (
        sent is not None
        and sent.currency == new.currency
        and len(old) == len(now_lines)
        and all(
            a.product_id == b.product_id and a.quantity == b.quantity and b.unit_price <= a.unit_price
            for a, b in zip(old, now_lines, strict=True)
        )
    )
    if not same:
        raise RuleViolation(
            "the re-quote would change an item (another brand) or raise a price: re-quote it on the deal",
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
