"""#368 (26 Dec, Hamthan): the buyer changes the quantity or the delivery date of a quotation they have.

"No new revision on every mention: one new revision, filled in, after the customer confirms it in the chat; no
repeated questions."

1. The buyer wonders ("what about 10 units?"): the change is noted on the deal (`deals.pending_change`), with
   every line of the quotation it touches, and the AI reads it back with one yes / no question.
2. They say yes, name the same change again, or told us clearly from the start ("make it 10 units"): the
   change is saved on the deal and ONE revision goes to the salesperson's Approval 1
   (`quotes.revise_for_buyer`). A yes that names only a part of what we read back is asked once more: a
   quotation never changes in a line the buyer did not mean.
3. More changes while that revision waits go into it (`quotes.follow_order`), never into another one.

What the CRM cannot price from the list (below the minimum order, outside the tiers, priced by hand), a line
that is not clear and a date our salesperson already answered go to the salesperson as a change request card
(§13). The buyer's own price is never used (Q3).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import (
    ChangeField,
    ChangeType,
    DealStage,
    OrderChange,
    OrderChangeResult,
    RequirementPatch,
)
from kx.core.errors import RuleViolation
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, DealRequirement, QuoteLine, QuoteLineTier, QuoteVersion
from kx.crm.negotiation.service import (
    FALLBACK_STAGES,
    agreed_terms,
    ensure_discussed,
    ensure_not_locked,
    open_task,
)
from kx.crm.pricing.api import PricingNeeded, QuantityOutsideTiers, units_label
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import ISSUED, WAITING, day_words, latest_version, local_today, tiers_of

log = get_logger(__name__)

_CHANGEABLE: Final = (*WAITING, *ISSUED, "expired")
_Row = tuple[QuoteLine, QuoteLineTier | None]


@dataclass(frozen=True, slots=True)
class _Wanted:
    """The change as it waits on the deal, tied to the version it changes (another version voids it)."""

    version_id: uuid.UUID
    quantities: Mapping[int, Decimal]  # by quotation line, in the line's own units
    needed_by: date | None

    def as_json(self, text: str) -> dict[str, Any]:
        return {
            "version_id": str(self.version_id),
            "quantities": {str(line_no): str(q) for line_no, q in self.quantities.items()},
            "needed_by": None if self.needed_by is None else self.needed_by.isoformat(),
            "text": text,
        }


def _held(deal: Deal, version: QuoteVersion) -> _Wanted | None:
    """The change that waits for the buyer's yes on this version, if there is one."""
    held = deal.pending_change
    if not held or held.get("version_id") != str(version.id):
        return None
    return _Wanted(
        version_id=version.id,
        quantities={int(n): Decimal(q) for n, q in (held.get("quantities") or {}).items()},
        needed_by=None if held.get("needed_by") is None else date.fromisoformat(held["needed_by"]),
    )


def _named(change: OrderChange, held: _Wanted | None, rows: list[_Row]) -> dict[int, Decimal] | None:
    """The quantities this message names, by quotation line; None when it is not clear which line it means.
    A quantity without a line is about the only line, or about what we just asked them to confirm."""
    if change.lines:
        known = {line.line_no for line, _ in rows}
        named = {c.line_no: c.quantity for c in change.lines}
        return named if set(named) <= known else None
    if change.quantity is None:
        return {}
    if len(rows) == 1:
        return {rows[0][0].line_no: change.quantity}
    asked = held.quantities if held is not None else {}
    if len(asked) == 1 or set(asked.values()) == {change.quantity}:
        return dict.fromkeys(asked, change.quantity)
    return None


def _said_yes(
    change: OrderChange, named: Mapping[int, Decimal], wanted: _Wanted, held: _Wanted | None
) -> bool:
    """They told us clearly, or named the change we read back once more. Naming only some of its lines says
    nothing about the others ("yes, 15 for the lid"): asked again, never guessed."""
    if held is not None and wanted == held and named and len(named) < len(held.quantities):
        return False
    return change.confirmed or (wanted == held and not change.first_mention)


async def _product_rows(session: AsyncSession, version: QuoteVersion) -> list[_Row]:
    return [(ln, snap) for ln, snap in await tiers_of(session, version.id) if ln.line_type == "product"]


def _amount(line: QuoteLine, quantity: Decimal) -> str:
    return units_label(quantity, line.pieces_per_unit, line.unit)


def _in_words(rows: list[_Row], quantities: Mapping[int, Decimal], needed_by: date | None) -> str:
    """ "10 units (10,000 pcs) instead of 6 units (6,000 pcs); delivery by 20 January 2027"; each line with
    its product when the quotation has several."""
    parts = []
    for line, _ in rows:
        if (quantity := quantities.get(line.line_no)) is not None:
            of = f" of {line.description}" if len(rows) > 1 else ""
            parts.append(f"{_amount(line, quantity)}{of} instead of {_amount(line, line.quantity)}")
    if needed_by is not None:
        parts.append(f"delivery by {day_words(needed_by)}")
    return "; ".join(parts)


