"""§20 screens 6, 7, 9 and the FX overrides of 11: contacts and companies, the product catalogue (the
CRM-owned fields), orders, FX rates.

* §3 visibility: a salesperson sees the contacts and orders of their own deals (and those they cover).
* §7 / D22: the CMS owns a product's description (name, specification, photos); the CRM owns prices, MOQ for
  quoting, the default delivery time and whether it may be quoted. Only those CRM fields are editable here.
* §10 / D38: "the manager can override" the daily FX rate; the latest rate per currency wins.
* #216 / #217 (16 Dec): staff correct a buyer's phone, email or Telegram id here. An address that belongs to
  another buyer is refused with the reason, never merged silently (D-4); "these details now belong to a new
  buyer" (#297, `claim-details`, a note required) moves it and keeps it on the old buyer as an expired detail.
  Every old value stays in the buyer's history (`expired_details`).
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Final, Literal, Self

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import ColumnElement, Select, and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core.auth import Principal, Role
from kx.core.currencies import QUOTE_CURRENCIES
from kx.core.db import get_or_404
from kx.core.errors import Forbidden, NotFound, RuleViolation
from kx.core.timewindow import language_tag, valid_timezone
from kx.crm._shared.api_context import ApiContext, HumanManager, Manager, Staff
from kx.crm._shared.journal import Actor, record
from kx.crm._shared.pagination import Page, keyset, page_of
from kx.crm._shared.schemas import CompanyRef, SavedBuyerRef
from kx.crm.catalogue import api as catalogue
from kx.crm.deals import api as deals
from kx.crm.deals.api import visible_to
from kx.crm.models import (
    Company,
    Contact,
    Deal,
    FxRate,
    Order,
    Product,
    ProductCategory,
    QuoteLine,
    QuoteVersion,
)
from kx.crm.pricing.api import current_tiers_many

Limit = Annotated[int, Query(ge=1, le=100)]
_CHANNEL: Final = "preferred_channel"


class _Row(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ContactRow(_Row):
    id: uuid.UUID
    full_name: str | None
    designation: str | None
    company_id: uuid.UUID | None
    phone_e164: str | None
    whatsapp_e164: str | None
    email: str | None
    preferred_channel: str | None
    language: str
    timezone: str
    phone_status: str  # §8.2: unknown | not_reached | reachable | likely | verified
    source: str
    created_at: datetime
    telegram_chat_id: str | None = None  # #116: the buyer's private chat with the Telegram bot
    company: CompanyRef | None = None  # CRM-15: the company's id and name (null: no company linked)
    # #179 (16 Dec): the double tick: the buyer confirmed the details we hold now (and when they last did)
    confirmed: bool = False
    confirmed_at: datetime | None = None


class ExpiredDetailOut(_Row):
    """#216 / #297: a phone, email or Telegram id taken off this buyer, with the reason staff gave."""

    kind: str
    value: str | None
    note: str
    new_contact_id: uuid.UUID | None
    by_user_id: uuid.UUID | None
    at: datetime


class VisitorOut(_Row):
    """28 Dec: a record that points to this buyer: a website visitor who typed this buyer's phone or email
    ("typed": shown under them, no proof), one who opened a link from this buyer's Telegram account and has
    not said whether they ordered before ("asked"), or one that is this buyer ("joined")."""

    id: uuid.UUID
    full_name: str | None
    phone_e164: str | None
    email: str | None
    why: str = Field(validation_alias="same_as_why")
    created_at: datetime


class ContactDetailRow(ContactRow):
    expired_details: list[ExpiredDetailOut] = []  # newest first
    same_as: SavedBuyerRef | None = None  # 28 Dec: the saved buyer this record points to
    visitors: list[VisitorOut] = []  # 28 Dec: the records that point to this buyer, the newest first


async def _contact_rows(s: AsyncSession, contacts: list[Contact]) -> list[ContactRow]:
    """CRM-15: each contact with its company's name, read in one query for the whole page (no N+1)."""
    ids = {c.company_id for c in contacts if c.company_id}
    names: dict[uuid.UUID, CompanyRef] = {}
    if ids:
        found = await s.execute(select(Company.id, Company.name).where(Company.id.in_(ids)))
        names = {cid: CompanyRef(id=cid, name=name) for cid, name in found.tuples()}
    return [
        ContactRow.model_validate(c).model_copy(
            update={
                "company": names.get(c.company_id) if c.company_id else None,
                "confirmed": deals.is_confirmed(c),
            }
        )
        for c in contacts
    ]


