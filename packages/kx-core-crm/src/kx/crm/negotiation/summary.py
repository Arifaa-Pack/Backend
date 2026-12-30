"""28 Dec (Hamthan, fix.md 13, 28): the full summary of the order, and the buyer's clear yes to it.

"Only a clear yes to the latest summary sends the quotation to the salesperson. A yes to an older one does not
count." The same summary before the first quotation (no price yet) and before the final one.
`deals.order_check` keeps what was shown last (`Order.key`: every line, price, date and place), how often we
asked, and the yes; the yes counts while the order is still exactly that. Before, the AI wrote the terms in
its own words and any "yes" after it counted.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import Changed, DealStage, OrderLineView, OrderView
from kx.core.errors import RuleViolation
from kx.core.money import display
from kx.crm._shared import alert_text
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, QuoteVersion
from kx.crm.negotiation.locks import ensure_discussed, ensure_not_locked, locked
from kx.crm.negotiation.our_changes import SHOWN, as_read, by_our_team
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import WAITING, Order, day_words, in_words

# a person is making another quotation. Not a rejected one (29 Dec): nobody works on it, the buyer never saw
# it, and the quotation they have can still be agreed to; what they asked for in it waits on the request card
_WITH_A_PERSON: Final = (*WAITING, "correction_requested")
_ON_THE_ENQUIRY: Final = ("delivery_place", "collection")  # not printed on the quotation
Kind = Literal["first", "final"]


def kind_of(deal: Deal) -> Kind:
    return "first" if DealStage(deal.stage) in (DealStage.NEW, DealStage.QUALIFIED) else "final"


async def view_of(session: AsyncSession, deal: Deal, order: Order) -> OrderView:
    """The order for the AI and for the summary the system writes. Nothing staff-only is in it."""
    rows = await change_requests.open_changes(session, deal.id)
    asked = await change_requests.price_card(session, deal, lock=False)
    waiting = [] if asked is None else [f"the price they asked for: {change_requests.ask_words(asked.ask)}"]
    waiting += [_waits(r) for r in rows if r.get("waits", "team") == "team" and not r.get("version_id")]
    kind = kind_of(deal)
    ready = _all_said(order) if kind == "first" else await _all_priced(session, deal, order) and not waiting
    check = _check(deal, kind, order)
    return OrderView(
        kind=kind,
        lines=tuple(
            OrderLineView(
                description=ln.description,
                quantity=ln.quantity,
                unit=ln.unit,
                pieces_per_unit=ln.pieces_per_unit,
                unit_price=ln.unit_price,
                line_total=ln.total,
                line_no=ln.line_no,
            )
            for ln in order.lines
        ),
        currency=order.currency,
        subtotal=order.subtotal,
        freight=None if order.freight is None else order.freight.line_total,
        needed_by=order.needed_by,
        delivery_time=order.delivery_time,
        from_buyer=order.from_buyer,
        city=order.city,
        country=order.country,
        collect=order.collect,
        incoterm=order.incoterm,
        changes=changes_of(order, rows),
        waiting=tuple(waiting),
        state="open" if check is None else ("confirmed" if check.get("confirmed_at") else "shown"),
        asks=0 if check is None else int(check.get("asks") or 0),
        complete=ready,
        by_our_team=await by_our_team(session, deal, order),
    )


def _waits(row: dict[str, Any]) -> str:
    asked = str(row.get("requested") or "")
    if row.get("field") == "quantity" and row.get("why"):
        return f"our price for {asked}"
    name = change_requests.field_name(row.get("field"))
    return asked if name == "other" else f"{name}: {asked}"


def changes_of(order: Order, rows: Sequence[dict[str, Any]]) -> tuple[Changed, ...]:
    """What is not as on the quotation the buyer has, the place and collecting from the request card."""
    held = [
        Changed(field=r["field"], now=str(r["requested"]), was=r.get("current"))
        for r in rows
        if r.get("field") in _ON_THE_ENQUIRY
    ]
    return (*order.differences, *held)


def _all_said(order: Order) -> bool:
    """Everything the first quotation is made from is known, so the buyer can check it. Not once our
    salesperson approved it (30 Dec, live check): the buyer's yes came in the seconds before it was sent, and
    the summary stood there again, with a price."""
    if order.version is not None:
        return False
    place = bool(order.city or order.country) or order.collect is not None
    lines = bool(order.lines) and all(ln.description and ln.quantity for ln in order.lines)
    return lines and place and order.needed_by is not None


async def _all_priced(session: AsyncSession, deal: Deal, order: Order) -> bool:
    """Every line has our price and no person is working on another quotation: a yes makes the final one."""
    if order.version is None or order.expired or order.why is not None or order.subtotal is None:
        return False
    latest = await quotes.latest_version(session, deal.id)
    return latest is None or latest.id == order.version.id or latest.status not in _WITH_A_PERSON


def _check(deal: Deal, kind: Kind, order: Order) -> dict[str, Any] | None:
    held = deal.order_check
    same = held is not None and held.get("kind") == kind and held.get("key") == order.key
    return held if same else None


def in_short(order: Order) -> str:
    """The order in one line, for the deal's history."""
    parts = []
    for ln in order.lines:
        price = ""
        if ln.unit_price is not None:
            price = (
                f" at {alert_text.price_words(ln.unit_price, order.currency, ln.pieces_per_unit, ln.unit)}"
            )
        parts.append(f"{ln.amount} of {ln.description}{price}".strip())
    if order.subtotal is not None:
        parts.append(f"total before VAT {order.currency} {display(order.subtotal, order.currency):,}")
    if order.needed_by is not None and (order.from_buyer or not order.delivery_time):
        parts.append(f"delivery by {day_words(order.needed_by)}")
    elif order.delivery_time:
        parts.append(f"delivery: {order.delivery_time}")
    return "; ".join(parts)


