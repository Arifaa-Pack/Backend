"""Deterministic negotiation. The engine decides; this module gives it the order as it is discussed now
(`quotes.order_now`) and records the rounds.

v1 (`pricing.mode = 'price_list'`, §12, D7; 27 Dec, the user): inside the catalogue range of the main line,
for the quantity discussed now, the AI answers alone, in one to six price moves the engine works out
(`evaluate_range_counter`): counter once, then agree. The moves and the buyer's asks count over the whole
deal, so a revised quotation never starts the bargaining again; asks below the minimum count per open
negotiation (deals.low_ask_count, reset when a new version is issued).

28 Dec (Hamthan, fix.md 4-6, 13, 28):

* A quantity named with the price is on the order first (`enquiry.save`); our price for it is known at once.
* A price below the minimum, and any price on a line priced by hand, is ONE price request the manager or the
  MD answers (`change_requests.ask_price`). A later message about the same offer updates it.
* Whatever they answer, the AI tells the buyer at once: the approved price, or the refusal with our last
  offer.

v2 (`'cost'`, kept): `cost_mode.py`. In both, concessions are traded for quantity, a repeat or a firm order,
never for longer delivery (DB CHECK on negotiation_rounds.traded_for).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage, OrderChangeResult
from kx.core.errors import RuleViolation
from kx.core.event_payloads import SpecialPriceSet
from kx.core.money import display, plain
from kx.core.no_prices import find_price
from kx.core.units import per_words
from kx.crm._shared import alert_text
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, NegotiationRound, QuoteVersion, TimelineEvent
from kx.crm.negotiation import cost_mode, enquiry
from kx.crm.negotiation.enquiry import Saved, Wish
from kx.crm.negotiation.locks import ensure_discussed, ensure_not_locked
from kx.crm.pricing.api import MAX_MOVES, RangeState, evaluate_range_counter, lowest_price, units_label
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import WAITING, Order, OrderLine, asks_and_moves
from kx.crm.rules import round_verdict

_K = CounterVerdictKind
_BACK_IN_RANGE: Final = "the buyer came back with a price we may give"


@dataclass(frozen=True, slots=True)
class _Ask:
    """What one message asks: the price per unit (None: "your best price?"), and what the AI tied a price move
    to (D67: a repeat order, a firm order today, another pitch)."""

    unit_price: Decimal | None
    basis: str | None
    channel: str
    words: str
    said_at: datetime | None = None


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
    words: str = "",
    said_at: datetime | None = None,
) -> CounterVerdict:
    """Answer a buyer's counter-offer; every answer is a recorded round (the deal row is locked). `words`:
    their message, for the person who may have to decide; `said_at`: when they wrote it."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    ensure_discussed(deal)
    await ensure_not_locked(session, deal)
    if not deal.ai_enabled:  # opted out
        return _with_a_person(deal.currency, "ai_paused")
    s = await deps.settings.get(session)
    before = await quotes.order_now(session, deps, deal)
    await _ensure_open(session, deal, before)
    ask = _Ask(ask_unit_price, basis, channel, words, said_at)
    saved = await _with_quantity(session, deps, deal, before, ask_quantity, ask=ask, actor=actor)
    order = before if saved is None else saved.order
    change = None if saved is None else _said(saved)
    if (
        saved is not None and saved.why is not None
    ):  # no price of ours for that quantity: the salesperson has it
        return _with_a_person(order.currency, "no_price", _K.CHANGE_REQUEST, change)
    line = order.main
    assert line is not None and before.main is not None
    held = before.main.quantity or Decimal(0)
    state = None
    if s.pricing_mode == "price_list" and line.tier is not None and line.unit_price is not None:
        state = await _range(session, deal, order, held)
    if await change_requests.price_card(session, deal) is not None:
        if line.unit_price is None or not _may_answer(state, line, ask_unit_price):
            await _ask_manager(session, deps, deal, order, ask, reason="below_range", actor=actor)
            return _with_a_person(order.currency, "open_request", change=change)
        await change_requests.price_settled(session, deal, actor, deps.now(), why=_BACK_IN_RANGE)
        await deal_svc.restart_if_waiting(session, s, deal, actor, deps.now())
    if line.unit_price is None:  # the salesperson prices this quantity already: their price goes with it
        await enquiry.note_price(session, deps, deal, order, ask_unit_price, words=words, actor=actor)
        return _with_a_person(order.currency, "no_price", _K.CHANGE_REQUEST, change)
    if await _before_our_offer(session, deal, order, ask):
        return _stands(line, order.currency, OFFER_NOT_READ).model_copy(update={"change": change})
    if s.pricing_mode == "price_list":
        verdict = _in_range(state, line, ask, order.currency)
    else:
        cost = await cost_mode.load(session, deal, s, order)
        assert cost is not None
        old = cost_mode.replace_base(cost.state, held)
        verdict = cost_mode.counter(old, ask_unit_price, ask_quantity)
    if verdict.kind is _K.NEEDS_MANAGER and await _just_decided(session, deal, order, ask_unit_price):
        verdict = _stands(line, order.currency, MANAGER_STANDS)
    verdict = verdict.model_copy(update={"quantity": line.quantity, "change": change})
    await _record_round(
        session,
        deps,
        deal,
        order,
        state=state,
        ask=ask,
        ask_quantity=ask_quantity,
        verdict=verdict,
        actor=actor,
    )
    if verdict.kind is _K.NEEDS_MANAGER:
        await _ask_manager(session, deps, deal, order, ask, reason=verdict.reason, actor=actor)
    await session.flush()
    return verdict


