"""A reminder the buyer asked for: "write to me next week", "call me on Monday" (§16; #378, 26 Dec).

Hamthan: each one becomes a task for the salesperson, and the AI says so. Up to one month ahead a message to
the buyer goes out by itself at that time; later than that the salesperson and the manager are alerted and
plan it by hand. A call is always a person's: the salesperson hears the time at once, and again when it is
due. The AI is told what really happened, so it promises nothing nobody set: before, a deal whose follow-ups
are off answered "scheduled" and nothing was.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage, FollowUpOutcome
from kx.core.errors import RuleViolation
from kx.core.event_payloads import FollowUpsStopped, StaffNotice
from kx.core.logging import get_logger
from kx.crm._shared import staff
from kx.crm._shared.buyer_channels import addresses
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.deals.reach import reach
from kx.crm.deals.reminder_task import NO_FOLLOW_UPS, TASK_KIND, open_reminder
from kx.crm.deals.service import contact_of, set_next_action
from kx.crm.models import Contact, Deal, Task, User

log = get_logger(__name__)
ONE_MONTH: Final = timedelta(days=31)  # "the same day next month" always fits
_FAR: Final = " That is more than a month ahead, so no automatic message is set: please plan it."
_STOPPED: Final = " They stopped our messages on every channel we have for them: please plan it."
_OFF: Final = " Automatic follow-ups are off for this deal: please plan it."


@dataclass(frozen=True, slots=True)
class Wish:
    """When the buyer wants to hear from us, what about, and whether they want a phone call."""

    due_at: datetime
    reason: str
    call: bool = False


async def buyer_asked(
    session: AsyncSession, deal: Deal, wish: Wish, actor: Actor, *, now: datetime
) -> FollowUpOutcome:
    """Set the buyer's own reminder, or tell the team when the system may not do it by itself. The answer
    says which of the two happened."""
    if wish.due_at <= now:
        raise RuleViolation("that time has already passed", reason="past_time")
    contact = await contact_of(session, deal)
    if not addresses(contact):
        return "no_address"
    owner = await staff.approver_for(session, deal)
    far = wish.due_at > now + ONE_MONTH
    off = (
        DealStage(deal.stage) in NO_FOLLOW_UPS
        or deal.opted_out_at is not None
        or deal.followups_paused_at is not None
    )
    channel = await reach(session, contact)  # a channel the buyer stopped would refuse it on the day (#147)
    by_itself = not (far or off or wish.call or channel is None)
    ours_before = await _task(session, deal, contact, wish, owner, by_itself=by_itself)
    if by_itself:
        await set_next_action(
            session, deal, wish.due_at, wish.reason, actor, first_contact=True, channel=channel
        )
        return "scheduled"
    if ours_before:
        await _cancel_message(session, deal, actor)
    deal.next_action_at, deal.next_action_kind = wish.due_at, "call" if wish.call else "contact"
    deal.next_action_reason = wish.reason
    people = (owner, await staff.manager_user(session)) if far else (owner,)
    why = _FAR if far else "" if wish.call else _OFF if off else _STOPPED
    await _tell(session, deal, contact, wish, actor, notify=people, why=why)
    return "team_told"


async def _task(
    session: AsyncSession, deal: Deal, contact: Contact, wish: Wish, owner: User, *, by_itself: bool
) -> bool:
    """One open reminder per deal: the buyer who names another day moves it. True when the one it replaces
    was to go out by itself."""
    task = await open_reminder(session, deal)
    ours_before = task is not None and bool(task.payload.get("by_itself"))
    if task is None:
        task = Task(deal_id=deal.id, kind=TASK_KIND)
        session.add(task)
    task.assigned_user_id, task.due_at = owner.id, wish.due_at
    task.payload = {
        "buyer_reason": wish.reason,
        "call": wish.call,
        "when": _local(wish.due_at, contact),
        "by_itself": by_itself,  # our message goes out by itself: no alert when it is due
    }
    await session.flush()
    return ours_before


async def _cancel_message(session: AsyncSession, deal: Deal, actor: Actor) -> None:
    """The buyer moved the reminder to a call or a far day: the message of the old day must not go out."""
    stopped = FollowUpsStopped(
        deal_ref=deal.id, reason="reminder_moved", cadence_only=False, reminder_only=True
    )
    await record(
        session,
        actor,
        "deal.reminder_moved",
        "deal",
        deal.id,
        emit=Emit(ev.DEAL_FOLLOWUPS_STOPPED, "deal", deal.id, stopped),
    )


async def announce_due(session: AsyncSession, now: datetime) -> int:
    """The salesperson hears it when the time has come for a call, or for a message the system may not send
    by itself (any more: `reminder_by_hand`). Once per task (`announced` in its payload)."""
    rows = await session.execute(
        select(Task, Deal)
        .join(Deal, Deal.id == Task.deal_id)
        .where(
            Task.kind == TASK_KIND,
            Task.status == "open",
            Task.due_at <= now,
            Task.payload["by_itself"].as_boolean().is_(False),
            Task.payload["announced"].is_(None),
            Deal.deleted_at.is_(None),  # nobody is asked to call about a deleted enquiry
            Deal.opted_out_at.is_(None),  # nor a buyer who asked us to stop (§8.1)
        )
        .limit(100)
        .with_for_update(skip_locked=True, of=Task)
    )
    done = 0
    for task, deal in rows.tuples().all():
        task.payload = {**task.payload, "announced": now.isoformat()}
        wish = "a call now" if task.payload.get("call") else "to hear from us now"
        text = f'Deal {deal.number}: the buyer asked for {wish}: "{task.payload.get("buyer_reason", "")}".'
        await _notice(
            session,
            deal,
            text,
            Actor.system("reminders"),
            notify=(await staff.approver_for(session, deal),),
            key=f"reminder-due:{task.id}:{task.due_at:%Y%m%d%H%M}",  # a moved reminder is told again
        )
        done += 1
    return done


def _local(due_at: datetime, contact: Contact) -> str:
    try:
        zone = ZoneInfo(contact.timezone)
    except ZoneInfoNotFoundError, ValueError:
        zone = ZoneInfo("Asia/Dubai")
    return f"{due_at.astimezone(zone):%A %d %B %Y, %H:%M} (the buyer's time)"


async def _tell(
    session: AsyncSession,
    deal: Deal,
    contact: Contact,
    wish: Wish,
    actor: Actor,
    *,
    notify: tuple[User, ...],
    why: str,
) -> None:
    asked = "a call" if wish.call else "to be contacted"
    text = (
        f"Deal {deal.number}: the buyer asked for {asked} on {_local(wish.due_at, contact)}: "
        f'"{wish.reason}".{why}'
    )
    log.info("reminder.team_told", call=wish.call, people=len({u.id for u in notify}))
    await _notice(
        session, deal, text, actor, notify=notify, key=f"reminder:{deal.id}:{wish.due_at:%Y%m%d%H%M}"
    )


async def _notice(
    session: AsyncSession, deal: Deal, text: str, actor: Actor, *, notify: tuple[User, ...], key: str
) -> None:
    await record(
        session,
        actor,
        "deal.reminder",
        "deal",
        deal.id,
        after={"notified": [str(u.id) for u in notify]},
        timeline=Timeline("reminder_asked", text, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=tuple({u.id: staff.staff_contact(u) for u in notify}.values()),
                text=text,
                key=key,
            ),
        ),
    )
