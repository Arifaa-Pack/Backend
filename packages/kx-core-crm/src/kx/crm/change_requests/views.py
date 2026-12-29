"""28 Dec (fix.md 4, 5, 32): a request as the CRM shows it, on the Requests page, in the Inbox and on the
deal.

One title everywhere, who acts next, the quotation that is prepared behind it, and what the signed-in person
may do about it (`actions`), so every screen has the same buttons. The server checks each of them again.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from typing import Final

from sqlalchemy import ColumnElement, and_, cast, exists, func, select
from sqlalchemy.dialects.postgresql import JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core.auth import Principal, Role
from kx.core.errors import DomainError
from kx.crm._shared import access
from kx.crm._shared.schemas import ChangeRequestOut, RequestAction, RevisionBrief
from kx.crm.approvals import api as approvals
from kx.crm.change_requests.cards import OPEN, takes_a_quote, takes_an_answer, title
from kx.crm.deals import api as deal_svc
from kx.crm.models import Approval, ChangeRequest, Deal, Quote, QuoteVersion, User

_ANOTHER_CHANGE: Final = '$[*] ? (@.state == "open" && @.field != "quantity")'


def inside_a_price_request() -> ColumnElement[bool]:
    """fix.md 6: "300 per kg if I take 60 kg" is one request. The 60 kg are on the order too (a change that
    waits for the buyer's yes), and the price request says them already, so the list shows only that one."""
    price = aliased(ChangeRequest)
    asked = exists().where(
        price.deal_id == ChangeRequest.deal_id, price.type == "price", price.status.in_(OPEN)
    )
    more = func.jsonb_path_exists(ChangeRequest.fields, cast(_ANOTHER_CHANGE, JSONPATH))
    return and_(
        ChangeRequest.status.in_(OPEN),
        ChangeRequest.waits_for == "buyer",
        ~more,
        asked.correlate(ChangeRequest),
    )


async def cards_out(
    session: AsyncSession, p: Principal, rows: Sequence[ChangeRequest]
) -> list[ChangeRequestOut]:
    """The cards of a page, with their buyer (BE-23), title, quotation and buttons; one query for each."""
    buyers = await deal_svc.buyers_by_deal(session, [c.deal_id for c in rows])
    deals = {
        d.id: d
        for d in (await session.execute(select(Deal).where(Deal.id.in_({c.deal_id for c in rows})))).scalars()
    }
    prepared = await _prepared(session, [c.resolved_version_id for c in rows])
    handlers = {c.assigned_to for c in rows if c.assigned_to is not None}
    found_names = await session.execute(select(User.id, User.full_name).where(User.id.in_(handlers)))
    names = dict(found_names.tuples().all())
    out = []
    for cr in rows:
        deal = deals[cr.deal_id]
        found = prepared.get(cr.resolved_version_id) if cr.resolved_version_id is not None else None
        revision, approval = found if found is not None else (None, None)
        extra = {
            **buyers.get(cr.deal_id, {}),
            "title": title(cr),
            "assigned_to_name": names.get(cr.assigned_to) if cr.assigned_to is not None else None,
            "deal_number": deal.number,
            "revision": revision,
            "actions": _actions(p, deal, cr, approval),
        }
        out.append(ChangeRequestOut.model_validate(cr).model_copy(update=extra))
    return out


async def _prepared(
    session: AsyncSession, ids: Sequence[uuid.UUID | None]
) -> dict[uuid.UUID, tuple[RevisionBrief, Approval | None]]:
    """The quotations behind the cards, each with its open approval."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    found = await session.execute(
        select(QuoteVersion, Quote.number)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(QuoteVersion.id.in_(wanted))
    )
    waiting = await session.execute(
        select(Approval).where(Approval.quote_version_id.in_(wanted), Approval.status.in_(approvals.OPEN))
    )
    open_ = {a.quote_version_id: a for a in waiting.scalars()}
    out = {}
    for v, number in found.tuples():
        approval = open_.get(v.id)
        brief = RevisionBrief(
            version_id=v.id,
            version_no=v.version_no,
            quote_number=number,
            kind=v.kind,
            status=v.status,
            approval_id=None if approval is None else approval.id,
            approval_kind=None if approval is None else approval.kind,
        )
        out[v.id] = (brief, approval)
    return out


def _allowed(p: Principal, deal: Deal, approval: Approval | None = None) -> bool:
    """May this person work on the deal (or give this approval)? The page shows only deals they may see, so a
    salesperson is the owner or the one who covers for them. The second sign-in step is asked on the click."""
    person = replace(p, mfa=True)
    covering = p.user_id if p.role is Role.SALES else None
    try:
        if approval is not None:
            access.ensure_can_approve(person, deal, approval, covering=covering)
        else:
            access.ensure_can_edit(person, deal, covering=covering)
    except DomainError:
        return False
    return True


def _actions(p: Principal, deal: Deal, cr: ChangeRequest, approval: Approval | None) -> list[RequestAction]:
    if cr.status not in OPEN or not _allowed(p, deal):
        return []
    if cr.type == "price":  # only the manager or the MD (28 Dec, decision 4)
        if p.role not in (Role.MANAGER, Role.MD):
            return []
        if (cr.ask or {}).get("unit_price") is None:
            return ["offer_price", "decline_price"]
        return ["accept_price", "offer_price", "decline_price"]
    out: list[RequestAction] = []
    if cr.type == "question":
        if cr.ai_answer:
            out.append("confirm_answer")
        out.append("answer")
    else:
        if approval is not None and _allowed(p, deal, approval):
            out.append("approve")
        if takes_a_quote(cr):
            out.append("revise" if cr.quote_version_id is not None else "make_quotation")
        if cr.type != "delivery" and takes_an_answer(cr):
            out.append("answer")
    out.append("decline")
    if p.role is Role.SALES and cr.waits_for == "team" and cr.escalated_at is None:
        out.append("ask_manager")
    return out