def _with_a_person(
    currency: str,
    reason: str,
    kind: CounterVerdictKind = _K.NEEDS_MANAGER,
    change: OrderChangeResult | None = None,
) -> CounterVerdict:
    return CounterVerdict(
        kind=kind,
        offer_unit_price=None,
        currency=currency,
        concessions_left=0,
        reason=reason,
        change=change,
    )


async def _ensure_open(session: AsyncSession, deal: Deal, order: Order) -> None:
    """There is a quotation the price can be discussed on. 29 Dec: one the nightly check has marked expired
    counts as expired too, not as "no quotation yet": the buyer's price was lost then."""
    version = order.version
    if order.expired:
        raise RuleViolation("the quote has expired; request a fresh quote", reason="quote_expired")
    if version is None or order.main is None or order.main.quoted is None:
        raise RuleViolation("no approved quote to negotiate on yet", reason="no_quotation")
    latest = await quotes.latest_version(session, deal.id)
    if latest is not None and latest.id != version.id and latest.status in WAITING:
        raise RuleViolation(
            "a revised quotation waits for approval: its price is not ours to say yet",
            reason="revision_waiting",
        )


async def _with_quantity(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    quantity: Decimal | None,
    *,
    ask: _Ask,
    actor: Actor,
) -> Saved | None:
    """The quantity they named with the price is on the order from now on. None: none was named, or that
    one."""
    main = order.main
    if quantity is None or main is None or main.line_no is None or quantity == main.quantity:
        return None
    wish = Wish({main.line_no: quantity})
    return await enquiry.save(
        session, deps, deal, order, wish, words=ask.words, actor=actor, ask=ask.unit_price
    )


def _said(saved: Saved) -> OrderChangeResult:
    kind = "noted" if saved.why is None else "person"
    return OrderChangeResult(
        kind=kind, text=enquiry.said(saved.changed), reason=saved.why, changed=saved.changed
    )


async def _range(session: AsyncSession, deal: Deal, order: Order, held: Decimal) -> RangeState:
    """§12.1: what the price list allows on the main line for the quantity discussed now. `held`: the quantity
    before this message, so a larger one counts as something they give (D67)."""
    line = order.main
    assert line is not None and line.tier is not None and line.unit_price is not None
    top = line.base_price or line.unit_price
    # top = the line's own price, so a quote the salesperson edited inside the range never re-opens higher
    floor = lowest_price(line.tier.min_price, top) if line.tier.max_steps else top  # 0 moves: no discount
    asked, moves = await asks_and_moves(session, deal.id, order.currency)
    return RangeState(
        floor=floor,
        max_moves=min(line.tier.max_steps, MAX_MOVES),
        moves_used=moves,
        current_offer=line.unit_price,
        base_quantity=held,
        answered_ask=asked if asked is not None and asked >= floor else None,
        low_ask_count=deal.low_ask_count,
        tier_id=line.tier.price_tier_id,
        currency=order.currency,
        pieces_per_unit=line.pieces_per_unit,
        unit=line.unit,
    )


def _may_answer(state: RangeState | None, line: OrderLine, ask: Decimal | None) -> bool:
    """27 Dec (live test, D-2026-00084: the buyer came back with a price inside the range and only heard "our
    team is reviewing"): such a price needs no manager any more, so the AI answers it."""
    if ask is None or line.unit_price is None:
        return False
    return ask >= (line.unit_price if state is None else min(state.floor, line.unit_price))


