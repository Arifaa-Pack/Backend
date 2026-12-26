"""18 Nov: the product workbook (one Excel file for products, prices and categories). Thin: the rules are in
`kx.crm.catalogue.workbook`. Screen flow: Download -> edit in Excel -> Upload (preview) -> Apply."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.errors import RuleViolation
from kx.crm._shared.api_context import STAFF, ApiContext
from kx.crm._shared.journal import Actor
from kx.crm.catalogue import costs, erp_import, erp_items, imports, variants, workbook

# client decision 18 Nov: manager, MD and admin (a person with MFA: the workbook changes prices)
Editor = Annotated[Principal, Depends(require_human_mfa(Role.MANAGER, Role.MD, Role.ADMIN))]
# D61: the ERP import and variant links touch no price: manager, MD or admin, signed in
Catalogue = Annotated[Principal, Depends(require_role(Role.MANAGER, Role.ADMIN))]
# #80: the for-sale switch is the manager's (the MD holds every role)
SaleSwitch = Annotated[Principal, Depends(require_role(Role.MANAGER))]
# #112: the ERP cost is for the manager and the MD only, signed in with MFA (like the minimum prices)
CostReader = Annotated[Principal, Depends(require_human_mfa(Role.MANAGER))]
Staff = Annotated[Principal, Depends(require_role(*STAFF))]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_BYTES = 10 * 1024 * 1024


class IssueOut(BaseModel):
    sheet: str
    row: int
    column: str
    message: str


class FieldChangeOut(BaseModel):
    field: str
    before: Any
    after: Any


class ProductChangeOut(BaseModel):
    code: str
    row: int
    is_new: bool
    changes: list[FieldChangeOut]
    website_draft: bool  # this product's details will be saved in the CMS as a draft


class TierChangeOut(BaseModel):
    code: str
    before: list[list[str | None]]  # [from qty, to qty, list price, minimum price]
    after: list[list[str | None]]


class CategoryChangeOut(BaseModel):
    code: str
    is_new: bool
    changes: list[FieldChangeOut]


class SummaryOut(BaseModel):
    new_products: int
    updated_products: int
    unchanged_products: int
    price_lists_changed: int
    categories_changed: int
    website_drafts: int


class PreviewOut(BaseModel):
    token: str  # send it back with the same file to apply
    ok: bool
    summary: SummaryOut
    errors: list[IssueOut]
    warnings: list[IssueOut]
    products: list[ProductChangeOut]
    price_lists: list[TierChangeOut]
    categories: list[CategoryChangeOut]


class AppliedOut(BaseModel):
    products_created: int
    products_updated: int
    price_lists_changed: int
    categories_changed: int
    website_drafts: int


def _txt(v: Any) -> str | None:
    return None if v is None else format(v.normalize(), "f") if hasattr(v, "normalize") else str(v)


def _preview_out(pv: workbook.Preview) -> PreviewOut:
    p = pv.plan
    return PreviewOut(
        token=pv.token,
        ok=p.ok,
        summary=SummaryOut(
            new_products=sum(x.is_new for x in p.products),
            updated_products=sum(not x.is_new for x in p.products),
            unchanged_products=p.unchanged_products,
            price_lists_changed=len(p.tiers),
            categories_changed=len(p.categories),
            website_drafts=sum(x.push for x in p.products),
        ),
        errors=[IssueOut(sheet=e.sheet, row=e.row, column=e.column, message=e.message) for e in p.errors],
        warnings=[IssueOut(sheet=e.sheet, row=e.row, column=e.column, message=e.message) for e in p.warnings],
        products=[
            ProductChangeOut(
                code=x.code,
                row=x.row,
                is_new=x.is_new,
                changes=[
                    FieldChangeOut(field=c.field, before=_txt(c.before), after=_txt(c.after))
                    for c in x.changes
                ],
                website_draft=x.push,
            )
            for x in p.products
        ],
        price_lists=[
            TierChangeOut(
                code=t.code,
                before=[[_txt(v) for v in r] for r in t.before],
                after=[[_txt(v) for v in r] for r in t.after],
            )
            for t in p.tiers
        ],
        categories=[
            CategoryChangeOut(
                code=c.code,
                is_new=c.is_new,
                changes=[
                    FieldChangeOut(field=f.field, before=_txt(f.before), after=_txt(f.after))
                    for f in c.changes
                ],
            )
            for c in p.categories
        ],
    )


class UnlinkedOut(BaseModel):
    sku: str
    description: str
    brand: str | None
    packing: str | None
    reason: str  # "no website product" | "two website products fit: choose one"


class ErpImportOut(BaseModel):
    rows: int
    created: int
    updated: int
    rekeyed: int  # items of the old description-based import given their PartNo (their code stays)
    for_sale: int
    not_for_sale: int
    missing_now_zero: int  # items of earlier imports no longer in the file: their stock is now 0
    costs_changed: int
    linked_to_website: int
    website_products_known: bool  # False: the CMS has published no product yet (nothing to link to)
    unlinked: list[UnlinkedOut]  # every for-sale item without a website link, and why (#92)
    link_warnings: list[str]  # links to confirm with the client (#110)
    errors: list[str]
    saved: bool
    cms_products_updated: int = 0  # 4 Dec: website products whose packings went to the CMS as drafts
    # #283 (16 Dec): a warning: rows whose Category column is empty (the first 100 named)
    no_category: int = 0
    no_category_rows: list[str] = []
    # #173 (16 Dec): unlinked for-sale items sent to the CMS as draft products, and (a warning) the published
    # website products no ERP item is linked to
    cms_new_products: int = 0
    website_not_in_erp: list[str] = []


# #288 (16 Dec): the uploaded file's name, for the import history (the body is the file itself)
FileName = Annotated[str | None, Query(max_length=255, description="the file's name, for the import history")]


class ImportRunOut(BaseModel):
    """#288: one upload in the import history."""

    kind: str  # erp | workbook | price_list
    at: datetime
    by: str
    by_name: str | None
    file_name: str | None
    rows: int | None
    created: int | None
    updated: int | None
    errors: int
    cms_drafts: int | None
    details: dict[str, Any]


