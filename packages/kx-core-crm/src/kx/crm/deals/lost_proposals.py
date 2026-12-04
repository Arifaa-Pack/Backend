"""Propose LOST after silence (the SRS §5 step 15, §16, §23 scenario 9; D15).

"No reply 14 days after day 10: the system proposes LOST (no response) and the salesperson confirms."
The proposal is a `lost_proposal` task for the deal's salesperson; the deal never moves by itself.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, Quote, QuoteSendGrant, QuoteVersion, Task, TimelineEvent
from kx.crm.rules import lost_proposal_due

AWAITING = ("QUOTATION", "NEGOTIATION")


async def _dismissed(session: AsyncSession, deal: Deal, sent_at: datetime) -> bool:
    """4 Dec SRS review (§16): the salesperson dismissed the proposal for this silence ("the deal stays
    open"); before, the next morning's run proposed LOST again, every day. A new quote or a buyer reply starts
    a new silence (another `quote_sent_at`), which may be proposed again."""
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Task.deal_id == deal.id,
                    Task.kind == "lost_proposal",
                    Task.payload["quote_sent_at"].astext == sent_at.isoformat(),
                )
            )
        )
    )


async def propose_lost(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """Daily: one open `lost_proposal` task per silent deal (idempotent)."""
    now = now or deps.now()
    last_sent = (
        select(Quote.deal_id, func.max(QuoteSendGrant.consumed_at).label("sent_at"))
        .join(QuoteVersion, QuoteVersion.quote_id == Quote.id)
        .join(QuoteSendGrant, QuoteSendGrant.quote_version_id == QuoteVersion.id)
        .where(QuoteSendGrant.consumed_at.is_not(None))
        .group_by(Quote.deal_id)
        .subquery()
    )
    # D63: the sequence runs from the quote or, after a reply, from the buyer's last message (the fresh one)
    start = func.greatest(last_sent.c.sent_at, func.coalesce(Deal.followup_fresh_at, last_sent.c.sent_at))
    replied = exists().where(
        TimelineEvent.deal_id == Deal.id,
        TimelineEvent.kind == "message_in",
        TimelineEvent.at > start,
    )
    proposed = exists().where(
        and_(Task.deal_id == Deal.id, Task.kind == "lost_proposal", Task.status == "open")
    )
    rows = (
        await session.execute(
            select(Deal, start)
            .join(last_sent, last_sent.c.deal_id == Deal.id)
            .where(Deal.stage.in_(AWAITING), ~replied, ~proposed)
            .with_for_update(of=Deal, skip_locked=True)
        )
    ).tuples()
    made = 0
    for deal, sent_at in list(rows):
        due = lost_proposal_due(sent_at)
        if due > now or await _dismissed(session, deal, sent_at):
            continue
        owner = await staff.approver_for(session, deal)
        session.add(
            Task(
                deal_id=deal.id,
                kind="lost_proposal",
                assigned_user_id=owner.id,
                due_at=now,
                payload={"lost_reason": "no_response_postponed", "quote_sent_at": sent_at.isoformat()},
            )
        )
        await session.flush()
        await record(
            session,
            Actor.system("lost_proposal"),
            "deal.lost_proposed",
            "deal",
            deal.id,
            timeline=Timeline(
                "lost_proposal",
                f"No reply after the last follow-up: LOST (no response) proposed to {owner.full_name}",
                deal.id,
                deal.primary_contact_id,
            ),
        )
        made += 1
    return made