async def show(session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor) -> OrderView:
    """The AI shows the summary of the order now and asks for a clear yes: what exactly it shows, kept so that
    only a yes to this one counts."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if kind_of(deal) == "final":
        ensure_discussed(deal)
        await ensure_not_locked(session, deal)
    order = await quotes.order_now(session, deps, deal)
    view = await view_of(session, deal, order)
    if not view.complete:
        waits = "; ".join(view.waiting) or "something the quotation needs is not known"
        raise RuleViolation(f"the order cannot be confirmed yet: {waits}", reason="order_not_ready")
    asks = view.asks + 1
    deal.order_check = {
        "kind": view.kind,
        "version_id": None if order.version is None else str(order.version.id),
        "key": order.key,
        "read": as_read(order),
        "asks": asks,
        "shown_at": deps.now().isoformat(),
        "confirmed_at": None,
    }
    await session.flush()
    again = f" (asked {asks} times now)" if asks > 1 else ""
    await record(
        session,
        actor,
        SHOWN,
        "deal",
        deal.id,
        after={"order_check": deal.order_check},
        timeline=Timeline(
            "agreement",
            f"The AI showed the order and asked for a clear yes{again}: {in_short(order)}",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return view.model_copy(update={"state": "shown", "asks": asks})


async def agreement_state(
    session: AsyncSession, deal: Deal, view: OrderView
) -> Literal["to_confirm", "locked"] | None:
    """19 Dec, for the AI (DealContext.agreement): `locked` once the final quote waits for Approval 2 or was
    approved (READY_TO_CLOSE); `to_confirm` while the summary of exactly this order waits for a clear yes."""
    if await locked(session, deal):
        return "locked"
    return "to_confirm" if view.kind == "final" and view.state == "shown" else None


async def confirm(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, actor: Actor
) -> QuoteVersion | None:
    """The buyer's clear yes. To the summary before the final quotation: that quotation is made from exactly
    this order (returned). To the one before the first quotation: the salesperson reads that the buyer
    confirmed it (None). Refused when the order is no longer the one we showed."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    kind = kind_of(deal)
    if kind == "final":
        ensure_discussed(deal)
        await ensure_not_locked(session, deal)
    order = await quotes.order_now(session, deps, deal)
    if kind == "final" and order.expired:
        raise RuleViolation("the quote has expired; request a fresh quote", reason="quote_expired")
    check = _check(deal, kind, order)
    if check is None:
        raise RuleViolation(
            "the buyer has not confirmed the order as it is now: show the summary first",
            reason="terms_not_read_back",
        )
    now = deps.now()
    if kind == "first":
        await _first_confirmed(session, deal, order, check, actor=actor, now=now)
        return None
    view = await view_of(session, deal, order)
    if not view.complete:
        waits = "; ".join(view.waiting) or "a price"
        raise RuleViolation(f"our team decides something first: {waits}", reason="order_not_ready")
    return await agree(session, deps, deal, order, actor=actor, confirmed_at=now)


async def _first_confirmed(
    session: AsyncSession, deal: Deal, order: Order, check: dict[str, Any], *, actor: Actor, now: datetime
) -> None:
    if check.get("confirmed_at"):
        return
    deal.order_check = {**check, "confirmed_at": now.isoformat()}
    waiting = await quotes.latest_version(session, deal.id)
    if waiting is not None and waiting.status in WAITING:
        waiting.buyer_confirmed_at = now
    await session.flush()
    await record(
        session,
        actor,
        "deal.order_confirmed",
        "deal",
        deal.id,
        after={"order_check": deal.order_check},
        timeline=Timeline(
            "agreement",
            f"The buyer confirmed the order before the quotation: {in_short(order)}",
            deal.id,
            deal.primary_contact_id,
        ),
    )


async def agree(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    *,
    actor: Actor,
    confirmed_at: datetime | None,
) -> QuoteVersion:
    """§14: the buyer accepted: the 'final' version of the order as discussed goes to Approval 2 (§12.2 rule
    7: an agreement in the chat is not the final quote). #104 (1 Dec): the deal moves to READY_TO_CLOSE only
    when that quotation is sent. `confirmed_at`: their yes in the chat; None when a colleague makes it
    (#138)."""
    now = deps.now()
    changes = changes_of(order, await change_requests.open_changes(session, deal.id))
    version = await quotes.create_final_version(
        session,
        deps,
        deal,
        order,
        actor=actor,
        change=in_words(changes, several=len(order.lines) > 1) or None,
        confirmed_at=confirmed_at,
    )
    await change_requests.in_version(session, deal, version, actor, now)
    await change_requests.price_settled(session, deal, actor, now, why="the buyer agreed to our price")
    kinds = ("ai_review", "final_quote_needed")  # #138: the final version exists now
    await deal_svc.close_open_requests(session, deal, actor, now, kinds, outcome="final_version")
    if deal.order_check is not None and confirmed_at is not None:
        deal.order_check = {**deal.order_check, "confirmed_at": confirmed_at.isoformat()}
    await session.flush()
    return version
