"""Deterministic negotiation. The engine decides; this module loads its state and records rounds.

v1 (`pricing.mode = 'price_list'`, §12, D7): the state is the latest ISSUED version's primary line and its
price-list snapshot (list price, minimum, steps, in the quote currency): a ladder of at most 3 equal steps
from the line's price to the minimum. Steps used and offers count per version; asks below the minimum
count per open negotiation (deals.low_ask_count, reset when a new version is issued). A line priced by
hand (no snapshot: custom/printed, D8) is never negotiated by the AI.

v2 (`'cost'`, kept): state from the MD-only cost snapshot; the per-piece cost is rebuilt UNROUNDED
(cost/1000 / 1000) so the ladder top equals the quoted price exactly; max concessions from the margin rule.

Both: concessions are traded for quantity, never for longer delivery (DB CHECK on
negotiation_rounds.traded_for). When a human must decide, the AI tells the buyer "within 60 minutes" and
is paused for the deal (NEGOTIATION_PAUSED).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage, RequirementPatch
from kx.core.errors import RuleViolation
from kx.core.event_payloads import NegotiationPaused, SpecialPriceSet, StaffNotice
from kx.core.money import display, plain
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Deal,
    MarginRuleRow,
    NegotiationRound,
    QuoteLine,
    QuoteLineCost,
    QuoteVersion,
    Task,
)
from kx.crm.pricing.api import (
    CostInputs,
    LadderState,
    MarginBand,
    NegotiationState,
    PriceTier,
    TierPrice,
    convert_tier,
    evaluate_ladder_counter,
    ladder_between,
    tier_in_unit,
    tiers_of_version,
    unit_cost_per_1000,
    units_label,
)
from kx.crm.pricing.api import evaluate_counter as engine_counter
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import (
    ISSUED,
    costs_of,
    create_final_version,
    latest_version,
    local_today,
    tiers_of,
)
from kx.crm.rules import PauseReason, round_verdict

THOUSAND = Decimal(1000)
EventReason = Literal["below_range", "concessions_exhausted", "exception", "manual"]


@dataclass(frozen=True, slots=True)
class LadderNegotiation:
    """v1 state for the deal's primary line; `state` None = a hand-priced line the AI never negotiates."""

    version: QuoteVersion
    line: QuoteLine
    state: LadderState | None
    tiers: tuple[PriceTier, ...]  # the line's price-list version, list prices in the quote currency


async def load_ladder(session: AsyncSession, deal: Deal) -> LadderNegotiation | None:
    """§12.1 ladder of the latest issued version (None before any quote is issued)."""
    version = await latest_version(session, deal.id, ISSUED)
    if version is None:
        return None
    line, snap = (await tiers_of(session, version.id))[0]
    if snap is None:
        return LadderNegotiation(version, line, None, ())
    # top = the line's own price, so a quote the salesperson edited inside the range never re-opens higher;
    # #151 / #362: the line's prices are per its unit (1,000 pcs for an item sold in packs), steps in fils
    pack = line.pieces_per_unit
    ladder = ladder_between(line.unit_price, min(snap.min_price, line.unit_price), snap.max_steps)
    rounds = list(
        (
            await session.execute(
                select(NegotiationRound)
                .where(NegotiationRound.deal_id == deal.id, NegotiationRound.quote_version_id == version.id)
                .order_by(NegotiationRound.round_no)
            )
        ).scalars()
    )
    offers = [r.offered_unit_price for r in rounds if r.offered_unit_price is not None]
    # the quantity the final quote is drafted with: the quote's, or more when the buyer traded or accepted
    # more (an accepted larger quantity in the same tier is the buyer's order, 4 Dec audit)
    traded_qty = [
        r.buyer_ask_quantity
        for r in rounds
        if (r.traded_for == "quantity_increase" or r.verdict == "accepted")
        and r.buyer_ask_quantity is not None
    ]
    fx = snap.fx_rate_to_aed
    # #362: the price list in the line's unit (a line issued in pieces before 26 Dec reads a list in units)
    tiers = tuple(
        PriceTier(
            t.tier_id,
            t.min_qty,
            t.max_qty,
            convert_tier(TierPrice(t.list_price, None, t.tier_id), fx).list_price,
            pieces_per_unit=t.pieces_per_unit,
        )
        for t in (
            tier_in_unit(row, pack)
            for row in (await tiers_of_version(session, snap.price_tier_id) if snap.price_tier_id else ())
        )
    )
    state = LadderState(
        ladder=ladder,
        steps_used=sum(1 for r in rounds if r.traded_for is not None),
        current_offer=offers[-1] if offers else line.unit_price,
        base_quantity=max([line.quantity, *traded_qty]),
        low_ask_count=deal.low_ask_count,
        tier_id=snap.price_tier_id,
        currency=version.currency,
        pieces_per_unit=pack,
    )
    return LadderNegotiation(version, line, state, tiers)


