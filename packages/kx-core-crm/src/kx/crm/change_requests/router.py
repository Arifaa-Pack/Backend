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
from kx.crm._shared.api_context import ApiContext, HumanManager, Staff
from kx.crm._shared.journal import Actor
from kx.crm._shared.schemas import (
    AnswerIn,
    AskManagerIn,
    ChangeRequestOut,
    ConfirmAnswerIn,
    DeclineIn,
    PriceAnswerIn,
    QuoteEditsIn,
    QuoteVersionOut,
    ResolveIn,
)
from kx.crm.change_requests import prices
from kx.crm.change_requests import service as change_requests
from kx.crm.change_requests.cards import OPEN
from kx.crm.change_requests.views import cards_out, inside_a_price_request
from kx.crm.deals import api as deal_svc
from kx.crm.deals.api import visible_to
from kx.crm.models import ChangeRequest, Deal
from kx.crm.negotiation import api as negotiation
from kx.crm.quotes import api as quotes


class RequestCounts(BaseModel):
    """BE-21: the totals of the requests list with its filters."""

    open: int
    closed: int


def _status(status: Literal["open", "closed"]) -> ColumnElement[bool]:
    return ChangeRequest.status.in_(OPEN) if status == "open" else ChangeRequest.status.not_in(OPEN)


async def _card(s: AsyncSession, p: Principal, cr: ChangeRequest) -> ChangeRequestOut:
    return (await cards_out(s, p, [cr]))[0]


async def _price_request(s: AsyncSession, p: Principal, cr_id: uuid.UUID) -> ChangeRequest:
    """The price request with its deal locked first, as every price round does; a message of the buyer in the
    same second waits, and is then an answer to the new price."""
    cr = await get_or_404(s, ChangeRequest, cr_id, f"change request {cr_id} not found")
    await access.check_edit(s, p, await deal_svc.get_deal(s, cr.deal_id, lock=True))
    await s.refresh(cr)
    return cr


