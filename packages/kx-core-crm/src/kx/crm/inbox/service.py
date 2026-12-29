"""§20.2 "My inbox": quotes to approve, the buyers' requests that wait for our team (28 Dec: a price below the
minimum too), pricing-needed and LOST-proposal tasks, a buyer not reached (§8.2) and an unclear stop to review
(§8.1 step 6), buyer messages on deals the AI is paused on, each with its SLA timer. A salesperson sees what
is assigned to them (and what they cover for an away colleague), and the price requests and questions of their
own deals; the manager and MD see everything."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role
from kx.crm._shared.quote_edits import MANAGER_WHY
from kx.crm.approvals import api as approvals
from kx.crm.change_requests import api as change_requests
from kx.crm.models import (
    Approval,
    ChangeRequest,
    ChannelTakeover,
    Deal,
    Quote,
    QuoteVersion,
    Task,
    TimelineEvent,
    User,
)

ItemKind = Literal[
    "approval",
    "special_price",
    "change_request",
    "price_request",  # 28 Dec (fix.md 4, 5): a price below the minimum, for the manager or the MD
    "ai_review",
    "tell_buyer_decline",  # until 28 Dec: the AI tells the buyer now
    "pricing_needed",
    "lost_proposal",
    "phone_unreached",  # §8.2 step 4 / #46: the buyer could not be reached; the salesperson decides
    "optout_review",  # §8.1 step 6: an unclear stop outside a live conversation; the salesperson reviews it
    "final_quote_needed",  # #138 (WP-E13): the buyer wrote after a sent quote and the AI did not answer
    "closing_reminder",  # #128 (WP-E17): READY_TO_CLOSE for 2 working days with no payment
    "winback",  # #232 (16 Dec): the win-back message of a LOST deal to check and send (or skip)
    "callback",  # #378 (26 Dec): the buyer asked to be contacted, or called, at this time
    "buyer_message",
    "unverified_email",  # M8: an email that failed SPF/DKIM/DMARC, for staff to check
]
UNVERIFIED_DAYS: Final = 7
_WINBACK_TITLES: Final = {
    "ready": "Win-back message for a LOST deal: check it, then send or skip it",
    "write": "Win-back message for a LOST deal: the AI could not write it; write one or skip it",
    "drafting": "Win-back message for a LOST deal: the AI is writing it",
}
_TASKS: Final[dict[str, ItemKind]] = {
    "ai_review": "ai_review",  # D65: the AI hit a limit; it holds the buyer
    "tell_buyer_decline": "tell_buyer_decline",  # #101: the manager declined a special price
    "pricing_needed": "pricing_needed",
    "lost_proposal": "lost_proposal",
    "phone_unreached": "phone_unreached",  # CRM-04 (WP-E8): it used to reach only the one-off notice
    "optout_review": "optout_review",
    "final_quote_needed": "final_quote_needed",  # #138: closes when a final version exists
    "closing_reminder": "closing_reminder",  # #128: closes on a payment or when the deal moves on
    "winback": "winback",  # #232: closes when the salesperson sends or skips it (POST /deals/{id}/winback)
    "callback": "callback",  # #378: closed by hand once the buyer was contacted
}
# The task kinds the inbox shows; the salesperson's "waiting for me" counts the same ones (CRM-04, WP-E5)
TASK_KINDS: Final = frozenset(_TASKS)


@dataclass(frozen=True, slots=True)
class InboxItem:
    kind: ItemKind
    ref_id: str
    deal_id: uuid.UUID
    deal_number: str
    title: str
    due_at: datetime | None
    created_at: datetime
    overdue: bool
    title_en: str | None = None  # #323: the English of a buyer's message not written in English


def _task_title(task: Task) -> str:
    """The inbox line says what the salesperson must do: the reason the buyer was not reached (§8.2) or the
    buyer's own unclear words (§8.1 step 6); other kinds keep their name."""
    payload = task.payload or {}
    if task.kind == "phone_unreached":
        return f"Buyer not reached: {str(payload.get('why') or 'check the number')[:160]}"
    if task.kind == "optout_review":
        return f"Unclear stop to review: “{str(payload.get('buyer_text') or '')[:120]}”"
    if task.kind == "closing_reminder":
        return "Waiting for payment at READY_TO_CLOSE: follow up with the buyer"
    if task.kind == "callback":
        wish = "asked for a call" if payload.get("call") else "asked to hear from us"
        itself = " (our message goes out by itself)" if payload.get("by_itself") else ""
        return (
            f"The buyer {wish}, {payload.get('when')}{itself}: "
            f"“{str(payload.get('buyer_reason') or '')[:120]}”"
        )
    if task.kind == "winback":
        return _WINBACK_TITLES.get(str(payload.get("status")), _WINBACK_TITLES["drafting"])
    return task.kind.replace("_", " ")


_STEPS: Final = {
    "initial": "Quotation {quote} to approve",
    "special_price": "Quotation {quote} for the manager: {why}",
    "final": "Final quotation {quote} to approve",
}


def _approval_title(a: Approval, quote: str) -> str:
    """28 Dec (fix.md 38, 44): what is asked, and why the manager is asked."""
    why = MANAGER_WHY[a.reason if a.reason in MANAGER_WHY else "below_minimum"]
    return _STEPS.get(a.kind, _STEPS["initial"]).format(quote=quote, why=why)