async def steps_left(session: AsyncSession, deal: Deal, s: BusinessSettings) -> int:
    """Concession steps still open on the deal (DealContext.concessions_left; a count, never the steps)."""
    if s.pricing_mode == "price_list":
        neg = await load_ladder(session, deal)
        if neg is None:
            return s.max_steps
        if neg.state is None:
            return 0
        return max(len(neg.state.ladder) - 1 - neg.state.steps_used, 0)
    cost = await load_state(session, deal, s)
    max_c = cost.state.band.max_concessions if cost else s.max_concessions_default
    return max(max_c - deal.concessions_used, 0)


async def agreed_terms(
    session: AsyncSession, deal: Deal, s: BusinessSettings
) -> tuple[QuoteVersion, Decimal, Decimal] | None:
    """The issued version, the current offer per unit of its primary line (#362) and the quantity in those
    units it was made for."""
    if s.pricing_mode == "price_list":
        neg = await load_ladder(session, deal)
        if neg is None:
            return None
        if neg.state is None:
            return neg.version, neg.line.unit_price, neg.line.quantity
        return neg.version, neg.state.current_offer, neg.state.base_quantity
    cost = await load_state(session, deal, s)
    if cost is None:
        return None
    return cost.version, cost.state.current_offer_unit_price, cost.state.base_quantity


@dataclass(frozen=True, slots=True)
class Negotiation:
    version: QuoteVersion
    line: QuoteLine
    state: NegotiationState


def unrounded_unit_cost(c: QuoteLineCost) -> Decimal:
    """Per-piece cost rebuilt from the snapshot: unit_cost_per_1000(...) / 1000 (exact, 7 dp)."""
    return (
        unit_cost_per_1000(
            CostInputs(
                material_rate_per_kg=c.material_rate,
                kg_per_1000=c.kg_per_1000,
                yield_pct=c.yield_pct,
                production_per_1000=c.production_per_1000,
                packaging_per_1000=c.packaging_per_1000,
                freight_per_1000=c.freight_per_1000,
            )
        )
        / THOUSAND
    )


async def load_state(session: AsyncSession, deal: Deal, s: BusinessSettings) -> Negotiation | None:
    """Engine state for the deal's primary line of the latest issued version (None before any quote)."""
    version = await latest_version(session, deal.id, ISSUED)
    if version is None:
        return None
    line, cost = (await costs_of(session, version.id))[0]
    max_c = (
        await session.scalar(
            select(MarginRuleRow.max_concessions).where(MarginRuleRow.id == cost.margin_rule_id)
        )
        if cost.margin_rule_id
        else None
    )
    band = MarginBand(
        markup_min_pct=cost.markup_min_pct,
        markup_max_pct=cost.markup_max_pct,
        max_concessions=s.max_concessions_default if max_c is None else max_c,
        rule_id=cost.margin_rule_id,
    )
    rounds = list(
        (
            await session.execute(
                select(NegotiationRound)
                .where(NegotiationRound.deal_id == deal.id, NegotiationRound.quote_version_id == version.id)
                .order_by(NegotiationRound.round_no)
            )
        ).scalars()
    )
    offers = [r.offered_unit_price for r in rounds if r.offered_unit_price is not None]
    traded_qty = [
        r.buyer_ask_quantity
        for r in rounds
        if r.traded_for == "quantity_increase" and r.buyer_ask_quantity is not None
    ]
    state = NegotiationState(
        unit_cost=unrounded_unit_cost(cost),
        band=band,
        concessions_used=deal.concessions_used,
        current_offer_unit_price=offers[-1] if offers else line.unit_price,
        base_quantity=max([line.quantity, *traded_qty]),
        currency=version.currency,
    )
    return Negotiation(version, line, state)


async def _primary_unit(session: AsyncSession, version: QuoteVersion) -> int:
    """#362: the pieces in one unit of the version's primary line (its prices and quantity count it)."""
    priced = await tiers_of(session, version.id)
    return priced[0][0].pieces_per_unit if priced else 1


async def _per_word(session: AsyncSession, version: QuoteVersion) -> str:
    return "per unit" if await _primary_unit(session, version) > 1 else "per piece"


async def _next_round_no(session: AsyncSession, deal_id: uuid.UUID) -> int:
    return (
        int(
            await session.scalar(
                select(func.coalesce(func.max(NegotiationRound.round_no), 0)).where(
                    NegotiationRound.deal_id == deal_id
                )
            )
            or 0
        )
        + 1
    )


