"""28 Dec (Hamthan, fix.md 28, 32, 34): the buyer changes the quotation they have.

"If the buyer changes any field, the AI updates it and shows the full summary again. This repeats until the
buyer says yes." It replaces the yes / no question about the change alone (#368, 26 Dec), after which a
revised quotation went out and the buyer had to agree once more.

1. What they name is on the enquiry at once, and on the Requests page (`enquiry.save`). Our price is worked
   out again (`quotes.order_now`); the AI shows the whole order and asks for a clear yes (`summary.show`).
2. What our price list does not cover goes to the salesperson first (`quotes.WHY`), so no yes is asked yet.
3. A change makes no revised quotation: their yes makes the final one from the order as it is then. Only a
   quotation that still waits for approval follows the change, and an expired one is quoted again at today's
   prices.
4. After their yes the order is locked. Only a clear request to change it opens it again (`locks.open_again`).

The buyer's own price is never used (Q3).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from decimal import Decimal
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage, OrderChange, OrderChangeResult, OrderView
from kx.core.errors import RuleViolation
from kx.core.event_payloads import StaffNotice
from kx.core.logging import get_logger
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, QuoteLine, QuoteVersion
from kx.crm.negotiation import enquiry
from kx.crm.negotiation.enquiry import Wish
from kx.crm.negotiation.locks import FALLBACK_STAGES, ensure_discussed, locked, open_again
from kx.crm.negotiation.summary import view_of
from kx.crm.pricing.api import PricingNeeded, QuantityOutsideTiers, quantity_in_unit, units_label
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import WAITING, Order, day_words, local_today

log = get_logger(__name__)

_SENT_BACK: Final = ("rejected", "correction_requested")


async def change_order(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    change: OrderChange,
    *,
    words: str,
    actor: Actor,
) -> OrderChangeResult:
    """What the buyer changed on the quotation they have; `words`: their message. See `OrderChangeResult`."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    closed = await locked(session, deal)
    if not closed:
        ensure_discussed(deal)
    s = await deps.settings.get(session)
    if change.needed_by is not None and change.needed_by < local_today(deps.now(), s):
        return OrderChangeResult(kind="bad_date", text=day_words(change.needed_by), reason="past_date")
    order = await quotes.order_now(session, deps, deal, await _with_them(session, deal))
    if order.version is None:
        raise RuleViolation("the buyer has no quotation to change yet", reason="no_quotation")
    wish = _wish(change, order)
    if wish is None:
        return OrderChangeResult(kind="which_line", text=_in_lines(order), reason="which_line")
    wish = enquiry.news(order, wish)
    if wish.empty:
        view = await view_of(session, deal, order)
        return OrderChangeResult(kind="same", text=_in_lines(order), order=view)
    opened = None
    if closed:
        if not change.confirmed:
            return OrderChangeResult(kind="locked", text=_in_lines(order), reason="order_locked")
        opened = await open_again(session, deps, deal, actor)
        order = await quotes.order_now(session, deps, deal, await _with_them(session, deal))
    result = await _saved(session, deps, deal, order, wish, words=words, actor=actor)
    if opened is not None:
        await _tell_reopened(session, deal, f"{result.text}. {opened}", actor)
    return result


async def _with_them(session: AsyncSession, deal: Deal) -> QuoteVersion | None:
    """The quotation the buyer has, one that expired too: the change is against what they read."""
    if (version := await quotes.with_buyer(session, deal.id)) is not None:
        return version
    latest = await quotes.latest_version(session, deal.id)
    return None if latest is None else await quotes.last_sent(session, latest.quote_id) or latest


def _wish(change: OrderChange, order: Order) -> Wish | None:
    """The change by quotation line; None when it is not clear which line they mean (never guessed)."""
    known = [ln.line_no for ln in order.lines if ln.line_no is not None]
    only = known[0] if len(known) == 1 else None
    quantities: dict[int, Decimal] = {c.line_no: c.quantity for c in change.lines}
    if change.quantity is not None and not change.lines:
        if only is None:
            return None
        quantities = {only: change.quantity}
    product = None
    if change.product_sku is not None:
        line_no = change.product_line or only
        if line_no is None:
            return None
        product = (line_no, change.product_sku)
    named = set(quantities) | ({product[0]} if product is not None else set())
    if not named <= set(known):
        return None
    return Wish(quantities, product, change.needed_by, change.city, change.country, change.collect)


