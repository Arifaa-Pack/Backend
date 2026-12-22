"""Per-deal actions: after the deal (§15 payment, WON, order status), §7A.1 reopen, §14 hand-over (reply
from the CRM inbox, click-to-call, personal contact).

Thin: kx.crm.deals.service does the work.
"""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_role
from kx.core.errors import Forbidden, NotFound
from kx.crm._shared import access
from kx.crm._shared.api_context import MANAGERS, ApiContext, HumanManager, HumanStaff, Staff
from kx.crm._shared.journal import Actor
from kx.crm._shared.schemas import (
    CallIn,
    CallOut,
    DealDetail,
    EraseIn,
    OptOutIn,
    OrderOut,
    OrderStatusIn,
    PaymentIn,
    PaymentOut,
    ReopenIn,
    StaffMessageIn,
    StaffMessageOut,
    WinbackIn,
    WinbackOut,
    WonIn,
)
from kx.crm.contacts import api as consent
from kx.crm.deals import service as deal_svc
from kx.crm.deals import winback
from kx.crm.deals.views import deal_detail
from kx.crm.handover import api as handover
from kx.crm.models import Task
from kx.crm.orders import api as orders
from kx.crm.retention import api as retention

OrderStaff = Annotated[Principal, Depends(require_role(Role.SALES, *MANAGERS))]  # not Admin / IT (§3)


