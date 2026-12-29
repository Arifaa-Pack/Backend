"""Deal routes for the team: pipeline list, detail, timeline, stage moves, AI takeover, payment, orders."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import Select, exists, func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Role
from kx.core.contracts import DealStage, DeliveryTerms, RequirementPatch
from kx.core.errors import Conflict, Forbidden, RuleViolation, problem_response
from kx.crm._shared import access
from kx.crm._shared.api_context import ApiContext, HumanManager, Manager, Staff
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.pagination import Page, decode_cursor, keyset, page_of
from kx.crm._shared.schemas import (
    AiToggleIn,
    BuyerCard,
    CompanyRef,
    DealDetail,
    DealSummary,
    FinalQuoteIn,
    ManagerOfferIn,
    ManualDealIn,
    QuoteCheckOut,
    QuoteEditsIn,
    QuoteFormOut,
    QuoteRefreshIn,
    QuoteVersionOut,
    SpecialPriceDeclineIn,
    StageMoveIn,
    TakeoverIn,
    TimelineOut,
)
from kx.crm.approvals import api as approvals
from kx.crm.assignment import api as assignment
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import followups, identity, qualify, takeover, visitors
from kx.crm.deals import service as deal_svc
from kx.crm.deals.views import deal_detail, visible_to
from kx.crm.models import (
    Approval,
    ChangeRequest,
    Company,
    Contact,
    Deal,
    DealRequirement,
    Product,
    Quote,
    QuoteVersion,
    TimelineEvent,
    User,
)
from kx.crm.negotiation import api as negotiation
from kx.crm.pricing import api as pricing
from kx.crm.quotes import api as quotes
from kx.crm.rules import OWN_ACTION_STAGES, STAGE_GATES


class RequirementIn(BaseModel):
    """4 Dec (CRUD): a deal line as staff enter or correct it."""

    product_sku: str | None = Field(default=None, max_length=200)
    product_text: str | None = Field(default=None, max_length=500)
    quantity: Decimal | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=40)  # pcs, kg ... ("units" = the item's ERP unit)
    units: Decimal | None = Field(default=None, gt=0)  # how many of the item's units (1 unit = 1*1000 PCS)
    application: str | None = Field(default=None, max_length=500)
    delivery_country: str | None = Field(default=None, min_length=2, max_length=2)
    delivery_city: str | None = Field(default=None, max_length=200)
    needed_by: date | None = None
    delivery_terms: DeliveryTerms | None = None  # #322: collect from Ajman, or deliver / ship
    # #284 (16 Dec): the salesperson's own shipping-carton size for this line (units per carton): recounted
    units_per_carton: int | None = Field(default=None, ge=1)

    def to_patch(self) -> RequirementPatch:
        fields = self.model_dump(exclude_unset=True, exclude={"units_per_carton"})
        return RequirementPatch.model_validate(fields)

    @property
    def emptied(self) -> frozenset[str]:
        """The details sent as null: the colleague took them off the line."""
        can = ("product_text", "application", "delivery_country", "delivery_city", "needed_by")
        return frozenset(f for f in can if f in self.model_fields_set and getattr(self, f) is None)


class DealFilters(BaseModel):
    """Query parameters of the §20.3 deals board."""

    stage: DealStage | None = None
    owner_user_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None  # #180: one buyer's deals
    company_id: uuid.UUID | None = None  # BE-13 (frontend, 19 Dec): one company's deals
    country: str | None = Field(default=None, min_length=2, max_length=2)
    product_id: uuid.UUID | None = None
    sku: str | None = None
    min_value_aed: Decimal | None = None
    max_value_aed: Decimal | None = None
    opted_out: bool | None = None
    # §7A.3 step 2 team board: deals nobody owns yet, and deals with an approval or change request past its
    # SLA and escalated to the manager (§16) that is still open
    unassigned: bool | None = None
    escalated: bool | None = None
    # BE-11 (frontend, 19 Dec): a deal by number, buyer name, phone or email, company or product
    q: str | None = Field(default=None, min_length=2, max_length=100)
    # #367 (26 Dec): chats where nobody named a product yet are not on the board; true lists only those
    visits: bool = False
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=100)


def _escalated() -> Any:
    """An open approval escalated to the manager at 120 minutes, or an open change request past its SLA and
    escalated (§16)."""
    approval = (
        select(Approval.id)
        .join(QuoteVersion, QuoteVersion.id == Approval.quote_version_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(
            Quote.deal_id == Deal.id,
            Approval.status.in_(approvals.OPEN),
            Approval.escalated_at.is_not(None),
        )
    )
    change = select(ChangeRequest.id).where(
        ChangeRequest.deal_id == Deal.id,
        ChangeRequest.status.in_(change_requests.OPEN),
        ChangeRequest.escalated_at.is_not(None),
    )
    return or_(exists(approval), exists(change))


def filtered(stmt: Select[tuple[Deal]], f: DealFilters) -> Select[tuple[Deal]]:
    if f.visits:
        stmt = stmt.where(deal_svc.only_a_visit())
    elif not f.q:  # a search finds them too
        stmt = stmt.where(~deal_svc.only_a_visit())
    if f.stage is not None:
        stmt = stmt.where(Deal.stage == f.stage.value)
    if f.owner_user_id is not None:
        stmt = stmt.where(Deal.owner_user_id == f.owner_user_id)
    if f.contact_id is not None:
        stmt = stmt.where(visitors.deals_of(f.contact_id))  # 28 Dec: with the visitors shown under them
    if f.company_id is not None:
        stmt = stmt.where(Deal.company_id == f.company_id)
    if f.opted_out is not None:
        stmt = stmt.where(Deal.opted_out_at.is_not(None) if f.opted_out else Deal.opted_out_at.is_(None))
    if f.unassigned is not None:
        stmt = stmt.where(Deal.owner_user_id.is_(None) if f.unassigned else Deal.owner_user_id.is_not(None))
    if f.escalated is not None:
        stmt = stmt.where(_escalated() if f.escalated else ~_escalated())
    req = select(DealRequirement.id).where(DealRequirement.deal_id == Deal.id)
    if f.country:
        stmt = stmt.where(exists(req.where(DealRequirement.delivery_country == f.country.upper())))
    if f.product_id is not None:
        stmt = stmt.where(exists(req.where(DealRequirement.product_id == f.product_id)))
    if f.sku:
        by_sku = req.join(Product, Product.id == DealRequirement.product_id).where(Product.sku == f.sku)
        stmt = stmt.where(exists(by_sku))
    total = (
        select(QuoteVersion.total_aed)
        .join(Quote, Quote.current_version_id == QuoteVersion.id)
        .where(Quote.deal_id == Deal.id)
        .scalar_subquery()
    )
    if f.min_value_aed is not None:
        stmt = stmt.where(total >= f.min_value_aed)
    if f.max_value_aed is not None:
        stmt = stmt.where(total <= f.max_value_aed)
    if f.q:
        stmt = stmt.where(_matches(f.q.strip(), req))
    return stmt


def _matches(q: str, req: Select[Any]) -> Any:
    """BE-11: the deal number, the buyer's name, phone, WhatsApp or email, the company, or a product (the
    buyer's words, the catalogue name or SKU), case-insensitive."""
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def has(col: Any) -> Any:
        return col.ilike(like, escape="\\")

    buyer = select(Contact.id).where(
        or_(Contact.id == Deal.primary_contact_id, Contact.id == visitors.buyer_of_deal()),
        or_(has(Contact.full_name), has(Contact.email), has(Contact.phone_e164), has(Contact.whatsapp_e164)),
    )
    company = select(Company.id).where(Company.id == Deal.company_id, has(Company.name))
    products = req.outerjoin(Product, Product.id == DealRequirement.product_id).where(
        or_(has(DealRequirement.product_text), has(Product.name), has(Product.sku))
    )
    return or_(has(Deal.number), exists(buyer), exists(company), exists(products))