def _in_range(state: RangeState | None, line: OrderLine, ask: _Ask, currency: str) -> CounterVerdict:
    if state is not None:
        return evaluate_range_counter(state, ask.unit_price, line.quantity, basis=ask.basis)
    # D8 / §23 scenario 5: the AI never gives a discount on a price a person set; that is the manager's
    ours = ask.unit_price is not None and line.unit_price is not None and ask.unit_price >= line.unit_price
    return CounterVerdict(
        kind=_K.ACCEPT if ours else _K.NEEDS_MANAGER,
        offer_unit_price=line.unit_price if ours else None,
        currency=currency,
        concessions_left=0,
        reason="" if ours else "custom_item",
        pieces_per_unit=line.pieces_per_unit if line.pieces_per_unit > 1 else None,
        unit=line.unit,
    )


MANAGER_STANDS: Final = "manager_price_stands"
OFFER_NOT_READ: Final = "offer_not_read"
_READS_IN: Final = timedelta(seconds=2)  # nobody reads our offer and answers it faster


async def _last_round(session: AsyncSession, deal: Deal) -> NegotiationRound | None:
    newest = select(NegotiationRound).where(NegotiationRound.deal_id == deal.id)
    return await session.scalar(newest.order_by(NegotiationRound.round_no.desc()).limit(1))


async def _just_decided(session: AsyncSession, deal: Deal, order: Order, ask: Decimal | None) -> bool:
    """30 Dec (live check): "why 305, I asked for 300", seconds after the manager had looked at the 300, went
    to them as a second request, and so did "why not?" after their no. The first time, the AI says that this
    is our answer. Whoever insists after that, offers more, or asks for another product or quantity, is the
    manager's again."""
    line, decided = order.main, await change_requests.last_decision(session, deal)
    if line is None or decided is None or decided.closed_at is None:
        return False
    if ask is not None and line.unit_price is not None and ask >= line.unit_price:
        return False
    last = await _last_round(session, deal)
    if last is not None and last.at > decided.closed_at:
        return False
    looked_at, now = decided.ask or {}, enquiry.ask_of(order, ask).as_json()
    given = last is not None and last.verdict == "exception" and last.offered_quantity == line.quantity
    if any(looked_at.get(k) not in (None, now[k]) for k in ("product", "unit", "pieces_per_unit")):
        return False
    if looked_at.get("quantity") not in (None, now["quantity"]) and not given:
        return False
    theirs = looked_at.get("unit_price")
    return ask is None or (theirs is not None and ask <= Decimal(str(theirs)))


async def _before_our_offer(session: AsyncSession, deal: Deal, order: Order, ask: _Ask) -> bool:
    """30 Dec (live check): "can you do 300 per unit?", and while we wrote that we can do 336, "we order
    every month". The second message answered nothing: the buyer had not read our offer, and the AI gave them
    the 300 at once. The same after our yes to their price, and for fewer units. A better figure of theirs
    (a higher price, more units) still counts."""
    line, last = order.main, await _last_round(session, deal)
    if ask.said_at is None or line is None or last is None or last.offered_unit_price is None:
        return False
    if order.version is None or last.quote_version_id != order.version.id:
        return False  # they had another quotation since
    if last.offered_quantity is not None and (line.quantity or 0) > last.offered_quantity:
        return False
    before = last.buyer_ask_unit_price
    if ask.unit_price is not None:
        ours = line.unit_price is not None and ask.unit_price >= line.unit_price
        if ours or before is None or ask.unit_price > before:
            return False
    told = select(func.min(TimelineEvent.at)).where(
        TimelineEvent.deal_id == deal.id, TimelineEvent.kind == "message_out", TimelineEvent.at >= last.at
    )
    sent = await session.scalar(told)
    return sent is None or ask.said_at <= sent + _READS_IN


def _stands(line: OrderLine, currency: str, reason: str) -> CounterVerdict:
    """The price they have from us, once more."""
    return CounterVerdict(
        kind=_K.COUNTER,
        offer_unit_price=line.unit_price,
        currency=currency,
        concessions_left=0,
        reason=reason,
        quantity=line.quantity,
        pieces_per_unit=line.pieces_per_unit if line.pieces_per_unit > 1 else None,
        unit=line.unit,
    )


async def _ask_manager(
    session: AsyncSession, deps: CrmDeps, deal: Deal, order: Order, ask: _Ask, *, reason: str, actor: Actor
) -> None:
    """The one price request of the deal: opened, or brought up to date (fix.md 6)."""
    why: change_requests.PriceWhy = "below_range"
    if reason in ("concessions_exhausted", "custom_item"):
        why = reason  # type: ignore[assignment]
    await change_requests.ask_price(
        session,
        deps,
        deal,
        enquiry.ask_of(order, ask.unit_price),
        words=ask.words,
        why=why,
        version=order.version,
        actor=actor,
    )