class ContactEditIn(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    designation: str | None = Field(default=None, max_length=200)
    company_id: uuid.UUID | None = None
    preferred_channel: Literal["whatsapp", "email", "phone", "telegram"] | None = None
    language: str | None = Field(default=None, max_length=16)
    timezone: str | None = Field(default=None, max_length=64)
    # #216 / #217 (16 Dec): staff correct the buyer's addresses (null clears one); one that belongs to another
    # buyer is refused (409), see `claim-details`. `note`: why, kept with the old value in the history.
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=320)
    telegram_chat_id: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("language")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        """L8: staff get a clear 422 for a value that is not a language tag ("en", "ar", "zh-hans")."""
        if v is None:
            return None
        if (tag := language_tag(v)) is None:
            raise ValueError("not a language tag (for example en, ar, hi)")
        return tag

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, v: str | None) -> str | None:
        """L8: an IANA time zone such as Asia/Dubai; a wrong one used to break the contact's follow-ups."""
        if v is None:
            return None
        if not valid_timezone(v.strip()):
            raise ValueError("unknown time zone (use an IANA name such as Asia/Dubai)")
        return v.strip()


class ClaimDetailsIn(BaseModel):
    """#297 step 3: "these details now belong to a new buyer". At least one address, and a note of what
    happened (kept on the old buyer with the expired detail)."""

    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=320)
    telegram_chat_id: str | None = Field(default=None, max_length=40)
    note: str = Field(min_length=3, max_length=500)


class SameBuyerIn(BaseModel):
    """28 Dec: which buyer this record is; empty: the one it points to already (`same_as`)."""

    buyer_id: uuid.UUID | None = None


_IDENTITY: Final = {"phone": "phone", "email": "email", "telegram_chat_id": "telegram"}


class CompanyRow(_Row):
    id: uuid.UUID
    name: str
    country_code: str | None
    city: str | None
    customer_type: str | None
    vat_trn: str | None
    website: str | None
    notes: str | None
    created_at: datetime


# crm.companies.customer_type CHECK (db/ddl/01_crm.sql): another value used to reach PostgreSQL and answer 500
# (found by the tester collection in the 19 Nov live re-test); now the API refuses it with 422
CustomerType = Literal[
    "distributor", "restaurant_chain", "caterer", "airline", "retailer", "manufacturer", "other"
]


class CompanyIn(BaseModel):
    # kx.crm.company.router has a model of the same name, so the OpenAPI component name carries the module
    # path: pinned to the pre-ADR-0001 module path to keep the published name (the module itself is gone).
    __module__ = "kx.crm.api.records"

    name: str = Field(min_length=1, max_length=300)
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    city: str | None = Field(default=None, max_length=200)
    customer_type: CustomerType | None = None
    vat_trn: str | None = Field(default=None, max_length=64)
    website: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)


class UnpricedOut(BaseModel):
    """#126: a for-sale catalogue item without a current price."""

    id: uuid.UUID
    sku: str
    name: str
    brand: str | None
    why: Literal["no_price_tiers", "not_quotable"]


class ProductRow(_Row):
    id: uuid.UUID
    sku: str  # the product code shared with the CMS
    name: str
    category_code: str
    unit: str
    moq: int | None
    carton_qty: int | None  # the old name of pieces_per_unit (kept for a while, #282)
    is_active: bool
    is_quotable: bool
    custom_printing: bool
    default_lead_days_min: int | None
    default_lead_days_max: int | None
    spec: dict[str, Any]
    cms_product_id: str | None
    cms_published: bool
    cms_synced_at: datetime | None
    # #282 (16 Dec): the pieces in one of the item's units ("Pieces per unit"; the old name carton_qty stays a
    # while); #284: how many units fit in one shipping carton
    pieces_per_unit: int | None = None
    units_per_carton: int | None = None
    # BE-08 (19 Dec, the frontend list): the lowest current list price of the item's price list (the price for
    # the largest quantity) and its currency; null when it has no price. Never the minimum price or the cost.
    list_price_from: Decimal | None = None
    currency: str | None = None
    # #381 (26 Dec): the item has a price, but the website does not show it, so the AI cannot offer it:
    # `not_linked` no website product fits it, `not_published` its page is not published; null = nothing to do
    website_warning: Literal["not_linked", "not_published"] | None = None

    @model_validator(mode="after")
    def _unit_names(self) -> Self:
        if self.pieces_per_unit is None:
            self.pieces_per_unit = self.carton_qty
        return self


# #283: a product's model number (the 8342 of 8342AC-ARF-1X1000-PCS), named in its packing items' descriptions
_MODEL: Final = re.compile(r"^(\d{3,})")


