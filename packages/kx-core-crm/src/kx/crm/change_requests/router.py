"""Change-request inbox and card actions (§13.2 quick actions, §20 "My inbox"). Thin: services do the work."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import ColumnElement, Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role
from kx.core.db import get_or_404
from kx.crm._shared import access
from kx.crm._shared.api_context import ApiContext, Staff
from kx.crm._shared.journal import Actor
from kx.crm._shared.schemas import (
    AnswerIn,
    AskManagerIn,
    ChangeRequestOut,
    DeclineIn,
    QuoteEditsIn,
    QuoteVersionOut,
    ResolveIn,
)
from kx.crm.change_requests import service as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deals.api import visible_to
from kx.crm.models import ChangeRequest, Deal
from kx.crm.quotes import api as quotes


async def _cards(s: AsyncSession, rows: list[ChangeRequest]) -> list[ChangeRequestOut]:
    """BE-23: each card with its buyer's name and company (one query for the page)."""
    buyers = await deal_svc.buyers_by_deal(s, [c.deal_id for c in rows])
    return [ChangeRequestOut.model_validate(c).model_copy(update=buyers.get(c.deal_id, {})) for c in rows]


class RequestCounts(BaseModel):
    """BE-21: the totals of the requests list with its filters."""

    open: int
    closed: int


def _status(status: Literal["open", "closed"]) -> ColumnElement[bool]:
    open_ = change_requests.OPEN
    return ChangeRequest.status.in_(open_) if status == "open" else ChangeRequest.status.not_in(open_)