class WebsiteLinkIn(BaseModel):
    cms_product_id: str | None  # the website product (ac-8325); null = unlink


class ForSaleIn(BaseModel):
    for_sale: bool | None  # true / false: the manager's switch; null: back to the import's rule


class ErpItemOut(BaseModel):
    sku: str
    part_no: str | None
    description: str
    brand: str | None
    packing: str | None
    unit: str
    for_sale: bool
    for_sale_override: bool | None
    cms_product_id: str | None
    link_warning: str | None
    link_manual: bool  # set by a person (a link or "no link"): imports and CMS publishes leave it
    stock: Decimal | None  # in the ERP unit (staff only; buyers never hear a stock level, #91)
    # #283 / #287 (16 Dec): the Category column, and the row as the file wrote it (its own headers and values:
    # PartNo, Item Description, Brand, Unit, Quantity, Category), for the screen to show unchanged
    category: str | None = None
    excel: dict[str, str] = {}


class ErpCostOut(BaseModel):
    sku: str
    part_no: str | None
    description: str
    brand: str | None
    packing: str
    unit: str
    cost_per_pack: Decimal  # AED per ERP unit (the ERP's CostPrice)
    cost_per_unit: Decimal  # AED per sale unit (#362: one unit of `pieces_per_unit` pieces, or a piece / kg)
    stock: Decimal  # in the ERP unit
    stock_value: Decimal  # AED
    lowest_minimum: Decimal | None  # AED per sale unit on the current price list
    below_cost: bool
    imported_at: datetime
    imported_by: str
    pieces_per_unit: int = 1  # #362: pieces in one sale unit (1 = sold loose)


class ErpCostsOut(BaseModel):
    items: list[ErpCostOut]
    stock_value: Decimal  # AED, every item with a cost
    below_cost: int  # items whose price list allows a price below the ERP cost


