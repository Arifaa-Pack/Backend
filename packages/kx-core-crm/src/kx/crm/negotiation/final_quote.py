"""#138: the staff make the final quote (CRM-09, decided 3 Dec by the client).

When the AI does not make the final quote, alert the staff; they make it themselves, as the worst case only.
SRS §14 step 10 (the AI drafts it when the buyer agrees in the chat) stays the normal path.
"""

from __future__ import annotations

import uuid
from typing import Final, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.errors import RuleViolation
from kx.core.event_payloads import StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, QuoteVersion, Task
from kx.crm.negotiation.locks import FALLBACK_STAGES, FINAL_PENDING
from kx.crm.negotiation.reviews import open_task
from kx.crm.negotiation.summary import agree
from kx.crm.quotes import api as quotes

FINAL_QUOTE_TASK: Final = "final_quote_needed"
NoAnswerWhy = Literal["unverified_email", "taken_over", "ai_off"]
_NO_ANSWER: Final[dict[str, str]] = {
    "unverified_email": "the e-mail failed the sender checks, so the AI does not answer it",
    "taken_over": "a person took that channel over, so the AI is quiet there",
    "ai_off": "the AI is switched off",
}


async def fallback_quote(session: AsyncSession, deal: Deal) -> QuoteVersion | None:
    """The sent quote a staff member may turn into the final quote: the deal is in QUOTATION or NEGOTIATION
    and the buyer has it, with no newer one in the making. None otherwise."""
    return await _they_have(session, deal) if DealStage(deal.stage) in FALLBACK_STAGES else None


async def _they_have(session: AsyncSession, deal: Deal) -> QuoteVersion | None:
    """29 Dec: the newest version may have been stopped or rejected before it reached the buyer (they changed
    the order, the manager said no to a price): then the one before it still counts."""
    newest = await quotes.newest_version(session, deal.id)
    if newest is not None and newest.status == "rejected":
        return await quotes.with_buyer(session, deal.id)
    return newest if newest is not None and newest.status == "sent" else None


async def staff_final_quote(
    session: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, *, actor: Actor, note: str | None = None
) -> QuoteVersion:
    """#138 (CRM-09): the buyer agreed where the AI could not make the final quote (on the phone, on a channel
    a person took over, by an e-mail whose sender could not be verified). The deal's salesperson, the manager
    or the MD makes it as the AI does (`summary.agree`), so the final version (the order as it is discussed
    now at our current price, never a price typed here) and Approval 2 (MFA) are exactly the AI's; a different
    price goes through Revise (Approval 1) first. Recorded as a staff fallback in the audit and the timeline.
    Idempotent: a final version already waiting for Approval 2 (a double click, or the AI's own) is returned,
    never a second one."""
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    pending = await quotes.latest_version(session, deal.id)
    if pending is not None and pending.kind == "final" and pending.status in FINAL_PENDING:
        return pending
    latest = await _they_have(session, deal)
    stage = DealStage(deal.stage)
    # #319 (16 Dec): a deal whose quote is drafted but not sent is still QUALIFIED; say what is missing
    if stage in (DealStage.QUALIFIED, *FALLBACK_STAGES) and latest is None:
        raise RuleViolation(
            "the latest quote version has not been sent to the buyer: approve and send it first",
            reason="quote_not_sent",
        )
    if stage not in FALLBACK_STAGES or latest is None:
        raise RuleViolation(
            "a final quote is made only in QUOTATION or NEGOTIATION, after a quote was sent "
            f"(stage is {stage})",
            reason="stage",
        )
    order = await quotes.order_now(session, deps, deal, latest)
    version = await agree(session, deps, deal, order, actor=actor, confirmed_at=None)
    text = (note or "").strip()[:1000] or None
    await record(
        session,
        actor,
        "negotiation.staff_final_quote",
        "deal",
        deal.id,
        after={"fallback": "staff", "version_id": version.id, "from_version_id": latest.id, "note": text},
        timeline=Timeline(
            "final_quote",
            f"Final quote v{version.version_no} made by staff (staff fallback, #138); Approval 2 follows"
            + (f". Note: {text[:300]}" if text else ""),
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return version


async def final_quote_needed(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    why: NoAnswerWhy,
    channel: str | None,
    text: str,
    actor: Actor,
) -> Task | None:
    """#138 (decided 3 Dec): the buyer wrote on a deal whose quote was sent and the AI does not answer
    (`why`), so nobody would notice an acceptance. The deal's salesperson gets ONE open `final_quote_needed`
    task (in the inbox, counted in "waiting for me") and a staff notice: if the buyer accepted, they make the
    final quote themselves (`staff_final_quote`). A chatty buyer is one task and one notice; the task closes
    when a final version exists. Nothing after an opt-out (no quote may go to that buyer, §8.1). 28 Dec
    (fix.md 11): not while a request is open: the AI answers then, a few seconds later."""
    if deal.opted_out_at is not None or await fallback_quote(session, deal) is None:
        return None
    if (existing := await open_task(session, deal, FINAL_QUOTE_TASK)) is not None:
        return existing
    s = await deps.settings.get(session)
    owner = await staff.approver_for(session, deal)
    task = Task(
        deal_id=deal.id,
        kind=FINAL_QUOTE_TASK,
        assigned_user_id=owner.id,
        due_at=s.alert_window().add_open_minutes(deps.now(), s.change_request_sla_working_hours * 60),
        payload={"reason": why, "channel": channel, "message": text.strip()[:300]},
    )
    session.add(task)
    await session.flush()
    on = f" on {channel}" if channel else ""
    notice = (
        f"Deal {deal.number}: the buyer wrote{on} after the quote was sent and the AI did not answer "
        f"({_NO_ANSWER[why]}). If the buyer accepted, make the final quote on the deal page; Approval 2 "
        "follows as usual."
    )
    await record(
        session,
        actor,
        "deal.final_quote_needed",
        "deal",
        deal.id,
        after={"task_id": task.id, "reason": why, "channel": channel},
        timeline=Timeline(
            "final_quote_needed",
            notice,
            deal.id,
            None if why == "unverified_email" else deal.primary_contact_id,  # M8: never linked by address
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=notice,
                key=f"final-quote-needed:{task.id}",
            ),
        ),
    )
    return task
