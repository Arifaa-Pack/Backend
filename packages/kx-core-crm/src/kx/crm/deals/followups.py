"""§16 buyer follow-ups: when a sequence starts and when it stops (D62, D63; OPEN_QUESTIONS #32, #97, #98).

The rules Hamthan decided on 1-2 Dec:

* A sent quote starts days 2, 5, 10, 17 and 24 (constants in `kx.core.followups`).
* A **buyer reply** cancels what is pending. A new or revised quote then starts its own sequence; if the buyer
  stays with the current quote and goes quiet, **one fresh sequence** for that quote runs from the buyer's
  last message. It is scheduled at once and simply restarts from each later message (a follow-up only fires
  after the buyer has been quiet for 2 days); once it has run to day 24 with no reply, automatic follow-ups
  end for that quote and only the salesperson restarts them.
* They stop on a **manual pause** (salesperson, manager, MD), an open request (a quote waiting for approval, a
  request our team has to answer: automation cancels on those events), READY_TO_CLOSE, PAYMENT, WON, LOST
  (automation, on the stage change) and opt-out / an unclear stop (§8.1). A change that only waits for the
  buyer's yes (28 Dec) stops nothing: the follow-ups are what brings the buyer back to it.
* **Resume** (salesperson, manager, MD) clears the pause and starts a new sequence from now for the quote.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.errors import RuleViolation
from kx.core.event_payloads import FollowUpsStopped
from kx.core.followups import FOLLOWUP_DAYS, expiry_reminder_day, reason_for_day
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import service as deal_svc
from kx.crm.deals.reminder_task import reminder_by_hand
from kx.crm.models import ChangeRequest, ChannelTakeover, Deal, Quote, QuoteSendGrant, QuoteVersion, Task
from kx.crm.rules import next_working_day

log = get_logger(__name__)
StopReason = Literal[
    "paused", "buyer_replied", "sequence_used", "not_awaiting", "quote_expired", "taken_over", "open_request"
]
# The stages in which the AI follows a sent quote up (the buyer is deciding).
AWAITING: frozenset[str] = frozenset({DealStage.QUOTATION, DealStage.NEGOTIATION})
_SEQUENCE: timedelta = timedelta(days=FOLLOWUP_DAYS[-1])
# In a live chat every buyer message would re-plan five follow-ups; within this gap the plan from the earlier
# message stands (a day-2 follow-up at most 30 minutes "early" against a 2-day silence).
_DEBOUNCE: timedelta = timedelta(minutes=30)


def may_follow_up(deal: Deal) -> bool:
    """The deal waits for the buyer and nobody stopped the follow-ups by hand or by opt-out."""
    return deal.stage in AWAITING and deal.followups_paused_at is None and deal.opted_out_at is None


async def on_hold(session: AsyncSession, deal: Deal) -> StopReason | None:
    """#113 rules 2-3: no scheduled follow-up while a channel is taken over or a request the AI cannot decide
    is open (they start again when a person resumes or the request is decided)."""
    if await session.scalar(select(exists().where(ChannelTakeover.deal_id == deal.id))):
        log.info("followup.on_hold", reason="taken_over")  # WP-G4c: why no follow-up is scheduled
        return "taken_over"
    review = exists().where(Task.deal_id == deal.id, Task.status == "open", Task.kind == "ai_review")
    request = exists().where(
        ChangeRequest.deal_id == deal.id,
        ChangeRequest.status.in_(("open", "in_progress")),
        ChangeRequest.waits_for != "buyer",
    )
    if await session.scalar(select(review | request)):
        log.info("followup.on_hold", reason="open_request")
        return "open_request"
    return None


async def last_quote_sent_at(session: AsyncSession, deal: Deal) -> datetime | None:
    return (await _last_sent(session, deal))[0]


async def _last_sent(session: AsyncSession, deal: Deal) -> tuple[datetime | None, date | None]:
    """When the deal's latest quote went to the buyer and until when it is valid (None, None: never)."""
    stmt = (
        select(QuoteSendGrant.consumed_at, QuoteVersion.valid_until)
        .join(QuoteVersion, QuoteVersion.id == QuoteSendGrant.quote_version_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.deal_id == deal.id, QuoteSendGrant.consumed_at.is_not(None))
        .order_by(QuoteSendGrant.consumed_at.desc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    return (row[0], row[1]) if row else (None, None)


async def schedule_sequence(
    session: AsyncSession,
    s: BusinessSettings,
    deal: Deal,
    start: datetime,
    actor: Actor,
    *,
    valid_until: date | None = None,
) -> None:
    """Days 2/5/10/17/24 from `start`, moved off the buyer country's weekend and into their contact hours.
    The deal's next action is the first one; automation keeps all five (one job per day, #97) and enforces
    the 2-in-7-days cap. The same day of an older sequence is replaced, so nothing is sent twice."""
    contact = await deal_svc.contact_of(session, deal)
    window = s.buyer_window(contact.timezone)
    reqs = await deal_svc.requirements_of(session, deal.id)
    country = (reqs[0].delivery_country or "") if reqs else ""
    weekend = frozenset(s.weekend_days_by_country.get(country.upper(), ()))
    reminder = expiry_reminder_day(start.date(), valid_until)  # D64: 2 days before the quote expires
    for n, days in enumerate(FOLLOWUP_DAYS):
        due = window.next_open(next_working_day(start + timedelta(days=days), weekend, contact.timezone))
        theme: Literal["quote_expiry"] | None = "quote_expiry" if days == reminder else None
        await deal_svc.set_next_action(
            session, deal, due, reason_for_day(days), actor, primary=n == 0, theme=theme
        )


async def on_quote_sent(
    session: AsyncSession,
    s: BusinessSettings,
    deal: Deal,
    sent_at: datetime,
    actor: Actor,
    *,
    valid_until: date | None = None,
) -> None:
    """A newly sent quote starts its own sequence; its one fresh sequence is still unused."""
    deal.followup_fresh_at = None
    if deal.followups_paused_at is not None or deal.opted_out_at is not None:
        return  # paused by hand: only a resume restarts them
    if await on_hold(session, deal) is not None:
        return  # a channel taken over / a request open: they start when a person resumes (#113)
    await schedule_sequence(session, s, deal, sent_at, actor, valid_until=valid_until)


async def on_buyer_message(session: AsyncSession, s: BusinessSettings, deal: Deal, at: datetime) -> None:
    """D63: the buyer wrote. Pending follow-ups are replaced by the one fresh sequence from this message, or
    cancelled when it is used up (or the deal no longer waits for the buyer)."""
    sent_at, valid_until = await _last_sent(session, deal)
    if sent_at is None or at < sent_at:
        return  # no quote to follow up yet (or a late message from before the quote)
    if not may_follow_up(deal):
        await _stop(session, deal, "paused" if deal.followups_paused_at else "not_awaiting")
        return
    if (held := await on_hold(session, deal)) is not None:
        await _stop(session, deal, held)
        return
    fresh = deal.followup_fresh_at
    if fresh is not None and at >= fresh + _SEQUENCE:
        await _stop(session, deal, "sequence_used")  # it ran to day 24: only the salesperson restarts
        return
    if fresh is not None and at < fresh + _DEBOUNCE:
        return  # a live chat: the sequence already runs from a message minutes ago (or a late older one)
    deal.followup_fresh_at = at
    await schedule_sequence(session, s, deal, at, Actor.system("followups"), valid_until=valid_until)


async def pause(session: AsyncSession, deal: Deal, actor: Actor, now: datetime) -> None:
    """ "Pause follow-ups" on the deal (salesperson, manager, MD): every queued follow-up is cancelled."""
    if deal.followups_paused_at is not None:
        return
    deal.followups_paused_at, deal.followups_paused_by = now, actor.user_id
    await reminder_by_hand(session, deal)
    await session.flush()
    await record(
        session,
        actor,
        "deal.followups_paused",
        "deal",
        deal.id,
        after={"followups_paused_at": now},
        emit=Emit(
            ev.DEAL_FOLLOWUPS_STOPPED,
            "deal",
            deal.id,
            FollowUpsStopped(deal_ref=deal.id, reason="paused", cadence_only=False),
        ),
        timeline=Timeline("followups_paused", "Follow-ups paused", deal.id, deal.primary_contact_id),
    )


async def resume(session: AsyncSession, s: BusinessSettings, deal: Deal, actor: Actor, now: datetime) -> None:
    """ "Resume follow-ups": clears the pause and, when a quote waits for the buyer, starts a new sequence
    from now (also after the fresh sequence was used up: the salesperson restarts them)."""
    sent_at, valid_until = await _last_sent(session, deal)
    if deal.opted_out_at is not None:
        raise RuleViolation("the buyer opted out (§8.1): follow-ups cannot be resumed")
    if deal.stage not in AWAITING or sent_at is None:
        raise RuleViolation(
            "follow-ups run only while a sent quote waits for the buyer (QUOTATION, NEGOTIATION)"
        )
    deal.followups_paused_at, deal.followups_paused_by, deal.followup_fresh_at = None, None, None
    await session.flush()
    await record(
        session,
        actor,
        "deal.followups_resumed",
        "deal",
        deal.id,
        after={"from": now},
        timeline=Timeline("followups_resumed", "Follow-ups resumed", deal.id, deal.primary_contact_id),
    )
    await schedule_sequence(session, s, deal, now, actor, valid_until=valid_until)


async def restart_if_waiting(
    session: AsyncSession, s: BusinessSettings, deal: Deal, actor: Actor, now: datetime
) -> bool:
    """A person resumed the AI (a takeover released, an open request closed): when a sent quote still waits
    for the buyer and nobody paused the follow-ups by hand, a new sequence starts from now (#113 rule 2)."""
    sent_at, valid_until = await _last_sent(session, deal)
    if sent_at is None or not may_follow_up(deal) or await on_hold(session, deal) is not None:
        return False
    deal.followup_fresh_at = None
    await schedule_sequence(session, s, deal, now, actor, valid_until=valid_until)
    return True


async def stop_followups(session: AsyncSession, deal: Deal, reason: StopReason) -> None:
    """The cadence of the deal stops (the buyer-asked `custom` / `reorder` stay); e.g. the quote expired with
    changed prices: its re-quote starts a new sequence when it is sent."""
    await _stop(session, deal, reason)


async def _stop(session: AsyncSession, deal: Deal, reason: StopReason) -> None:
    await record(
        session,
        Actor.system("followups"),
        "deal.followups_stopped",
        "deal",
        deal.id,
        after={"reason": reason},
        emit=Emit(
            ev.DEAL_FOLLOWUPS_STOPPED,
            "deal",
            deal.id,
            FollowUpsStopped(deal_ref=deal.id, reason=reason, cadence_only=True),
        ),
    )
