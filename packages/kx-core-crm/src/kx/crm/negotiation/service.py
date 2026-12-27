"""Deterministic negotiation. The engine decides; this module loads its state and records rounds.

v1 (`pricing.mode = 'price_list'`, §12, D7; 27 Dec, the user): the state is the latest ISSUED version's
primary line and its price-list snapshot (list price, minimum, in the quote currency). Inside that range the
AI answers alone, in one to six price moves the engine works out (`evaluate_range_counter`): counter once,
then agree. The moves and the buyer's asks count over the whole deal, so a revised quotation never starts the
bargaining again; asks below the minimum count per open negotiation (deals.low_ask_count, reset when a new
version is issued). A larger quantity is judged by the range of its own price tier. A line priced by hand (no
snapshot: custom/printed, D8) is never negotiated by the AI.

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
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage
from kx.core.errors import RuleViolation
from kx.core.event_payloads import NegotiationPaused, SpecialPriceSet, StaffNotice
from kx.core.money import display, plain
from kx.core.units import per_words
from kx.crm._shared import alert_text, staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Deal,
    MarginRuleRow,
    NegotiationRound,
    Product,
    QuoteLine,
    QuoteLineCost,
    QuoteVersion,
    Task,
)
from kx.crm.pricing.api import (
    MAX_MOVES,
    CostInputs,
    MarginBand,
    NegotiationState,
    PriceTier,
    RangeState,
    TierPrice,
    category_min_pct,
    convert_tier,
    evaluate_range_counter,
    lowest_price,
    min_price_for,
    resolve_tier,
    tier_in_unit,
    tiers_of_version,
    unit_cost_per_1000,
    units_label,
)
from kx.crm.pricing.api import evaluate_counter as engine_counter
from kx.crm.quotes.api import (
    ISSUED,
    Offer,
    asks_and_moves,
    costs_of,
    create_final_version,
    latest_version,
    local_today,
    offer_in,
    quantity_traded,
    rounds_of,
    tiers_of,
)
from kx.crm.rules import PauseReason, round_verdict

THOUSAND = Decimal(1000)
EventReason = Literal["below_range", "concessions_exhausted", "exception", "manual"]


@dataclass(frozen=True, slots=True)
class RangeNegotiation:
    """v1 state for the deal's primary line; `state` None = a hand-priced line the AI never negotiates."""

    version: QuoteVersion
    line: QuoteLine
    state: RangeState | None
    tiers: tuple[PriceTier, ...]  # the line's price-list version in the quote currency, each with its minimum
    offer: Offer | None = None  # our newest offer: a price move or the manager's price


async def _tiers_in(
    session: AsyncSession, line: QuoteLine, tier_id: uuid.UUID | None, fx: Decimal
) -> tuple[PriceTier, ...]:
    """The price list the line was quoted from, in the quote currency and the line's unit (#362: a line issued
    in pieces before 26 Dec reads a list in units), each tier with its minimum."""
    if tier_id is None:
        return ()
    product = await session.get(Product, line.product_id) if line.product_id is not None else None
    pct = None if product is None else await category_min_pct(session, product.category_code)
    out: list[PriceTier] = []
    for row in await tiers_of_version(session, tier_id):
        t = tier_in_unit(row, line.pieces_per_unit)
        listed = TierPrice(t.list_price, t.min_price, t.tier_id, t.pieces_per_unit)
        conv = convert_tier(TierPrice(t.list_price, min_price_for(listed, pct), t.tier_id), fx)
        out.append(
            PriceTier(t.tier_id, t.min_qty, t.max_qty, conv.list_price, conv.min_price, t.pieces_per_unit)
        )
    return tuple(out)


def _tier_of(tiers: tuple[PriceTier, ...], quantity: Decimal) -> TierPrice | None:
    try:
        return resolve_tier(tiers, quantity)
    except LookupError:
        return None