def _ensure_discussed(deal: Deal) -> None:
    """§5 / §7A.1 (4 Dec audit): the price is negotiated and agreed only while the quote is discussed
    (QUOTATION or NEGOTIATION). After the final quote (READY_TO_CLOSE, PAYMENT) a new ladder step or a second
    final quote would supersede the approved final the order is made from; the salesperson reopens the price
    by moving the deal back to NEGOTIATION."""
    if (stage := DealStage(deal.stage)) not in FALLBACK_STAGES:
        raise RuleViolation(
            f"the price is discussed in QUOTATION or NEGOTIATION; the deal is {stage}", reason="stage"
        )


async def evaluate_counter(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    *,
    ask_unit_price: Decimal,
    ask_quantity: Decimal | None,
    channel: str,
    actor: Actor,
    basis: str | None = None,
) -> CounterVerdict:
    """Answer a buyer's counter-offer; every answer is a recorded round (the deal row is locked). `basis`
    (D67): what the AI tied a further step to (a repeat order, a firm order today, another pitch)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    _ensure_discussed(deal)
    await _ensure_not_locked(session, deal)
    deal.terms_read_back_version_id = None  # 19 Dec: a new round replaces terms read back earlier
    s = await deps.settings.get(session)
    if not deal.ai_enabled or await _open_task(session, deal, "below_range_review") is not None:
        # opted out, or a special price is open (#113): the manager decides; the AI holds, never negotiates
        return CounterVerdict(
            kind=CounterVerdictKind.NEEDS_MANAGER,
            offer_unit_price=None,
            currency=deal.currency,
            concessions_left=0,
            reason="ai_paused" if not deal.ai_enabled else "open_request",
        )
    if s.pricing_mode == "price_list":
        return await _evaluate_ladder(
            session,
            deps,
            deal,
            s,
            ask_unit_price=ask_unit_price,
            ask_quantity=ask_quantity,
            channel=channel,
            actor=actor,
            basis=basis,
        )
    neg = await load_state(session, deal, s)
    if neg is None:
        raise RuleViolation("no approved quote to negotiate on yet")
    now = deps.now()
    if neg.version.valid_until is not None and neg.version.valid_until < local_today(now, s):
        raise RuleViolation("the quote has expired; request a fresh quote")
    verdict = engine_counter(neg.state, ask_unit_price, ask_quantity)
    used = neg.state.concessions_used + (1 if verdict.traded_for is not None else 0)
    session.add(
        NegotiationRound(
            deal_id=deal.id,
            quote_version_id=neg.version.id,
            round_no=await _next_round_no(session, deal.id),
            channel=channel,
            buyer_ask_unit_price=ask_unit_price,
            buyer_ask_quantity=ask_quantity,
            verdict=round_verdict(verdict),
            offered_unit_price=verdict.offer_unit_price,
            concession_no=used if verdict.traded_for is not None else None,
            traded_for=verdict.traded_for,
            ai_reasoning=verdict.reason or None,
        )
    )
    deal.concessions_used = used
    if DealStage(deal.stage) is DealStage.QUOTATION:
        await deal_svc.move_stage(
            session, deal, DealStage.NEGOTIATION, actor, now=now, reason="buyer countered"
        )
    await record(
        session,
        actor,
        "negotiation.round",
        "deal",
        deal.id,
        after={
            "ask": ask_unit_price,
            "qty": ask_quantity,
            "verdict": verdict.kind.value,
            "offer": verdict.offer_unit_price,
        },
        timeline=_round_line(verdict, ask_unit_price, deal),
    )
    if verdict.kind is CounterVerdictKind.NEEDS_MANAGER:
        below = verdict.reason == "below_range"
        await pause_ai(
            session,
            deps,
            deal,
            reason="below_range" if below else "exception",
            event_reason="below_range" if below else "concessions_exhausted",
            actor=actor,
            task_payload={
                "ask_unit_price": str(ask_unit_price),
                "ask_quantity": str(ask_quantity) if ask_quantity else None,
            },
        )
    await session.flush()
    return verdict


_K = CounterVerdictKind


async def _minimum_reached(
    session: AsyncSession, deal: Deal, version_id: uuid.UUID, actor: Actor, now: datetime
) -> None:
    """D67 (#9): the AI just offered the last step (the minimum). How fast deals get here is monitored and
    reported to the manager: rounds on this quote and hours since its first round."""
    first, rounds = (
        await session.execute(
            select(func.min(NegotiationRound.at), func.count()).where(
                NegotiationRound.deal_id == deal.id, NegotiationRound.quote_version_id == version_id
            )
        )
    ).one()
    hours = round((now - first).total_seconds() / 3600, 2) if first is not None else 0.0
    await record(
        session,
        actor,
        "negotiation.minimum_reached",
        "deal",
        deal.id,
        after={"rounds": int(rounds) + 1, "hours_from_first_round": hours, "version_id": version_id},
        timeline=Timeline(
            "negotiation",
            f"The AI reached the lowest price after {int(rounds) + 1} round(s)",
            deal.id,
            deal.primary_contact_id,
        ),
    )


async def _evaluate_ladder(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    s: BusinessSettings,
    *,
    ask_unit_price: Decimal,
    ask_quantity: Decimal | None,
    channel: str,
    actor: Actor,
    basis: str | None = None,
) -> CounterVerdict:
    """v1: §12.2 rules 1-5 on the issued version's ladder; every answer is a recorded round."""
    neg = await load_ladder(session, deal)
    if neg is None:
        raise RuleViolation("no approved quote to negotiate on yet")
    now = deps.now()
    if neg.version.valid_until is not None and neg.version.valid_until < local_today(now, s):
        raise RuleViolation("the quote has expired; request a fresh quote")
    if neg.state is None:  # D8 / §23 scenario 5: custom items are never negotiated by the AI
        verdict = CounterVerdict(
            kind=_K.CHANGE_REQUEST,
            offer_unit_price=None,
            currency=neg.version.currency,
            concessions_left=0,
            reason="custom_item",
        )
    else:
        verdict = evaluate_ladder_counter(
            neg.state, ask_unit_price, ask_quantity, tiers=neg.tiers, basis=basis
        )
        if ask_unit_price < neg.state.ladder[-1] and verdict.kind in (_K.COUNTER, _K.NEEDS_MANAGER):
            deal.low_ask_count += 1  # §12.2 rule 4: the second one pauses the AI
        grows = verdict.kind is _K.ACCEPT or verdict.traded_for == "quantity_increase"
        base = neg.state.base_quantity
        verdict = verdict.model_copy(
            update={"quantity": max(base, ask_quantity) if grows and ask_quantity else base}
        )
    offered = verdict.offer_unit_price if verdict.kind in (_K.ACCEPT, _K.COUNTER) else None
    session.add(
        NegotiationRound(
            deal_id=deal.id,
            quote_version_id=neg.version.id,
            round_no=await _next_round_no(session, deal.id),
            channel=channel,
            buyer_ask_unit_price=ask_unit_price,
            buyer_ask_quantity=ask_quantity,
            verdict=round_verdict(verdict),
            offered_unit_price=offered,
            concession_no=(neg.state.steps_used + 1) if neg.state and verdict.traded_for else None,
            traded_for=verdict.traded_for,
            ai_reasoning=verdict.reason or None,
        )
    )
    if verdict.traded_for is not None:
        deal.concessions_used += 1
        if neg.state is not None and verdict.concessions_left == 0:
            await _minimum_reached(session, deal, neg.version.id, actor, now)
    if DealStage(deal.stage) is DealStage.QUOTATION:
        await deal_svc.move_stage(
            session, deal, DealStage.NEGOTIATION, actor, now=now, reason="buyer countered"
        )
    await record(
        session,
        actor,
        "negotiation.round",
        "deal",
        deal.id,
        after={"ask": ask_unit_price, "qty": ask_quantity, "verdict": verdict.kind.value, "offer": offered},
        timeline=_round_line(verdict, ask_unit_price, deal),
    )
    await session.flush()
    match verdict.kind:
        case _K.NEEDS_MANAGER:
            reason: Literal["below_range", "concessions_exhausted"] = (
                "below_range" if verdict.reason == "below_range" else "concessions_exhausted"
            )
            await pause_ai(
                session,
                deps,
                deal,
                reason=reason,
                event_reason=reason,
                actor=actor,
                task_payload={
                    "ask_unit_price": str(ask_unit_price),
                    "ask_quantity": str(ask_quantity) if ask_quantity else None,
                },
            )
        case _K.REQUOTE if ask_quantity is not None:  # §12.2 rule 5: revised quote for the salesperson
            # #362: the ask counts the line's units (the item's units, or pieces on a line issued before)
            patch = (
                RequirementPatch(units=ask_quantity)
                if neg.line.pieces_per_unit > 1
                else RequirementPatch(quantity=ask_quantity, unit=neg.line.unit)
            )
            await deal_svc.patch_requirement(session, deal, patch, actor)
            await quotes.request_quote(session, deps, deal.id, actor)
        case _:
            pass
    await session.flush()
    return verdict


def _round_line(v: CounterVerdict, ask: Decimal, deal: Deal) -> Timeline:
    """19 Dec (Hamthan's live test: "Buyer asked AED 0.120000/pc → accept" showed in the chat like an AI
    message): the CRM's note of a negotiation round is a system line for the team, on no channel, never a
    message the buyer saw."""
    return Timeline(
        "negotiation",
        _round_summary(v, ask),
        deal.id,
        deal.primary_contact_id,
        direction="internal",
        actor_type="system",
    )


def _round_summary(v: CounterVerdict, ask: Decimal) -> str:
    """#151 / #282 / #362: per unit with 2 decimals and the pieces beside, the way the buyer is told it (the
    prices are per unit already); an item sold by the piece keeps its piece price."""

    def priced(amount: Decimal) -> str:
        n = v.pieces_per_unit or 1
        if n > 1:
            return f"{v.currency} {display(amount, v.currency):,} per unit of {n:,} pcs"
        return f"{v.currency} {plain(amount)} per piece"

    offer = f"; we offered {priced(v.offer_unit_price)}" if v.offer_unit_price is not None else ""
    return f"Negotiation round: the buyer asked {priced(ask)}; the CRM's answer: {v.kind.value}{offer}"


async def pause_ai(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    reason: PauseReason,
    event_reason: EventReason,
    actor: Actor,
    task_payload: dict[str, str | None] | None = None,
) -> None:
    """D65 / D66 (#113, #101, #102): an **open request** on the deal; the AI is NOT turned off. The buyer
    gets a holding line plus a follow-up question and the chat goes on, on every channel. A price below the
    minimum (or every step used) is a `below_range_review` the manager or MD decides; anything else the AI
    hit (a price-guard double block, every model down, the buyer asking for a person) is an `ai_review` for
    the salesperson. The salesperson is alerted at once and the manager notified; the reply clock counts
    working hours only (a request at 21:40 is due at 08:40). One open request of a kind at a time
    (idempotent)."""
    now = deps.now()
    s = await deps.settings.get(session)
    kind = "below_range_review" if event_reason in ("below_range", "concessions_exhausted") else "ai_review"
    if await _open_task(session, deal, kind) is not None:
        return
    owner, manager = await staff.approver_for(session, deal), await staff.manager_user(session)
    window = s.alert_window()
    respond_by = window.add_open_minutes(now, s.below_range_reply_minutes)
    task = Task(
        deal_id=deal.id,
        kind=kind,
        assigned_user_id=owner.id,
        due_at=respond_by,
        payload={"reason": event_reason, "pause_reason": reason, **(task_payload or {})},
    )
    session.add(task)
    alert = (staff.staff_contact(owner),)
    ladder = kind == "below_range_review"
    # #14 / D70: a special-price request alerts the manager AND the MD (both may decide it)
    heads = (manager, await staff.md_user(session)) if ladder else (manager,)
    notify = tuple({u.id: staff.staff_contact(u) for u in heads if u.id != owner.id}.values())
    await session.flush()  # #101: 0 both, 30 preferred channel, 60 call, 120 the manager
    local = respond_by.astimezone(ZoneInfo(s.alert_hours.tz or "Asia/Dubai"))
    what = "special price" if kind == "below_range_review" else "review"
    await record(
        session,
        actor,
        "deal.open_request",
        "deal",
        deal.id,
        after={"kind": kind, "reason": event_reason},
        timeline=Timeline(
            "open_request",
            f"Open request ({what}, {event_reason}): the AI keeps the buyer engaged; team to reply by "
            f"{local:%d %b %H:%M}",
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.NEGOTIATION_PAUSED,
            "deal",
            deal.id,
            NegotiationPaused(
                deal_ref=deal.id,
                deal_number=deal.number,
                reason=event_reason,
                alert=alert,
                respond_by=respond_by,
                notify=notify,
                request_ref=task.id if ladder else None,
                remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1])
                if ladder
                else (),
                escalate_at=window.add_open_minutes(now, s.reminder_minutes[-1]) if ladder else None,
                escalate_to=staff.staff_contact(manager) if ladder and manager.id != owner.id else None,
            ),
        ),
    )


