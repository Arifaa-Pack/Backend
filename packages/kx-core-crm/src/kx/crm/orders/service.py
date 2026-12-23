"""After the deal (the SRS §15; D13, D15, D20): advance -> PAYMENT, WON + order, order status.

1. Payment (human only): the salesperson agrees the method with the buyer and **confirms** the advance was
   received. The advance is always required; recording its amount, currency, method, reference, date and
   proof file is optional (§15.1, D20). The deal moves to PAYMENT.
2. WON: once the advance is confirmed the salesperson marks the deal WON (mandatory, §15.2). The expected
   re-order date is optional; when filled, the v2 re-order follow-ups use it. An order record is created.
3. Order statuses: in production -> ready -> shipped -> delivered, updated by hand.
The stage machine refuses WON without a payment row. The `source` columns ('manual' | 'erp') are the seam for
the v2 ERP plugin.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.db import get_or_404
from kx.core.errors import Conflict, RuleViolation
from kx.core.event_payloads import DealWon, OrderStatusChanged
from kx.core.identity import new_id
from kx.crm._shared import staff
from kx.crm._shared.buyer_channels import address_on
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Contact, Deal, Order, OrderStatusHistory, Payment, StockItem, StockMovement
from kx.crm.quotes.api import ISSUED, latest_version, recipient

ORDER_FLOW: Final[dict[str, frozenset[str]]] = {
    "in_production": frozenset({"ready", "cancelled"}),
    "ready": frozenset({"shipped", "cancelled"}),
    "shipped": frozenset({"delivered"}),
    "delivered": frozenset(),
    "cancelled": frozenset(),
}
_DATE_FIELD: Final = {
    "in_production": "production_started_on",
    "ready": "ready_on",
    "shipped": "shipped_on",
    "delivered": "delivered_on",
}


async def record_payment(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    actor: Actor,
    *,
    amount: Decimal | None = None,
    currency: str | None = None,
    method: str | None = None,
    reference: str | None = None,
    paid_on: date | None = None,
    note: str | None = None,
    proof_s3_key: str | None = None,
) -> Payment:
    """§15.1: the salesperson confirms a payment received outside the system. Every detail is optional (D20);
    an amount without a currency is refused (it could not be read back). #321 / #193 (16 Dec): there is no
    PAYMENT stage and the stage never moves here: the advance is recorded in READY_TO_CLOSE (or with "Mark
    WON"), and a WON deal takes later payments (a balance); before the final quote is out it is refused."""
    if actor.user_id is None:
        raise RuleViolation("a payment is confirmed by a CRM user")
    if amount is not None and not currency:
        raise RuleViolation("give the currency of the advance amount (or leave the amount empty)")
    now = deps.now()
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    stage = DealStage(deal.stage)
    if stage not in (DealStage.READY_TO_CLOSE, DealStage.WON):
        raise RuleViolation(
            "a payment is confirmed after the final quote is sent (READY_TO_CLOSE) or on a WON deal; "
            "the deal "
            f"is {stage}",
            reason="stage",
        )
    final = await latest_version(session, deal.id, ISSUED)
    if final is None:
        raise RuleViolation("no approved quote for this deal")
    payment = Payment(
        deal_id=deal.id,
        confirmed_by=actor.user_id,
        amount=amount,
        currency=currency.upper() if currency else None,
        method=method or None,
        reference=reference,
        paid_on=paid_on or now.date(),
        note=note,
        proof_s3_key=proof_s3_key,
    )
    session.add(payment)
    await session.flush()
    await record(
        session,
        actor,
        "payment.recorded",
        "deal",
        deal.id,
        after={"amount": amount, "currency": payment.currency, "method": method, "reference": reference},
        timeline=Timeline("payment", _payment_summary(payment), deal.id, deal.primary_contact_id),
    )
    return payment


def _payment_summary(p: Payment) -> str:
    """Timeline line: what was confirmed, with whatever details the salesperson chose to record."""
    details = " ".join(x for x in (p.currency, str(p.amount) if p.amount is not None else None) if x)
    by = f" by {p.method}" if p.method else ""
    return f"Advance confirmed: {details}{by}" if details else f"Advance confirmed{by}"


async def mark_won(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    actor: Actor,
    *,
    expected_reorder_date: date | None = None,
) -> Order:
    """§15.2: the salesperson marks WON once the buyer confirmed (#321, 16 Dec: straight from READY_TO_CLOSE,
    no PAYMENT stage; the advance, when there is one, is recorded with it, #193); the expected re-order date
    is optional (D20). The order is created."""
    now = deps.now()
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    if expected_reorder_date is not None and expected_reorder_date < now.date():
        raise RuleViolation("the expected re-order date is in the past")
    final = await latest_version(session, deal.id, ISSUED)
    if final is None:
        raise RuleViolation("no approved quote for this deal")
    await deal_svc.move_stage(session, deal, DealStage.WON, actor, now=now, reason="marked won")
    order = Order(
        id=new_id(),
        deal_id=deal.id,
        final_quote_version_id=final.id,
        delivery_estimate_id=final.delivery_estimate_id,
        production_started_on=now.date(),
        expected_reorder_date=expected_reorder_date,
    )
    await _announce_won(session, deal, actor)
    session.add(order)
    await session.flush()
    await _order_changed(
        session,
        order,
        contact_id=deal.primary_contact_id,
        status="in_production",
        day=now.date(),
        actor=actor,
        note="order created",
        buyer_update=(await deps.settings.get(session)).order_status_to_buyer,
    )
    return order


async def deal_of_order(session: AsyncSession, order_id: uuid.UUID) -> Deal:
    """The deal an order belongs to, so the API can apply the §3 edit rule (own deal, covering colleague,
    manager / MD) before an order update."""
    order = await get_or_404(session, Order, order_id, f"order {order_id} not found")
    return await deal_svc.get_deal(session, order.deal_id)


async def update_order_status(
    session: AsyncSession,
    deps: CrmDeps,
    order_id: uuid.UUID,
    status: str,
    actor: Actor,
    *,
    on_date: date | None = None,
    tracking_ref: str | None = None,
) -> Order:
    """§15.3: In production -> Ready -> Shipped (with tracking number or documents) -> Delivered, by hand.
    WP-E28: Shipped needs its tracking number or document reference, and no status is dated in the future."""
    order = await get_or_404(session, Order, order_id, f"order {order_id} not found", lock=True)
    if status not in ORDER_FLOW.get(order.status, frozenset()):
        raise RuleViolation(f"order cannot move from {order.status} to {status}")
    tracking_ref = (tracking_ref or "").strip() or None
    if status == "shipped" and not (tracking_ref or order.tracking_ref):
        raise RuleViolation(
            "Shipped needs the tracking number or the shipping document's reference", reason="tracking_ref"
        )
    today = deps.now().date()
    if on_date is not None and on_date > today:
        raise RuleViolation("an order status cannot be dated in the future", reason="on_date")
    day = on_date or today
    order.status = status
    if field := _DATE_FIELD.get(status):
        setattr(order, field, day)
    if tracking_ref:
        order.tracking_ref = tracking_ref
    deal = await deal_svc.get_deal(session, order.deal_id)
    await session.flush()
    await _order_changed(
        session,
        order,
        contact_id=deal.primary_contact_id,
        status=status,
        day=day,
        actor=actor,
        note=tracking_ref or "",
        buyer_update=(await deps.settings.get(session)).order_status_to_buyer,
    )
    return order


async def _order_changed(
    session: AsyncSession,
    order: Order,
    *,
    contact_id: uuid.UUID,
    status: str,
    day: date,
    actor: Actor,
    note: str,
    buyer_update: bool = False,
) -> None:
    """Order status history, timeline and ORDER_STATUS_CHANGED; with `buyer_update` (the client's choice,
    §15.3) the event carries the buyer's WhatsApp so automation can send the update (§17)."""
    contact = await session.get(Contact, contact_id) if buyer_update else None
    chat, address = _buyer_chat(contact)
    session.add(
        OrderStatusHistory(
            order_id=order.id, status=status, on_date=day, by_user=actor.user_id, source=order.source
        )
    )
    await record(
        session,
        actor,
        "order.status_changed",
        "order",
        order.id,
        after={"status": status},
        timeline=Timeline(
            "order",
            f"Order {order.number}: {status.replace('_', ' ')}",
            order.deal_id,
            contact_id,
            ref_type="order",
            ref_id=str(order.id),
        ),
        emit=Emit(
            ev.ORDER_STATUS_CHANGED,
            "order",
            order.id,
            OrderStatusChanged(
                order_ref=order.id,
                deal_ref=order.deal_id,
                contact_ref=contact_id,
                status=status,
                note=note,
                notify_buyer=address is not None,
                buyer_channel=chat,
                buyer_address=address,
                order_number=order.number,
                language=contact.language if contact else None,
                buyer_timezone=contact.timezone if contact else None,
            ),
        ),
    )


def _buyer_chat(contact: Contact | None) -> tuple[Literal["whatsapp", "telegram"], str | None]:
    """§17: the order update goes to the buyer's chat: WhatsApp for a buyer who prefers it, else the Telegram
    bot when the buyer wrote there, else WhatsApp (#116; 3 Dec, the quote's own order, `grants.recipient`); an
    email-only buyer gets none (it is a WhatsApp template's wording)."""
    if contact is None:
        return "whatsapp", None
    chats: tuple[Literal["whatsapp", "telegram"], ...] = (
        ("whatsapp", "telegram") if contact.preferred_channel == "whatsapp" else ("telegram", "whatsapp")
    )
    for chat in chats:
        if address := address_on(contact, chat):
            return chat, address
    return "whatsapp", None


async def move_stock(
    session: AsyncSession,
    stock_item_id: uuid.UUID,
    delta: Decimal,
    kind: str,
    actor: Actor,
    *,
    order_id: uuid.UUID | None = None,
    note: str | None = None,
) -> StockItem:
    """One stock movement. reserve/release move reserved_quantity; the rest move on-hand quantity."""
    item = await get_or_404(
        session, StockItem, stock_item_id, f"stock item {stock_item_id} not found", lock=True
    )
    match kind:
        case "reserve" | "release":
            change = delta if kind == "reserve" else -delta
            if item.reserved_quantity + change < 0 or item.reserved_quantity + change > item.quantity:
                raise Conflict("reservation exceeds stock on hand")
            item.reserved_quantity += change
        case "adjust" | "receive" | "consume":
            item.quantity += -abs(delta) if kind == "consume" else delta
        case _:
            raise RuleViolation(f"unknown stock movement {kind!r}")
    item.updated_by = actor.user_id
    session.add(
        StockMovement(
            stock_item_id=item.id, delta=delta, kind=kind, order_id=order_id, by_user=actor.user_id, note=note
        )
    )
    await session.flush()
    await record(
        session,
        actor,
        f"stock.{kind}",
        "stock_item",
        item.id,
        after={"delta": delta, "quantity": item.quantity, "reserved": item.reserved_quantity},
    )
    return item


async def set_stock(
    session: AsyncSession,
    *,
    product_id: uuid.UUID | None = None,
    material_code: str | None = None,
    quantity: Decimal,
    unit: str,
    actor: Actor,
) -> StockItem:
    """§15.5 manual stock table: finished goods per product code or raw material, set by the manager;
    salespersons see it when they set delivery times; the AI does not use it in v1."""
    if (product_id is None) == (material_code is None):
        raise RuleViolation("set stock for one product or one material")
    if quantity < 0:
        raise RuleViolation("stock cannot be negative")
    cond = StockItem.product_id == product_id if product_id else StockItem.material_code == material_code
    item = (await session.execute(select(StockItem).where(cond).with_for_update())).scalar_one_or_none()
    if item is None:
        item = StockItem(
            item_type="finished" if product_id else "raw",
            product_id=product_id,
            material_code=material_code,
            quantity=Decimal(0),
            unit=unit,
            updated_by=actor.user_id,
        )
        session.add(item)
        await session.flush()
    delta = quantity - item.quantity
    if delta:
        await move_stock(session, item.id, delta, "adjust", actor, note="stock table update")
    return item


async def _announce_won(session: AsyncSession, deal: Deal, actor: Actor) -> None:
    """§17 "Payment recorded / WON": the manager and the MD are notified; the buyer is thanked."""
    contact = await deal_svc.contact_of(session, deal)
    owner = await staff.owner_of(session, deal)
    notify = tuple(
        {
            u.id: staff.staff_contact(u)
            for u in (await staff.manager_user(session), await staff.md_user(session))
        }.values()
    )
    channel, address = recipient(contact)
    await record(
        session,
        actor,
        "deal.won_announced",
        "deal",
        deal.id,
        emit=Emit(
            ev.DEAL_WON,
            "deal",
            deal.id,
            DealWon(
                deal_ref=deal.id,
                deal_number=deal.number,
                contact_ref=contact.id,
                notify=notify,
                salesperson_name=owner.full_name if owner else None,
                buyer_channel=channel,
                buyer_address=address,
                language=contact.language,
                buyer_timezone=contact.timezone,
            ),
        ),
    )