class PackingItemOut(BaseModel):
    """#283 (16 Dec): an ERP packing item (not for sale) whose description names the product's model."""

    sku: str
    description: str
    brand: str | None
    packing: str | None
    category: str | None


class ProductDetail(ProductRow):
    """One product with its ERP packing items (outer cartons, lids ...; staff only, #283)."""

    erp_category: str | None = None
    packing_items: list[PackingItemOut] = []


class ProductEditIn(BaseModel):
    """CRM-owned fields only (D22): the CMS owns the description."""

    moq: int | None = Field(default=None, ge=1)
    carton_qty: int | None = Field(default=None, ge=1)  # old name of pieces_per_unit (#282)
    pieces_per_unit: int | None = Field(default=None, ge=1)  # #282: wins over carton_qty
    units_per_carton: int | None = Field(default=None, ge=1)  # #284: units in one shipping carton
    unit: str | None = Field(default=None, max_length=16)
    is_active: bool | None = None
    is_quotable: bool | None = None
    default_lead_days_min: int | None = Field(default=None, ge=0, le=365)
    default_lead_days_max: int | None = Field(default=None, ge=0, le=365)
    # BE-20 (19 Dec): correct an item's category (one of `GET /v1/categories`; an unknown code is a 422)
    category_code: str | None = Field(default=None, min_length=1, max_length=64)


class ProductCreateIn(BaseModel):
    """#205 (16 Dec): one new product, with the product workbook's columns (the same names and rules)."""

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=300)
    category_code: str = Field(min_length=1, max_length=64)
    category_name: str | None = Field(default=None, max_length=200)  # only to create a new category
    unit: str | None = Field(default=None, max_length=16)
    moq: int | None = Field(default=None, ge=1)
    carton_qty: int | None = Field(default=None, ge=1)  # pieces per unit (#282)
    units_per_carton: int | None = Field(default=None, ge=1)  # #284
    lead_min: int | None = Field(default=None, ge=0, le=365)
    lead_max: int | None = Field(default=None, ge=0, le=365)
    custom_printing: bool | None = None
    active: bool | None = None
    website: bool | None = None  # a CMS draft for the manager to publish (default yes)
    shortDescription: str | None = Field(default=None, max_length=1000)  # noqa: N815 - the CMS field name
    descriptionText: str | None = Field(default=None, max_length=10_000)  # noqa: N815
    material: str | None = Field(default=None, max_length=200)
    capacity: str | None = Field(default=None, max_length=200)
    dimensions: str | None = Field(default=None, max_length=200)
    thickness: str | None = Field(default=None, max_length=200)
    colours: str | None = Field(default=None, max_length=200)
    lidOptions: str | None = Field(default=None, max_length=200)  # noqa: N815


class OrderRow(_Row):
    id: uuid.UUID
    number: str
    deal_id: uuid.UUID
    status: str
    production_started_on: date | None
    ready_on: date | None
    shipped_on: date | None
    delivered_on: date | None
    tracking_ref: str | None
    created_at: datetime
    # BE-07 (19 Dec, the frontend list): who ordered what, from the deal and its final quotation
    expected_reorder_date: date | None = None  # D15: stored at WON
    buyer_name: str | None = None
    company_name: str | None = None
    product: str | None = None  # the final quotation's first product line
    more_lines: int = 0  # how many more product lines the final quotation has
    quantity: Decimal | None = None  # of that first line, in its unit
    unit: str | None = None
    value: Decimal | None = None  # the final quotation's total (VAT included)
    currency: str | None = None


class FxRow(_Row):
    currency: str
    rate_to_aed: Decimal
    as_of: date
    source: str


class FxIn(BaseModel):
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    rate_to_aed: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    as_of: date


def _with_list_price(row: ProductRow, tiers: tuple[Any, ...]) -> ProductRow:
    """BE-08: "from AED x" on the product list: the lowest list price of the current version (staff only;
    the minimum price is never part of it)."""
    if not tiers:
        return row
    return row.model_copy(update={"list_price_from": min(t.list_price for t in tiers), "currency": "AED"})


