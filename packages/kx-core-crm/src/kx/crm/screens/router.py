"""§20 screens: my inbox, price list (tiers, Excel import/export, change history), stock table. Thin:
services do the work."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.db import get_or_404
from kx.core.errors import DomainError
from kx.crm._shared.api_context import ApiContext, Staff
from kx.crm._shared.journal import Actor
from kx.crm.deals import api as deal_api
from kx.crm.inbox import api as inbox
from kx.crm.models import AuditEvent, Material, Product, ProductPriceTier, StockItem, User
from kx.crm.orders import api as orders
from kx.crm.pricing import api as price_lists
from kx.crm.quotes import api as quotes
from kx.crm.reports.api import PRICE_LIST_ACTIONS

# §3 "Edit price list: manager and admin" (a person with MFA: prices are money)
PriceEditor = Annotated[Principal, Depends(require_human_mfa(Role.MANAGER, Role.ADMIN))]
StockEditor = Annotated[Principal, Depends(require_role(Role.MANAGER, Role.ADMIN))]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class InboxItemOut(_Out):
    kind: str
    ref_id: str
    deal_id: uuid.UUID
    deal_number: str
    title: str
    due_at: datetime | None
    created_at: datetime
    overdue: bool
    title_en: str | None = None  # #323 (16 Dec): the English of a buyer's message not written in English
    # BE-23 (frontend, 19 Dec): the buyer first
    buyer_name: str | None = None
    buyer_identified: bool = False
    buyer_confirmed: bool = False
    company_name: str | None = None


class TasksDoneIn(BaseModel):
    """BE-32 (frontend, 19 Dec): several inbox tasks closed in one call."""

    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class TaskRefused(BaseModel):
    id: uuid.UUID
    reason: str  # the refusal's code or reason: not_found, forbidden, closes_itself ...


class TasksDoneOut(BaseModel):
    done: list[uuid.UUID]
    refused: list[TaskRefused]


class TaskOut(_Out):
    """An inbox task after "Done" (CRM-04, WP-E8)."""

    id: uuid.UUID
    deal_id: uuid.UUID | None
    kind: str
    status: Literal["open", "done", "cancelled"]
    assigned_user_id: uuid.UUID | None
    due_at: datetime | None
    created_at: datetime
    done_at: datetime | None
    done_by: uuid.UUID | None


class PriceTierOut(_Out):
    id: uuid.UUID
    product_id: uuid.UUID
    min_qty: Decimal
    max_qty: Decimal | None
    list_price: Decimal
    min_price: Decimal | None
    currency: str
    valid_from: datetime
    # #362 (26 Dec): the unit the tier is written in: above 1, min / max count units of that many pieces and
    # the prices are per unit; 1 = pieces (or kg). New tiers take the item's "Pieces per unit".
    pieces_per_unit: int = 1
    # current = quotes use it now; scheduled = a later valid_from; superseded = history (CRM-01). Set on the
    # price-list read; None on the answer to a single tier change.
    status: Literal["current", "scheduled", "superseded"] | None = None
    # 27 Dec: what looks wrong beside the other tiers: a bigger quantity that costs more, or quantities with
    # no price (the AI cannot quote them). Shown beside the tier; nothing is refused
    warning: str | None = None


_DUBAI = ZoneInfo("Asia/Dubai")


def _dubai_when_bare(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=_DUBAI)


StartsAt = Annotated[datetime, AfterValidator(_dubai_when_bare)]


class PriceTierIn(BaseModel):
    min_qty: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    max_qty: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    list_price: Decimal = Field(gt=0, max_digits=14, decimal_places=6)
    min_price: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=6)
    valid_from: StartsAt | None = None


class PriceTierPatch(BaseModel):
    min_qty: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    max_qty: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    list_price: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=6)
    min_price: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=6)
    # #364 (26 Dec): the date the price list starts. It belongs to the whole list, so every quantity of the
    # item in that list moves with it (422 `price_list_order` / `price_list_gap`). A date without a time zone
    # is Dubai time
    valid_from: StartsAt | None = None


class RowErrorOut(BaseModel):
    row: int
    field: str
    error: str


class TierMoveOut(BaseModel):
    """#212 (16 Dec): one uploaded tier against today's price for the same quantity (units)."""

    row: int
    sku: str
    min_qty: Decimal
    max_qty: Decimal | None
    old_price: Decimal | None  # null: no price yet for this quantity
    new_price: Decimal
    old_min_price: Decimal | None
    new_min_price: Decimal | None
    move_pct: Decimal | None  # + rise / - drop, in %
    big: bool  # moves more than `big_change_pct`: the upload needs confirm=true