class VariantOut(BaseModel):
    sku: str
    description: str
    packing: str | None
    unit: str
    availability: str
    moq: int | None
    quantity_breaks: list[str]
    quotable: bool


async def _file(request: Request) -> bytes:
    data = await request.body()
    if not data:
        raise RuleViolation("send the .xlsx file as the request body")
    if len(data) > MAX_BYTES:
        raise RuleViolation("the workbook is larger than 10 MB")
    return data


def router(ctx: ApiContext) -> APIRouter:
    root = APIRouter()
    r = APIRouter(prefix="/catalogue/workbook", tags=["product workbook"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.get("")
    async def download(s: Session, _: Editor) -> Response:
        """Download the current catalogue (products, price tiers, categories, how-to sheet). Staff edit this
        file and upload it back; it contains minimum prices, so only manager / MD / admin get it."""
        data = await workbook.download(s, deps.now())
        return Response(
            data,
            media_type=XLSX,
            headers={"Content-Disposition": 'attachment; filename="product-workbook.xlsx"'},
        )

    @r.post("/preview", response_model=PreviewOut)
    async def preview(request: Request, s: Session, _: Editor) -> PreviewOut:
        """Body: the .xlsx file. Saves nothing: returns every change and every error (sheet, row, column),
        plus the `token` that `apply` needs."""
        return _preview_out(await workbook.preview(s, await _file(request), deps.now()))

    @r.post("/apply", response_model=AppliedOut)
    async def apply(
        request: Request,
        s: Session,
        p: Editor,
        token: Annotated[str, Query(min_length=64, max_length=64)],
        file_name: FileName = None,
    ) -> AppliedOut:
        """Body: the SAME .xlsx file as the preview; `token` from the preview. Saves everything or nothing.
        409 when the catalogue changed since the preview (preview again); 422 when the file has errors.
        `file_name` (optional) goes to the import history (#288)."""
        done = await workbook.apply(
            s, await _file(request), token, actor=Actor.user(p), now=deps.now(), file_name=file_name
        )
        return AppliedOut(
            products_created=done.products_created,
            products_updated=done.products_updated,
            price_lists_changed=done.price_lists_changed,
            categories_changed=done.categories_changed,
            website_drafts=done.website_drafts,
        )

    erp = APIRouter(prefix="/catalogue", tags=["product workbook"])

    @erp.get("/imports", response_model=list[ImportRunOut])
    async def import_history(
        s: Session, _: Catalogue, limit: Annotated[int, Query(ge=1, le=500)] = 100
    ) -> list[ImportRunOut]:
        """#288 (16 Dec): every ERP import, product workbook upload and price-list upload, newest first: when,
        who, the file name, rows, created, updated, errors and CMS drafts (from the audit log)."""
        runs = await imports.import_history(s, limit)
        return [ImportRunOut.model_validate(i, from_attributes=True) for i in runs]

    @erp.post("/erp-import", response_model=ErpImportOut)
    async def import_erp(
        request: Request,
        s: Session,
        p: Catalogue,
        dry_run: Annotated[bool, Query()] = False,
        file_name: FileName = None,
    ) -> ErpImportOut:
        """D61 / WP-D12: body = the ERP stock list, AppSoft's "Stock Status - Location" export (.xlsx or CSV
        with the columns PartNo, Item Description, Brand, Unit, Quantity, CostPrice). An item is PartNo +
        Brand + Unit (#80). Every row is kept (packing and raw material too, not for sale); the quantity
        becomes the item's stock and an item no longer listed has none; the cost goes to the manager / MD
        cost table (#112); for-sale items are linked to their website product where it is safe, and every
        one that is not is listed (the admin and the manager are told, #92). Prices are never touched.
        `dry_run=true` shows what would change and saves nothing."""
        data = await _file(request)
        async with s.begin_nested() as nested:
            report = await erp_import.import_erp(
                s, data, actor=Actor.user(p), now=deps.now(), file_name=file_name
            )
            if dry_run:
                await nested.rollback()
        out = erp_import.summary(report)
        return ErpImportOut.model_validate({**out, "saved": not dry_run})

    @erp.get("/erp-items", response_model=list[ErpItemOut])
    async def list_erp_items(
        s: Session,
        _: Catalogue,
        unlinked: Annotated[bool, Query(description="for-sale items with no website product")] = False,
        warnings: Annotated[bool, Query(description="links still to confirm (#110)")] = False,
        for_sale: Annotated[bool | None, Query()] = None,
    ) -> list[ErpItemOut]:
        """WP-D12: the ERP items for the catalogue screen: link, link warning, for-sale state (the rule or the
        manager's switch) and stock in the ERP unit. No cost (#112)."""
        found = await erp_items.list_items(s, unlinked=unlinked, warnings=warnings, sale=for_sale)
        return [ErpItemOut.model_validate(i, from_attributes=True) for i in found]

    @erp.put("/products/{sku}/for-sale", response_model=ErpItemOut)
    async def set_for_sale(sku: str, body: ForSaleIn, s: Session, p: SaleSwitch) -> ErpItemOut:
        """#80: the manager switches an ERP item on or off for sale (null: back to the import's rule); the
        switch survives later imports. Off sale = never quoted, linked or shown to buyers."""
        product = await erp_items.set_for_sale(s, sku, body.for_sale, Actor.user(p))
        (item,) = await erp_items.list_items(s, sku=product.sku)
        return ErpItemOut.model_validate(item, from_attributes=True)

    @erp.get("/erp-costs", response_model=ErpCostsOut)
    async def erp_costs(
        s: Session, _: CostReader, below_cost_only: Annotated[bool, Query()] = False
    ) -> ErpCostsOut:
        """#112: the ERP cost of every item, manager and MD only: per pack (the ERP's CostPrice) and per piece
        (cost per pack / pieces per pack), the stock value, and the lowest minimum of the item's price list,
        flagged when it is below the cost."""
        lines = await costs.item_costs(s, now=deps.now())
        shown = [c for c in lines if c.below_cost] if below_cost_only else lines
        return ErpCostsOut(
            items=[ErpCostOut.model_validate(c, from_attributes=True) for c in shown],
            stock_value=sum((c.stock_value for c in lines), Decimal(0)),
            below_cost=sum(c.below_cost for c in lines),
        )

    @erp.put("/products/{sku}/website-link", status_code=204)
    async def set_website_link(sku: str, body: WebsiteLinkIn, s: Session, p: Catalogue) -> Response:
        """#92: the admin or the manager links an ERP item (a variant) to its website product, or unlinks it
        (null): when the automatic match was not sure, or was wrong. Setting a link confirms it: a #110
        warning ("link to confirm") goes. 422 when the CMS has not published that website product."""
        await erp_items.set_link(s, sku, body.cms_product_id, Actor.user(p))
        return Response(status_code=204)

    @erp.get("/website-products/{cms_product_id}/variants", response_model=list[VariantOut])
    async def website_variants(
        cms_product_id: str,
        s: Session,
        _: Staff,
        quantity: Annotated[Decimal | None, Query(gt=0, description="pieces or kg the buyer wants")] = None,
    ) -> list[VariantOut]:
        """The sellable variants of a website product, as the AI describes them: availability as a word for
        `quantity` (else the MOQ; #91 "in_stock" or "made_to_order", never a stock level), the quantities
        where a better price starts; no amounts. Arifa's own brand stands for the same item in other brands
        (#109)."""
        demand = (variants.Demand(None, quantity),) if quantity is not None else ()
        found = await variants.variants_of(s, cms_product_id, demand=demand, now=deps.now())
        return [
            VariantOut(
                sku=v.sku,
                description=v.description,
                packing=v.packing,
                unit=v.unit,
                availability=v.availability,
                moq=v.moq,
                quantity_breaks=[str(q) for q in v.quantity_breaks],
                quotable=v.quotable,
            )
            for v in found
        ]

    root.include_router(r)
    root.include_router(erp)
    return root