async def _record_round(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    *,
    state: RangeState | None,
    ask: _Ask,
    ask_quantity: Decimal | None,
    verdict: CounterVerdict,
    actor: Actor,
) -> None:
    version, line, now = order.version, order.main, deps.now()
    assert version is not None and line is not None
    low = state is not None and ask.unit_price is not None and ask.unit_price < state.floor
    if low and verdict.kind in (_K.COUNTER, _K.NEEDS_MANAGER):
        deal.low_ask_count += 1  # §12.2 rule 4: the second one goes to the manager
    offered = verdict.offer_unit_price if verdict.kind in (_K.ACCEPT, _K.COUNTER) else None
    moves = deal.concessions_used if state is None else state.moves_used
    session.add(
        NegotiationRound(
            deal_id=deal.id,
            quote_version_id=version.id,
            round_no=await _next_round_no(session, deal.id),
            channel=ask.channel,
            buyer_ask_unit_price=ask.unit_price,
            buyer_ask_quantity=ask_quantity,
            verdict=round_verdict(verdict),
            offered_unit_price=offered,
            offered_quantity=None if offered is None else line.quantity,
            product_id=line.product_id if line.replaced else None,
            concession_no=moves + 1 if verdict.traded_for is not None else None,
            traded_for=verdict.traded_for,
            ai_reasoning=verdict.reason or None,
        )
    )
    if verdict.traded_for is not None:
        deal.concessions_used += 1
        if state is not None and offered is not None and offered <= state.floor:
            await _minimum_reached(session, deal, version.id, actor, now)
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
            "ask": ask.unit_price,
            "qty": ask_quantity,
            "verdict": verdict.kind.value,
            "offer": verdict.offer_unit_price,
        },
        timeline=_round_line(verdict, ask.unit_price, line, deal),
    )
    await session.flush()


async def _next_round_no(session: AsyncSession, deal_id: uuid.UUID) -> int:
    held = await session.scalar(
        select(func.coalesce(func.max(NegotiationRound.round_no), 0)).where(
            NegotiationRound.deal_id == deal_id
        )
    )
    return int(held or 0) + 1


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
        after={"rounds": int(rounds), "hours_from_first_round": hours, "version_id": version_id},
        timeline=Timeline(
            "negotiation",
            f"The AI reached the lowest price after {int(rounds)} round(s)",
            deal.id,
            deal.primary_contact_id,
        ),
    )


def _round_line(v: CounterVerdict, ask: Decimal | None, line: OrderLine, deal: Deal) -> Timeline:
    """19 Dec (Hamthan's live test: "Buyer asked AED 0.120000/pc → accept" showed in the chat like an AI
    message): the CRM's note of a negotiation round is a system line for the team, on no channel, never a
    message the buyer saw. #151 / #282 / #362: per unit with 2 decimals and the pieces beside, the way the
    buyer is told it; an item sold by the piece or kg keeps that price."""
    n = line.pieces_per_unit

    def priced(amount: Decimal) -> str:
        figure = f"{display(amount, v.currency):,}" if n > 1 else plain(amount)
        return f"{v.currency} {figure} {per_words(n, line.unit)}"

    asked = "a better price" if ask is None else priced(ask)
    offer = f"; we offered {priced(v.offer_unit_price)}" if v.offer_unit_price is not None else ""
    answer = v.kind.value.replace("_", " ")
    said = f"the buyer asked {asked} for {line.amount}; the CRM's answer: {answer}{offer}"
    return Timeline(
        "negotiation",
        f"Negotiation round: {said}",
        deal.id,
        deal.primary_contact_id,
        direction="internal",
        actor_type="system",
    )


async def steps_left(session: AsyncSession, deal: Deal, s: BusinessSettings, order: Order) -> int:
    """Price moves still open on the deal (DealContext.concessions_left; a count, never a price)."""
    line = order.main
    if order.version is None or line is None:
        return s.max_steps if s.pricing_mode == "price_list" else s.max_concessions_default
    if s.pricing_mode == "price_list":
        if line.tier is None:
            return 0
        _, moves = await asks_and_moves(session, deal.id, order.currency)
        return max(min(line.tier.max_steps, MAX_MOVES) - moves, 0)
    cost = await cost_mode.load(session, deal, s, order)
    most = s.max_concessions_default if cost is None else cost.state.band.max_concessions
    return max(most - deal.concessions_used, 0)