async def _people(session: AsyncSession, p: Principal) -> list[uuid.UUID] | None:
    """None = everyone (manager, MD); else the user and the away colleagues they back up (§9.3)."""
    if p.has(Role.MANAGER) or p.user_id is None:
        return None
    covered = (
        await session.execute(select(User.id).where(User.backup_user_id == p.user_id, User.is_away))
    ).scalars()
    return [p.user_id, *covered]


async def inbox_for(session: AsyncSession, p: Principal, now: datetime, limit: int = 200) -> list[InboxItem]:
    who = await _people(session, p)
    items: list[InboxItem] = []

    stmt = (
        select(Approval, Deal.id, Deal.number, Quote.number, QuoteVersion.version_no)
        .join(QuoteVersion, QuoteVersion.id == Approval.quote_version_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .join(Deal, Deal.id == Quote.deal_id)
        # 27 Dec: nobody works on a deleted deal; its open work comes back when it is restored
        .where(Approval.status.in_(approvals.OPEN), Deal.deleted_at.is_(None))
    )
    if who is not None:
        stmt = stmt.where(Approval.assigned_user_id.in_(who))
    for a, deal_id, number, qnum, vno in (await session.execute(stmt.limit(limit))).tuples():
        kind: ItemKind = "special_price" if a.kind == "special_price" else "approval"
        items.append(
            InboxItem(
                kind,
                str(a.id),
                deal_id,
                number,
                _approval_title(a, f"{qnum} v{vno}"),
                a.deadline_at,
                a.submitted_at,
                a.deadline_at <= now,
            )
        )

    # one that waits for the buyer's yes is on the Requests page only; one in a quotation is the approval
    # above
    cr_stmt = (
        select(ChangeRequest, Deal.number)
        .join(Deal, Deal.id == ChangeRequest.deal_id)
        .where(
            ChangeRequest.status.in_(change_requests.OPEN),
            ChangeRequest.waits_for == "team",
            Deal.deleted_at.is_(None),
        )
    )
    if who is not None:  # the manager answers a price, but the salesperson follows it on their deal
        followed = and_(ChangeRequest.type == "price", Deal.owner_user_id.in_(who))
        cr_stmt = cr_stmt.where(or_(ChangeRequest.assigned_to.in_(who), followed))
    for cr, number in (await session.execute(cr_stmt.limit(limit))).tuples():
        items.append(
            InboxItem(
                "price_request" if cr.type == "price" else "change_request",
                str(cr.id),
                cr.deal_id,
                number,
                change_requests.title(cr),
                cr.sla_due_at,
                cr.created_at,
                cr.sla_due_at <= now,
            )
        )

    t_stmt = (
        select(Task, Deal.number)
        .join(Deal, Deal.id == Task.deal_id)
        .where(Task.status == "open", Task.kind.in_(tuple(_TASKS)), Deal.deleted_at.is_(None))
    )
    if who is not None:
        t_stmt = t_stmt.where(Task.assigned_user_id.in_(who))
    for task, number in (await session.execute(t_stmt.limit(limit))).tuples():
        assert task.deal_id is not None
        items.append(
            InboxItem(
                _TASKS[task.kind],
                str(task.id),
                task.deal_id,
                number,
                _task_title(task),
                task.due_at,
                task.created_at,
                task.due_at is not None and task.due_at <= now,
            )
        )

    # The buyer's messages nobody but a person answers (D-9, live test 18 Nov; D65 / #113): those on a channel
    # a person took over (from the moment it was taken), and every message of an opted-out buyer.
    taken = exists().where(
        ChannelTakeover.deal_id == Deal.id,
        ChannelTakeover.channel == TimelineEvent.channel,
        ChannelTakeover.taken_at <= TimelineEvent.at,
    )
    off = and_(
        Deal.ai_enabled.is_(False),
        or_(Deal.ai_paused_at.is_(None), TimelineEvent.at >= Deal.ai_paused_at),
    )
    m_stmt = (
        select(TimelineEvent, Deal.number)
        .join(Deal, Deal.id == TimelineEvent.deal_id)
        .where(TimelineEvent.kind == "message_in", or_(off, taken), Deal.deleted_at.is_(None))
        .order_by(TimelineEvent.at.desc())
    )
    if who is not None:
        m_stmt = m_stmt.where(and_(Deal.owner_user_id.in_(who), Deal.taken_over_by.is_(None)))
    for ev, number in (await session.execute(m_stmt.limit(limit))).tuples():
        assert ev.deal_id is not None
        english = ev.summary_en[:200] if ev.summary_en else None
        items.append(
            InboxItem(
                "buyer_message", str(ev.id), ev.deal_id, number, ev.summary[:200], None, ev.at, False, english
            )
        )

    # M8: emails whose sender could not be verified (last 7 days), whatever the AI status of the deal
    u_stmt = (
        select(TimelineEvent, Deal.number)
        .join(Deal, Deal.id == TimelineEvent.deal_id)
        .where(
            TimelineEvent.kind == "message_in_unverified",
            TimelineEvent.at >= now - timedelta(days=UNVERIFIED_DAYS),
            Deal.deleted_at.is_(None),
        )
        .order_by(TimelineEvent.at.desc())
    )
    if who is not None:
        u_stmt = u_stmt.where(Deal.owner_user_id.in_(who))
    for ev, number in (await session.execute(u_stmt.limit(limit))).tuples():
        assert ev.deal_id is not None
        items.append(
            InboxItem(
                "unverified_email", str(ev.id), ev.deal_id, number, ev.summary[:200], None, ev.at, False
            )
        )

    items.sort(key=lambda i: (i.due_at is None, i.due_at or i.created_at))
    return items[:limit]
