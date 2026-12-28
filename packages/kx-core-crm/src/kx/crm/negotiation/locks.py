"""When the price and the order may be discussed (§5, §7A.1), and when the order is locked.

19 Dec (Hamthan): after the buyer's yes the final quotation waits for the salesperson and the order is locked.
28 Dec (fix.md 28, decision 14): it stays locked until the buyer clearly asks for a change of it; then the
waiting quotation is stopped, or the deal goes back to NEGOTIATION when the final quotation went out already.
Price talk after the yes opens nothing: that is the salesperson's.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.core.errors import RuleViolation
from kx.crm._shared.journal import Actor
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, QuoteVersion
from kx.crm.quotes import api as quotes

FALLBACK_STAGES: Final = (DealStage.QUOTATION, DealStage.NEGOTIATION)
FINAL_PENDING: Final = ("draft", "pending_approval", "overdue")
_AGREED_AGAIN: Final = "the buyer changed the order after their yes"


def ensure_discussed(deal: Deal) -> None:
    """§5 / §7A.1 (4 Dec audit): the price is negotiated and agreed only while the quote is discussed
    (QUOTATION or NEGOTIATION). After the final quote (READY_TO_CLOSE, PAYMENT) a new price or a second final
    quote would supersede the approved final the order is made from."""
    if (stage := DealStage(deal.stage)) not in FALLBACK_STAGES:
        raise RuleViolation(
            f"the price is discussed in QUOTATION or NEGOTIATION; the deal is {stage}", reason="stage"
        )


async def final_pending(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """The final quote waiting for Approval 2, else None."""
    latest = await quotes.latest_version(session, deal_id)
    if latest is not None and latest.kind == "final" and latest.status in FINAL_PENDING:
        return latest
    return None


async def locked(session: AsyncSession, deal: Deal) -> bool:
    """The buyer said yes: the final quote waits for Approval 2, is on its way, or was sent
    (READY_TO_CLOSE)."""
    if DealStage(deal.stage) is DealStage.READY_TO_CLOSE:
        return True
    latest = await quotes.latest_version(session, deal.id)
    return latest is not None and latest.kind == "final" and latest.status in (*FINAL_PENDING, "approved")


async def ensure_not_locked(session: AsyncSession, deal: Deal) -> None:
    """No new price round and no second agreement while the final quote waits for Approval 2."""
    if await locked(session, deal):
        raise RuleViolation("the buyer agreed to this order already: it is locked", reason="order_locked")


async def open_again(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> str:
    """The buyer asked for a change of the order they had agreed to. Returns what happened to the final
    quotation, in staff words."""
    now = deps.now()
    deal.order_check = None  # their yes was to the order before this change
    if DealStage(deal.stage) is DealStage.READY_TO_CLOSE:
        await deal_svc.move_stage(
            session, deal, DealStage.NEGOTIATION, actor, now=now, reason=f"{_AGREED_AGAIN} (it was sent)"
        )
        return "The deal is back in Negotiation: a new final quotation follows once they say yes"
    latest = await quotes.latest_version(session, deal.id)
    assert latest is not None
    await quotes.take_back(session, deps, deal, latest, actor=actor, why=_AGREED_AGAIN)
    await change_requests.version_stopped(session, deal, latest.id, waits="buyer", now=now)
    return f"The final quotation (version {latest.version_no}) no longer waits for your approval"