async def _order_details(s: AsyncSession, rows: list[Order]) -> dict[uuid.UUID, dict[str, Any]]:
    """BE-07: the buyer, the company and the final quotation's first product line and total of each order, in
    three queries for the whole page."""
    if not rows:
        return {}
    who = {
        d: (n, c)
        for d, n, c in (
            await s.execute(
                select(Deal.id, Contact.full_name, Company.name)
                .join(Contact, Contact.id == Deal.primary_contact_id)
                .outerjoin(Company, Company.id == Deal.company_id)
                .where(Deal.id.in_([o.deal_id for o in rows]))
            )
        ).tuples()
    }
    vids = [o.final_quote_version_id for o in rows]
    versions = {
        v.id: v for v in (await s.execute(select(QuoteVersion).where(QuoteVersion.id.in_(vids)))).scalars()
    }
    lines: dict[uuid.UUID, list[QuoteLine]] = {}
    for ln in (
        await s.execute(
            select(QuoteLine)
            .where(QuoteLine.quote_version_id.in_(vids), QuoteLine.line_type == "product")
            .order_by(QuoteLine.quote_version_id, QuoteLine.line_no)
        )
    ).scalars():
        lines.setdefault(ln.quote_version_id, []).append(ln)
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for o in rows:
        name, company = who.get(o.deal_id, (None, None))
        version = versions.get(o.final_quote_version_id)
        mine = lines.get(o.final_quote_version_id, [])
        first = mine[0] if mine else None
        out[o.id] = {
            "buyer_name": name,
            "company_name": company,
            "product": first.description if first else None,
            "more_lines": max(len(mine) - 1, 0),
            "quantity": first.quantity if first else None,
            "unit": first.unit if first else None,
            "value": version.total if version else None,
            "currency": version.currency if version else None,
        }
    return out


def _own_contacts[S: Select[Any]](stmt: S, p: Principal) -> S:
    """The buyers of the salesperson's own deals; 28 Dec: with the saved buyer a visitor is shown under, and
    the visitors shown under those buyers."""
    if p.role is not Role.SALES:
        return stmt
    theirs = visible_to(select(Deal.primary_contact_id), p)
    shown_under = visible_to(select(deals.buyer_of_deal()).select_from(Deal), p)
    visitor = and_(
        deals.only_repeats(), or_(Contact.same_as_id.in_(theirs), Contact.same_as_id.in_(shown_under))
    )
    return stmt.where(or_(Contact.id.in_(theirs), Contact.id.in_(shown_under), visitor))


def _found(q: str) -> ColumnElement[bool]:
    """A buyer by name, email or phone digits, also by what a visitor shown under them typed (28 Dec)."""
    like = f"%{q.strip()}%"

    def has(who: Any) -> ColumnElement[bool]:
        return or_(who.full_name.ilike(like), who.email.ilike(like), who.phone_e164.like(like))

    visitor = aliased(Contact)
    under = exists().where(visitor.same_as_id == Contact.id, visitor.anonymised_at.is_(None), has(visitor))
    return or_(has(Contact), under)


