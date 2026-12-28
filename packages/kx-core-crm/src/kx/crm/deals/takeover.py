"""The AI is never silent (D65; OPEN_QUESTIONS #113, #7, #117; decided 28 Nov, reworked 1-2 Dec).

Two separate things replace the deal's single "AI off" switch:

* **An open request** the AI cannot decide belongs to the deal, so every channel knows it: a price below the
  minimum (an open `price` card; before 28 Dec a task), another request our team has to act on (an open card
  that waits for the team), or a review after the AI hit a limit (a price-guard double block, every model
  down, the buyer asking for a person: an `ai_review` task). The buyer gets a holding line plus a follow-up
  question and the chat goes on; the AI never decides, states or negotiates anything on that request.
* **A channel taken over** by a person (the salesperson, the manager, the MD), always by their own action:
  the AI is quiet on that channel only. 19 Dec (Hamthan: "take over should not be automatic"): nothing takes
  a channel over by itself any more (before: the final quote's channel at READY_TO_CLOSE, #7, and a staff
  reply from the CRM inbox). Every buyer message on a taken-over channel alerts the person who took it and
  the deal's salesperson at once (`notify_buyer_wrote`). When no staff member replies within
  `takeover.ai_fallback_hours` working hours, the AI answers there with a holding line only and re-alerts the
  salesperson. The website chat is never taken over. Pausing the AI is a takeover (one channel or all).

Only an opt-out (§8.1) is fully silent: still `deals.ai_enabled = false, ai_paused_reason = 'opt_out'`.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Final, Literal, get_args

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.errors import RuleViolation
from kx.core.event_payloads import StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import followups
from kx.crm.models import ChangeRequest, ChannelTakeover, Deal, Task, TimelineEvent, User

TakeoverChannel = Literal["whatsapp", "email", "phone", "telegram"]
BUYER_CHANNELS: Final[tuple[str, ...]] = get_args(TakeoverChannel)
# 19 Dec: only "manual" and "md_takeover" are made now; the others stay readable on older rows
TakeoverReason = Literal["manual", "ready_to_close", "md_takeover", "staff_reply", "reopened"]
OpenRequest = Literal["special_price", "change_request", "review"]
_CHANGE_OPEN: Final = ("open", "in_progress")
_LABEL: Final[dict[str, str]] = {
    "whatsapp": "WhatsApp",
    "email": "email",
    "phone": "calls",
    "telegram": "Telegram",
}


def channels_of(choice: Iterable[str] | None) -> tuple[str, ...]:
    """None = every buyer channel. The website chat (`web_chat`, `web_voice`) can never be taken over."""
    if choice is None:
        return BUYER_CHANNELS
    picked = tuple(dict.fromkeys(c for c in choice))
    bad = [c for c in picked if c not in BUYER_CHANNELS]
    if bad:
        raise RuleViolation(
            f"cannot take over {', '.join(bad)}: the website chat is never taken over (#113)",
            reason="channel",
        )
    if not picked:
        raise RuleViolation("choose at least one channel", reason="channel")
    return picked


async def taken_over(session: AsyncSession, deal: Deal) -> list[ChannelTakeover]:
    rows = await session.execute(
        select(ChannelTakeover).where(ChannelTakeover.deal_id == deal.id).order_by(ChannelTakeover.channel)
    )
    return list(rows.scalars())


async def take_over(
    session: AsyncSession,
    deal: Deal,
    channels: Iterable[str] | None,
    actor: Actor,
    reason: TakeoverReason,
    *,
    now: datetime,
) -> tuple[str, ...]:
    """The AI goes quiet on these channels (all buyer channels when None); the follow-ups stop until a person
    resumes (#113 rule 3). Idempotent: an already taken channel keeps its first time and reason."""
    wanted = channels_of(channels)
    have = {t.channel for t in await taken_over(session, deal)}
    new = tuple(c for c in wanted if c not in have)
    if not new:
        return ()
    for channel in new:
        session.add(
            ChannelTakeover(
                deal_id=deal.id, channel=channel, taken_by=actor.user_id, taken_at=now, reason=reason
            )
        )
    await session.flush()
    names = ", ".join(_LABEL[c] for c in new)
    await record(
        session,
        actor,
        "deal.channels_taken_over",
        "deal",
        deal.id,
        after={"channels": list(new), "reason": reason},
        timeline=Timeline(
            "ai_paused", f"AI quiet on {names}: taken over ({reason})", deal.id, deal.primary_contact_id
        ),
    )
    await followups.stop_followups(session, deal, "taken_over")
    return new


async def release(
    session: AsyncSession,
    s: BusinessSettings,
    deal: Deal,
    channels: Iterable[str] | None,
    actor: Actor,
    *,
    now: datetime,
) -> tuple[str, ...]:
    """Resume the AI on these channels (all when None): the deal's salesperson, the manager or the MD (#113
    rule 6). When nothing stays taken over and a sent quote waits for the buyer, its follow-ups start
    again."""
    if deal.opted_out_at is not None:
        raise RuleViolation("the buyer opted out: the AI stays off (§8.1)", reason="opted_out")
    wanted = channels_of(channels)
    gone = tuple(t.channel for t in await taken_over(session, deal) if t.channel in wanted)
    if not gone:
        return ()
    await session.execute(
        delete(ChannelTakeover).where(ChannelTakeover.deal_id == deal.id, ChannelTakeover.channel.in_(gone))
    )
    await session.flush()
    await record(
        session,
        actor,
        "deal.channels_resumed",
        "deal",
        deal.id,
        after={"channels": list(gone)},
        timeline=Timeline(
            "ai_resumed",
            "AI resumed on " + ", ".join(_LABEL[c] for c in gone),
            deal.id,
            deal.primary_contact_id,
        ),
    )
    if not await taken_over(session, deal):
        await followups.restart_if_waiting(session, s, deal, actor, now)
    return gone


async def channel_state(
    session: AsyncSession, s: BusinessSettings, deal: Deal, now: datetime
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(quiet, fallback): the taken-over channels where the AI stays quiet, and those where the buyer wrote
    and no staff member answered within the fallback working hours (the AI sends a holding line there)."""
    quiet: list[str] = []
    fallback: list[str] = []
    window = s.alert_window()
    for t in await taken_over(session, deal):
        buyer_at = await session.scalar(
            select(func.max(TimelineEvent.at)).where(
                TimelineEvent.deal_id == deal.id,
                TimelineEvent.kind == "message_in",
                TimelineEvent.channel == t.channel,
                TimelineEvent.at >= t.taken_at,
            )
        )
        if buyer_at is None:
            quiet.append(t.channel)
            continue
        answered = await session.scalar(
            select(
                exists().where(
                    TimelineEvent.deal_id == deal.id,
                    TimelineEvent.kind == "message_out",
                    TimelineEvent.actor_type == "user",
                    TimelineEvent.channel == t.channel,
                    TimelineEvent.at >= buyer_at,
                )
            )
        )
        due = window.add_open_minutes(buyer_at, s.takeover_fallback_hours * 60)
        (fallback if not answered and now >= due else quiet).append(t.channel)
    return tuple(quiet), tuple(fallback)


async def open_request(session: AsyncSession, deal: Deal) -> OpenRequest | None:
    """The deal-wide request the AI cannot decide, the most binding first. A question waiting for our answer
    (#376) is none: the price talk goes on. 28 Dec (fix.md 28): neither is a change that only waits for the
    buyer's own yes, or that sits in a quotation waiting for approval."""
    waiting = set(
        (
            await session.execute(
                select(ChangeRequest.type).where(
                    ChangeRequest.deal_id == deal.id,
                    ChangeRequest.status.in_(_CHANGE_OPEN),
                    ChangeRequest.waits_for == "team",
                    ChangeRequest.type != "question",
                )
            )
        ).scalars()
    )
    if "price" in waiting:
        return "special_price"
    if waiting:
        return "change_request"
    review = exists().where(Task.deal_id == deal.id, Task.status == "open", Task.kind == "ai_review")
    return "review" if await session.scalar(select(review)) else None


_REALERT_TEXT: Final[dict[str, str]] = {
    "open_request": "Deal {number}: the buyer asked again about the open request ({channel}). "
    "The AI gave a holding line; please reply.",
    "takeover_fallback": "Deal {number}: the buyer wrote on {channel}, which you took over, and nobody "
    "replied in time. The AI sent a holding line; please reply.",
}


async def realert(
    session: AsyncSession,
    deal: Deal,
    why: str,
    channel: str,
    actor: Actor,
    *,
    now: datetime,
    words: str = "",
) -> None:
    """Remind the deal's salesperson (one notice per deal, reason and hour: a chatty buyer is one alert).
    `words`: what the buyer wrote. A request on a card has its own reminder
    (`change_requests.asked_again`)."""
    owner = await staff.approver_for(session, deal)
    text = _REALERT_TEXT.get(why, _REALERT_TEXT["open_request"]).format(
        number=deal.number, channel=_LABEL.get(channel, channel)
    )
    await record(
        session,
        actor,
        "deal.team_realerted",
        "deal",
        deal.id,
        after={"why": why, "channel": channel},
        timeline=Timeline("realert", text, deal.id, deal.primary_contact_id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=text,
                key=f"realert:{deal.id}:{why}:{now:%Y%m%d%H}",
                detail=f'The buyer wrote: "{words.strip()[-400:]}"' if words.strip() else "",
            ),
        ),
    )


async def notify_buyer_wrote(
    session: AsyncSession, deal: Deal, channel: str, message_ref: str, actor: Actor
) -> bool:
    """19 Dec (Hamthan: "if the buyer messages we have to alert and notify the salesperson"): on a channel a
    person took over, every buyer message alerts that person and the deal's salesperson at once (one notice
    per message; before, only after the fallback working hours). False when the channel is not taken over."""
    rows = [t for t in await taken_over(session, deal) if t.channel == channel]
    if not rows:
        return False
    owner = await staff.approver_for(session, deal)
    people: dict[object, User] = {owner.id: owner}
    for row in rows:
        if row.taken_by is not None and row.taken_by not in people:
            user = await session.get(User, row.taken_by)
            if user is not None and user.is_active:
                people[user.id] = user
    text = _BUYER_WROTE.format(number=deal.number, channel=_LABEL.get(channel, channel))
    await record(
        session,
        actor,
        "deal.taken_over_message",
        "deal",
        deal.id,
        after={"channel": channel, "notified": len(people)},
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=tuple(staff.staff_contact(u) for u in people.values()),
                text=text,
                key=f"taken-msg:{deal.id}:{message_ref}",
            ),
        ),
    )
    return True


_BUYER_WROTE: Final = (
    "Deal {number}: the buyer wrote on {channel}. You took this channel over, so the AI is quiet there: "
    "please reply from the CRM inbox."
)


async def close_open_requests(
    session: AsyncSession,
    deal: Deal,
    actor: Actor,
    now: datetime,
    kinds: tuple[str, ...] = ("ai_review",),
    *,
    outcome: str = "resolved",
) -> int:
    """The open tasks of these kinds are settled: the AI talks about it again (a resume, a new quotation)."""
    tasks = list(
        (
            await session.execute(
                select(Task).where(Task.deal_id == deal.id, Task.kind.in_(kinds), Task.status == "open")
            )
        ).scalars()
    )
    for task in tasks:
        task.status, task.done_at, task.done_by = "done", now, actor.user_id
        task.payload = {**task.payload, "outcome": outcome}
    if tasks:
        await session.flush()
        await record(
            session,
            actor,
            "deal.open_request_closed",
            "deal",
            deal.id,
            after={"kinds": sorted({t.kind for t in tasks}), "outcome": outcome},
        )
    return len(tasks)