async def _open_task(session: AsyncSession, deal: Deal, kind: str) -> Task | None:
    return (
        await session.execute(
            select(Task).where(Task.deal_id == deal.id, Task.kind == kind, Task.status == "open").limit(1)
        )
    ).scalar_one_or_none()


async def resume_ai(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> None:
    """A person hands the conversation back to the AI (the salesperson, the manager or the MD, #113 rule 6):
    every taken-over channel is resumed, a review request is closed and the follow-ups start again when a
    quote waits. Never after an opt-out: the AI may add a stop but never remove one (§8.1 step 6)."""
    if deal.opted_out_at is not None:
        raise RuleViolation(
            "the buyer opted out: the AI stays off until the buyer writes again and consents (§8.1)",
            reason="opted_out",
        )
    now = deps.now()
    s = await deps.settings.get(session)
    await deal_svc.close_open_requests(session, deal, actor, now, ("ai_review",))
    if not await deal_svc.release(session, s, deal, None, actor, now=now):
        await deal_svc.restart_if_waiting(session, s, deal, actor, now)


async def manager_offer(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    unit_price: Decimal,
    *,
    actor: Actor,
    resume: bool = True,
) -> None:
    """T6: the manager sets an approved price (may be below range) and hands back to the AI.
    Recorded as an 'exception' round so the price becomes an allowed price the AI may say. WP-E28: only
    while the quote is discussed (QUOTATION or NEGOTIATION), and never above the current offer: a special
    price lowers the price, it never raises what the buyer was offered (§12.2 rule 1). #156 (decided 4 Dec,
    Hamthan): handed back to the AI (`resume`), the price goes to the buyer straight away, with no salesperson
    approval: `negotiation.special_price_set` makes the AI tell the buyer on their chat channel."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if (stage := DealStage(deal.stage)) not in FALLBACK_STAGES:
        raise RuleViolation(
            f"a special price is set while the quote is discussed; the deal is {stage}", reason="stage"
        )
    s = await deps.settings.get(session)
    terms = await agreed_terms(session, deal, s)
    if terms is None:
        raise RuleViolation("no approved quote to negotiate on")
    issued, offer, quantity = terms
    per = await _per_word(session, issued)
    if unit_price > offer:
        raise RuleViolation(
            f"a special price may not be above the current offer ({issued.currency} {plain(offer)} {per})",
            reason="above_offer",
        )
    session.add(
        NegotiationRound(
            deal_id=deal.id,
            quote_version_id=issued.id,
            round_no=await _next_round_no(session, deal.id),
            channel="crm",
            verdict="exception",
            offered_unit_price=unit_price,
            ai_reasoning=f"manager price by {actor.id}",
        )
    )
    await record(
        session,
        actor,
        "negotiation.manager_offer",
        "deal",
        deal.id,
        after={"unit_price": unit_price},
        timeline=Timeline(
            "negotiation",
            f"Manager approved {issued.currency} {plain(unit_price)} {per}"
            + (" (the AI tells the buyer now)" if resume else ""),
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.SPECIAL_PRICE_SET,
            "deal",
            deal.id,
            SpecialPriceSet(
                deal_ref=deal.id, unit_price=unit_price, currency=issued.currency, quantity=quantity
            ),
        )
        if resume
        else (),
    )
    if resume:  # #113: the special-price button closes the open request and restarts the follow-ups
        now = deps.now()
        await deal_svc.close_open_requests(
            session, deal, actor, now, ("below_range_review",), outcome="approved"
        )
        await deal_svc.restart_if_waiting(session, s, deal, actor, now)


async def decline_special_price(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, note: str, *, actor: Actor
) -> Task:
    """#101 (2 Dec): only the manager or the MD declines a special price. The salesperson tells the buyer (a
    task with the reason); the AI keeps the buyer engaged and never says the request was declined (the AI
    telling a decline itself is v2). The follow-ups start again when a quote waits."""
    if not note.strip():
        raise RuleViolation("give the reason for the salesperson")
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    now = deps.now()
    if not await deal_svc.close_open_requests(
        session, deal, actor, now, ("below_range_review",), outcome="declined"
    ):
        raise RuleViolation("no special-price request is open on this deal", reason="no_request")
    s = await deps.settings.get(session)
    owner = await staff.approver_for(session, deal)
    task = Task(
        deal_id=deal.id,
        kind="tell_buyer_decline",
        assigned_user_id=owner.id,
        due_at=s.alert_window().add_open_minutes(now, s.below_range_reply_minutes),
        payload={"reason": note.strip()[:1000]},
    )
    session.add(task)
    await session.flush()
    await record(
        session,
        actor,
        "negotiation.special_price_declined",
        "deal",
        deal.id,
        after={"note": note.strip()[:1000], "task_id": task.id},
        timeline=Timeline(
            "negotiation",
            f"Special price declined: {note.strip()[:300]} (the salesperson tells the buyer)",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    await deal_svc.restart_if_waiting(session, s, deal, actor, now)
    return task


async def mark_agreed(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor, *, confirmed: bool = False
) -> QuoteVersion:
    """§14: the buyer accepted the current offer: a 'final' version at the agreed price and quantity goes to
    Approval 2 (§12.2 rule 7: agreement in chat is not the final quote). #104 (1 Dec): the deal moves to
    READY_TO_CLOSE only when Approval 2 approves it (approvals.decide), not here. `confirmed` (19 Dec, the
    AI's path): only after the AI read these terms back and the buyer said yes (`read_back_terms`), else
    refused; the staff's own fallback (`staff_final_quote`) needs no read-back."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    _ensure_discussed(deal)
    s = await deps.settings.get(session)
    terms = await agreed_terms(session, deal, s)
    if terms is None:
        raise RuleViolation("no approved quote to agree on")
    issued, price, qty = terms
    if confirmed and deal.terms_read_back_version_id != issued.id:
        raise RuleViolation(
            "the buyer has not confirmed the terms read back on the current quote",
            reason="terms_not_read_back",
        )
    version = await create_final_version(
        session, deps, deal, issued, unit_price=price, quantity=qty, actor=actor
    )
    deal.terms_read_back_version_id = None
    await _close_final_quote_tasks(session, deal, actor, deps.now())  # #138: the final version exists now
    return version


async def read_back_terms(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor) -> None:
    """19 Dec (Hamthan: "the AI confirms the terms twice before the deal goes for approval"): the buyer agreed
    and the AI read the terms back (product, quantity, price, delivery) and asked them to confirm. Recorded
    on the issued version, so only the buyer's yes on the same terms drafts the final quote
    (`mark_agreed`)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    _ensure_discussed(deal)
    await _ensure_not_locked(session, deal)
    terms = await agreed_terms(session, deal, await deps.settings.get(session))
    if terms is None:
        raise RuleViolation("no approved quote to agree on")
    issued, price, qty = terms
    pack = await _primary_unit(session, issued)
    deal.terms_read_back_version_id = issued.id
    await record(
        session,
        actor,
        "deal.terms_read_back",
        "deal",
        deal.id,
        after={"version_id": issued.id, "unit_price": price, "quantity": qty},
        timeline=Timeline(
            "agreement",
            f"The buyer agreed: the AI read the terms back ({units_label(qty, pack)} at {issued.currency} "
            f"{plain(price)} {'per unit' if pack > 1 else 'per piece'}) and asked the buyer to confirm "
            "before the final quote",
            deal.id,
            deal.primary_contact_id,
        ),
    )


async def final_pending(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """19 Dec: the final quote waiting for Approval 2 (the order is locked), else None."""
    latest = await latest_version(session, deal_id)
    if latest is not None and latest.kind == "final" and latest.status in FINAL_PENDING:
        return latest
    return None


async def agreement_state(session: AsyncSession, deal: Deal) -> Literal["to_confirm", "locked"] | None:
    """19 Dec, for the AI (DealContext.agreement): `locked` once the final quote waits for Approval 2 or was
    approved (READY_TO_CLOSE); `to_confirm` while the terms the AI read back on the current quote wait for the
    buyer's yes."""
    if DealStage(deal.stage) is DealStage.READY_TO_CLOSE or await final_pending(session, deal.id) is not None:
        return "locked"
    if deal.terms_read_back_version_id is None or DealStage(deal.stage) not in FALLBACK_STAGES:
        return None
    issued = await latest_version(session, deal.id, ISSUED)
    return "to_confirm" if issued is not None and issued.id == deal.terms_read_back_version_id else None


async def _ensure_not_locked(session: AsyncSession, deal: Deal) -> None:
    """19 Dec: the final quote waits for Approval 2: no new price round and no second agreement (the order is
    locked; the salesperson moves the deal back to NEGOTIATION to reopen the price)."""
    if await final_pending(session, deal.id) is not None:
        raise RuleViolation("the final quote waits for approval: the order is locked", reason="order_locked")


# ---------------------------------------------------------------- #138: the staff make the final quote
# CRM-09 / OPEN_QUESTIONS #138, decided 3 Dec by the client: when the AI does not make the final quote, alert
# the staff; they make it themselves, as the worst case only. SRS §14 step 10 (the AI drafts it when the buyer
# agrees in the chat) stays the normal path.
FALLBACK_STAGES: Final = (DealStage.QUOTATION, DealStage.NEGOTIATION)
FINAL_PENDING: Final = ("draft", "pending_approval", "overdue")
FINAL_QUOTE_TASK: Final = "final_quote_needed"
NoAnswerWhy = Literal["unverified_email", "taken_over", "ai_off", "special_price", "review"]
_NO_ANSWER: Final[dict[str, str]] = {
    "unverified_email": "the e-mail failed the sender checks, so the AI does not answer it",
    "taken_over": "a person took that channel over, so the AI is quiet there",
    "ai_off": "the AI is switched off",
    "special_price": "a special-price request is open, so the AI only holds the buyer on the price",
    "review": "the AI handed the deal to the team, so it only holds the buyer",
}


async def fallback_quote(session: AsyncSession, deal: Deal) -> QuoteVersion | None:
    """The sent quote a staff member may turn into the final quote: the deal is in QUOTATION or NEGOTIATION
    and its latest version went to the buyer. None otherwise."""
    if DealStage(deal.stage) not in FALLBACK_STAGES:
        return None
    latest = await latest_version(session, deal.id)
    return latest if latest is not None and latest.status == "sent" else None


async def staff_final_quote(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, *, actor: Actor, note: str | None = None
) -> QuoteVersion:
    """#138 (CRM-09): the buyer agreed where the AI could not make the final quote (on the phone, on a channel
    a person took over, by an e-mail whose sender could not be verified, while the AI was holding or had
    handed over). The deal's salesperson, the manager or the MD makes it with the AI's own `mark_agreed`, so
    the final version (the current offer of the sent quote, never a price typed here) and Approval 2 (MFA)
    are exactly the AI's; a different price goes through Revise (Approval 1) first. Recorded as a staff
    fallback in the audit and the timeline. Idempotent: a final version already waiting for Approval 2 (a
    double click, or the AI's own) is returned, never a second one."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    latest = await latest_version(session, deal.id)
    if latest is not None and latest.kind == "final" and latest.status in FINAL_PENDING:
        return latest
    stage = DealStage(deal.stage)
    # #319 (16 Dec): a deal whose quote is drafted but not sent is still QUALIFIED; say what is missing
    if stage in (DealStage.QUALIFIED, *FALLBACK_STAGES) and (latest is None or latest.status != "sent"):
        raise RuleViolation(
            "the latest quote version has not been sent to the buyer: approve and send it first",
            reason="quote_not_sent",
        )
    if stage not in FALLBACK_STAGES or latest is None:
        raise RuleViolation(
            "a final quote is made only in QUOTATION or NEGOTIATION, after a quote was sent "
            f"(stage is {stage})",
            reason="stage",
        )
    version = await mark_agreed(session, deps, deal.id, actor)
    text = (note or "").strip()[:1000] or None
    await record(
        session,
        actor,
        "negotiation.staff_final_quote",
        "deal",
        deal.id,
        after={"fallback": "staff", "version_id": version.id, "from_version_id": latest.id, "note": text},
        timeline=Timeline(
            "final_quote",
            f"Final quote v{version.version_no} made by staff (staff fallback, #138); Approval 2 follows"
            + (f". Note: {text[:300]}" if text else ""),
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return version


async def final_quote_needed(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    why: NoAnswerWhy,
    channel: str | None,
    text: str,
    actor: Actor,
) -> Task | None:
    """#138 (decided 3 Dec): the buyer wrote on a deal whose quote was sent and the AI did not answer (`why`),
    so nobody would notice an acceptance. The deal's salesperson gets ONE open `final_quote_needed` task (in
    the inbox, counted in "waiting for me") and a staff notice: if the buyer accepted, they make the final
    quote themselves (`staff_final_quote`). A chatty buyer is one task and one notice; the task closes when a
    final version exists (`mark_agreed`). Nothing after an opt-out (no quote may go to that buyer, §8.1)."""
    if deal.opted_out_at is not None or await fallback_quote(session, deal) is None:
        return None
    if (existing := await _open_task(session, deal, FINAL_QUOTE_TASK)) is not None:
        return existing
    s = await deps.settings.get(session)
    owner = await staff.approver_for(session, deal)
    task = Task(
        deal_id=deal.id,
        kind=FINAL_QUOTE_TASK,
        assigned_user_id=owner.id,
        due_at=s.alert_window().add_open_minutes(deps.now(), s.change_request_sla_working_hours * 60),
        payload={"reason": why, "channel": channel, "message": text.strip()[:300]},
    )
    session.add(task)
    await session.flush()
    on = f" on {channel}" if channel else ""
    notice = (
        f"Deal {deal.number}: the buyer wrote{on} after the quote was sent and the AI did not answer "
        f"({_NO_ANSWER[why]}). If the buyer accepted, make the final quote on the deal page; Approval 2 "
        "follows as usual."
    )
    await record(
        session,
        actor,
        "deal.final_quote_needed",
        "deal",
        deal.id,
        after={"task_id": task.id, "reason": why, "channel": channel},
        timeline=Timeline(
            "final_quote_needed",
            notice,
            deal.id,
            None if why == "unverified_email" else deal.primary_contact_id,  # M8: never linked by address
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=notice,
                key=f"final-quote-needed:{task.id}",
            ),
        ),
    )
    return task


async def _close_final_quote_tasks(session: AsyncSession, deal: Deal, actor: Actor, now: datetime) -> None:
    """#138: the final version exists (made by the AI or by staff): the reminder is done."""
    tasks = list(
        (
            await session.execute(
                select(Task).where(
                    Task.deal_id == deal.id, Task.kind == FINAL_QUOTE_TASK, Task.status == "open"
                )
            )
        ).scalars()
    )
    if not tasks:
        return
    for task in tasks:
        task.status, task.done_at, task.done_by = "done", now, actor.user_id
        task.payload = {**task.payload, "outcome": "final_version"}
    await session.flush()
    await record(
        session,
        actor,
        "deal.final_quote_task_closed",
        "deal",
        deal.id,
        after={"task_ids": [str(t.id) for t in tasks], "outcome": "final_version"},
    )