class ExpiringQuoteOut(BaseModel):
    """#212: a sent quotation this upload would make outdated. A list-price one expires at once and its
    re-quote is drafted (#131); a negotiated one keeps its own end date (`negotiated`, #130)."""

    deal_id: uuid.UUID
    deal_number: str
    version_id: uuid.UUID
    version_no: int
    changed_lines: list[str]
    direction: str
    negotiated: bool


class ImportOut(BaseModel):
    saved: int
    errors: list[RowErrorOut]
    # #212 (16 Dec): the preview (`dry_run=true`) and the saved upload both list each tier's old and new
    # price; the preview also lists the sent quotations the upload would make outdated
    dry_run: bool = False
    big_change_pct: Decimal | None = None
    needs_confirm: bool = False
    tiers: list[TierMoveOut] = []
    expiring_quotes: list[ExpiringQuoteOut] = []


class ChangeOut(_Out):
    """One logged change (§3 "every change is logged"): who, when, what, old and new value."""

    # kx.crm.texts.router has a model of the same name, so the OpenAPI component name carries the module
    # path: pinned to the pre-ADR-0001 module path to keep the published name (the module itself is gone).
    __module__ = "kx.crm.api.screens"

    at: datetime
    actor_type: str
    actor_id: str
    action: str
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class StockOut(_Out):
    id: uuid.UUID
    item_type: str
    product_id: uuid.UUID | None
    material_code: str | None
    quantity: Decimal
    reserved_quantity: Decimal
    unit: str
    # BE-09 (19 Dec, the frontend list): what the item is, and who changed it last (from the change log)
    product_sku: str | None = None
    product_name: str | None = None
    material_name: str | None = None
    source: str | None = None  # manual (the stock table) | erp (the ERP import)
    updated_at: datetime | None = None
    updated_by: str | None = None  # the user id, or the job that changed it
    updated_by_name: str | None = None  # null for a job

    @field_validator("updated_by", mode="before")
    @classmethod
    def _as_text(cls, v: object) -> object:
        return str(v) if isinstance(v, uuid.UUID) else v  # the row's user id, or a job's name


class StockChangeOut(BaseModel):
    """BE-09: one change of a stock item: when, who, what (`after`: delta, quantity, reserved)."""

    at: datetime
    action: str  # stock.adjust | stock.reserve | stock.release | stock.consume | stock.erp_set ...
    actor_type: str
    actor_id: str
    actor_name: str | None = None
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class StockIn(BaseModel):
    product_id: uuid.UUID | None = None
    material_code: str | None = None
    quantity: Decimal = Field(ge=0, max_digits=16, decimal_places=3)
    unit: str = "pcs"


async def _names(s: AsyncSession, ids: Sequence[str]) -> dict[str, str]:
    """The staff names of these user ids (ids that are not a user's are left out)."""
    uids = {uuid.UUID(i) for i in ids if _is_uuid(i)}
    if not uids:
        return {}
    rows = await s.execute(select(User.id, User.full_name).where(User.id.in_(uids)))
    return {str(i): n for i, n in rows.tuples()}