class RequestFilter:
    """BE-22 (19 Dec): the list's filters, shared by the list and its counts (BE-21), with the visibility."""

    def __init__(
        self,
        deal_id: uuid.UUID | None = None,
        type: str | None = None,
        assigned_to: uuid.UUID | None = None,
        escalated: bool | None = None,
        q: Annotated[str | None, Query(max_length=200)] = None,
    ) -> None:
        self.deal_id, self.type, self.assigned_to, self.escalated, self.q = (
            deal_id,
            type,
            assigned_to,
            escalated,
            q,
        )

    def apply[S: Select[Any]](self, stmt: S, p: Principal) -> S:
        # 27 Dec: the cards of a deleted deal wait with it (they come back when it is restored)
        stmt = stmt.where(ChangeRequest.deal_id.in_(select(Deal.id).where(Deal.deleted_at.is_(None))))
        if self.deal_id is not None:
            stmt = stmt.where(ChangeRequest.deal_id == self.deal_id)
        if self.type is not None:
            stmt = stmt.where(ChangeRequest.type == self.type)
        if self.assigned_to is not None:
            stmt = stmt.where(ChangeRequest.assigned_to == self.assigned_to)
        if self.escalated is not None:
            esc = ChangeRequest.escalated_at
            stmt = stmt.where(esc.is_not(None) if self.escalated else esc.is_(None))
        if self.q and self.q.strip():
            like = f"%{self.q.strip()}%"
            stmt = stmt.where(
                or_(ChangeRequest.buyer_text.ilike(like), ChangeRequest.buyer_text_en.ilike(like))
            )
        if p.role is Role.SALES:  # own + covered (§9.3)
            stmt = visible_to(stmt.join(Deal, Deal.id == ChangeRequest.deal_id), p)
        return stmt


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(prefix="/change-requests", tags=["change-requests"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.get("", response_model=list[ChangeRequestOut])
    async def inbox(
        s: Session,
        p: Staff,
        f: Annotated[RequestFilter, Depends()],
        *,
        status: Literal["open", "closed"] = "open",
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> list[ChangeRequestOut]:
        """Open cards with SLA timers, oldest due first. A salesperson sees the cards of their own deals.
        BE-22 (19 Dec): narrowed by `type`, `assigned_to`, `escalated` (true: escalated to the manager; false:
        not) and `q` (the buyer's words or their English translation); the same visibility. BE-21: the next
        page is `offset` (the number of cards already shown); `GET /change-requests/counts` gives the
        totals. The answer stays a list."""
        stmt = f.apply(select(ChangeRequest).where(_status(status)), p)
        stmt = stmt.order_by(ChangeRequest.sla_due_at, ChangeRequest.id).offset(offset).limit(limit)
        return await _cards(s, list((await s.execute(stmt)).scalars()))

    @r.get("/counts", response_model=RequestCounts)
    async def counts(s: Session, p: Staff, f: Annotated[RequestFilter, Depends()]) -> RequestCounts:
        """BE-21 (19 Dec): how many open and closed cards the list has with these filters (the same filters
        and visibility as the list), for the tab counts and the pager."""

        async def total(status: Literal["open", "closed"]) -> int:
            stmt = f.apply(select(func.count(ChangeRequest.id)).where(_status(status)), p)
            return int(await s.scalar(stmt) or 0)

        return RequestCounts(open=await total("open"), closed=await total("closed"))

    @r.get("/{cr_id}", response_model=ChangeRequestOut)
    async def card(cr_id: uuid.UUID, s: Session, p: Staff) -> ChangeRequestOut:
        """§13 change request card: what the buyer asked (their words), current vs requested values, SLA."""
        cr = await get_or_404(s, ChangeRequest, cr_id, f"change request {cr_id} not found")
        await access.check_view(s, p, await deal_svc.get_deal(s, cr.deal_id))
        return (await _cards(s, [cr]))[0]

    @r.post("/{cr_id}/start", response_model=ChangeRequestOut)
    async def start(cr_id: uuid.UUID, s: Session, p: Staff) -> ChangeRequestOut:
        """Take the change request (starts work; the SLA keeps running)."""
        return ChangeRequestOut.model_validate(await change_requests.start(s, deps, cr_id, p))

    @r.post("/{cr_id}/revise", response_model=QuoteVersionOut, status_code=201)
    async def revise(cr_id: uuid.UUID, body: QuoteEditsIn, s: Session, p: Staff) -> QuoteVersionOut:
        """ "Revise quote": a new version with the edits; approving it resolves the card (§13.3-4). 422
        `question_needs_answer`: a buyer's question is answered (`/answer`) or declined (#376)."""
        cr = await get_or_404(s, ChangeRequest, cr_id, f"change request {cr_id} not found")
        await access.check_edit(s, p, await deal_svc.get_deal(s, cr.deal_id))
        edits = body.to_edits(note=body.note or f"Change request ({cr.type})")
        version = await quotes.revise_quote(s, deps, cr.deal_id, edits, Actor.user(p))
        await change_requests.link_revision(s, deps, cr_id, version.id, p)
        return QuoteVersionOut.model_validate(version)

    @r.post("/{cr_id}/resolve", response_model=ChangeRequestOut)
    async def resolve(cr_id: uuid.UUID, body: ResolveIn, s: Session, p: Staff) -> ChangeRequestOut:
        """Close the change request as done: §13.4 "Resolved (new version sent)", so `version_id` is a version
        approved and sent after the request (422 `no_new_version` otherwise). Approving the revision made with
        "Revise quote" resolves the card by itself; a request that needs no new quote is answered
        (`/answer`) or declined."""
        return ChangeRequestOut.model_validate(
            await change_requests.resolve(s, deps, cr_id, body.version_id, p)
        )

    @r.post("/{cr_id}/answer", response_model=ChangeRequestOut)
    async def answer(cr_id: uuid.UUID, body: AnswerIn, s: Session, p: Staff) -> ChangeRequestOut:
        """#376: answer the buyer's question (a card of type `question`, or any request that needs no new
        quotation). The AI passes the answer on to the buyer, unless `tell_buyer` is false, and the card is
        resolved. 422 `price_in_answer`: a price goes on a quotation. 422 `needs_revision` (27 Dec): a price,
        quantity or product request ends with "Revise quote" or "Decline". 422 `not_in_catalogue` (27 Dec):
        the answer names an item code that is not for sale in the catalogue (`fields`: the codes)."""
        return ChangeRequestOut.model_validate(
            await change_requests.answer(s, deps, cr_id, body.answer, p, tell_buyer=body.tell_buyer)
        )

    @r.post("/{cr_id}/ask-manager", response_model=ChangeRequestOut)
    async def ask_manager(cr_id: uuid.UUID, body: AskManagerIn, s: Session, p: Staff) -> ChangeRequestOut:
        """27 Dec: the salesperson asks the manager for help on an open request (otherwise the manager hears
        of it after 2 working hours without an answer). The card stays open; either of them answers, revises
        or declines it. 409 `already_escalated`: the manager was told already."""
        return ChangeRequestOut.model_validate(
            await change_requests.ask_manager(s, deps, cr_id, body.note, p)
        )

    @r.post("/{cr_id}/decline", response_model=ChangeRequestOut)
    async def decline(cr_id: uuid.UUID, body: DeclineIn, s: Session, p: Staff) -> ChangeRequestOut:
        """Decline the change request with a reason the buyer is told."""
        return ChangeRequestOut.model_validate(await change_requests.decline(s, deps, cr_id, body.reason, p))

    return r
