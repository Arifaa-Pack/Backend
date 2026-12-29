"""The system moves a deal to QUALIFIED, not the AI (28 Dec, Hamthan, fix.md 45).

Everything the quotation of deal 097 needed was on file at 18:46, and the deal stayed in New: only the AI
could move it, by calling a check of its own, and it never did. "The system never forgets, and it gives the
same result every time." So every save looks at the whole list (`rules.missing_fields`), whoever made it:
the AI, the Telegram link, a colleague in the CRM.

* `after_save`: nothing is missing, so the deal moves and its quotation is prepared (`jobs`: a draft for
  approval, or the "Pricing needed" task). A name, phone, email or channel belongs to the buyer, so all their
  deals that still wait are looked at (`service.lock_waiting`).
* `report`: the list cannot be completed (a custom product, a detail the buyer will not give). Only the AI
  can read that from their words; the salesperson then prices it by hand and sees what is missing.

A person may still move a deal by hand with less (#103), and a deal entered by hand stays with its
salesperson.
"""

from __future__ import annotations

import uuid
from typing import Final

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage, QualifyResult
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor
from kx.crm.assignment import api as assignment
from kx.crm.deals import service as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import ChangeRequest, Deal
from kx.crm.quotes import api as quotes
from kx.crm.rules import in_words, missing_fields, missing_for_a_person

log = get_logger(__name__)
SYSTEM: Final = Actor.system("qualification")
_ASSIGNMENT: Final = Actor.system("assignment")


async def after_save(session: AsyncSession, deps: CrmDeps, deal: Deal, *, reordered: bool = False) -> bool:
    """A detail of this deal or of its buyer was saved; the caller holds the deal row. True when the deal
    moved or its first quotation was drafted now. `reordered`: the save changed what they order."""
    if deal.deleted_at is not None or deal.opted_out_at is not None:  # §8.1: after a stop nothing starts
        return False
    await session.flush()
    stage = DealStage(deal.stage)
    if stage is DealStage.NEW:
        return await _move(session, deps, deal)
    if stage is DealStage.QUALIFIED and (
        reordered or deal.qualification == "basic" or not await _with_a_person(session, deal)
    ):
        return await _first_quotation(session, deps, deal)
    return False


async def _with_a_person(session: AsyncSession, deal: Deal) -> bool:
    """Our team prices it: the "Pricing needed" task, or an open request (no price for the quantity). A
    complete deal with neither and no quotation is one whose draft failed or never started: it stood still
    until somebody pressed "Request quote" (29 Dec)."""
    if await deal_svc.for_a_person(session, deal):
        return True
    still_open = ChangeRequest.status.in_(("open", "in_progress"))
    return bool(await session.scalar(select(exists().where(ChangeRequest.deal_id == deal.id, still_open))))


async def order_saved(
    session: AsyncSession, deps: CrmDeps, deal: Deal, before: quotes.OrderFacts, actor: Actor
) -> bool:
    """A product line was saved (`before`: the order as it was): a quotation that waits for approval follows
    it (#368), then `after_save`."""
    await quotes.follow_order(session, deps, deal, before, actor)
    after = await quotes.order_facts(session, deal.id)
    return await after_save(session, deps, deal, reordered=after != before)


async def _move(session: AsyncSession, deps: CrmDeps, deal: Deal) -> bool:
    result = await deal_svc.try_qualify(session, deal, SYSTEM, deps.now())
    if result.qualified:
        await assignment.settle_at_qualification(session, deps, deal, _ASSIGNMENT)  # §5 step 4
        log.info("deal.qualified_by_itself", deal_ref=str(deal.id))
    return result.qualified


async def _first_quotation(session: AsyncSession, deps: CrmDeps, deal: Deal) -> bool:
    """A deal already QUALIFIED that has no quotation yet: a person or the AI's report moved it with a detail
    missing, or the buyer changed what they order. Once nothing is missing it is quoted like any other."""
    if deal.source == deal_svc.MANUAL or await deal_svc.missing_for(session, deal):
        return False
    if await quotes.latest_version(session, deal.id) is not None:
        return False
    deal.qualification = "full"
    version = await quotes.draft_first_quote(session, deps, deal.id, SYSTEM)
    if version is None:
        return False
    await quotes.pricing_done(session, deal.id, now=deps.now())  # nobody has to price it by hand any more
    return True


async def report(session: AsyncSession, deps: CrmDeps, deal: Deal, why: str, actor: Actor) -> QualifyResult:
    """The AI says why the rest will not come. With a product and a phone or an email the deal moves as it is,
    and the salesperson gets the "Pricing needed" task with that reason and what is missing. Without them, or
    once it is quoted, nothing changes; `missing_fields` then says what the AI asks for first. A complete
    order waits for nobody: it is quoted like any other, and the approver finds the reason in its history."""
    said = why.strip().rstrip(".")
    facts = await deal_svc.qualification_facts(session, deal)
    stage = DealStage(deal.stage)
    needs = missing_for_a_person(facts)
    quoted = stage not in (DealStage.NEW, DealStage.QUALIFIED) or (
        await quotes.latest_version(session, deal.id) is not None
    )
    if needs or quoted:
        return QualifyResult(qualified=quoted, missing_fields=needs)
    missing = missing_fields(facts)
    if not missing:  # a task for a person would only hold its quotation back
        await deal_svc.add_note(session, deal, "note", f"The AI reported: {said}.", actor)
        await after_save(session, deps, deal)
        return QualifyResult(qualified=True, missing_fields=(), level="full")
    told = f"{said}. Still missing: {in_words(missing)}."
    await quotes.pricing_needed(session, deps, deal.id, told, actor)
    if stage is DealStage.NEW:
        reported = f"the AI reported: {said}"
        await deal_svc.try_qualify(session, deal, SYSTEM, deps.now(), accept_basic=True, why=reported)
        await assignment.settle_at_qualification(session, deps, deal, _ASSIGNMENT)
    return QualifyResult(qualified=True, missing_fields=missing, level="basic")


async def others_waiting(session: AsyncSession, deal_id: uuid.UUID) -> list[uuid.UUID]:
    """The same buyer's other deals that wait for a detail."""
    buyer = select(Deal.primary_contact_id).where(Deal.id == deal_id).scalar_subquery()
    stmt = select(Deal.id).where(
        Deal.primary_contact_id == buyer, Deal.id != deal_id, deal_svc.waits_for_details()
    )
    return list((await session.execute(stmt.order_by(Deal.id))).scalars())
