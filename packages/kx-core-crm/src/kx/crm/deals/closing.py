"""A deal waiting at READY_TO_CLOSE is not forgotten (OPEN_QUESTIONS #128, decided 3 Dec; SRS §14, §16).

At READY_TO_CLOSE the final quote went to the buyer and the deal is the salesperson's: the AI is quiet on that
channel and the payment follow-up is v2. So a closing deal could stall with nobody noticing. A daily check:

* after **2 working days** at READY_TO_CLOSE with no payment recorded, the salesperson gets a
  `closing_reminder` task in the inbox (and a staff notice);
* after **4 working days**, the manager is told as well (once);
* the task closes by itself when a payment is recorded or the deal leaves READY_TO_CLOSE; the salesperson may
  also mark it done.

Working days are the company's alert hours (08:00-22:00 Dubai by default) on Arifa's working week (Saturday
and Sunday off, or the `followup.weekend_days_by_country` entry for AE when one is set).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Final

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.event_payloads import StaffNotice
from kx.core.timewindow import Window
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, Payment, StageHistory, Task

CLOSING_TASK: Final = "closing_reminder"
SALES_AFTER_DAYS: Final = 2
MANAGER_AFTER_DAYS: Final = 4
_READY: Final = DealStage.READY_TO_CLOSE.value
_ACTOR: Final = Actor.system("closing_reminder")


def working_window(s: BusinessSettings) -> Window:
    """The company's working hours on Arifa's working week (the alert hours, without the weekend)."""
    h = s.alert_hours
    weekend = set(s.weekend_days_by_country.get("AE", (6, 7)))
    return Window(h.start, h.end, h.tz or "Asia/Dubai", frozenset(range(1, 8)) - weekend)


def after_working_days(window: Window, since: datetime, days: int) -> datetime:
    """`days` full working days of open time after `since` (a deal entering on Thursday afternoon is due on
    Monday or Tuesday, never at the weekend)."""
    per_day = (
        datetime.combine(date.min, window.end) - datetime.combine(date.min, window.start)
    ).seconds // 60
    return window.add_open_minutes(since, days * per_day)


async def remind_closing(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """Daily: the reminders above. Returns how many reminders (task or manager notice) were made."""
    now = now or deps.now()
    s = await deps.settings.get(session)
    window = working_window(s)
    await _close_settled(session, now)
    entered = (
        select(StageHistory.deal_id, func.max(StageHistory.at).label("at"))
        .where(StageHistory.to_stage == _READY)
        .group_by(StageHistory.deal_id)
        .subquery()
    )
    paid = exists().where(Payment.deal_id == Deal.id, Payment.confirmed_at >= entered.c.at)
    rows = (
        await session.execute(
            select(Deal, entered.c.at)
            .join(entered, entered.c.deal_id == Deal.id)
            .where(Deal.stage == _READY, ~paid)
            .with_for_update(of=Deal, skip_locked=True)
        )
    ).tuples()
    made = 0
    for deal, since in list(rows):
        if now < after_working_days(window, since, SALES_AFTER_DAYS):
            continue
        task = await _task_for(session, deal, since)
        if task is None:
            await _remind_salesperson(session, deal, since, now)
            made += 1
        elif now >= after_working_days(window, since, MANAGER_AFTER_DAYS) and not (task.payload or {}).get(
            "manager_told"
        ):
            await _tell_manager(session, deal, task, since)
            made += 1
    return made


async def _task_for(session: AsyncSession, deal: Deal, since: datetime) -> Task | None:
    """The reminder of this READY_TO_CLOSE period, open or done. #128: the salesperson is reminded once and
    the manager told once; before (4 Dec SRS review) a reminder marked done was made again the next day, and
    the manager was told again with it."""
    return (
        await session.execute(
            select(Task)
            .where(
                Task.deal_id == deal.id,
                Task.kind == CLOSING_TASK,
                Task.payload["ready_since"].astext == since.isoformat(),
            )
            .order_by(Task.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _remind_salesperson(session: AsyncSession, deal: Deal, since: datetime, now: datetime) -> None:
    owner = await staff.approver_for(session, deal)
    task = Task(
        deal_id=deal.id,
        kind=CLOSING_TASK,
        assigned_user_id=owner.id,
        due_at=now,
        payload={"ready_since": since.isoformat()},
    )
    session.add(task)
    await session.flush()
    text = (
        f"Deal {deal.number} has waited at READY_TO_CLOSE for {SALES_AFTER_DAYS} working days with no "
        "payment recorded. Please follow up with the buyer."
    )
    await record(
        session,
        _ACTOR,
        "deal.closing_reminder",
        "deal",
        deal.id,
        after={"task_id": task.id, "ready_since": since.isoformat(), "to": "salesperson"},
        timeline=Timeline("closing_reminder", text, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=text,
                key=f"closing-reminder:{task.id}",
            ),
        ),
    )


async def _tell_manager(session: AsyncSession, deal: Deal, task: Task, since: datetime) -> None:
    manager = await staff.manager_user(session)
    task.payload = {**(task.payload or {}), "manager_told": True}
    await session.flush()
    text = (
        f"Deal {deal.number} has waited at READY_TO_CLOSE for {MANAGER_AFTER_DAYS} working days with no "
        "payment recorded; the salesperson was reminded."
    )
    await record(
        session,
        _ACTOR,
        "deal.closing_reminder",
        "deal",
        deal.id,
        after={"task_id": task.id, "ready_since": since.isoformat(), "to": "manager"},
        timeline=Timeline("closing_reminder", text, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(manager),),
                text=text,
                key=f"closing-reminder-manager:{task.id}",
            ),
        ),
    )


async def _close_settled(session: AsyncSession, now: datetime) -> None:
    """Open reminders whose deal left READY_TO_CLOSE or got a payment are done (the work happened)."""
    paid = exists().where(Payment.deal_id == Task.deal_id, Payment.confirmed_at >= Task.created_at)
    rows = (
        await session.execute(
            select(Task)
            .join(Deal, Deal.id == Task.deal_id)
            .where(Task.kind == CLOSING_TASK, Task.status == "open", (Deal.stage != _READY) | paid)
            .with_for_update(of=Task, skip_locked=True)
        )
    ).scalars()
    for task in list(rows):
        task.status, task.done_at = "done", now
        await session.flush()
        await record(
            session,
            _ACTOR,
            "task.done",
            "task",
            task.id,
            before={"status": "open"},
            after={"status": "done", "kind": CLOSING_TASK, "deal_id": task.deal_id},
        )
