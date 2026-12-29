"""What the deal screens read, below the routes: the deal detail card and who may see which deal (§3, §9.3).

Moved unchanged out of `router.py` (19 Nov) because other slices use them (records, reports, change
requests, assignment) and slice code may not depend on a router (ADR-0001 rule 4).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role
from kx.crm._shared.schemas import CompanyRef, ContactOut, DealDetail, DealSummary, RequirementOut
from kx.crm.deals import identity, takeover
from kx.crm.deals import service as deal_svc
from kx.crm.models import Company, Contact, Deal, User


async def deal_detail(s: AsyncSession, deal: Deal) -> DealDetail:
    contact = await deal_svc.contact_of(s, deal)
    reqs = await deal_svc.requirements_of(s, deal.id)
    company = await s.get(Company, contact.company_id) if contact.company_id else None
    saved = await s.get(Contact, contact.same_as_id) if contact.same_as_id is not None else None
    same_as = identity.saved_buyer_ref(contact, saved)
    return DealDetail.model_validate(
        {
            **DealSummary.model_validate(deal).model_dump(),
            **identity.buyer_fields(contact),  # #180: the buyer first, with #179's double tick
            "same_as": same_as,  # 28 Dec: the saved buyer this visitor may be
            # CRM-15 (§20 item 4 "buyer and company"): the company's name with the contact
            "contact": ContactOut.model_validate(contact).model_copy(
                update={
                    "company": CompanyRef.model_validate(company) if company else None,
                    "confirmed": identity.is_confirmed(contact),
                    "same_as": same_as,
                }
            ),
            "requirements": [RequirementOut.model_validate(x) for x in reqs],
            "missing_fields": list(await deal_svc.missing_for(s, deal)),
            "lost_reason": deal.lost_reason,
            "lost_note": deal.lost_note,
            "ai_summary": deal.ai_summary,
            "ai_summary_at": deal.ai_summary_at,
            "personal_contact_shared_at": deal.personal_contact_shared_at,
            "followups_paused_at": deal.followups_paused_at,
            "auto_refresh_quote": deal.auto_refresh_quote,
            "taken_over_channels": [t.channel for t in await takeover.taken_over(s, deal)],
            "open_request": await takeover.open_request(s, deal),
            "qualification": deal.qualification,
            "next_stages": await deal_svc.next_stages_of(s, deal),
            # #320 / #327: the "Quotation in progress" badge
            "quotation_in_progress": deal.id in await deal_svc.quotation_in_progress(s, [deal.id]),
            "manager_approval": (await deal_svc.manager_approvals(s, [deal.id])).get(deal.id),
            "products": (await deal_svc.products_of(s, [deal.id])).get(deal.id, []),  # #180
        }
    )


def visible_to[S: Select[Any]](stmt: S, p: Principal) -> S:
    """§3 "the salesperson sees their own; the manager and MD see all": a salesperson's lists show their
    own deals plus those of an away colleague they cover as backup (§9.3)."""
    stmt = stmt.where(Deal.deleted_at.is_(None))  # 4 Dec: a deleted deal is in the deleted-items list only
    if p.role is not Role.SALES:
        return stmt
    covered = select(User.id).where(User.is_away.is_(True), User.backup_user_id == p.user_id)
    return stmt.where(or_(Deal.owner_user_id == p.user_id, Deal.owner_user_id.in_(covered)))