async def load_range(
    session: AsyncSession, deal: Deal, quantity: Decimal | None = None
) -> RangeNegotiation | None:
    """§12.1 range of the latest issued version (None before any quote is issued). `quantity`: what the buyer
    asks for now; a larger one is judged by the range of its own tier, as long as our price fits in it."""
    version = await latest_version(session, deal.id, ISSUED)
    if version is None:
        return None
    line, snap = (await tiers_of(session, version.id))[0]
    rounds = await rounds_of(session, version.id)
    offer = offer_in(rounds, line)
    if snap is None:
        return RangeNegotiation(version, line, None, (), offer)
    tiers = await _tiers_in(session, line, snap.price_tier_id, snap.fx_rate_to_aed)
    base = quantity_traded(rounds, line)  # what the final quote is drafted with
    # top = the line's own price, so a quote the salesperson edited inside the range never re-opens higher
    top, minimum, tier_id = line.unit_price, snap.min_price, snap.price_tier_id
    current = top if offer is None else offer.unit_price
    wanted = max(base, quantity) if quantity is not None else base
    if wanted > line.quantity and (tier := _tier_of(tiers, wanted)) is not None and tier.tier_id != tier_id:
        assert tier.min_price is not None
        if tier.min_price <= current:  # else its price is higher: a revised quotation (§12.2 rule 5)
            top, minimum, tier_id = min(top, tier.list_price), tier.min_price, tier.tier_id
            current = min(current, top)
    asked, moves = await asks_and_moves(session, deal.id, version.currency)
    floor = lowest_price(minimum, top) if snap.max_steps else top  # 0 moves: the AI gives no discount
    state = RangeState(
        floor=floor,
        max_moves=min(snap.max_steps, MAX_MOVES),
        moves_used=moves,
        current_offer=current,
        base_quantity=base,
        answered_ask=asked if asked is not None and asked >= floor else None,
        low_ask_count=deal.low_ask_count,
        tier_id=tier_id,
        currency=version.currency,
        pieces_per_unit=line.pieces_per_unit,
        unit=line.unit,
    )
    return RangeNegotiation(version, line, state, tiers, offer)


async def steps_left(session: AsyncSession, deal: Deal, s: BusinessSettings) -> int:
    """Price moves still open on the deal (DealContext.concessions_left; a count, never a price)."""
    if s.pricing_mode == "price_list":
        neg = await load_range(session, deal)
        if neg is None:
            return s.max_steps
        if neg.state is None:
            return 0
        return max(neg.state.max_moves - neg.state.moves_used, 0)
    cost = await load_state(session, deal, s)
    max_c = cost.state.band.max_concessions if cost else s.max_concessions_default
    return max(max_c - deal.concessions_used, 0)


async def agreed_terms(
    session: AsyncSession, deal: Deal, s: BusinessSettings
) -> tuple[QuoteVersion, Decimal, Decimal] | None:
    """The issued version, the current offer per unit of its primary line (#362) and the quantity in those
    units it was made for."""
    if s.pricing_mode == "price_list":
        neg = await load_range(session, deal)
        if neg is None:
            return None
        if neg.state is None:  # priced by hand: no range, but the manager may have set a special price
            offer = neg.offer or Offer(neg.line.unit_price, neg.line.quantity)
            return neg.version, offer.unit_price, offer.quantity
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


async def _counted_in(session: AsyncSession, version: QuoteVersion) -> tuple[int, str]:
    """#362 / #363: what the version's primary line counts and prices: units of this many pieces, or (1) the
    line's own unit, pcs or kg."""
    priced = await tiers_of(session, version.id)
    return (priced[0][0].pieces_per_unit, priced[0][0].unit) if priced else (1, "pcs")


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


def ensure_discussed(deal: Deal) -> None:
    """§5 / §7A.1 (4 Dec audit): the price is negotiated and agreed only while the quote is discussed
    (QUOTATION or NEGOTIATION). After the final quote (READY_TO_CLOSE, PAYMENT) a new ladder step or a second
    final quote would supersede the approved final the order is made from; the salesperson reopens the price
    by moving the deal back to NEGOTIATION."""
    if (stage := DealStage(deal.stage)) not in FALLBACK_STAGES:
        raise RuleViolation(
            f"the price is discussed in QUOTATION or NEGOTIATION; the deal is {stage}", reason="stage"
        )


async def _back_in_range(
    session: AsyncSession, deal: Deal, s: BusinessSettings, ask: Decimal | None, quantity: Decimal | None
) -> bool:
    """27 Dec (live test, D-2026-00084: the buyer came back with a price inside the range and only heard "our
    team is reviewing"): such a price needs no manager any more, so the AI answers it."""
    if ask is None or s.pricing_mode != "price_list":
        return False
    neg = await load_range(session, deal, quantity)
    return neg is not None and neg.state is not None and ask >= neg.state.floor