def _as_quoted(version: QuoteVersion, rows: list[_Row]) -> str:
    """What the quotation says already, without its prices; several lines with their numbers, so the AI can
    say which one the buyer means."""
    items = "; ".join(
        (f"{ln.line_no}. " if len(rows) > 1 else "") + f"{_amount(ln, ln.quantity)} of {ln.description}"
        for ln, _ in rows
    )
    when = f"; delivery: {version.delivery_time_text}" if version.delivery_time_text else ""
    return items + when


async def pending_text(session: AsyncSession, deal: Deal) -> str | None:
    """For the AI (DealContext.pending_change): the change read back to the buyer that waits for their yes."""
    if not deal.pending_change or DealStage(deal.stage) not in FALLBACK_STAGES:
        return None
    version = await latest_version(session, deal.id)
    if version is None or _held(deal, version) is None or version.kind == "final":
        return None
    return str(deal.pending_change.get("text") or "") or None


async def revision_waiting(session: AsyncSession, deal: Deal) -> str | None:
    """For the AI (DealContext.revision_waiting): what the revised quotation that waits for approval says,
    never its price (§12.2 rule 5). None for a first quotation and for a final one."""
    if DealStage(deal.stage) not in FALLBACK_STAGES:
        return None
    version = await latest_version(session, deal.id)
    if version is None or version.status not in WAITING or version.kind == "final":
        return None
    return _as_quoted(version, await _product_rows(session, version))


async def change_order(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    change: OrderChange,
    *,
    words: str,
    actor: Actor,
) -> OrderChangeResult:
    """The buyer spoke about another quantity or date for the quotation they have (or said yes to the change
    read back: `confirmed` with nothing named). See the module for what happens."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    ensure_discussed(deal)
    await ensure_not_locked(session, deal)
    version = await latest_version(session, deal.id)
    if (
        version is None
        or version.status not in _CHANGEABLE  # rejected, or sent back: a person is working on it by hand
        or await open_task(session, deal, "below_range_review") is not None  # the manager is on the price
    ):
        return await _person(session, deps, deal, "quantity", words=words, asked=words, actor=actor)
    rows = await _product_rows(session, version)
    held = None if change.instead else _held(deal, version)
    named = _named(change, held, rows)
    if not rows or named is None:  # no line to change, or which one is not clear
        return await _person(session, deps, deal, "quantity", words=words, asked=words, actor=actor)
    quantities = {**(held.quantities if held else {}), **named}
    needed_by = change.needed_by or (held.needed_by if held else None)
    s = await deps.settings.get(session)
    if needed_by is not None and needed_by < local_today(deps.now(), s):
        return OrderChangeResult(kind="bad_date", text=day_words(needed_by), reason="past_date")
    as_quoted = {line.line_no: line.quantity for line, _ in rows}
    quantities = {n: q for n, q in sorted(quantities.items()) if q != as_quoted[n]}
    if needed_by is not None and needed_by == version.delivery_requested_date:
        if version.delivery_time_text and day_words(needed_by) not in version.delivery_time_text:
            # our salesperson knows this date and quoted another delivery time: their call, not a revision's
            return await _person(
                session, deps, deal, "delivery", words=words, asked=day_words(needed_by), actor=actor
            )
        needed_by = None
    if not quantities and needed_by is None:
        deal.pending_change = None
        return OrderChangeResult(kind="same", text=_as_quoted(version, rows))
    text = _in_words(rows, quantities, needed_by)
    if not await _priced_from_the_list(session, deps, rows, quantities):
        return await _person(session, deps, deal, "quantity", words=words, asked=text, actor=actor)
    wanted = _Wanted(version.id, quantities, needed_by)
    if not _said_yes(change, named, wanted, held):
        await _note(session, deal, wanted, text, actor)
        return OrderChangeResult(kind="ask", text=text)
    return await _apply(session, deps, deal, version, wanted, rows=rows, text=text, words=words, actor=actor)


async def _priced_from_the_list(
    session: AsyncSession, deps: CrmDeps, rows: list[_Row], quantities: Mapping[int, Decimal]
) -> bool:
    """The price list covers every new quantity, so the revision needs nobody to price it."""
    for line, snap in rows:
        quantity = quantities.get(line.line_no)
        if quantity is None:
            continue
        if snap is None or not await quotes.can_price(session, line, quantity, deps):
            return False
    return True


async def drop_change(session: AsyncSession, deal_id: uuid.UUID, actor: Actor) -> None:
    """The buyer said no to the change read back: the quotation stays as it was sent."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if deal.pending_change is None:
        return
    text = str(deal.pending_change.get("text") or "")
    deal.pending_change = None
    await _record(
        session, deal, actor, "deal.change_dropped", f"The buyer keeps the quotation as it is ({text})"
    )


