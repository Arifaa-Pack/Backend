"""Reassign, MD takeover and hand-back (§9.4, §3, D5). Thin: kx.crm.assignment.service does the work."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm._shared import access
from kx.crm._shared.api_context import ApiContext, Manager, Staff
from kx.crm._shared.journal import Actor
from kx.crm._shared.schemas import DealDetail, ManualQuoteIn, QuoteCheckOut, QuoteVersionOut, ReassignIn
from kx.crm.assignment import service as assignment
from kx.crm.deals import api as deal_svc
from kx.crm.deals.api import deal_detail
from kx.crm.quotes import api as quotes


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(prefix="/deals", tags=["deals"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.post("/{deal_id}/reassign", response_model=DealDetail)
    async def reassign(deal_id: uuid.UUID, body: ReassignIn, s: Session, p: Manager) -> DealDetail:
        """§9.4: the manager or MD reassigns; both salespersons are notified, pending items follow."""
        return await deal_detail(s, await assignment.reassign(s, deps, deal_id, body.user_id, p))

    @r.post("/{deal_id}/takeover", response_model=DealDetail)
    async def take_over(deal_id: uuid.UUID, s: Session, p: Manager) -> DealDetail:
        """§3: the MD (or, #168 16 Dec, the manager) takes the deal over; the salesperson is read-only until
        hand-back."""
        return await deal_detail(s, await assignment.take_over(s, deps, deal_id, p))

    @r.post("/{deal_id}/handback", response_model=DealDetail)
    async def hand_back(deal_id: uuid.UUID, s: Session, p: Manager) -> DealDetail:
        """End an MD or manager takeover: the salesperson can edit and approve again (§3). The person who took
        it over hands it back, or the MD."""
        return await deal_detail(s, await assignment.hand_back(s, deps, deal_id, p))

    def lines_of(body: ManualQuoteIn) -> list[quotes.ManualLine]:
        return [
            quotes.ManualLine(
                x.description, x.quantity, x.unit_price, x.unit, x.product_id, x.pieces_per_unit
            )
            for x in body.lines
        ]

    @r.post("/{deal_id}/quotes/manual", response_model=QuoteVersionOut, status_code=201)
    async def manual_quote(deal_id: uuid.UUID, body: ManualQuoteIn, s: Session, p: Staff) -> QuoteVersionOut:
        """D8 / §23 scenario 5: a quote priced by hand by the salesperson, then approved as usual. 28 Dec:
        with its delivery terms, place and freight; `manager_step` in the answer says when the manager
        approves it first, and why. `unchanged`: the quotation that waits says exactly this already, nothing
        new was made. 409 `old_version`: another version was made since `base_version_id`. 422 `no_changes`:
        the buyer has exactly this quotation, or it was sent back like this. 422 `delivery_time_no_date`."""
        await access.check_edit(s, p, await deal_svc.get_deal(s, deal_id, lock=True))
        before = await quotes.newest_version(s, deal_id)
        terms = body.terms()
        version = await quotes.manual_quote(
            s,
            deps,
            deal_id,
            lines_of(body),
            delivery_time_text=terms.delivery_time_text,
            buyer_note=terms.buyer_note,
            terms=terms,
            actor=Actor.user(p),
        )
        return await quotes.version_made(s, version, before)

    @r.post("/{deal_id}/quotes/manual/check", response_model=QuoteCheckOut)
    async def check_manual_quote(
        deal_id: uuid.UUID, body: ManualQuoteIn, s: Session, p: Staff
    ) -> QuoteCheckOut:
        """28 Dec: what this manual quotation would say, and whether the manager has to approve it first and
        why (`needs_manager`, `reason_text`: no catalogue price for this item, or a price below the minimum),
        so the form tells the salesperson before it is sent. Nothing is saved; the same refusals."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_edit(s, p, deal)
        return await quotes.check_manual(s, deps, deal, lines_of(body), body.terms())

    return r
