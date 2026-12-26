"""Closing an inbox task by hand (CRM-04, WP-E8): "Done" on the inbox row.

Some tasks close themselves when the work is done in the CRM (a hand-priced quote closes `pricing_needed`, the
manager's decision closes `below_range_review`, a resume closes `ai_review`). The kinds below have no such
event: only the person who dealt with it knows (they called the buyer, told them the special price was
declined, kept the deal open). Without this action they would stay in the inbox and in "waiting for me"
forever.

Who: the person the task is assigned to (or the colleague covering them while they are away, §9.3), the
manager and the MD. Admin / IT does not work on deals (L4), another salesperson gets 403.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role
from kx.core.errors import Forbidden, NotFound, RuleViolation
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.models import Deal, Task, User

# The task kinds a person closes by hand: nothing else in the CRM marks them done
MANUAL_DONE_KINDS: Final = frozenset(
    {
        "phone_unreached",
        "optout_review",
        "tell_buyer_decline",
        "lost_proposal",
        "final_quote_needed",
        "closing_reminder",
        "callback",
    }
)
_DONE_TEXT: Final = {
    "phone_unreached": "Buyer not reached: dealt with",
    "optout_review": "Unclear stop reviewed",
    "tell_buyer_decline": "The buyer was told the special price was declined",
    "lost_proposal": "LOST proposal dismissed: the deal stays open",
    # #138: the buyer's message was not an acceptance (a final version closes the task by itself)
    "final_quote_needed": "Checked the buyer's message: no final quote needed",
    "closing_reminder": "Followed up on the payment",  # #128
    "callback": "Contacted the buyer as they asked",  # #378
}


async def _may_close(session: AsyncSession, p: Principal, task: Task) -> None:
    """The assignee, the colleague covering an away assignee, the manager and the MD; nobody else."""
    if p.role is Role.ADMIN:
        raise Forbidden("Admin / IT accounts do not work on deals")
    if p.has(Role.MANAGER):
        return
    if p.user_id is not None and task.assigned_user_id is not None:
        if p.user_id == task.assigned_user_id:
            return
        assignee = await session.get(User, task.assigned_user_id)
        if assignee is not None and assignee.is_away and assignee.backup_user_id == p.user_id:
            return
    raise Forbidden("this task is assigned to another salesperson")


async def mark_done(session: AsyncSession, p: Principal, task_id: uuid.UUID, now: datetime) -> Task:
    """Close one task. Idempotent: a task already closed is returned unchanged (a double click, a retry)."""
    task = (await session.execute(select(Task).where(Task.id == task_id).with_for_update())).scalar()
    if task is None:
        raise NotFound(f"task {task_id} not found")
    await _may_close(session, p, task)
    if task.status != "open":
        return task
    if task.kind not in MANUAL_DONE_KINDS:
        raise RuleViolation(
            "this task closes by itself when the work is done in the CRM", reason="closes_itself"
        )
    actor = Actor.user(p)
    task.status, task.done_at, task.done_by = "done", now, actor.user_id
    task.payload = {**(task.payload or {}), "outcome": "done"}
    await session.flush()
    contact_id = (
        await session.scalar(select(Deal.primary_contact_id).where(Deal.id == task.deal_id))
        if task.deal_id
        else None
    )
    await record(
        session,
        actor,
        "task.done",
        "task",
        task.id,
        before={"status": "open"},
        after={"status": "done", "kind": task.kind, "deal_id": task.deal_id},
        timeline=Timeline("task", _DONE_TEXT.get(task.kind, "Task done"), task.deal_id, contact_id)
        if task.deal_id
        else None,
    )
    return task