class RequestFilter:
    """BE-22 (19 Dec): the list's filters, shared by the list and its counts (BE-21), with the visibility."""

    def __init__(
        self,
        deal_id: uuid.UUID | None = None,
        type: str | None = None,
        assigned_to: uuid.UUID | None = None,
        escalated: bool | None = None,
        *,
        q: Annotated[str | None, Query(max_length=200)] = None,
        waits_for: Literal["team", "buyer", "approval"] | None = None,
    ) -> None:
        self.deal_id, self.type, self.assigned_to, self.escalated, self.q, self.waits_for = (
            deal_id,
            type,
            assigned_to,
            escalated,
            q,
            waits_for,
        )

    def apply[S: Select[Any]](self, stmt: S, p: Principal) -> S:
        # 27 Dec: the cards of a deleted deal wait with it (they come back when it is restored)
        stmt = stmt.where(ChangeRequest.deal_id.in_(select(Deal.id).where(Deal.deleted_at.is_(None))))
        stmt = stmt.where(~inside_a_price_request())
        if self.deal_id is not None:
            stmt = stmt.where(ChangeRequest.deal_id == self.deal_id)
        if self.type is not None:
            stmt = stmt.where(ChangeRequest.type == self.type)
        if self.assigned_to is not None:
            stmt = stmt.where(ChangeRequest.assigned_to == self.assigned_to)
        if self.waits_for is not None:
            stmt = stmt.where(ChangeRequest.waits_for == self.waits_for)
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
        """Open cards with SLA timers, oldest due first. A salesperson sees the cards of their own deals. 28
        Dec: a price below the minimum (`type` `price`) is here too; `waits_for` says who acts next (`team`,
        the buyer, or the approval of `revision`) and `actions` which buttons the signed-in person has. BE-22
        (19 Dec): narrowed by `type`, `assigned_to`, `escalated` (true: escalated to the manager; false: not),
        `waits_for` and `q` (the buyer's words or their English translation); the same visibility. BE-21: the
        next page is `offset` (the number of cards already shown); `GET /change-requests/counts` gives the
        totals. The answer stays a list."""
        stmt = f.apply(select(ChangeRequest).where(_status(status)), p)
        stmt = stmt.order_by(ChangeRequest.sla_due_at, ChangeRequest.id).offset(offset).limit(limit)
        return await cards_out(s, p, list((await s.execute(stmt)).scalars()))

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
        return await _card(s, p, cr)

    @r.post("/{cr_id}/start", response_model=ChangeRequestOut)
    async def start(cr_id: uuid.UUID, s: Session, p: Staff) -> ChangeRequestOut:
        """Take the change request (starts work; the SLA keeps running)."""
        return await _card(s, p, await change_requests.start(s, deps, cr_id, p))

    @r.post("/{cr_id}/revise", response_model=QuoteVersionOut, status_code=201)
    async def revise(cr_id: uuid.UUID, body: QuoteEditsIn, s: Session, p: Staff) -> QuoteVersionOut:
        """ "Revise quote": a new version with the edits; approving it resolves the card (§13.3-4). 422
        `question_needs_answer`: a buyer's question is answered (`/answer`) or declined (#376). 28 Dec: the
        same answers and refusals as `POST /deals/{id}/quotes/revise`."""
        cr = await get_or_404(s, ChangeRequest, cr_id, f"change request {cr_id} not found")
        await access.check_edit(s, p, await deal_svc.get_deal(s, cr.deal_id, lock=True))
        before = await quotes.newest_version(s, cr.deal_id)
        edits = body.to_edits(f"Change request ({cr.type})")
        version = await quotes.revise_quote(s, deps, cr.deal_id, edits, Actor.user(p))
        await change_requests.link_revision(s, deps, cr_id, version.id, p)
        return await quotes.version_made(s, version, before)

    @r.post("/{cr_id}/resolve", response_model=ChangeRequestOut)
    async def resolve(cr_id: uuid.UUID, body: ResolveIn, s: Session, p: Staff) -> ChangeRequestOut:
        """Close the change request as done: §13.4 "Resolved (new version sent)", so `version_id` is a version
        approved and sent after the request (422 `no_new_version` otherwise). Approving the revision made with
        "Revise quote" resolves the card by itself; a request that needs no new quote is answered
        (`/answer`) or declined."""
        return await _card(s, p, await change_requests.resolve(s, deps, cr_id, body.version_id, p))

    @r.post("/{cr_id}/answer", response_model=ChangeRequestOut)
    async def answer(cr_id: uuid.UUID, body: AnswerIn, s: Session, p: Staff) -> ChangeRequestOut:
        """#376: answer the buyer's question (a card of type `question`, or any request that needs no new
        quotation). The AI passes the answer on to the buyer, unless `tell_buyer` is false, and the card is
        resolved. 422 `price_in_answer`: a price goes on a quotation. 422 `needs_revision` (27 Dec): a price,
        quantity or product request ends with "Revise quote" or "Decline". 422 `not_in_catalogue` (27 Dec):
        the answer names an item code that is not for sale in the catalogue (`fields`: the codes)."""
        done = await change_requests.answer(s, deps, cr_id, body.answer, p, tell_buyer=body.tell_buyer)
        return await _card(s, p, done)

    @r.post("/{cr_id}/confirm", response_model=ChangeRequestOut)
    async def confirm(cr_id: uuid.UUID, body: ConfirmAnswerIn, s: Session, p: Staff) -> ChangeRequestOut:
        """28 Dec: "The answer is right": the AI answered the buyer's question at once from the product
        details (`ai_answer`) and the salesperson or the manager confirms it. The AI tells the buyer shortly
        that our team confirmed it, unless `tell_buyer` is false. 422 `no_ai_answer`: there is nothing to
        confirm, use `/answer`."""
        done = await change_requests.confirm_answer(s, deps, cr_id, p, tell_buyer=body.tell_buyer)
        return await _card(s, p, done)

    @r.post("/{cr_id}/price", response_model=ChangeRequestOut)
    async def answer_price(
        cr_id: uuid.UUID, body: PriceAnswerIn, s: Session, p: HumanManager
    ) -> ChangeRequestOut:
        """28 Dec: the manager or the MD (two-step sign-in) answers a price request: "Accept" (`accept` true,
        with the figures on the screen; 409 `ask_changed` when the buyer asked for another price meanwhile) or
        another price, for `quantity` when it is not the one discussed. The AI tells the buyer at once. 422
        `above_offer`: a special price is never above our current offer."""
        cr = await _price_request(s, p, cr_id)
        prices.ensure_answerable(cr, *((body.unit_price, body.quantity) if body.accept else ()))
        await negotiation.manager_offer(
            s, deps, cr.deal_id, body.unit_price, quantity=body.quantity, actor=Actor.user(p)
        )
        await s.refresh(cr)
        return await _card(s, p, cr)

    @r.post("/{cr_id}/price/decline", response_model=ChangeRequestOut)
    async def decline_price(
        cr_id: uuid.UUID, body: DeclineIn, s: Session, p: HumanManager
    ) -> ChangeRequestOut:
        """28 Dec: the manager or the MD (two-step sign-in) declines a price request. The AI tells the buyer
        at once, politely, and repeats our last valid offer. 422 `price_in_reason`: the reason may not name a
        price (use "Set another price")."""
        cr = await _price_request(s, p, cr_id)
        prices.ensure_answerable(cr)
        await negotiation.decline_special_price(s, deps, cr.deal_id, body.reason, actor=Actor.user(p))
        await s.refresh(cr)
        return await _card(s, p, cr)

    @r.post("/{cr_id}/ask-manager", response_model=ChangeRequestOut)
    async def ask_manager(cr_id: uuid.UUID, body: AskManagerIn, s: Session, p: Staff) -> ChangeRequestOut:
        """27 Dec: the salesperson asks the manager for help on an open request (otherwise the manager hears
        of it after 2 working hours without an answer). The card stays open; either of them answers, revises
        or declines it. 409 `already_escalated`: the manager was told already."""
        return await _card(s, p, await change_requests.ask_manager(s, deps, cr_id, body.note, p))

    @r.post("/{cr_id}/decline", response_model=ChangeRequestOut)
    async def decline(cr_id: uuid.UUID, body: DeclineIn, s: Session, p: Staff) -> ChangeRequestOut:
        """Decline the change request with a reason the buyer is told. 28 Dec: the enquiry says again what it
        said before the change, and a quotation prepared with it (`revision`) is stopped. 422 `price_request`:
        a price request has its own answer (`/price/decline`)."""
        return await _card(s, p, await change_requests.decline(s, deps, cr_id, body.reason, p))

    return r