# ---------------------------------------------------------------- the manager's answer
async def manager_offer(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    unit_price: Decimal,
    *,
    actor: Actor,
    quantity: Decimal | None = None,
    resume: bool = True,
) -> None:
    """T6: the manager or the MD sets an approved price (it may be below the range) for `quantity` (None: the
    quantity discussed now). Recorded as an 'exception' round so the price becomes one the AI may say. WP-E28:
    only while the quotation is discussed, and never above what the buyer was offered for that quantity: a
    special price never raises it (§12.2 rule 1). #156 (4 Dec, Hamthan): the price goes to the buyer straight
    away (`resume`), with no salesperson approval: `negotiation.special_price_set` makes the AI tell the buyer
    on their channel. 29 Dec: a revised quotation that waits for approval says the price too
    (`quotes.with_price`)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    ensure_discussed(deal)
    await ensure_not_locked(session, deal)
    order = await quotes.order_now(session, deps, deal)
    version, line = order.version, order.main
    if version is None or line is None or line.line_no is None or line.quantity is None:
        raise RuleViolation("no approved quote to negotiate on", reason="no_quotation")
    amount = line.quantity if quantity is None else quantity
    ours = line.unit_price
    if ours is not None and amount >= line.quantity and unit_price > ours:
        said = alert_text.price_words(ours, order.currency, line.pieces_per_unit, line.unit)
        raise RuleViolation(
            f"a special price may not be above the current offer ({said})", reason="above_offer"
        )
    price = alert_text.price_words(unit_price, order.currency, line.pieces_per_unit, line.unit)
    approved = f"{price} for {units_label(amount, line.pieces_per_unit, line.unit)}"
    await _approved_round(
        session,
        deal,
        version,
        line,
        unit_price=unit_price,
        quantity=amount,
        approved=approved,
        actor=actor,
        tell=resume,
    )
    now = deps.now()
    await change_requests.price_settled(session, deal, actor, now, price=approved)
    if amount != line.quantity or line.why is not None:  # the order follows what the manager approved
        await enquiry.save(session, deps, deal, order, Wish({line.line_no: amount}), words="", actor=actor)
    waiting = await quotes.latest_version(session, deal.id)
    if waiting is not None and waiting.id != version.id and waiting.status in WAITING:
        said = f"the special price the manager gave: {approved}"
        waiting = await quotes.with_price(
            session,
            deps,
            deal,
            waiting,
            line=line,
            unit_price=unit_price,
            quantity=amount,
            currency=version.currency,
            change=said,
            actor=actor,
        )
        await change_requests.in_version(session, deal, waiting, actor, now)
    if resume:  # #113: the follow-ups start again when the quotation waits for the buyer
        await deal_svc.restart_if_waiting(session, await deps.settings.get(session), deal, actor, now)


async def _approved_round(
    session: AsyncSession,
    deal: Deal,
    version: QuoteVersion,
    line: OrderLine,
    *,
    unit_price: Decimal,
    quantity: Decimal,
    approved: str,
    actor: Actor,
    tell: bool,
) -> None:
    session.add(
        NegotiationRound(
            deal_id=deal.id,
            quote_version_id=version.id,
            round_no=await _next_round_no(session, deal.id),
            channel="crm",
            verdict="exception",
            offered_unit_price=unit_price,
            offered_quantity=quantity,
            product_id=line.product_id if line.replaced else None,
            ai_reasoning=f"manager price by {actor.id}",
        )
    )
    await session.flush()
    await record(
        session,
        actor,
        "negotiation.manager_offer",
        "deal",
        deal.id,
        after={"unit_price": unit_price, "quantity": quantity},
        timeline=Timeline(
            "negotiation",
            f"Special price approved: {approved}" + (" (the AI tells the buyer now)" if tell else ""),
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
                currency=version.currency,
                quantity=quantity,
                pieces_per_unit=line.pieces_per_unit,
                unit=line.unit,
            ),
        )
        if tell
        else (),
    )


async def decline_special_price(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, reason: str, *, actor: Actor
) -> None:
    """28 Dec (Hamthan, decision 5): the manager or the MD says no, and the AI tells the buyer at once,
    politely, with our last valid offer (before, the salesperson had to: #101). The follow-ups start again
    when a quote waits."""
    if not reason.strip():
        raise RuleViolation("give the reason: the AI tells it to the buyer politely", reason="no_reason")
    if find_price(reason) is not None:
        raise RuleViolation(
            "leave prices out of the reason: the AI repeats our last valid offer itself",
            reason="price_in_reason",
        )
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    now = deps.now()
    if await change_requests.price_declined(session, deal, reason, actor, now) is None:
        raise RuleViolation("no special-price request is open on this deal", reason="no_request")
    await enquiry.recheck(session, deps, deal, actor)
    await deal_svc.restart_if_waiting(session, await deps.settings.get(session), deal, actor, now)