async def _stock_history(s: AsyncSession, stock_id: uuid.UUID, limit: int) -> list[StockChangeOut]:
    await get_or_404(s, StockItem, stock_id, "stock item not found")
    events = list(
        (
            await s.execute(
                select(AuditEvent)
                .where(AuditEvent.entity_type == "stock_item", AuditEvent.entity_id == str(stock_id))
                .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    names = await _names(s, [str(e.actor_id) for e in events if e.actor_type == "user"])
    return [
        StockChangeOut(
            at=e.at,
            action=e.action,
            actor_type=e.actor_type,
            actor_id=str(e.actor_id),
            actor_name=names.get(str(e.actor_id)) if e.actor_type == "user" else None,
            before=e.before,
            after=e.after,
        )
        for e in events
    ]


def _is_uuid(text: str) -> bool:
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True


async def _stock_rows(s: AsyncSession, items: list[StockItem]) -> list[StockOut]:
    """BE-09: the stock rows with the product's code and name, the material's name and the last change (who
    and when) from the change log, in four queries for the whole table."""
    if not items:
        return []
    pids = [i.product_id for i in items if i.product_id]
    products = {
        pid: (sku, name)
        for pid, sku, name in (
            await s.execute(select(Product.id, Product.sku, Product.name).where(Product.id.in_(pids)))
        ).tuples()
    }
    codes = [i.material_code for i in items if i.material_code]
    materials = dict(
        (await s.execute(select(Material.code, Material.name).where(Material.code.in_(codes)))).tuples().all()
    )
    last = {
        e.entity_id: e
        for e in (
            await s.execute(
                select(AuditEvent)
                .distinct(AuditEvent.entity_id)
                .where(
                    AuditEvent.entity_type == "stock_item",
                    AuditEvent.entity_id.in_([str(i.id) for i in items]),
                )
                .order_by(AuditEvent.entity_id, AuditEvent.at.desc(), AuditEvent.id.desc())
            )
        ).scalars()
    }
    names = await _names(s, [str(e.actor_id) for e in last.values() if e.actor_type == "user"])
    out: list[StockOut] = []
    for i in items:
        sku, name = products.get(i.product_id, (None, None)) if i.product_id else (None, None)
        change = last.get(str(i.id))
        out.append(
            StockOut.model_validate(i).model_copy(
                update={
                    "product_sku": sku,
                    "product_name": name,
                    "material_name": materials.get(i.material_code) if i.material_code else None,
                    "source": i.source,
                    "updated_at": change.at if change else i.updated_at,
                    "updated_by": str(change.actor_id)
                    if change
                    else (str(i.updated_by) if i.updated_by else None),
                    "updated_by_name": names.get(str(change.actor_id)) if change else None,
                }
            )
        )
    return out


def _import_out(
    saved: int,
    errors: Sequence[price_lists.RowError],
    moves: Sequence[price_lists.TierMove],
    pct: Decimal,
    *,
    dry_run: bool,
    expiring: list[ExpiringQuoteOut] | None = None,
) -> ImportOut:
    return ImportOut(
        saved=saved,
        errors=[RowErrorOut(row=e.row, field=e.field, error=e.error) for e in errors],
        dry_run=dry_run,
        big_change_pct=pct,
        needs_confirm=any(m.big for m in moves),
        tiers=[
            TierMoveOut(
                row=m.row,
                sku=m.sku,
                min_qty=m.min_qty,
                max_qty=m.max_qty,
                old_price=m.old_price,
                new_price=m.new_price,
                old_min_price=m.old_min_price,
                new_min_price=m.new_min_price,
                move_pct=m.move_pct,
                big=m.big,
            )
            for m in moves
        ],
        expiring_quotes=expiring or [],
    )


async def _preview(s: AsyncSession, data: bytes, now: datetime, actor: Actor, pct: Decimal) -> ImportOut:
    """#212: the upload checked and compared, nothing saved. The quotations it would make outdated are found
    by saving it inside a savepoint, reading them, and rolling the savepoint back."""
    prepared = await price_lists.prepare_import(s, data, at=now, big_change_pct=pct)
    expiring: list[ExpiringQuoteOut] = []
    if not prepared.errors:
        before = {o.version_id for o in await quotes.outdated_quotes(s, now)}
        async with s.begin_nested() as trial:
            await price_lists.save_import(s, prepared, valid_from=now, actor=actor)
            expiring = [
                ExpiringQuoteOut(
                    deal_id=o.deal_id,
                    deal_number=o.deal_number,
                    version_id=o.version_id,
                    version_no=o.version_no,
                    changed_lines=list(o.changed_lines),
                    direction=o.direction,
                    negotiated=o.negotiated,
                )
                for o in await quotes.outdated_quotes(s, now)
                if o.version_id not in before
            ]
            await trial.rollback()
    return _import_out(0, prepared.errors, prepared.moves, pct, dry_run=True, expiring=expiring)


async def _close_all(s: AsyncSession, p: Principal, ids: list[uuid.UUID], now: datetime) -> TasksDoneOut:
    """BE-32: each task closed in its own savepoint, so one refusal never undoes the others."""
    done: list[uuid.UUID] = []
    refused: list[TaskRefused] = []
    for task_id in dict.fromkeys(ids):  # a repeated id counts once
        try:
            async with s.begin_nested():
                await inbox.mark_done(s, p, task_id, now)
        except DomainError as exc:
            refused.append(TaskRefused(id=task_id, reason=str(exc.extra.get("reason") or exc.code)))
        else:
            done.append(task_id)
    return TasksDoneOut(done=done, refused=refused)


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per route
    r = APIRouter()
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.get("/inbox", response_model=list[InboxItemOut], tags=["inbox"])
    async def my_inbox(
        s: Session, p: Staff, limit: Annotated[int, Query(ge=1, le=500)] = 200
    ) -> list[InboxItemOut]:
        """§20.2: approvals, change requests, below-minimum alerts, buyer messages on handed-over deals."""
        items = await inbox.inbox_for(s, p, deps.now(), limit)
        buyers = await deal_api.buyers_by_deal(s, [i.deal_id for i in items])
        return [InboxItemOut.model_validate(i).model_copy(update=buyers.get(i.deal_id, {})) for i in items]

    @r.post("/tasks/{task_id}/done", response_model=TaskOut, tags=["inbox"])
    async def task_done(task_id: uuid.UUID, s: Session, p: Staff) -> TaskOut:
        """CRM-04: close an inbox task the salesperson dealt with (`ref_id` of the inbox item): buyer not
        reached, unclear stop reviewed, special-price decline told, LOST proposal dismissed, a buyer message
        after a sent quote checked (no final quote needed, #138). The assignee (or
        the colleague covering them), the manager and the MD; others 403. Idempotent: a closed task comes
        back unchanged. 422 `closes_itself` for a kind the CRM closes when the work is done."""
        return TaskOut.model_validate(await inbox.mark_done(s, p, task_id, deps.now()))

    @r.post("/tasks/done", response_model=TasksDoneOut, tags=["inbox"])
    async def tasks_done(body: TasksDoneIn, s: Session, p: Staff) -> TasksDoneOut:
        """BE-32 (frontend, 19 Dec): "Mark N done" in one call. Each task follows the rules of
        `POST /tasks/{task_id}/done`; one refused task never stops the others. Answers which were done and
        which were refused, with the reason."""
        return await _close_all(s, p, body.ids, deps.now())

    # ------------------------------------------------------------ price list (§10, §20.7)
    @r.get("/products/{product_id}/price-tiers", response_model=list[PriceTierOut], tags=["price list"])
    async def tiers(product_id: uuid.UUID, s: Session, _: Staff, history: bool = False) -> list[PriceTierOut]:
        """§20.7 price list: the quantity tiers of one product (list price and minimum per tier). Default:
        the current version and any scheduled one (`status` says which); `history=true` adds superseded
        versions. `warning` (27 Dec): a bigger quantity that costs more, or quantities with no price."""
        product = await get_or_404(s, Product, product_id, f"product {product_id} not found")  # ARIFA-010
        warnings = await price_lists.warnings_for(s, product, deps.now())
        return [
            PriceTierOut.model_validate(t).model_copy(
                update={"status": status, "warning": warnings.get(t.id)}
            )
            for t, status in await price_lists.tiers_for(s, product_id, deps.now(), history=history)
        ]

    async def _tier_out(s: AsyncSession, tier: ProductPriceTier) -> PriceTierOut:
        product = await s.get(Product, tier.product_id)
        assert product is not None
        warnings = await price_lists.warnings_for(s, product, deps.now())
        return PriceTierOut.model_validate(tier).model_copy(update={"warning": warnings.get(tier.id)})

    @r.post(
        "/products/{product_id}/price-tiers",
        response_model=PriceTierOut,
        status_code=201,
        tags=["price list"],
    )
    async def add_tier(product_id: uuid.UUID, body: PriceTierIn, s: Session, p: PriceEditor) -> PriceTierOut:
        """Manager (MFA): add a quantity tier (every change is logged, §3)."""
        tier = await price_lists.add_tier(
            s,
            product_id,
            min_qty=body.min_qty,
            max_qty=body.max_qty,
            list_price=body.list_price,
            min_price=body.min_price,
            valid_from=body.valid_from,  # none: joins the price list in force (CRM-01)
            now=deps.now(),
            actor=Actor.user(p),
        )
        return await _tier_out(s, tier)

    @r.patch("/price-tiers/{tier_id}", response_model=PriceTierOut, tags=["price list"])
    async def edit_tier(tier_id: uuid.UUID, body: PriceTierPatch, s: Session, p: PriceEditor) -> PriceTierOut:
        """Manager (MFA): change a tier's prices or quantities (logged with old and new value). #364: a new
        `valid_from` moves the whole price list the tier belongs to (every quantity of the item in it)."""
        changes: dict[str, Any] = body.model_dump(exclude_unset=True)
        tier = await price_lists.update_tier(s, tier_id, changes, Actor.user(p), now=deps.now())
        return await _tier_out(s, tier)

    @r.delete("/price-tiers/{tier_id}", status_code=204, tags=["price list"])
    async def remove_tier(tier_id: uuid.UUID, s: Session, p: PriceEditor) -> None:
        """Manager (MFA): delete a tier (logged)."""
        await price_lists.delete_tier(s, tier_id, Actor.user(p), deps.now())

    @r.post("/price-list/import", response_model=ImportOut, tags=["price list"])
    async def import_price_list(
        request: Request,
        s: Session,
        p: PriceEditor,
        *,
        dry_run: Annotated[bool, Query()] = False,
        confirm: Annotated[bool, Query()] = False,
        file_name: Annotated[str | None, Query(max_length=255)] = None,  # #288: the import history
    ) -> ImportOut:
        """Body: the .xlsx file (columns sku, min_qty, max_qty, list_price, min_price, currency; quantities
        in the item's units). #212 (16 Dec): first `dry_run=true`, the preview, which saves nothing: every
        tier with its old and new price, the bad rows, and the sent quotations the change would make
        outdated. Then the same file without `dry_run` saves it ("Apply"). #210: a file with bad rows answers
        422 `price_list_rows` with every bad row (`errors`: row, field, error) and saves nothing. A price that
        moves more than the setting `pricing.big_change_pct` (30 %) answers 422 `price_list_big_change`
        (`big_changes`) until it is sent with `confirm=true`."""
        data, now, actor = await request.body(), deps.now(), Actor.user(p)
        pct = (await deps.settings.get(s)).pricing_big_change_pct
        if not dry_run:
            result = await price_lists.import_xlsx(
                s, data, valid_from=now, actor=actor, confirm=confirm, big_change_pct=pct, file_name=file_name
            )
            return _import_out(result.saved, result.errors, result.moves, pct, dry_run=False)
        return await _preview(s, data, now, actor, pct)

    @r.get("/price-list/export", tags=["price list"])
    async def export_price_list(s: Session, _: Staff) -> Response:
        """Download the price list as Excel (the same layout the import accepts)."""
        data = await price_lists.export_xlsx(s, deps.now())
        return Response(
            data, media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="price-list.xlsx"'}
        )

    @r.get("/products/{product_id}/history", response_model=list[ChangeOut], tags=["price list"])
    async def product_history(
        product_id: uuid.UUID, s: Session, _: Staff, limit: Annotated[int, Query(ge=1, le=500)] = 100
    ) -> list[ChangeOut]:
        """§20.7 change history of one product: its CRM-owned fields and its price tiers, newest first."""
        await get_or_404(s, Product, product_id, f"product {product_id} not found")  # ARIFA-010
        pid = str(product_id)
        own = (AuditEvent.entity_type == "product") & (AuditEvent.entity_id == pid)
        tier = (AuditEvent.entity_type == "price_tier") & or_(
            AuditEvent.after["product_id"].astext == pid, AuditEvent.before["product_id"].astext == pid
        )
        stmt = (
            select(AuditEvent)
            .where(or_(own, tier))
            .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
            .limit(limit)
        )
        return [ChangeOut.model_validate(e) for e in (await s.execute(stmt)).scalars()]

    @r.get("/price-list/history", response_model=list[ChangeOut], tags=["price list"])
    async def price_list_history(
        s: Session, _: Staff, limit: Annotated[int, Query(ge=1, le=500)] = 100
    ) -> list[ChangeOut]:
        """§20.7 change history of the whole price list (tier edits and Excel imports), newest first."""
        stmt = (
            select(AuditEvent)
            .where(AuditEvent.action.in_(PRICE_LIST_ACTIONS))
            .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
            .limit(limit)
        )
        return [ChangeOut.model_validate(e) for e in (await s.execute(stmt)).scalars()]

    # ------------------------------------------------------------ stock table (§15.5, §20.8)
    @r.get("/stock", response_model=list[StockOut], tags=["stock"])
    async def stock(s: Session, _: Staff) -> list[StockOut]:
        """§20.8 stock table: quantity on hand per product or material."""
        rows = (await s.execute(select(StockItem).order_by(StockItem.item_type, StockItem.id))).scalars()
        return await _stock_rows(s, list(rows))

    @r.get("/stock/{stock_id}/history", response_model=list[StockChangeOut], tags=["stock"])
    async def stock_history(
        stock_id: uuid.UUID, s: Session, _: Staff, limit: Annotated[int, Query(ge=1, le=500)] = 100
    ) -> list[StockChangeOut]:
        """BE-09 (19 Dec): one stock item's changes, newest first (the stock table and the ERP import), with
        the person's name."""
        return await _stock_history(s, stock_id, limit)

    @r.put("/stock", response_model=StockOut, tags=["stock"])
    async def set_stock(body: StockIn, s: Session, p: StockEditor) -> StockOut:
        """Manager or admin: set the quantity on hand of a product or material (logged)."""
        item = await orders.set_stock(
            s,
            product_id=body.product_id,
            material_code=body.material_code,
            quantity=body.quantity,
            unit=body.unit,
            actor=Actor.user(p),
        )
        await s.refresh(item)
        return (await _stock_rows(s, [item]))[0]

    return r