def _card_of(deal: DealSummary) -> uuid.UUID | None:
    """The card a deal is on: its buyer's, or the saved buyer's whose detail the visitor typed (28 Dec)."""
    shown = deal.same_as is not None and deal.same_as.why in visitors.SHOWN_UNDER
    return deal.same_as.id if shown and deal.same_as is not None else deal.contact_id


async def records_companies(s: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, CompanyRef]:
    """The companies of a page of buyers, in one query (CRM-15: id and name)."""
    if not ids:
        return {}
    found = await s.execute(select(Company.id, Company.name).where(Company.id.in_(set(ids))))
    return {cid: CompanyRef(id=cid, name=name) for cid, name in found.tuples()}


class NoteIn(BaseModel):
    """BE-29: an internal note on a deal (staff only)."""

    text: str = Field(min_length=1, max_length=4000)


async def _staff_names(s: AsyncSession, ids: list[str]) -> dict[str, str]:
    """The staff names of these user ids (BE-29: who wrote a timeline line)."""
    uids = set()
    for i in ids:
        try:
            uids.add(uuid.UUID(i))
        except ValueError:
            continue
    if not uids:
        return {}
    rows = await s.execute(select(User.id, User.full_name).where(User.id.in_(uids)))
    return {str(i): n for i, n in rows.tuples()}


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per deal action
    r = APIRouter(prefix="/deals", tags=["deals"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    detail = deal_detail

    @r.get("", response_model=Page[DealSummary])
    async def list_deals(s: Session, p: Staff, f: Annotated[DealFilters, Query()]) -> Page[DealSummary]:
        """§20.3 deals board: by stage, with filters for salesperson, country, product and value (the
        current quote's total in AED). §7A.3 team board: `unassigned=true`, `escalated=true`. A salesperson
        sees only their own (and covered) deals (§3). #367: a chat where nobody named a product yet is not
        listed (`visits=true` lists only those; a search with `q` finds them)."""
        stmt = keyset(
            filtered(visible_to(select(Deal), p), f),
            f.cursor,
            f.limit,
            Deal.updated_at,
            Deal.id,
            parse=(datetime.fromisoformat, uuid.UUID),
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), f.limit, lambda d: (d.updated_at, d.id))
        deals = cast(list[Deal], rows)
        return Page(items=await _summaries(s, deals, visits=f.visits), next_cursor=nxt)

    async def _summaries(s: AsyncSession, deals: list[Deal], *, visits: bool = False) -> list[DealSummary]:
        """Board rows: #320's "Quotation in progress" badge and #180's buyer and products, read for the
        page at once. The Visitors list (`visits`) also has each visitor's last words (27 Dec)."""
        ids = [d.id for d in deals]
        waiting = await deal_svc.quotation_in_progress(s, ids)
        manager = await deal_svc.manager_approvals(s, ids)
        buyers = await identity.buyers_by_deal(s, ids)  # #180 / BE-11: the buyer and their company
        products = await deal_svc.products_of(s, ids)  # #180: what each deal is for
        values = await _values(s, ids)  # BE-11: the current quotation's total
        words = await deal_svc.last_words(s, ids) if visits else {}
        return [
            DealSummary.model_validate(d).model_copy(
                update={
                    "quotation_in_progress": d.id in waiting,
                    "manager_approval": manager.get(d.id),
                    "products": products.get(d.id, []),
                    **buyers.get(d.id, {}),
                    **values.get(d.id, {}),
                    **words.get(d.id, {}),
                }
            )
            for d in deals
        ]

    async def _values(s: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
        """BE-11: each deal's current quotation total and its currency (none before a quotation)."""
        if not ids:
            return {}
        rows = await s.execute(
            select(Quote.deal_id, QuoteVersion.total, QuoteVersion.currency)
            .join(QuoteVersion, QuoteVersion.id == Quote.current_version_id)
            .where(Quote.deal_id.in_(ids))
        )
        return {deal_id: {"value": total, "value_currency": cur} for deal_id, total, cur in rows}

    @r.get("/buyers", response_model=Page[BuyerCard])
    async def buyers_board(s: Session, p: Staff, f: Annotated[DealFilters, Query()]) -> Page[BuyerCard]:
        """#180 (16 Dec): the board by buyer: one card per buyer (name, company, phone, email, the ✓✓ once
        they confirmed their details, #179) holding their deals, one per product (#115), each with its stage.
        A website visitor not identified yet has `identified` false ("Website visitor (not identified)"); once
        identified, the deal moves under the buyer's card. 28 Dec: so does the enquiry of a visitor who typed
        a saved buyer's phone or email, with `same_as` on it. The same filters as the deals board; `limit`
        counts cards, newest activity first. A salesperson sees only the buyers of their own deals (§3)."""
        buyer = visitors.buyer_of_deal().label("buyer_id")
        deals_q = filtered(visible_to(select(Deal), p), f).add_columns(buyer).subquery()
        last = func.max(deals_q.c.updated_at)
        stmt = select(deals_q.c.buyer_id, last).group_by(deals_q.c.buyer_id)
        if f.cursor:
            at, cid = decode_cursor(f.cursor, 2)
            key = tuple_(last, deals_q.c.buyer_id)
            stmt = stmt.having(key < tuple_(datetime.fromisoformat(at), uuid.UUID(cid)))
        stmt = stmt.order_by(last.desc(), deals_q.c.buyer_id.desc()).limit(f.limit + 1)
        page, nxt = page_of(list((await s.execute(stmt)).tuples()), f.limit, lambda row: (row[1], row[0]))
        ids = [cid for cid, _ in page]
        rows = filtered(visible_to(select(Deal), p), f).where(visitors.buyer_of_deal().in_(ids))
        found = await s.execute(rows.order_by(Deal.updated_at.desc(), Deal.id.desc()))
        deals = cast(list[Deal], list(found.scalars()))
        summaries = await _summaries(s, deals, visits=f.visits)
        buyers = await identity.buyers_of(s, ids)
        companies = await records_companies(s, [b.company_id for b in buyers.values() if b.company_id])
        cards = []
        for cid, at in page:
            b = buyers[cid]
            cards.append(
                BuyerCard(
                    contact_id=cid,
                    name=b.full_name,
                    company=companies.get(b.company_id) if b.company_id else None,
                    phone=b.phone_e164 or b.whatsapp_e164,
                    email=b.email,
                    confirmed=identity.is_confirmed(b),
                    identified=identity.identified(b),
                    last_activity_at=at,
                    deals=[x for x in summaries if _card_of(x) == cid],
                )
            )
        return Page(items=cards, next_cursor=nxt)

    @r.post("", response_model=DealDetail, status_code=201)
    async def create_deal(body: ManualDealIn, s: Session, p: Staff) -> DealDetail:
        """#103: a salesperson (or the manager / MD) enters a deal by hand: a product description and a phone
        or email are enough. It is QUALIFIED at once (basic: the salesperson prices it; full: the automatic
        quotation) and belongs to the salesperson who made it (the manager's goes to the usual assignment)."""
        if p.role is Role.ADMIN:
            raise Forbidden("Admin / IT accounts can view deals but not work on them")
        actor = Actor.user(p)
        deal, _ = await deal_svc.create_manual_deal(
            s,
            product_text=body.product_text,
            phone=body.phone,
            email=body.email,
            name=body.name,
            company=body.company,
            product_sku=body.product_sku,
            quantity=body.quantity,
            unit=body.unit,
            delivery_country=body.delivery_country,
            delivery_city=body.delivery_city,
            actor=actor,
            now=deps.now(),
        )
        if p.role is Role.SALES and deal.owner_user_id is None:
            deal.owner_user_id, deal.owner_alerted_at = p.user_id, deps.now()  # they made it themselves
        if DealStage(deal.stage) is DealStage.QUALIFIED and deal.owner_user_id is None:
            await assignment.assign(s, deps, deal, actor)
        for waiting in await deal_svc.lock_waiting(s, deal.primary_contact_id):
            await qualify.after_save(s, deps, waiting)  # the buyer's other deals may have waited for this
        return await detail(s, deal)

    @r.get("/{deal_id}", response_model=DealDetail)
    async def get_deal(deal_id: uuid.UUID, s: Session, p: Staff) -> DealDetail:
        """§20.4 deal page: buyer, company, requirement, stage, AI state, AI summary (§7A.2), opt-out."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_view(s, p, deal)
        return await detail(s, deal)

    @r.get("/{deal_id}/timeline", response_model=Page[TimelineOut])
    async def timeline(
        deal_id: uuid.UUID,
        s: Session,
        p: Staff,
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> Page[TimelineOut]:
        """§20.4 full timeline: every message, call transcript, stage change and AI action (newest first)."""
        await access.check_view(s, p, await deal_svc.get_deal(s, deal_id))
        stmt = keyset(
            select(TimelineEvent).where(TimelineEvent.deal_id == deal_id), cursor, limit, TimelineEvent.id
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda t: (t.id,))
        names = await _staff_names(s, [t.actor_id for t in rows if t.actor_type == "user" and t.actor_id])
        return Page(
            items=[
                TimelineOut.model_validate(t).model_copy(update={"actor_name": names.get(t.actor_id or "")})
                for t in rows
            ],
            next_cursor=nxt,
        )

    @r.post("/{deal_id}/notes", response_model=TimelineOut, status_code=201)
    async def add_note(deal_id: uuid.UUID, body: NoteIn, s: Session, p: Staff) -> TimelineOut:
        """BE-29 (19 Dec): an internal note on the deal (the salesperson on their own deals, the manager, the
        MD): a timeline line of kind `note` with its author and time. Never sent to the buyer, never given to
        the AI (the AI does not read the timeline) and never translated. 422 `empty_note` for blank text."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_edit(s, p, deal)
        text = body.text.strip()
        if not text:
            raise RuleViolation("write the note first: it is empty", reason="empty_note", fields=["text"])
        line = await record(
            s,
            Actor.user(p),
            "deal.note_added",
            "deal",
            deal.id,
            timeline=Timeline(kind="note", summary=text, deal_id=deal.id, contact_id=deal.primary_contact_id),
        )
        assert line is not None  # a timeline was given
        await s.flush()
        names = await _staff_names(s, [str(p.user_id)])
        return TimelineOut.model_validate(line).model_copy(update={"actor_name": names.get(str(p.user_id))})

    @r.get("/{deal_id}/quotes", response_model=list[QuoteVersionOut])
    async def deal_quotes(deal_id: uuid.UUID, s: Session, p: Staff) -> list[QuoteVersionOut]:
        """§20.4 quote versions, newest first (the screen compares two side by side). #218 (16 Dec): each with
        its lines, its newest approval (who decided, when, the note) and when and where it was sent."""
        await access.check_view(s, p, await deal_svc.get_deal(s, deal_id))
        stmt = (
            select(QuoteVersion)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .where(Quote.deal_id == deal_id)
            .order_by(QuoteVersion.version_no.desc())
        )
        return await quotes.versions_out(s, list((await s.execute(stmt)).scalars()))

    @r.post("/{deal_id}/stage", response_model=DealDetail)
    async def move(deal_id: uuid.UUID, body: StageMoveIn, s: Session, p: Staff) -> DealDetail:
        """Move the deal to another stage (rules in §5). A stage needs what it stands for, whoever moves it
        (WP-E28): QUALIFIED the product and one channel (422 `needs_qualified` with `fields`), QUOTATION a
        drafted quote (`needs_quote_waiting`), NEGOTIATION a quote sent to the buyer (`needs_quote_issued`),
        READY_TO_CLOSE the final quote approved and sent (`needs_final_quote`); LOST needs a reason. WON has
        its own action (`POST /won`, with any advance, #193): here 422 `own_action`. The deal page lists
        the moves that will work in `next_stages`. `expected_version` guards against overwriting a newer
        change (409)."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        if body.to in OWN_ACTION_STAGES:
            raise RuleViolation(f"{body.to} is reached through Mark WON (POST /won)", reason="own_action")
        if deal.version != body.expected_version:
            raise Conflict("deal was changed by someone else; reload", current_version=deal.version)
        actor, now = Actor.user(p), deps.now()
        if body.to is DealStage.QUALIFIED and DealStage(deal.stage) is DealStage.NEW:
            # the same step as the AI's and a hand-entered deal's (#103: a person's judgement accepts BASIC):
            # the level is kept, the Requirement Summary goes to the buyer, `deal.qualified` is announced
            result = await deal_svc.try_qualify(s, deal, actor, now, accept_basic=True)
            if not result.qualified:
                raise RuleViolation(
                    STAGE_GATES[DealStage.QUALIFIED][1],
                    reason="needs_qualified",
                    fields=await deal_svc.missing_for_basic(s, deal),
                )
        else:
            await deal_svc.move_stage(
                s,
                deal,
                body.to,
                actor,
                now=now,
                reason=body.reason,
                lost_reason=body.lost_reason,
                lost_note=body.lost_note,
            )
        if body.to is DealStage.QUALIFIED:  # §5 step 4
            await assignment.settle_at_qualification(s, deps, deal, actor)
        return await detail(s, deal)

    @r.post("/{deal_id}/requirements", response_model=DealDetail, status_code=201)
    async def add_line(deal_id: uuid.UUID, body: RequirementIn, s: Session, p: Staff) -> DealDetail:
        """4 Dec (CRUD): staff add a product line to a deal (a product and its details). Staff may keep
        several products on one deal (the one-deal-per-product rule is the AI's). `product_sku` is a
        catalogue item code (or a website product id / reference); with `unit` "units" the quantity is in
        the item's unit."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        if body.product_sku is None and body.product_text is None:
            raise RuleViolation(
                "a new line needs a product (product_sku or product_text)", reason="no_product"
            )
        before = await quotes.order_facts(s, deal.id)
        await deal_svc.add_line(s, deal, body.to_patch(), Actor.user(p))
        await qualify.order_saved(s, deps, deal, before, Actor.user(p))
        return await detail(s, deal)

    @r.patch("/{deal_id}/requirements/{requirement_id}", response_model=DealDetail)
    async def edit_line(
        deal_id: uuid.UUID, requirement_id: uuid.UUID, body: RequirementIn, s: Session, p: Staff
    ) -> DealDetail:
        """4 Dec (CRUD; the owner's "no such product in the catalogue" at approval): staff correct a line,
        including picking its exact catalogue item when the AI only knew the website product (422
        `line_not_matched` on a quote lists the candidates). Only the fields sent change; the description,
        the use, the country, the city and the date sent as null are taken off the line (29 Dec). #368 (26
        Dec): a quotation that still waits for approval follows the change (new figures, a fresh
        approval)."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        patch = body.to_patch().model_copy(update={"requirement_id": requirement_id})
        before = await quotes.order_facts(s, deal.id)
        await deal_svc.patch_requirement(s, deal, patch, Actor.user(p), clear=body.emptied)
        await qualify.order_saved(s, deps, deal, before, Actor.user(p))
        if body.units_per_carton is not None:  # #284: the salesperson's carton plan, confirmed and recounted
            await deal_svc.plan_cartons(
                s,
                deal,
                requirement_id,
                Decimal(body.units_per_carton),
                confirmed=True,
                source="staff",
                actor=Actor.user(p),
            )
        return await detail(s, deal)

    @r.post("/{deal_id}/quotes", response_model=QuoteVersionOut, status_code=201)
    async def request_quote(
        deal_id: uuid.UUID, request: Request, s: Session, p: Staff
    ) -> QuoteVersionOut | Response:
        """Ask the backend to build the quote from the price list (§11.1). The AI never prices; staff approve
        before anything is sent. #206 (16 Dec): when it cannot be priced the 422 names the line and the cause
        (`reason`: line_not_matched, line_no_quantity, priced_by_hand, price_missing, below_moq,
        outside_tiers; `requirement_id`, `sku`), the salesperson can quote it by hand
        (POST /v1/deals/{id}/quotes/manual), and the manager and the MD are warned when the catalogue needs
        updating (no price, or no tier for the quantity)."""
        actor = Actor.user(p)
        await access.check_edit(s, p, await deal_svc.get_deal(s, deal_id))
        try:
            async with s.begin_nested():
                version = await quotes.request_quote(s, deps, deal_id, actor)
        except (pricing.PricingNeeded, pricing.QuantityOutsideTiers) as exc:
            await quotes.warn_catalogue_gap(s, deps, deal_id, exc, actor)
            return problem_response(request, exc)  # the warning above is kept (the transaction commits)
        return QuoteVersionOut.model_validate(version)

    @r.post("/{deal_id}/quotes/revise", response_model=QuoteVersionOut, status_code=201)
    async def revise_quote(deal_id: uuid.UUID, body: QuoteEditsIn, s: Session, p: Staff) -> QuoteVersionOut:
        """§11.3 Edit then approve: a new version; below the minimum goes to the manager first (D3). 28 Dec:
        send `base_version_id` (the version the form shows) and every line's quantity and price as shown.
        `manager_step` in the answer says when the manager approves it first, and why. `unchanged`: the
        quotation that waits says exactly this already, nothing new was made. 409 `old_version`: another
        version was made since. 422 `no_changes`: nothing is different from what the buyer has, or from what
        was sent back (a `note` sends that again). 422 `delivery_time_no_date`."""
        await access.check_edit(s, p, await deal_svc.get_deal(s, deal_id, lock=True))
        before = await quotes.newest_version(s, deal_id)
        version = await quotes.revise_quote(s, deps, deal_id, body.to_edits(), Actor.user(p))
        return await quotes.version_made(s, version, before)

    @r.post("/{deal_id}/quotes/revise/check", response_model=QuoteCheckOut)
    async def check_revision(deal_id: uuid.UUID, body: QuoteEditsIn, s: Session, p: Staff) -> QuoteCheckOut:
        """28 Dec: what this revision would say, by the same code that makes it: a line with another quantity
        and no price gets the price our list has for it, so the form shows the price that will be saved; and
        whether the manager has to approve it first, and why. Nothing is saved; the same refusals."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_edit(s, p, deal)
        base = await quotes.seen_version(s, deal, body.base_version_id)
        if base is None:
            raise RuleViolation("there is no quote to revise yet", reason="no_quotation")
        return await quotes.check_revision(s, deps, deal, base, body.to_edits())

    @r.get("/{deal_id}/quotes/form", response_model=QuoteFormOut)
    async def quote_form(deal_id: uuid.UUID, s: Session, p: Staff, final: bool = False) -> QuoteFormOut:
        """28 Dec: what the Revise, the Manual quote and the Special price form start with: the order as it is
        discussed now (quantity, our price for it, the date, the place) beside the newest quotation, the
        price the buyer asked, and who a waiting quotation waits for. 29 Dec: send `order_key` back with the
        form. `final=true`: what "Make final quote" would say, from the quotation the buyer has."""
        deal = await deal_svc.get_deal(s, deal_id)
        await access.check_edit(s, p, deal)
        return await quotes.form_for(s, deps, deal, final=final)

    @r.post("/{deal_id}/ai", response_model=DealDetail)
    async def toggle_ai(deal_id: uuid.UUID, body: AiToggleIn, s: Session, p: Staff) -> DealDetail:
        """D65 (#113): pausing the AI is a takeover of every buyer channel (never the website chat);
        resuming hands every channel back and closes a review request. The salesperson, manager or MD."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        if body.enabled:
            await negotiation.resume_ai(s, deps, deal, Actor.user(p))
        else:
            reason: takeover.TakeoverReason = "md_takeover" if p.role is Role.MD else "manual"
            await takeover.take_over(s, deal, None, Actor.user(p), reason, now=deps.now())
        return await detail(s, deal)

    @r.post("/{deal_id}/channels/takeover", response_model=DealDetail)
    async def take_over_channels(deal_id: uuid.UUID, body: TakeoverIn, s: Session, p: Staff) -> DealDetail:
        """D65 (#113 rule 3): take one channel over or all (`channels` None). The AI is quiet there only; on
        the buyer's other channels it answers as usual. 422 for the website chat (it is never taken over)."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        await takeover.take_over(s, deal, body.channels, Actor.user(p), "manual", now=deps.now())
        return await detail(s, deal)

    @r.post("/{deal_id}/channels/release", response_model=DealDetail)
    async def release_channels(deal_id: uuid.UUID, body: TakeoverIn, s: Session, p: Staff) -> DealDetail:
        """D65 (#113 rule 6): the deal's salesperson, the manager or the MD resumes the AI on these channels
        (all when None); the follow-ups start again once no channel is taken over. 422 after an opt-out."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        s_ = await deps.settings.get(s)
        await takeover.release(s, s_, deal, body.channels, Actor.user(p), now=deps.now())
        return await detail(s, deal)

    @r.post("/{deal_id}/followups/pause", response_model=DealDetail)
    async def pause_followups(deal_id: uuid.UUID, s: Session, p: Staff) -> DealDetail:
        """D63 (#98): the salesperson, manager or MD stops the AI's follow-ups on this deal (every queued one
        is cancelled). Idempotent. Only "Resume follow-ups" starts them again."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        await followups.pause(s, deal, Actor.user(p), deps.now())
        return await detail(s, deal)

    @r.post("/{deal_id}/followups/resume", response_model=DealDetail)
    async def resume_followups(deal_id: uuid.UUID, s: Session, p: Staff) -> DealDetail:
        """D63: clears the pause and starts a new day 2/5/10/17/24 sequence from now for the sent quote
        (also after the buyer's one fresh sequence was used up). 422 when no sent quote waits for the buyer
        or the buyer opted out."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        await followups.resume(s, await deps.settings.get(s), deal, Actor.user(p), deps.now())
        return await detail(s, deal)

    @r.put("/{deal_id}/quote-refresh", response_model=DealDetail)
    async def quote_refresh(deal_id: uuid.UUID, body: QuoteRefreshIn, s: Session, p: Manager) -> DealDetail:
        """D64 (#100): "keep refreshing this quote". Off (default): one re-quote on expiry per deal. On: every
        expiry with changed catalogue prices drafts a re-quote again. Manager or MD."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await quotes.set_auto_refresh(s, deal, body.enabled, Actor.user(p))
        return await detail(s, deal)

    @r.post("/{deal_id}/offer/decline", status_code=204)
    async def decline_offer(
        deal_id: uuid.UUID, body: SpecialPriceDeclineIn, s: Session, p: HumanManager
    ) -> None:
        """#101 (2 Dec): only the manager or the MD declines a special price (MFA). 28 Dec: the AI tells the
        buyer at once, politely, with our last valid offer. 422 `price_in_reason`: the reason may not name a
        price. The same as `POST /change-requests/{id}/price/decline`."""
        await negotiation.decline_special_price(s, deps, deal_id, body.note, actor=Actor.user(p))

    @r.post("/{deal_id}/final-quote", response_model=QuoteVersionOut)
    async def staff_final_quote(
        deal_id: uuid.UUID, s: Session, p: Staff, body: FinalQuoteIn | None = None
    ) -> QuoteVersionOut:
        """#138 (CRM-09, decided 3 Dec): the worst case only. The buyer agreed where the AI could not make the
        final quote (on the phone, a taken-over channel, an unverified e-mail, the AI holding or handed over):
        the deal's salesperson, the manager or the MD makes it with the AI's own step, at the sent quote's
        current offer, so the final version and Approval 2 (MFA) are the same. Only after the latest version
        was sent, in QUOTATION or NEGOTIATION (else 422 `stage` / `quote_not_sent`). Idempotent: a final
        version waiting for Approval 2 is returned, never a second one. Admin / IT: 403."""
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        version = await negotiation.staff_final_quote(
            s, deps, deal_id, actor=Actor.user(p), note=body.note if body else None
        )
        return QuoteVersionOut.model_validate(version)

    @r.post("/{deal_id}/offer", status_code=204)
    async def manager_offer(deal_id: uuid.UUID, body: ManagerOfferIn, s: Session, p: HumanManager) -> None:
        """§12, manager or MD (MFA): set an approved special price (may be below the range, D3), for
        `quantity` when it is not the one discussed; the AI tells the buyer at once (`resume_ai`). It answers
        an open price request, like `POST /change-requests/{id}/price`."""
        await negotiation.manager_offer(
            s,
            deps,
            deal_id,
            body.unit_price,
            quantity=body.quantity,
            actor=Actor.user(p),
            resume=body.resume_ai,
        )

    return r