async def _saved(
    session: AsyncSession, deps: CrmDeps, deal: Deal, order: Order, wish: Wish, *, words: str, actor: Actor
) -> OrderChangeResult:
    latest = await quotes.latest_version(session, deal.id)
    assert latest is not None
    before = await quotes.order_facts(session, deal.id)
    person = enquiry.BY_HAND if latest.status in _SENT_BACK else None
    saved = await enquiry.save(session, deps, deal, order, wish, words=words, actor=actor, person=person)
    if wish.product is not None:
        saved = await _without_the_old_price(session, deps, deal, order, saved, actor=actor)
    text = enquiry.said(saved.changed)
    deal.order_check = None  # what they were shown is not the order any more
    await _tell_the_manager(session, deps, deal, saved.order, words=words, actor=actor)
    follows = latest.kind != "final" and latest.status in WAITING
    if saved.why is None and (follows or latest.status == "expired"):
        why = await _into_quotation(
            session,
            deps,
            deal,
            latest,
            order=saved.order,
            wish=wish,
            before=before,
            change=text,
            actor=actor,
        )
        view = await view_of(session, deal, await quotes.order_now(session, deps, deal))
        kind = "revision" if why is None else "person"
        return OrderChangeResult(kind=kind, text=text, reason=why, changed=saved.changed, order=view)
    view = await view_of(session, deal, saved.order)
    kind = "person" if saved.why is not None else "summary" if view.complete else "noted"
    return OrderChangeResult(kind=kind, text=text, reason=saved.why, changed=saved.changed, order=view)


async def _without_the_old_price(
    session: AsyncSession, deps: CrmDeps, deal: Deal, before: Order, saved: enquiry.Saved, *, actor: Actor
) -> enquiry.Saved:
    """29 Dec: the buyer takes another product, so the price they had asked for says nothing any more: the
    request closes instead of asking the manager for that figure on the new product. What our price list does
    not cover goes to the salesperson, which the open price request had held back."""
    was, now = before.main, saved.order.main
    if was is None or now is None or was.product_id == now.product_id:
        return saved
    why = "the buyer chose another product"
    if not await change_requests.price_settled(session, deal, actor, deps.now(), why=why):
        return saved
    if now.why is None or saved.why is not None:
        return saved
    reason = quotes.WHY[now.why]
    await change_requests.to_team(session, deps, deal, reason, version=saved.order.version, actor=actor)
    return replace(saved, why=reason)


async def _tell_the_manager(
    session: AsyncSession, deps: CrmDeps, deal: Deal, order: Order, *, words: str, actor: Actor
) -> None:
    """The manager is deciding a price: they hear the new quantity in the same request (fix.md 6)."""
    if order.main is not None and order.main.quoted is not None:
        ask = enquiry.ask_of(order, None)
        await change_requests.follow_ask(
            session, deal, ask, words=words, version=order.version, actor=actor, now=deps.now()
        )


async def _into_quotation(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    base: QuoteVersion,
    *,
    order: Order,
    wish: Wish,
    before: quotes.OrderFacts,
    change: str,
    actor: Actor,
) -> str | None:
    """The quotation that waits for approval says the change too; an expired one is quoted again. Returns why
    only a person can do it (nothing is written then, and the salesperson gets the request), None when it is
    done."""
    moved = wish.product is not None or wish.country is not None
    try:
        async with session.begin_nested():
            if base.status != "expired" and moved:
                await _followed(session, deps, deal, base, before, actor=actor)
            else:
                named = {} if base.status == "expired" else await _by_its_lines(session, base, order, wish)
                await quotes.revise_for_buyer(
                    session, deps, deal, base, quantities=named, change=change, actor=actor
                )
    except (PricingNeeded, QuantityOutsideTiers) as exc:
        log.info("order_change.needs_person", why=type(exc).__name__, reason=exc.extra.get("reason"))
        await session.refresh(deal)  # the refused quotation was undone: read both rows again
        if order.version is not None:
            await session.refresh(order.version)
        # a quantity the list does not cover: the manager hears of it too
        await quotes.warn_catalogue_gap(session, deps, deal.id, exc, actor)
    else:
        waiting = await quotes.latest_version(session, deal.id)
        if waiting is not None and waiting.status in WAITING:
            await change_requests.in_version(session, deal, waiting, actor, deps.now())
            return None
    why = "the quotation has to be priced again by hand"
    await change_requests.to_team(session, deps, deal, why, version=order.version, actor=actor)
    return why


async def _followed(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    base: QuoteVersion,
    before: quotes.OrderFacts,
    *,
    actor: Actor,
) -> None:
    """Another product or country: every price of the quotation that waits is worked out again."""
    if await quotes.priced_by_hand(session, base.id):
        raise PricingNeeded("a person priced this quotation by hand", reason="priced_by_hand")
    await quotes.follow_order(session, deps, deal, before, actor)


