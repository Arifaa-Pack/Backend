"""The AI needs a person on the chat (D65 / D66, #113): a price-guard double block, every model down, the
buyer asking for a person. It is an `ai_review` task for the salesperson; the AI is NOT turned off, it keeps
the buyer engaged.

28 Dec (fix.md 4): a price below the minimum is no review any more. It is a price request the manager answers
(`change_requests.ask_price`).
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.errors import RuleViolation
from kx.core.event_payloads import NegotiationPaused
from kx.crm._shared import alert_text, staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, Task
from kx.crm.quotes import api as quotes
from kx.crm.rules import PauseReason

EventReason = Literal["exception", "manual"]


async def open_task(session: AsyncSession, deal: Deal, kind: str) -> Task | None:
    return (
        await session.execute(
            select(Task).where(Task.deal_id == deal.id, Task.kind == kind, Task.status == "open").limit(1)
        )
    ).scalar_one_or_none()


async def pause_ai(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    reason: PauseReason,
    event_reason: EventReason,
    actor: Actor,
) -> None:
    """An open review on the deal: the buyer gets a holding line and the chat goes on, on every channel. The
    salesperson is alerted at once and the manager only when nobody has answered for 120 minutes (27 Dec,
    Hamthan). The reply clock counts working hours only (a request at 21:40 is due at 08:40). One open review
    at a time (idempotent)."""
    if await open_task(session, deal, "ai_review") is not None:
        return
    now = deps.now()
    s = await deps.settings.get(session)
    owner, manager = await staff.approver_for(session, deal), await staff.manager_user(session)
    window = s.alert_window()
    respond_by = window.add_open_minutes(now, s.below_range_reply_minutes)
    task = Task(
        deal_id=deal.id,
        kind="ai_review",
        assigned_user_id=owner.id,
        due_at=respond_by,
        payload={"reason": event_reason, "pause_reason": reason},
    )
    session.add(task)
    await session.flush()
    by = alert_text.by_time(respond_by, s.alert_hours.tz)
    facts = await alert_text.deal_facts(
        session, deal, await quotes.latest_version(session, deal.id, quotes.ISSUED)
    )
    await record(
        session,
        actor,
        "deal.open_request",
        "deal",
        deal.id,
        after={"kind": "ai_review", "reason": event_reason},
        timeline=Timeline(
            "open_request",
            f"The AI needs help on this chat ({event_reason}) and keeps the buyer engaged; "
            f"team to reply by {by}",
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
                alert=(staff.staff_contact(owner),),
                respond_by=respond_by,
                request_ref=task.id,
                remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:1]),  # no call
                escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                escalate_to=staff.staff_contact(manager) if manager.id != owner.id else None,
                headline=f"The AI needs your help on {deal.number}",
                detail=alert_text.detail(
                    facts,
                    "The AI stopped at this point and told the buyer a colleague will help. "
                    "Read the chat and reply.",
                    f"Please answer by {by}.",
                ),
            ),
        ),
    )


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
