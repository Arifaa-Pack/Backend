"""§8.2 "Confirming the buyer's phone number silently and naturally" (D19).

No codes, no "verify your identity", no test call: the Requirement Summary is the useful thing that proves the
number, and WhatsApp's own signals are read silently.

| Signal                                   | Status       |
| WhatsApp shows Delivered                 | reachable    |
| WhatsApp shows Read (read receipts on)   | likely       |
| The buyer replies from that number        | verified     |
| Delivery fails (not on WhatsApp/invalid)  | not_reached  |

"Read receipts can be switched off, so no Read tick is not a failure": the status only moves forward, and a
failure never downgrades a number that already proved itself. Quotes go only to Reachable or better.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.models import Contact, Deal, Task, TimelineEvent

PhoneStatus = Literal["unknown", "not_reached", "reachable", "likely", "verified"]
Signal = Literal["delivered", "read", "reply", "failed"]
# CRM-04 (WP-E8): how much a "buyer not reached" reason needs the salesperson. "held": the buyer got nothing
# (no address, the summary or the quote did not arrive, a quote held for an unclear number); "warning": it
# went out, to a number not confirmed yet. "not_sent" (#382): one message did not arrive, whatever the cause;
# only the salesperson closes it, a number that works says nothing about it. One open task per deal keeps the
# strongest reason.
Severity = Literal["warning", "held", "not_sent"]
_SEVERITY: Final[dict[str, int]] = {"warning": 1, "held": 2, "not_sent": 3}
REACHABLE: Final[frozenset[str]] = frozenset({"reachable", "likely", "verified"})
_RANK: Final[dict[str, int]] = {"unknown": 0, "not_reached": 1, "reachable": 2, "likely": 3, "verified": 4}
_TARGET: Final[dict[Signal, PhoneStatus]] = {
    "delivered": "reachable",
    "read": "likely",
    "reply": "verified",
    "failed": "not_reached",
}


def next_status(current: str, signal: Signal) -> PhoneStatus | None:
    """The new status for this signal, or None when it changes nothing (forward only)."""
    target = _TARGET[signal]
    if signal == "failed":
        return "not_reached" if current == "unknown" else None
    return target if _RANK[target] > _RANK.get(current, 0) else None


def reachable(contact: Contact) -> bool:
    return contact.phone_status in REACHABLE


async def apply_signal(
    session: AsyncSession, contact: Contact, signal: Signal, at: datetime, *, profile_name: str | None = None
) -> bool:
    """Move the contact's phone status forward; store the WhatsApp profile name (shown on the deal card)."""
    changed = False
    if profile_name and profile_name != contact.whatsapp_profile_name:
        contact.whatsapp_profile_name, changed = profile_name[:200], True
    new = next_status(contact.phone_status, signal)
    if new is not None:
        before = contact.phone_status
        contact.phone_status, contact.phone_status_at = new, at
        if new == "verified" and contact.phone_verified_at is None:
            contact.phone_verified_at = at
        await session.flush()
        await record(
            session,
            Actor.system("phone_status"),
            "contact.phone_status",
            "contact",
            contact.id,
            before={"phone_status": before},
            after={"phone_status": new, "signal": signal},
        )
        if new in REACHABLE and (before not in REACHABLE or new == "verified"):
            await _close_unreached(session, contact, new, at)
        return True
    if changed:
        await session.flush()
    return changed


async def _close_unreached(session: AsyncSession, contact: Contact, status: str, at: datetime) -> None:
    """§8.2 step 6 / #46 "until it is clear": the "buyer not reached" tasks of this buyer's deals leave the
    salesperson's inbox (CRM-04, WP-E8). A number that starts to work clears "the quote was not sent"; "sent
    to a number not confirmed yet" stays until the buyer answers from it (`verified`), because a number that
    only takes deliveries may still be someone else's. A message that did not arrive (#382) stays too: the
    buyer still does not have it."""
    rows = (
        await session.execute(
            select(Task)
            .join(Deal, Deal.id == Task.deal_id)
            .where(
                Deal.primary_contact_id == contact.id,
                Task.kind == "phone_unreached",
                Task.status == "open",
            )
            .with_for_update(of=Task)
        )
    ).scalars()
    keep = {"not_sent"} if status == "verified" else {"not_sent", "warning"}
    tasks = [t for t in rows if (t.payload or {}).get("severity") not in keep]
    for task in tasks:
        task.status, task.done_at = "done", at
        task.payload = {**(task.payload or {}), "outcome": f"number {status}"}
    if not tasks:
        return
    await session.flush()
    for task in tasks:
        await record(
            session,
            Actor.system("phone_status"),
            "task.done",
            "task",
            task.id,
            before={"status": "open"},
            after={"status": "done", "kind": task.kind, "deal_id": task.deal_id, "phone_status": status},
            timeline=Timeline(
                "phone",
                f"The buyer's number is now {status}: no longer 'not reached'",
                task.deal_id,
                contact.id,
            ),
        )