def _winback_out(task: Task) -> WinbackOut:
    payload = task.payload or {}
    lost_at = payload.get("lost_at")
    return WinbackOut(
        task_id=task.id,
        status=winback.status_of(task),
        channel=payload.get("channel"),
        draft=payload.get("draft"),
        sent=payload.get("sent"),
        lost_at=datetime.fromisoformat(lost_at) if lost_at else None,
        created_at=task.created_at,
    )


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per deal action
    r = APIRouter(prefix="/deals", tags=["deals"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.post("/{deal_id}/reopen", response_model=DealDetail)
    async def reopen(deal_id: uuid.UUID, body: ReopenIn, s: Session, p: HumanManager) -> DealDetail:
        """§7A.1 / D24: the manager (or MD) reopens a LOST deal to the stage it was lost from; the AI stays
        paused until a person resumes it."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        reopened = await deal_svc.reopen(s, deal, Actor.user(p), now=deps.now(), reason=body.reason)
        return await deal_detail(s, reopened)

    @r.post("/{deal_id}/personal-contact-shared", response_model=DealDetail)
    async def personal_contact_shared(deal_id: uuid.UUID, s: Session, p: Staff) -> DealDetail:
        """§14 practical notes: record that the salesperson shared a personal contact with the buyer."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        return await deal_detail(
            s, await deal_svc.personal_contact_shared(s, deal, Actor.user(p), deps.now())
        )

    @r.post("/{deal_id}/messages", response_model=StaffMessageOut, status_code=202)
    async def staff_message(
        deal_id: uuid.UUID, body: StaffMessageIn, s: Session, p: Staff
    ) -> StaffMessageOut:
        """§14 / D21: reply to the buyer on the same channel and company number, signed with the
        salesperson's name. Goes through the outbound gate (consent, opt-out, 24-hour rule); a price that is
        not in an approved quote is refused (422 `unapproved_price`). WhatsApp after 24 h of buyer silence
        answers 422 `window_closed`: send again with `reopen_template=true`. The AI stops replying."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        message_id = await handover.reply(
            s,
            deps,
            deal,
            p,
            text=body.text,
            client_key=body.client_key,
            channel=body.channel,
            reopen_template=body.reopen_template,
        )
        return StaffMessageOut(message_id=message_id)

    @r.get("/{deal_id}/winback", response_model=WinbackOut)
    async def winback_message(deal_id: uuid.UUID, s: Session, p: Staff) -> WinbackOut:
        """#232 (16 Dec): the newest win-back message of a LOST deal (the inbox item `winback` opens it):
        the AI's draft to check, or what was sent or skipped. 404 when the deal never had one."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_view(s, p, deal)
        task = await winback.open_task(s, deal)
        if task is None:
            raise NotFound("this deal has no win-back message")
        return _winback_out(task)

    @r.post("/{deal_id}/winback", response_model=WinbackOut)
    async def winback_decide(deal_id: uuid.UUID, body: WinbackIn, s: Session, p: Staff) -> WinbackOut:
        """#232: the salesperson sends the win-back message (the AI's draft, or `text` when edited) or skips
        it. It goes through the outbound gate like a follow-up (contact hours, the weekly cap, the marketing
        switch), on WhatsApp outside the 24-hour window as the approved win-back template. Refused: 422
        `unapproved_price` (any amount or percentage), `opt_out`, `empty`, `drafting` (the AI is still writing
        and no `text` was given), `template` (the window is closed and the template is not approved yet),
        `no_address`; 404 when no win-back message waits. Who may write to the buyer: the deal's salesperson,
        the manager, the MD."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        if body.action == "skip":
            task = await winback.skip(s, deps, deal, p)
        else:
            task = await winback.send(s, deps, deal, p, text=body.text)
        return _winback_out(task)

    @r.post("/{deal_id}/call", response_model=CallOut, status_code=202)
    async def call(deal_id: uuid.UUID, body: CallIn, s: Session, p: Staff) -> CallOut:
        """§14: click-to-call through the company number. The salesperson's phone rings first, then the
        buyer; logged on the deal. Refused (422 `opt_out`) when the buyer asked not to be called."""
        deal = await deal_svc.get_deal(s, deal_id)
        return CallOut(call_id=await handover.call_buyer(s, deps, deal, p, client_key=body.client_key))

    @r.post("/{deal_id}/opt-out", response_model=DealDetail)
    async def opt_out(deal_id: uuid.UUID, body: OptOutIn, s: Session, p: Staff) -> DealDetail:
        """§8.1 step 4: the salesperson records a stop (and the buyer's own reason, if given) after a
        conversation the buyer started. Same effect as a STOP: suppression list, queued follow-ups cancelled,
        Opted out badge, LOST proposed. Add only; a stop is never removed here."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        await consent.record_opt_out(
            s,
            deps,
            deal,
            scope=body.scope,
            words=body.words,
            reason=body.reason,
            decided_by=f"salesperson:{p.user_id}",
            source="salesperson",
            actor=Actor.user(p),
        )
        return await deal_detail(s, deal)

    @r.post("/{deal_id}/buyer/erase", response_model=DealDetail)
    async def erase_buyer(deal_id: uuid.UUID, body: EraseIn, s: Session, p: HumanManager) -> DealDetail:
        """#124 (2 Dec): "Delete this buyer's data" (manager or MD, MFA). Every channel is stopped first, then
        the person's details and messages are removed from the CRM, automation and the AI's records
        (CONTACT_ANONYMISED); only the hashed stop stays, so they are never contacted again. #132 (decided
        3 Dec): their files go too (sent quote and summary PDFs, payment proofs; payment references and notes
        cleared); deals, quotes and orders keep only their numbers and amounts, with no personal data."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        contact = await deal_svc.contact_of(s, deal)
        if contact.anonymised_at is not None:
            return await deal_detail(s, deal)
        if deal.opted_out_at is None:
            await consent.record_opt_out(
                s,
                deps,
                deal,
                scope="all",
                words=body.words,
                reason="data deletion requested",
                decided_by=f"manager:{p.user_id}",
                source="salesperson",
                actor=Actor.user(p),
            )
        await retention.anonymise_contact(s, contact, "buyer_request", deps.now())
        await retention.erase_files(s, deps, contact, deps.now())
        return await deal_detail(s, deal)

    @r.post("/{deal_id}/payments", response_model=PaymentOut, status_code=201)
    async def payment(deal_id: uuid.UUID, body: PaymentIn, s: Session, p: HumanStaff) -> PaymentOut:
        """§15.1 / D20: the salesperson (human, MFA) confirms a payment; every detail is optional. #321 / #193
        (16 Dec): in READY_TO_CLOSE or on a WON deal (a later balance); the stage does not move."""
        await access.check_edit(s, p, await deal_svc.get_deal(s, deal_id))
        payment = await orders.record_payment(s, deps, deal_id, Actor.user(p), **body.model_dump())
        return PaymentOut.model_validate(payment)

    @r.post("/{deal_id}/won", response_model=OrderOut, status_code=201)
    async def won(deal_id: uuid.UUID, body: WonIn, s: Session, p: HumanStaff) -> OrderOut:
        """§15.2: WON (mandatory) with an optional expected re-order date; the order record is created. #321 /
        #193 (16 Dec): straight from READY_TO_CLOSE; the advance, when given, is recorded first."""
        await access.check_edit(s, p, await deal_svc.get_deal(s, deal_id))
        if body.advance is not None:
            await orders.record_payment(s, deps, deal_id, Actor.user(p), **body.advance.model_dump())
        order = await orders.mark_won(
            s, deps, deal_id, Actor.user(p), expected_reorder_date=body.expected_reorder_date
        )
        return OrderOut.model_validate(order)

    @r.patch("/orders/{order_id}", response_model=OrderOut)
    async def order_status(order_id: uuid.UUID, body: OrderStatusIn, s: Session, p: OrderStaff) -> OrderOut:
        """§15.3 order tracking: in production -> ready -> shipped -> delivered (the buyer is told if
        configured). §3 / §5 step 14: the deal's salesperson (or the colleague covering them) updates it, as
        do the manager and the MD; cancelling an order is not in the SRS's salesperson list, so it stays with
        the manager / MD."""
        if body.status == "cancelled" and p.role is Role.SALES:
            raise Forbidden("only the manager or the MD cancels an order")
        await access.check_edit(s, p, await orders.deal_of_order(s, order_id))
        order = await orders.update_order_status(
            s,
            deps,
            order_id,
            body.status,
            Actor.user(p),
            on_date=body.on_date,
            tracking_ref=body.tracking_ref,
        )
        return OrderOut.model_validate(order)

    return r
