"""Who may act on a deal (the SRS §3, D1, D2, D5). Pure checks on loaded rows.

* Approve and send quotes: the deal's salesperson, the manager (any deal) and the MD, the master user, on
  any deal (D70, #105, 1 Dec; before: only on its own takeover). A price below the tier minimum needs a
  `special_price` the manager or the MD approves (D3, #14).
* MD takeover: the salesperson keeps view access but cannot edit or approve until hand-back (§3).
* A salesperson works on their own deals only (§3 "the salesperson sees their own").
* Every approval needs a person signed in with MFA (`require_human_mfa` at the route, again here).
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role
from kx.core.errors import Conflict, Forbidden, NotFound
from kx.crm._shared import staff
from kx.crm.models import Approval, Deal

TAKEN_OVER = "the MD has taken over this deal: you can view it until it is handed back"


def _mine(p: Principal, deal: Deal, covering: uuid.UUID | None) -> bool:
    """The salesperson's own deal, or one they cover for an away colleague (§9.3)."""
    return p.user_id is not None and p.user_id in (deal.owner_user_id, covering)


def _not_yours(deal: Deal) -> Forbidden:
    """19 Dec final live test: a NEW deal has no salesperson until it is qualified (assignment, §9), and the
    refusal said "assigned to another salesperson"; it now says why, with a reason a screen can use."""
    if deal.owner_user_id is None:
        return Forbidden(
            "this deal has no salesperson yet: it is assigned when it is qualified; the manager or the MD "
            "can open it now",
            reason="not_assigned",
        )
    return Forbidden("this deal is assigned to another salesperson", reason="other_salesperson")


def ensure_can_edit(p: Principal, deal: Deal, *, covering: uuid.UUID | None = None) -> None:
    """Edits by staff (quotes, requirement, stage, change requests). 403 for the owner during a takeover.
    L4 (security review 19 Nov): Admin / IT runs users, settings, catalogue and prices (§3), not deals: it may
    view a deal but never quote, move, price or record anything on one."""
    if p.role is Role.ADMIN:
        raise Forbidden("Admin / IT accounts can view deals but not work on them")
    if deal.deleted_at is not None:  # 4 Dec: restore it first (deleted-items list)
        raise Conflict("this deal is deleted: a manager or the MD restores it first", reason="deleted")
    if p.role is Role.SALES:
        if deal.taken_over_by is not None:
            raise Forbidden(TAKEN_OVER)
        if not _mine(p, deal, covering):
            raise _not_yours(deal)


def ensure_can_view(p: Principal, deal: Deal, *, covering: uuid.UUID | None = None) -> None:
    """§3: the salesperson sees their own deals (also while the MD has taken one over); others see all. 4 Dec:
    a deleted deal is seen only by the manager and the MD (in the deleted-items list)."""
    if deal.deleted_at is not None and not p.has(Role.MANAGER):
        raise NotFound("deal not found")
    if p.role is Role.SALES and not _mine(p, deal, covering):
        raise _not_yours(deal)


async def check_edit(session: AsyncSession, p: Principal, deal: Deal) -> None:
    covering = await staff.covering_user(session, deal) if p.role is Role.SALES else None
    ensure_can_edit(p, deal, covering=covering)


async def check_contact_buyer(session: AsyncSession, p: Principal, deal: Deal) -> None:
    """§14 / WP17: who may write to or call the buyer from the CRM: the deal's salesperson (or the colleague
    covering them), the manager, and the MD (the master user, #105: no takeover needed). Admin / IT never
    talks to buyers."""
    if p.role is Role.ADMIN:
        raise Forbidden("admin accounts do not contact buyers")
    await check_edit(session, p, deal)


async def check_view(session: AsyncSession, p: Principal, deal: Deal) -> None:
    covering = await staff.covering_user(session, deal) if p.role is Role.SALES else None
    ensure_can_view(p, deal, covering=covering)


def _md_on_takeover(p: Principal, deal: Deal) -> bool:
    return p.role is Role.MD and deal.taken_over_by is not None and deal.taken_over_by == p.user_id


def ensure_can_approve(
    p: Principal, deal: Deal, approval: Approval, *, covering: uuid.UUID | None = None
) -> None:
    """D1 / §3 "Approve and send quotes", D3 special price, plus the optional MD value limit."""
    if not p.is_human or not p.mfa:
        raise Forbidden("approvals need a person signed in with MFA")
    if p.role is Role.MD:  # D70 (#105): the master user approves anything, a special price included
        return
    if approval.kind == "special_price":  # D3: below the minimum -> the manager (or the MD, above)
        if p.role is Role.MANAGER:
            return
        raise Forbidden("a price below the minimum needs the manager's or the MD's approval")
    if approval.required_role == "md" and deal.taken_over_by is None:
        # approval.md_value_limit_aed is set and the quote is above it (off in v1 by default)
        raise Forbidden("this quote is above the MD value limit: the MD approves it")
    match p.role:
        case Role.MANAGER:
            return  # D1: the manager may approve any deal
        case Role.SALES:
            ensure_can_edit(p, deal, covering=covering)
            return
        case _:
            raise Forbidden("approvals are for the deal's salesperson, the manager or the MD on takeover")