async def _by_its_lines(
    session: AsyncSession, base: QuoteVersion, order: Order, wish: Wish
) -> dict[int, Decimal]:
    """The quantities by the lines of the version that waits, in its own units: it may have other lines than
    the quotation the buyer reads."""
    lines = [ln for ln, _ in await quotes.tiers_of(session, base.id) if ln.line_type == "product"]
    out: dict[int, Decimal] = {}
    for ln in order.lines:
        if ln.line_no not in wish.quantities or ln.quantity is None:
            continue
        there = _same_line(lines, ln.product_id, ln.line_no)
        if there is None:
            raise PricingNeeded("this line is not on the quotation that waits", reason="line_not_on_deal")
        out[there.line_no] = quantity_in_unit(ln.quantity, ln.pieces_per_unit, there.pieces_per_unit)
    return out


def _same_line(lines: list[QuoteLine], product_id: uuid.UUID | None, line_no: int | None) -> QuoteLine | None:
    same = [ln for ln in lines if ln.product_id == product_id]
    if len(same) == 1:
        return same[0]
    return next((ln for ln in same if ln.line_no == line_no), None)


async def drop_change(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor
) -> OrderView | None:
    """The buyer keeps the quotation as it was sent: the open changes are taken back everywhere. Returns the
    order then; None when no change was open (or they said yes to it already: only `change_order` opens
    that)."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if await locked(session, deal):
        return None
    before = await quotes.order_facts(session, deal.id)
    if await change_requests.drop_changes(session, deps, deal, actor) is None:
        return None
    deal.order_check = None
    await deal_svc.restart_if_waiting(session, await deps.settings.get(session), deal, actor, deps.now())
    latest = await quotes.latest_version(session, deal.id)
    if latest is not None and latest.kind != "final" and latest.status in WAITING:
        await quotes.follow_order(session, deps, deal, before, actor)
    order = await quotes.order_now(session, deps, deal)
    await _tell_the_manager(session, deps, deal, order, words="", actor=actor)
    return await view_of(session, deal, order)


_OUR_PRICE: Final = "the buyer goes on with our price"


async def take_our_price(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor) -> bool:
    """The buyer gives up the price they asked for: the manager's price request and a price wish for another
    product are closed, and the order waits for nobody because of them."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if await locked(session, deal):
        return False
    settled = await change_requests.price_settled(session, deal, actor, deps.now(), why=_OUR_PRICE)
    dropped = await change_requests.drop_price_wishes(session, deps, deal, actor, why=_OUR_PRICE)
    if settled or dropped:
        await deal_svc.restart_if_waiting(session, await deps.settings.get(session), deal, actor, deps.now())
    return settled or dropped


async def _tell_reopened(session: AsyncSession, deal: Deal, what: str, actor: Actor) -> None:
    """28 Dec (decision 14): the salesperson was about to approve (or had sent) the final quotation."""
    owner = await staff.approver_for(session, deal)
    text = f"{deal.number}: the buyer changed the order after their yes. {what}"
    await record(
        session,
        actor,
        "deal.order_opened_again",
        "deal",
        deal.id,
        after={"stage": deal.stage},
        timeline=Timeline("order_change", text, deal.id, deal.primary_contact_id, direction="internal"),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=text,
                key=f"order-opened:{deal.id}:{uuid.uuid4()}",
            ),
        ),
    )


def _in_lines(order: Order) -> str:
    """What is discussed now, without prices; several lines with their numbers, so the AI can say which one
    the buyer means."""
    items = "; ".join(
        (f"{ln.line_no}. " if len(order.lines) > 1 and ln.line_no is not None else "")
        + f"{ln.amount} of {ln.description}".strip()
        for ln in order.lines
    )
    if order.needed_by is not None and order.from_buyer:
        return f"{items}; delivery by {day_words(order.needed_by)}"
    return items + (f"; delivery: {order.delivery_time}" if order.delivery_time else "")


async def revision_waiting(session: AsyncSession, deal: Deal) -> str | None:
    """For the AI (DealContext.revision_waiting): what the revised quotation that waits for approval says,
    never its price (§12.2 rule 5). None for a first quotation and for a final one."""
    if DealStage(deal.stage) not in FALLBACK_STAGES:
        return None
    version = await quotes.latest_version(session, deal.id)
    if version is None or version.status not in WAITING or version.kind == "final":
        return None
    lines = [ln for ln, _ in await quotes.tiers_of(session, version.id) if ln.line_type == "product"]
    items = "; ".join(
        (f"{ln.line_no}. " if len(lines) > 1 else "")
        + f"{units_label(ln.quantity, ln.pieces_per_unit, ln.unit)} of {ln.description}"
        for ln in lines
    )
    return items + (f"; delivery: {version.delivery_time_text}" if version.delivery_time_text else "")