async def delivery_unknown(session: AsyncSession, deal: Deal, kind: str, channel: str) -> None:
    """D6: the sender stopped while a message was being sent, so nobody knows whether the buyer got it. The
    salesperson checks the conversation before resending (an automatic resend could send a quote twice). The
    phone status is left alone: this says nothing about the number."""
    owner = await staff.approver_for(session, deal)
    what = f"a {kind.replace('_', ' ')} on {channel or 'its channel'}"
    await record(
        session,
        Actor.system("delivery"),
        "deal.delivery_unknown",
        "deal",
        deal.id,
        timeline=Timeline("delivery", f"Delivery unknown: {what}", deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=f"Deal {deal.number}: {what} may not have been delivered. Please check the conversation "
                "and resend if needed.",
                key=f"delivery-unknown:{deal.id}:{kind}",
            ),
        ),
    )


async def _told(session: AsyncSession, deal: Deal, message_ref: uuid.UUID) -> bool:
    """This message was reported already (refused at the gate and again by a retry, refused and returned)."""
    return (
        await session.scalar(
            select(TimelineEvent.id)
            .where(
                TimelineEvent.deal_id == deal.id,
                TimelineEvent.kind == "delivery",
                TimelineEvent.ref_type == "outbound_message",
                TimelineEvent.ref_id == str(message_ref),
            )
            .limit(1)
        )
    ) is not None


async def tell_salesperson(
    session: AsyncSession,
    deal: Deal,
    why: str,
    *,
    severity: Severity = "held",
    message_ref: uuid.UUID | None = None,
) -> None:
    """§8.2 step 4 "Otherwise the salesperson is told": a task on the deal and a notice (alert hours).

    CRM-04 (WP-E8): one open "buyer not reached" task per deal, so the inbox shows one line, not one per
    attempt. A new reason replaces the task's reason only when it is at least as strong: "the quote was NOT
    sent" must not be overwritten by a later "sent to a number not confirmed yet". Every call is still on the
    timeline and notified, because each is a real event; one message (`message_ref`, #382) only once."""
    owner = await staff.approver_for(session, deal)
    # the deal row lock serialises two reports for the same deal (two workers could otherwise add two tasks)
    await session.execute(select(Deal.id).where(Deal.id == deal.id).with_for_update())
    if message_ref is not None and await _told(session, deal, message_ref):
        return
    task = (
        await session.execute(
            select(Task).where(Task.deal_id == deal.id, Task.kind == "phone_unreached", Task.status == "open")
        )
    ).scalar()
    if task is None:
        task = Task(
            deal_id=deal.id,
            kind="phone_unreached",
            assigned_user_id=owner.id,
            payload={"why": why, "severity": severity},
        )
        session.add(task)
    elif _SEVERITY[severity] >= _SEVERITY.get(str((task.payload or {}).get("severity")), _SEVERITY["held"]):
        task.payload = {**(task.payload or {}), "why": why, "severity": severity}
    await session.flush()
    await record(
        session,
        Actor.system("phone_status"),
        "deal.phone_unreached",
        "deal",
        deal.id,
        after={"task_id": task.id, "reason": why, "severity": severity, "task_reason": task.payload["why"]},
        timeline=Timeline(
            "phone" if message_ref is None else "delivery",
            f"Buyer not reached: {why}",
            deal.id,
            deal.primary_contact_id,
            ref_type=None if message_ref is None else "outbound_message",
            ref_id=None if message_ref is None else str(message_ref),
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=f"Deal {deal.number}: buyer not reached ({why}). Please check the contact details or "
                "call.",
                key=f"unreached:{deal.id}:{why[:40]}" if message_ref is None else f"not-sent:{message_ref}",
            ),
        ),
    )