async def evaluate_counter(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    *,
    ask_unit_price: Decimal | None,
    ask_quantity: Decimal | None,
    channel: str,
    actor: Actor,
    basis: str | None = None,
) -> CounterVerdict:
    """Answer a buyer's counter-offer; every answer is a recorded round (the deal row is locked). `basis`
    (D67): what the AI tied a price move to (a repeat order, a firm order today, another pitch). No price: the
    buyer asked for a better one without a figure (27 Dec)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    ensure_discussed(deal)
    await ensure_not_locked(session, deal)
    deal.terms_read_back_version_id = None  # 19 Dec: a new round replaces terms read back earlier
    s = await deps.settings.get(session)
    special = await open_task(session, deal, "below_range_review") is not None
    back = special and await _back_in_range(session, deal, s, ask_unit_price, ask_quantity)
    if not deal.ai_enabled or (special and not back):
        # opted out, or a special price is open (#113): the manager decides; the AI holds, never negotiates
        return CounterVerdict(
            kind=CounterVerdictKind.NEEDS_MANAGER,
            offer_unit_price=None,
            currency=deal.currency,
            concessions_left=0,
            reason="ai_paused" if not deal.ai_enabled else "open_request",
        )
    if back:  # nothing is left for the manager to decide
        await deal_svc.close_open_requests(
            session, deal, actor, deps.now(), ("below_range_review",), outcome="back_in_range"
        )
    if s.pricing_mode == "price_list":
        return await _evaluate_range(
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
    if ask_unit_price is None:
        raise RuleViolation("in cost mode a counter-offer needs the buyer's price", reason="no_price")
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


async def _evaluate_range(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    s: BusinessSettings,
    *,
    ask_unit_price: Decimal | None,
    ask_quantity: Decimal | None,
    channel: str,
    actor: Actor,
    basis: str | None = None,
) -> CounterVerdict:
    """v1: §12.2 on the issued version's range (27 Dec); every answer is a recorded round."""
    neg = await load_range(session, deal, ask_quantity)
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
        verdict = evaluate_range_counter(
            neg.state, ask_unit_price, ask_quantity, tiers=neg.tiers, basis=basis
        )
        low = ask_unit_price is not None and ask_unit_price < neg.state.floor
        if low and verdict.kind in (_K.COUNTER, _K.NEEDS_MANAGER):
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
            concession_no=(neg.state.moves_used + 1) if neg.state and verdict.traded_for else None,
            traded_for=verdict.traded_for,
            ai_reasoning=verdict.reason or None,
        )
    )
    if verdict.traded_for is not None:
        deal.concessions_used += 1
        if neg.state is not None and offered is not None and offered <= neg.state.floor:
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
                    "ask_unit_price": None if ask_unit_price is None else str(ask_unit_price),
                    "ask_quantity": str(ask_quantity) if ask_quantity else None,
                },
            )
        case _:  # #368: a requote (§12.2 rule 5) is drafted by `order_changes`, once the buyer confirms it
            pass
    await session.flush()
    return verdict


def _round_line(v: CounterVerdict, ask: Decimal | None, deal: Deal) -> Timeline:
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