def _own_companies[S: Select[Any]](stmt: S, p: Principal) -> S:
    """L3 (security review 19 Nov): a salesperson sees and edits the companies of their own deals' contacts,
    plus companies no contact belongs to yet (one they just created, so they can link a contact to it); never
    another salesperson's customer."""
    if p.role is not Role.SALES:
        return stmt
    mine = _own_contacts(select(Contact.company_id).where(Contact.company_id.is_not(None)), p)
    claimed = select(Contact.company_id).where(Contact.company_id.is_not(None))
    return stmt.where(or_(Company.id.in_(mine), Company.id.not_in(claimed)))


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per screen action
    r = APIRouter(tags=["records"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806

    # ---------------------------------------------------------------- contacts (§20.6)
    @r.get("/contacts", response_model=Page[ContactRow])
    async def contacts(
        s: Session, p: Staff, q: str | None = None, cursor: str | None = None, limit: Limit = 50
    ) -> Page[ContactRow]:
        """Search by name, email or phone digits. A salesperson sees the contacts of their own deals. 28 Dec:
        a visitor who typed a saved buyer's phone or email is on that buyer's page (`visitors`), not in this
        list."""
        listed = (Contact.anonymised_at.is_(None), Contact.deleted_at.is_(None), ~deals.only_repeats())
        stmt = _own_contacts(select(Contact).where(*listed), p)
        if q:
            stmt = stmt.where(_found(q))
        stmt = keyset(
            stmt, cursor, limit, Contact.created_at, Contact.id, parse=(datetime.fromisoformat, uuid.UUID)
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda c: (c.created_at, c.id))
        return Page(items=await _contact_rows(s, rows), next_cursor=nxt)

    async def _contact(s: AsyncSession, p: Principal, contact_id: uuid.UUID) -> Contact:
        found = (await s.execute(_own_contacts(select(Contact).where(Contact.id == contact_id), p))).scalar()
        if found is None:
            raise NotFound("contact not found")
        return found

    @asynccontextmanager
    async def _their_deals(s: AsyncSession, *buyers: uuid.UUID) -> AsyncIterator[None]:
        """28 Dec (fix.md 45): a detail typed here may be all that a deal of this buyer waited for."""
        waiting = await deals.lock_waiting(s, *buyers)
        yield
        for deal in waiting:
            await deals.after_save(s, ctx.deps, deal)

    async def _detail_row(s: AsyncSession, c: Contact) -> ContactDetailRow:
        (row,) = await _contact_rows(s, [c])
        saved = await s.get(Contact, c.same_as_id) if c.same_as_id is not None else None
        return ContactDetailRow(
            **row.model_dump(),
            expired_details=[
                ExpiredDetailOut.model_validate(x) for x in await deals.expired_details(s, c.id)
            ],
            same_as=deals.saved_buyer_ref(c, saved),
            visitors=[VisitorOut.model_validate(v) for v in await deals.shown_with(s, c)],
        )

    @r.get("/contacts/{contact_id}", response_model=ContactDetailRow)
    async def contact(contact_id: uuid.UUID, s: Session, p: Staff) -> ContactDetailRow:
        """§20.6 one contact (a salesperson only for contacts of their own deals), with its company, the
        ✓✓ (#179), the expired details (#216 / #297) and (28 Dec) the saved buyer this record points to
        (`same_as`) or the records that point to this buyer (`visitors`)."""
        return await _detail_row(s, await _contact(s, p, contact_id))

    @r.post("/contacts/{contact_id}/same-buyer", response_model=ContactDetailRow)
    async def same_buyer(contact_id: uuid.UUID, body: SameBuyerIn, s: Session, p: Staff) -> ContactDetailRow:
        """28 Dec (Hamthan): a person joins two records by hand; the system never does it on a guess. This
        record's enquiries go to the buyer `buyer_id` (empty: the one it points to), and what that buyer's
        record lacks is taken over; nothing saved is replaced. A website chat goes on with its own enquiries
        only. A salesperson joins records of their own deals. 409 when it is joined to another buyer already.
        Answers the buyer."""
        if p.role is Role.ADMIN:
            raise Forbidden("Admin / IT accounts cannot join buyers")
        c = await _contact(s, p, contact_id)
        if body.buyer_id is not None and body.buyer_id != c.same_as_id:
            await _contact(s, p, body.buyer_id)  # only a buyer they may see
        both = [i for i in (c.id, body.buyer_id or c.same_as_id) if i is not None]
        async with _their_deals(s, *both):
            buyer = await deals.same_buyer(s, c, body.buyer_id, Actor.user(p))
        return await _detail_row(s, buyer)

    @r.post("/contacts/{contact_id}/not-same-buyer", response_model=ContactDetailRow)
    async def not_same_buyer(contact_id: uuid.UUID, s: Session, p: Staff) -> ContactDetailRow:
        """28 Dec (Hamthan): this visitor is not the saved buyer the record points to: a buyer of their own
        again, with their enquiries. A phone or email that is the saved buyer's is taken off this record. A
        record that points to nobody comes back unchanged."""
        if p.role is Role.ADMIN:
            raise Forbidden("Admin / IT accounts cannot separate buyers")
        c = await _contact(s, p, contact_id)
        await deals.not_the_same(s, c, Actor.user(p))
        return await _detail_row(s, c)

    @r.patch("/contacts/{contact_id}", response_model=ContactDetailRow)
    async def edit_contact(
        contact_id: uuid.UUID, body: ContactEditIn, s: Session, p: Staff
    ) -> ContactDetailRow:
        """Edit name, designation, company, preferred channel, language, time zone, and (#216 / #217, 16
        Dec) the phone, email or Telegram id: one that belongs to another buyer gets 409 with the reason
        (use `claim-details`); the old value is kept in the history. A changed detail loses the ✓✓."""
        changes = body.model_dump(exclude_unset=True)
        addresses = {_IDENTITY[k]: changes.pop(k) for k in list(changes) if k in _IDENTITY}
        note = changes.pop("note", None)
        if addresses and p.role is Role.ADMIN:
            raise Forbidden("Admin / IT accounts cannot change a buyer's phone, email or Telegram id")
        c = await _contact(s, p, contact_id)
        if changes.get("company_id") is not None:  # L3: only a company this salesperson may see
            await _company(s, p, changes["company_id"])
        actor = Actor.user(p)
        async with _their_deals(s, c.id):
            if _CHANNEL in changes:  # one channel for all their deals, shown in the history of each
                wanted = changes.pop(_CHANNEL)
                await deals.choose_channel(s, c, wanted, actor, at=ctx.deps.now())
            before = {k: getattr(c, k) for k in changes}
            for k, v in changes.items():
                setattr(c, k, v)
            moved = await deals.edit_identity(s, c, addresses, note, actor) if addresses else {}
            await s.flush()
            if changes or moved:
                now = {**changes, **moved}
                await record(s, actor, "contact.updated", "contact", c.id, before=before, after=now)
        return await _detail_row(s, c)

    @r.post("/contacts/{contact_id}/claim-details", response_model=ContactDetailRow)
    async def claim_details(
        contact_id: uuid.UUID, body: ClaimDetailsIn, s: Session, p: Staff
    ) -> ContactDetailRow:
        """#297 step 3 (16 Dec): "these details now belong to a new buyer". After talking to the buyer, the
        salesperson (or the manager / MD) moves a phone, email or Telegram id that another buyer holds to this
        buyer: it is marked expired on the other buyer, kept in their history with the note, and their deals
        stay where they are. A detail nobody holds is simply added."""
        if p.role is Role.ADMIN:
            raise Forbidden("Admin / IT accounts cannot change a buyer's phone, email or Telegram id")
        details = {_IDENTITY[k]: v for k, v in body.model_dump(exclude={"note"}).items() if v is not None}
        if not details:
            raise RuleViolation("give the phone, email or Telegram id that now belongs to this buyer")
        c = await _contact(s, p, contact_id)
        async with _their_deals(s, c.id):
            moved = await deals.claim_details(s, c, details, body.note.strip(), Actor.user(p))
            await record(
                s,
                Actor.user(p),
                "contact.details_claimed",
                "contact",
                c.id,
                after={**moved, "note": body.note.strip()},
            )
        return await _detail_row(s, c)

    # ---------------------------------------------------------------- companies (§20.6)
    async def _company(s: AsyncSession, p: Principal, company_id: uuid.UUID) -> Company:
        found = (await s.execute(_own_companies(select(Company).where(Company.id == company_id), p))).scalar()
        if found is None:
            raise NotFound("company not found")
        return found

    @r.get("/companies", response_model=Page[CompanyRow])
    async def companies(
        s: Session, p: Staff, q: str | None = None, cursor: str | None = None, limit: Limit = 50
    ) -> Page[CompanyRow]:
        """§20.6 companies: search by name, newest first. A salesperson sees the companies of their own deals'
        contacts and companies nobody is linked to yet (L3)."""
        stmt = _own_companies(
            select(Company).where(Company.anonymised_at.is_(None), Company.deleted_at.is_(None)), p
        )
        if q:
            stmt = stmt.where(Company.name.ilike(f"%{q.strip()}%"))
        stmt = keyset(
            stmt, cursor, limit, Company.created_at, Company.id, parse=(datetime.fromisoformat, uuid.UUID)
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda c: (c.created_at, c.id))
        return Page(items=[CompanyRow.model_validate(c) for c in rows], next_cursor=nxt)

    @r.get("/companies/{company_id}", response_model=CompanyRow)
    async def company(company_id: uuid.UUID, s: Session, p: Staff) -> CompanyRow:
        """#211 (16 Dec): one company, with the list's visibility (a salesperson: the companies of their own
        deals' contacts and those nobody is linked to yet); 404 when unknown, deleted or not visible."""
        found = await _company(s, p, company_id)
        if found.deleted_at is not None or found.anonymised_at is not None:
            raise NotFound("company not found")
        return CompanyRow.model_validate(found)

    @r.post("/companies", response_model=CompanyRow, status_code=201)
    async def create_company(body: CompanyIn, s: Session, p: Staff) -> CompanyRow:
        """Create a company record."""
        company = Company(**body.model_dump())
        s.add(company)
        await s.flush()
        await record(s, Actor.user(p), "company.created", "company", company.id, after=body.model_dump())
        return CompanyRow.model_validate(company)

    @r.patch("/companies/{company_id}", response_model=CompanyRow)
    async def edit_company(company_id: uuid.UUID, body: CompanyIn, s: Session, p: Staff) -> CompanyRow:
        """Edit a company record (logged); a salesperson only a company they may see (L3)."""
        company = await _company(s, p, company_id)
        changes = body.model_dump(exclude_unset=True)
        before = {k: getattr(company, k) for k in changes}
        for k, v in changes.items():
            setattr(company, k, v)
        await s.flush()
        await record(s, Actor.user(p), "company.updated", "company", company.id, before=before, after=changes)
        return CompanyRow.model_validate(company)

    # ---------------------------------------------------------------- product catalogue (§20.7, D22)
    @r.get("/products", response_model=list[ProductRow])
    async def products(
        s: Session,
        _: Staff,
        *,
        category: str | None = None,
        quotable: bool | None = None,
        for_sale: bool | None = None,
    ) -> list[ProductRow]:
        """§20.7 product catalogue with the CRM-owned fields (MOQ, lead time, quotable) and CMS sync state;
        #381: `website_warning` on a priced item the website does not show. `for_sale=true` (27 Dec): only
        the items a deal or a quotation can take, for every product picker (no packing parts, raw material or
        switched-off items; any other code is refused with 422 `not_for_sale`)."""
        stmt = (
            select(Product).where(Product.deleted_at.is_(None)).order_by(Product.category_code, Product.sku)
        )
        if category:
            stmt = stmt.where(Product.category_code == category)
        if quotable is not None:
            stmt = stmt.where(Product.is_quotable.is_(quotable))
        if for_sale is not None:
            sold = and_(Product.sellable, Product.is_active)
            stmt = stmt.where(sold if for_sale else ~sold)
        items = list((await s.execute(stmt)).scalars())
        tiers = await current_tiers_many(s, [x.id for x in items], ctx.deps.now())
        gaps = await catalogue.website_gaps(s, items, {pid for pid, rows in tiers.items() if rows})
        return [
            _with_list_price(ProductRow.model_validate(x), tiers.get(x.id, ())).model_copy(
                update={"website_warning": gaps.get(x.id)}
            )
            for x in items
        ]

    @r.post("/products", response_model=ProductRow, status_code=201)
    async def add_product(body: ProductCreateIn, s: Session, p: HumanManager) -> ProductRow:
        """#205 / #213 (16 Dec): the manager or the MD (MFA) adds one product, checked like a row of the
        product workbook; its text goes to the CMS as a draft for the manager to publish (`website`, default
        yes). 409 `product_exists` when the code exists already (an ERP item or any product: edit it instead);
        422 `product_invalid` with every problem (`errors`: field, error). Quotable once it has a price."""
        product = await catalogue.add_product(
            s, body.model_dump(exclude_none=True), actor=Actor.user(p), now=ctx.deps.now()
        )
        return ProductRow.model_validate(product)

    @r.get("/products/unpriced", response_model=list[UnpricedOut])
    async def unpriced(s: Session, _: Manager) -> list[UnpricedOut]:
        """#126 (decided 3 Dec): every product must have a price. The for-sale, active catalogue items that
        have no current price tier or are switched off for quoting (custom-printing items are priced by hand
        by design and not listed). Manager / MD; a quote that meets one also warns them."""
        stmt = (
            select(Product)
            .where(
                Product.sellable.is_(True), Product.is_active.is_(True), Product.custom_printing.is_(False)
            )
            .order_by(Product.sku)
        )
        items = list((await s.execute(stmt)).scalars())
        tiers = await current_tiers_many(s, [x.id for x in items], ctx.deps.now())
        out: list[UnpricedOut] = []
        for x in items:
            why = "not_quotable" if not x.is_quotable else None if tiers.get(x.id) else "no_price_tiers"
            if why is not None:
                out.append(UnpricedOut(id=x.id, sku=x.sku, name=x.name, brand=x.brand, why=why))
        return out

    @r.get("/products/{product_id}", response_model=ProductDetail)
    async def product(product_id: uuid.UUID, s: Session, _: Staff) -> ProductDetail:
        """One product with its specification (from the CMS) and CRM-owned fields; #283 (16 Dec): its ERP
        Category and the ERP packing items whose description names its model (the 8342's outer cartons and
        lids; not for sale, staff only)."""
        found = await get_or_404(s, Product, product_id, "product not found")
        tiers = await current_tiers_many(s, [found.id], ctx.deps.now())
        gaps = await catalogue.website_gaps(s, [found], {pid for pid, rows in tiers.items() if rows})
        return ProductDetail.model_validate(found).model_copy(
            update={
                "erp_category": found.erp_category,
                "packing_items": await _packing_items(s, found),
                "website_warning": gaps.get(found.id),
            }
        )

    async def _packing_items(s: AsyncSession, product: Product) -> list[PackingItemOut]:
        model = _MODEL.match(product.erp_part_no or product.sku)
        if model is None:
            return []
        rows = await s.execute(
            select(Product)
            .where(
                Product.id != product.id,
                Product.deleted_at.is_(None),
                Product.sellable.is_(False),
                Product.erp_description.op("~*")(rf"\m{model.group(1)}\M"),
            )
            .order_by(Product.erp_description, Product.brand)
            .limit(50)
        )
        return [
            PackingItemOut(
                sku=x.sku,
                description=x.erp_description or x.name,
                brand=x.brand,
                packing=x.erp_packing,
                category=x.erp_category,
            )
            for x in rows.scalars()
        ]

    @r.patch("/products/{product_id}", response_model=ProductRow)
    async def edit_product(
        product_id: uuid.UUID, body: ProductEditIn, s: Session, p: HumanManager
    ) -> ProductRow:
        """Manager (MFA): MOQ for quoting, default delivery time, quotable/active (D22: CRM-owned fields)."""
        found = await get_or_404(s, Product, product_id, "product not found", lock=True)
        changes = body.model_dump(exclude_unset=True)
        if "pieces_per_unit" in changes:  # #282: the unit name wins over the old carton name
            changes["carton_qty"] = changes.pop("pieces_per_unit")
        if (
            changes.get("category_code") is not None
            and await s.get(ProductCategory, changes["category_code"]) is None
        ):
            raise RuleViolation(
                "this category does not exist: pick one from the category list",
                reason="unknown_category",
                fields=["category_code"],
            )
        if "category_code" in changes and changes["category_code"] is None:
            changes.pop("category_code")  # every item keeps a category
        before = {k: getattr(found, k) for k in changes}
        for k, v in changes.items():
            setattr(found, k, v)
        lo, hi = found.default_lead_days_min, found.default_lead_days_max
        if lo is not None and hi is not None and lo > hi:  # ARIFA-006: a 422, not the database's 500
            raise RuleViolation(
                "the minimum delivery days may not exceed the maximum",
                reason="lead_days",
                fields=["lead_days"],
            )
        await s.flush()
        await record(s, Actor.user(p), "product.updated", "product", found.id, before=before, after=changes)
        return ProductRow.model_validate(found)

    # ---------------------------------------------------------------- orders (§20.9)
    @r.get("/orders", response_model=Page[OrderRow])
    async def orders(
        s: Session,
        p: Staff,
        status: str | None = None,
        cursor: str | None = None,
        limit: Limit = 50,
    ) -> Page[OrderRow]:
        """§20.9 orders (a salesperson: their own deals), newest first."""
        stmt = select(Order).join(Deal, Deal.id == Order.deal_id)
        stmt = visible_to(stmt, p)
        if status:
            stmt = stmt.where(Order.status == status)
        stmt = keyset(
            stmt, cursor, limit, Order.created_at, Order.id, parse=(datetime.fromisoformat, uuid.UUID)
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda o: (o.created_at, o.id))
        details = await _order_details(s, rows)
        return Page(
            items=[OrderRow.model_validate(o).model_copy(update=details.get(o.id, {})) for o in rows],
            next_cursor=nxt,
        )

    # ---------------------------------------------------------------- FX (§10, §20.11, D38)
    @r.get("/fx-rates", response_model=list[FxRow])
    async def fx_rates(s: Session, _: Manager) -> list[FxRow]:
        """The latest rate per currency (the one quotes use)."""
        stmt = (
            select(FxRate)
            .where(FxRate.currency.in_(QUOTE_CURRENCIES))
            .distinct(FxRate.currency)
            .order_by(FxRate.currency, FxRate.as_of.desc())
        )
        return [FxRow.model_validate(x) for x in (await s.execute(stmt)).scalars()]

    @r.post("/fx-rates", response_model=FxRow, status_code=201)
    async def fx_override(body: FxIn, s: Session, p: HumanManager) -> FxRow:
        """D38 "the manager can override": a manual rate for a day (it replaces that day's rate)."""
        if body.currency == "AED":
            raise Forbidden("AED is the base currency")
        if body.currency not in QUOTE_CURRENCIES:
            raise RuleViolation("quotations are in AED or USD: only USD has a rate", reason="currency")
        row = await s.get(FxRate, (body.currency, body.as_of))
        before = {"rate_to_aed": row.rate_to_aed, "source": row.source} if row else None
        if row is None:
            row = FxRate(
                currency=body.currency, as_of=body.as_of, rate_to_aed=body.rate_to_aed, source="manual"
            )
            s.add(row)
        else:
            row.rate_to_aed, row.source = body.rate_to_aed, "manual"
        await s.flush()
        await record(
            s,
            Actor.user(p),
            "fx.override",
            "fx_rate",
            f"{body.currency}:{body.as_of}",
            before=before,
            after={"rate_to_aed": body.rate_to_aed, "source": "manual"},
        )
        return FxRow.model_validate(row)

    return r