async def _note(session: AsyncSession, deal: Deal, wanted: _Wanted, text: str, actor: Actor) -> None:
    deal.pending_change = wanted.as_json(text)
    deal.terms_read_back_version_id = None  # terms read back before are no longer what they agree to
    await _record(
        session,
        deal,
        actor,
        "deal.change_noted",
        f"The buyer asks for a change: {text}. The AI asked them to confirm it before revising the quotation",
    )


async def _record(session: AsyncSession, deal: Deal, actor: Actor, action: str, line: str) -> None:
    await session.flush()
    await record(
        session,
        actor,
        action,
        "deal",
        deal.id,
        after={"pending_change": deal.pending_change},
        timeline=Timeline(
            "order_change", line, deal.id, deal.primary_contact_id, direction="internal", actor_type="system"
        ),
    )


async def _apply(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    version: QuoteVersion,
    wanted: _Wanted,
    *,
    rows: list[_Row],
    text: str,
    words: str,
    actor: Actor,
) -> OrderChangeResult:
    """The confirmed change: on the deal, then in the one revision that waits for the salesperson."""
    reqs = await deal_svc.requirements_of(session, deal.id)
    patches = _patches(reqs, rows, wanted)
    if patches is None:
        return await _person(session, deps, deal, "quantity", words=words, asked=text, actor=actor)
    offer = await _offer(session, deps, deal, version)
    before = await quotes.order_facts(session, deal.id)
    try:
        async with session.begin_nested():
            for patch in patches:
                await deal_svc.patch_requirement(session, deal, patch, actor)
            if version.status in WAITING:
                revised = await quotes.follow_order(session, deps, deal, before, actor)
            else:
                revised = await quotes.revise_for_buyer(
                    session, deps, deal, version, before=before, offer=offer, actor=actor
                )
    except (PricingNeeded, QuantityOutsideTiers) as exc:
        log.info("order_change.needs_person", why=type(exc).__name__)
        await session.refresh(deal)
        return await _person(session, deps, deal, "quantity", words=words, asked=text, actor=actor)
    deal.pending_change = None
    deal.terms_read_back_version_id = None
    if revised is None:  # a hand-priced quotation still waiting: the salesperson has the card
        return OrderChangeResult(kind="person", text=text)
    await _record(
        session,
        deal,
        actor,
        "deal.change_confirmed",
        f"The buyer confirmed the change: {text}. Revised quotation v{revised.version_no} waits for approval",
    )
    return OrderChangeResult(kind="revision", text=text)


def _patches(reqs: list[DealRequirement], rows: list[_Row], wanted: _Wanted) -> list[RequirementPatch] | None:
    """The change as the deal keeps it: every line it names, then the date, which is every line's. #362: a
    line in units changes its units, a line sold loose its pieces or kg. None when a quotation line cannot be
    matched to a line of the deal (a person changes that one)."""
    patches = []
    for line in [ln for ln, _ in rows if ln.line_no in wanted.quantities] or [rows[0][0]]:
        req = _requirement_of(reqs, rows, line)
        if req is None:
            return None
        quantity = wanted.quantities.get(line.line_no)
        if quantity is not None and line.pieces_per_unit > 1:
            patches.append(RequirementPatch(requirement_id=req.id, units=quantity))
        elif quantity is not None:
            patches.append(RequirementPatch(requirement_id=req.id, quantity=quantity, unit=line.unit))
    if wanted.needed_by is not None:
        patches.append(RequirementPatch(needed_by=wanted.needed_by))
    return patches


def _requirement_of(reqs: list[DealRequirement], rows: list[_Row], line: QuoteLine) -> DealRequirement | None:
    """The deal line behind a quotation line: a draft prices the deal's lines in order; else by product."""
    if len(reqs) == len(rows):
        return reqs[[ln.id for ln, _ in rows].index(line.id)]
    same = [r for r in reqs if r.product_id is not None and r.product_id == line.product_id]
    return same[0] if len(same) == 1 else None


async def _offer(
    session: AsyncSession, deps: CrmDeps, deal: Deal, version: QuoteVersion
) -> quotes.Offer | None:
    """Q3: the newest price our side offered on the main line of the quotation they have, and for how many.
    It stays theirs whichever line they change."""
    if version.status not in ISSUED:
        return None
    terms = await agreed_terms(session, deal, await deps.settings.get(session))
    return None if terms is None else quotes.Offer(terms[1], terms[2])


async def _person(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    type: ChangeType,
    *,
    words: str,
    asked: str,
    actor: Actor,
) -> OrderChangeResult:
    """§13: the salesperson gets the card with the buyer's words; the AI promises nothing itself."""
    deal.pending_change = None
    if not words.strip():
        raise RuleViolation("a change request needs the buyer's words", reason="no_words")
    field = "quantity" if type == "quantity" else "delivery_time"
    await change_requests.raise_change_request(
        session,
        deps,
        deal.id,
        type=type,
        buyer_text=words,
        fields=(ChangeField(field=field, requested=asked[:500]),),
        actor=actor,
    )
    return OrderChangeResult(kind="person", text=asked)
