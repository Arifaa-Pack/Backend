"""#367 (26 Dec, Hamthan): "hide orders without a product from the pipeline, give no number until something is
saved, and close empty ones after 30 days."

Every chat needs a deal row before the AI reads its first message, so a visitor who only said hello leaves an
empty one. It is in the Visitors list (`service.only_a_visit`), or on the board once there is a name or a
contact detail (27 Dec); here the daily job closes it once nothing happened on it for 30 days. A visitor who
comes back later simply gets a new one."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor
from kx.crm.deals.service import asked_for_nothing, move_stage
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, TimelineEvent

log = get_logger(__name__)

EMPTY_FOR: Final = timedelta(days=30)
_BATCH: Final = 500


async def close_empty(session: AsyncSession, deps: CrmDeps) -> int:
    """Daily: chats opened by a visitor who never named a product, quiet for 30 days, become LOST. Nothing is
    sent to anyone, and they are in no report (not a lost deal)."""
    now = deps.now()
    since = now - EMPTY_FOR
    rows = await session.execute(
        select(Deal)
        .where(
            Deal.stage == DealStage.NEW.value,
            Deal.created_at < since,
            Deal.deleted_at.is_(None),
            asked_for_nothing(),
            ~exists().where(TimelineEvent.deal_id == Deal.id, TimelineEvent.at >= since),
        )
        .order_by(Deal.created_at)
        .limit(_BATCH)
        .with_for_update(of=Deal, skip_locked=True)
    )
    closed = 0
    for deal in list(rows.scalars()):
        await move_stage(
            session,
            deal,
            DealStage.LOST,
            Actor.system("empty_deals"),
            now=now,
            lost_reason="no_response_postponed",
            reason="no product named in 30 days",
        )
        closed += 1
    if closed:
        log.info("crm.empty_deals_closed", closed=closed)
    return closed
