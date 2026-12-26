"""The open "the buyer asked to hear from us" task of a deal (§16; #378), apart from the rules that set it.

A leaf module (ORM only): whatever stops a deal's automatic messages (a stage, a pause, an unclear stop, a
refused message) hands the reminder to the salesperson here, without importing the reminder rules.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.crm.models import Deal, Task

TASK_KIND: Final = "callback"  # the salesperson's inbox task, closed by hand
# §16: no automatic message after the final quote (the salesperson has the buyer) or on a closed deal
NO_FOLLOW_UPS: Final = frozenset({DealStage.READY_TO_CLOSE, DealStage.WON, DealStage.LOST})


async def open_reminder(session: AsyncSession, deal: Deal) -> Task | None:
    found: Task | None = await session.scalar(
        select(Task)
        .where(Task.deal_id == deal.id, Task.kind == TASK_KIND, Task.status == "open")
        .limit(1)
        .with_for_update()
    )
    return found


async def reminder_by_hand(session: AsyncSession, deal: Deal, *, told_at: datetime | None = None) -> None:
    """Our message will not reach the buyer (the automatic messages stopped, or it was refused), so the
    reminder is the salesperson's to do. `told_at`: they have just been told; else they hear it when it is
    due. The buyer was promised a message on that day, so it never just disappears."""
    task = await open_reminder(session, deal)
    if task is None or not task.payload.get("by_itself"):
        return
    told = {"announced": told_at.isoformat()} if told_at is not None else {}
    task.payload = {**task.payload, "by_itself": False, **told}
    await session.flush()