def _round_summary(v: CounterVerdict, ask: Decimal | None) -> str:
    """#151 / #282 / #362: per unit with 2 decimals and the pieces beside, the way the buyer is told it (the
    prices are per unit already); an item sold by the piece or kg keeps that price."""
    n = v.pieces_per_unit or 1

    def priced(amount: Decimal) -> str:
        figure = f"{display(amount, v.currency):,}" if n > 1 else plain(amount)
        return f"{v.currency} {figure} {per_words(n, v.unit)}"

    offer = f"; we offered {priced(v.offer_unit_price)}" if v.offer_unit_price is not None else ""
    asked = "for a better price" if ask is None else priced(ask)
    return f"Negotiation round: the buyer asked {asked}; the CRM's answer: {v.kind.value}{offer}"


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
    the salesperson. The salesperson is alerted at once; the manager too for a price below the minimum, else
    only when nobody has answered for 120 minutes (27 Dec, Hamthan: "the manager only when the salesperson
    asks", or after 2 working hours). The reply clock counts working hours only (a request at 21:40 is due at
    08:40). One open request of a kind at a time (idempotent)."""
    now = deps.now()
    s = await deps.settings.get(session)
    kind = "below_range_review" if event_reason in ("below_range", "concessions_exhausted") else "ai_review"
    if await open_task(session, deal, kind) is not None:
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
    special = kind == "below_range_review"
    # #14 / D70: a special-price request alerts the manager AND the MD (both may decide it)
    heads = (manager, await staff.md_user(session)) if special else ()
    remind_at = tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1])
    notify = tuple({u.id: staff.staff_contact(u) for u in heads if u.id != owner.id}.values())
    await session.flush()  # #101: 0 both, 30 preferred channel, 60 call, 120 the manager
    local = respond_by.astimezone(ZoneInfo(s.alert_hours.tz or "Asia/Dubai"))
    what = "special price" if special else "review"
    headline, said = await _pause_words(session, deal, event_reason, task_payload or {})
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
                request_ref=task.id,
                remind_at=remind_at if special else remind_at[:1],  # a review: no call to the salesperson
                escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                escalate_to=staff.staff_contact(manager) if manager.id != owner.id else None,
                headline=headline,
                detail=f"{said}\nPlease answer by {local:%d %b %H:%M}.",
            ),
        ),
    )


async def _pause_words(
    session: AsyncSession, deal: Deal, reason: EventReason, asked: dict[str, str | None]
) -> tuple[str, str]:
    """27 Dec: what the alert says: the buyer's price beside our last offer, and what to do."""
    version = await latest_version(session, deal.id, ISSUED)
    facts = await alert_text.deal_facts(session, deal, version)
    if reason not in ("below_range", "concessions_exhausted"):
        return f"The AI needs your help on {deal.number}", alert_text.detail(
            facts,
            "The AI stopped at this point and told the buyer a colleague will help. Read the chat and reply.",
        )
    price, quantity = asked.get("ask_unit_price"), asked.get("ask_quantity")
    wish = "a better price than the catalogue allows"
    if version is not None:
        pieces, unit = await _counted_in(session, version)
        rounds = await rounds_of(session, version.id)
        offers = [r.offered_unit_price for r in rounds if r.offered_unit_price is not None]
        if price is not None:
            wish = alert_text.price_words(Decimal(price), version.currency, pieces, unit)
        if quantity is not None:
            wish += f" for {units_label(Decimal(quantity), pieces, unit)}"
        if offers:
            wish += f" (our last offer: {alert_text.price_words(offers[-1], version.currency, pieces, unit)})"
    return f"Price below the minimum on {deal.number}", alert_text.detail(
        facts,
        f"The buyer asks {wish}.",
        "Set a special price or decline it on the deal page; the AI tells the buyer an approved price.",
    )


async def open_task(session: AsyncSession, deal: Deal, kind: str) -> Task | None:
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
    pieces, unit = await _counted_in(session, issued)
    per = per_words(pieces, unit)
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
                deal_ref=deal.id,
                unit_price=unit_price,
                currency=issued.currency,
                quantity=quantity,
                pieces_per_unit=pieces,
                unit=unit,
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
    ensure_discussed(deal)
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
    await deal_svc.close_open_requests(session, deal, actor, deps.now(), outcome="agreed")
    return version


async def read_back_terms(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor) -> None:
    """19 Dec (Hamthan: "the AI confirms the terms twice before the deal goes for approval"): the buyer agreed
    and the AI read the terms back (product, quantity, price, delivery) and asked them to confirm. Recorded
    on the issued version, so only the buyer's yes on the same terms drafts the final quote
    (`mark_agreed`)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    ensure_discussed(deal)
    await ensure_not_locked(session, deal)
    terms = await agreed_terms(session, deal, await deps.settings.get(session))
    if terms is None:
        raise RuleViolation("no approved quote to agree on")
    issued, price, qty = terms
    pieces, unit = await _counted_in(session, issued)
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
            f"The buyer agreed: the AI read the terms back ({units_label(qty, pieces, unit)} at "
            f"{issued.currency} {plain(price)} {per_words(pieces, unit, short=True)}) and asked the buyer to "
            "confirm before the final quote",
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


async def ensure_not_locked(session: AsyncSession, deal: Deal) -> None:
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
    if (existing := await open_task(session, deal, FINAL_QUOTE_TASK)) is not None:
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
