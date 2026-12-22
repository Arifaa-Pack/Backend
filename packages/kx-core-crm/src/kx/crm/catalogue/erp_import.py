"""WP-C9 / D61, WP-D12 (#80, #109, #112): load Arifa's ERP stock list into the CRM.

The file is AppSoft's "Stock Status - Location" export (an .xlsx, or CSV with the same columns), unchanged:

    PartNo | Item Description | Brand | Unit | Quantity | CostPrice | CostValue

An ERP item is its **PartNo + Brand + Unit** (#80): PartNo + Brand repeats (`45CM` NJM in 1.500 and 2.000 KG
rolls), the three together never do. Odd part numbers (`2` = 8389 LID, `838.9` = 8389 E) stay as they are. The
file covers Arifa's one location; the location is never stored or shown.

Every row is kept: finished goods of every brand (ARF is Arifa's own; NJM, NESTO ... are other companies'
products Arifa also sells, #109), and packing material, raw material and scrap, so the CRM's stock is
complete. Only items **for sale** can be quoted, linked to the website or shown to buyers: a PartNo with PM /
RM and the packing and raw-material words mean not for sale; a manager can switch any item on or off, and the
switch survives later imports.

A new item's CRM code is made from PartNo + Brand + Unit (`8325-01` ARF `1*1000 PCS` ->
`8325-01-ARF-1X1000-PCS`); the same file imported again updates the same items, and an item from the old
description-based import is re-keyed in place (its code stays, so the product workbook and old quotes still
find it). New items are not quotable until a manager prices them (the product workbook): the import never
touches prices. `Quantity` (in the ERP unit) becomes the item's stock, and an item no longer in the file has
none. `CostPrice` (per ERP unit) goes to a manager / MD only table (#112), a new row whenever it changes. Then
for-sale items are linked to their website product (`variants.link_unlinked`); every item that cannot be
linked is named in the report, and the admin and the manager are told.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Final

from openpyxl import load_workbook  # type: ignore[import-untyped]  # types-openpyxl not in uv.lock
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.errors import RuleViolation
from kx.core.event_payloads import ErpPackingsChanged, ProductContentChanged, StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.catalogue.items import (
    MAX_CODE,
    OWN_BRAND,
    digest,
    for_sale,
    item_code,
    item_name,
    measure,
    norm,
    pieces_per_pack,
    website_key,
)
from kx.crm.catalogue.variants import link_unlinked
from kx.crm.models import ErpCost, Product, ProductCategory, StockItem, User, WebsiteProduct

COLUMNS: Final = ("PartNo", "Item Description", "Brand", "Unit", "Quantity", "CostPrice", "Category")
# #287 (16 Dec): the columns staff see as the file has them (never CostPrice: the cost is manager / MD only)
SHOWN: Final = ("PartNo", "Item Description", "Brand", "Unit", "Quantity", "Category")
MAX_LISTED: Final = 100  # #283: rows without a category named in the report; the rest only counted
REQUIRED: Final = ("PartNo", "Item Description", "Unit", "Quantity")
_NOT_FOR_SALE: Final = ("ERP_NOT_FOR_SALE", "From the ERP: packing, raw material, scrap")
_FOR_SALE: Final = ("ERP_FOR_SALE", "From the ERP: for sale (set the category in the product workbook)")


@dataclass(frozen=True, slots=True)
class ErpRow:
    line: int
    part_no: str  # as the ERP writes it (spaces collapsed, upper case): 8325-01, 2, 838.9, 83120 L - LID
    description: str
    brand: str | None  # ARF, NJM, NESTO ... or a colour (BLACK, CLEAR) for cutlery
    unit: str  # the ERP "Unit": 1*1000 PCS, 1*1.500 KG, PIECES, KILO GRAM, CARTON
    quantity: Decimal  # in the ERP unit (packs, cartons, kg)
    cost: Decimal | None  # CostPrice per ERP unit (#112: manager / MD only)
    category: str | None = None  # #283 (16 Dec): the optional Category column ("8342 Outer Container")
    raw: dict[str, str] = field(default_factory=dict)  # #287: the file's own headers and cells (SHOWN)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.part_no, self.brand or "", self.unit


@dataclass(frozen=True, slots=True)
class Unlinked:
    sku: str
    description: str
    brand: str | None
    packing: str | None
    reason: str  # "no website product" | "two website products fit: choose one"


@dataclass(slots=True)
class ErpReport:
    rows: int = 0
    created: int = 0
    updated: int = 0
    rekeyed: int = 0
    for_sale: int = 0
    not_for_sale: int = 0
    missing: int = 0  # ERP items of earlier imports no longer in the file: their stock is now 0
    costs_changed: int = 0
    linked: int = 0
    website_known: bool = True  # False: the CMS has published no product yet (nothing to link to)
    unlinked: list[Unlinked] = field(default_factory=list)
    link_warnings: list[str] = field(default_factory=list)  # #110: links to confirm with the client
    errors: list[str] = field(default_factory=list)
    cms_products: int = 0  # 4 Dec: website products whose packings went to the CMS (as drafts)
    no_category: int = 0  # #283 (16 Dec): rows whose Category is empty (a warning)
    no_category_rows: list[str] = field(default_factory=list)  # the first MAX_LISTED of them
    cms_new_products: int = 0  # #173 (16 Dec): unlinked for-sale items sent to the CMS as draft products
    website_not_in_erp: list[str] = field(default_factory=list)  # #173: website products no ERP item has


def _cell(value: object) -> str:
    """One spreadsheet cell as text. Excel keeps part numbers like 2 and 838.9 as numbers: 2.0 reads as 2."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _records(data: bytes) -> list[list[str]]:
    if data[:2] == b"PK":  # an .xlsx
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [[_cell(c) for c in row] for ws in wb.worksheets for row in ws.iter_rows(values_only=True)]
    text = data.decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;") if text.strip() else csv.excel
    return list(csv.reader(io.StringIO(text), dialect))


def _number(text: str, *, optional: bool = False) -> Decimal | None:
    value = text.replace(",", "").strip()
    if not value:
        return None if optional else Decimal(0)
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def _header(cells: list[str]) -> dict[str, int] | None:
    names = {norm(c): i for i, c in enumerate(cells) if c}
    if norm("PartNo") not in names or norm("Item Description") not in names:
        return None
    return {name: names[norm(name)] for name in COLUMNS if norm(name) in names}


def _file_names(cells: list[str], cols: dict[str, int]) -> dict[str, str]:
    """#287: each known column's header exactly as the file writes it."""
    return {name: cells[i] for name, i in cols.items() if i < len(cells)}


def parse(data: bytes) -> tuple[list[ErpRow], list[str]]:
    """The ERP rows of the file and the problems (a repeated header row is skipped; a row repeating an item
    already read is reported and skipped)."""
    rows: list[ErpRow] = []
    errors: list[str] = []
    header: dict[str, int] | None = None
    titles: dict[str, str] = {}
    seen: set[tuple[str, str, str]] = set()
    for n, rec in enumerate(_records(data), start=1):
        cells = [c.strip() for c in rec]
        if not any(cells):
            continue
        if (found := _header(cells)) is not None:
            header, titles = found, _file_names(cells, found)
            if missing := [c for c in REQUIRED if c not in header]:
                errors.append(f"line {n}: the header has no column {', '.join(missing)}")
                header = None
            continue
        if header is None:
            continue
        row = _row(n, cells, header, errors, titles)
        if row is None:
            continue
        if row.key in seen:
            errors.append(f"line {n}: {' / '.join(x for x in row.key if x)} is listed twice; kept the first")
            continue
        seen.add(row.key)
        rows.append(row)
    if header is None and not rows:
        errors.append(
            "no header row: the file needs the columns " + ", ".join(REQUIRED) + " (and Brand, CostPrice)"
        )
    return rows, errors


def _row(
    n: int, cells: list[str], cols: dict[str, int], errors: list[str], titles: dict[str, str]
) -> ErpRow | None:
    def get(name: str) -> str:
        i = cols.get(name)
        return cells[i] if i is not None and i < len(cells) else ""

    part_no, description = norm(get("PartNo")), " ".join(get("Item Description").split())
    if not part_no or not description:
        return None
    try:
        quantity = _number(get("Quantity")) or Decimal(0)
        cost = _number(get("CostPrice"), optional=True)
    except ValueError as exc:
        errors.append(f"line {n}: {exc}")
        return None
    if cost is not None and cost < 0:
        errors.append(f"line {n}: a negative cost ({cost}) was not kept")
        cost = None
    return ErpRow(
        n,
        part_no,
        description,
        norm(get("Brand")) or None,
        norm(get("Unit")) or "PCS",
        quantity,
        cost,
        category=" ".join(get("Category").split()) or None,
        raw={titles.get(name, name): get(name) for name in SHOWN if name in cols},
    )


async def import_erp(
    session: AsyncSession, data: bytes, *, actor: Actor, now: datetime, file_name: str | None = None
) -> ErpReport:
    """Create or update every ERP item, its stock and its cost; then link the for-sale items to the website
    and tell the admin and the manager about the ones that could not be linked."""
    rows, errors = parse(data)
    report = ErpReport(rows=len(rows), errors=errors)
    if not rows:
        problems = "; ".join(errors or ["empty file"])
        raise RuleViolation(f"the file has no ERP rows: {problems}", reason="erp_file")
    touched: list[uuid.UUID] = []
    # Arifa's own rows first: an item of the old description-based import is re-keyed to the ARF row
    for row in sorted(rows, key=lambda r: (r.brand != OWN_BRAND, r.line)):
        product, how = await _item(session, row, report)
        before = None if how == "created" else _erp_fields(product)
        rule = for_sale(row.part_no, row.description)
        product.sellable = rule if product.for_sale_override is None else product.for_sale_override
        product.erp_part_no, product.erp_description = row.part_no, row.description
        product.erp_packing, product.brand = row.unit, row.brand
        product.erp_category, product.erp_raw = row.category, row.raw  # #283 / #287
        if row.category is None:  # #283: Hamthan fills the Category column; every empty one is a warning
            report.no_category += 1
            if len(report.no_category_rows) < MAX_LISTED:
                what = " ".join(x for x in (row.part_no, row.brand, row.unit) if x)
                report.no_category_rows.append(f"line {row.line}: {what} ({row.description})")
        await session.flush()
        touched.append(product.id)
        if before is None:  # #105: who created which item, when, with what
            await record(
                session,
                actor,
                "catalogue.erp_item_created",
                "product",
                product.id,
                after=_erp_fields(product),
            )
        elif before != (after := _erp_fields(product)):
            await record(
                session,
                actor,
                "catalogue.erp_item_changed",
                "product",
                product.id,
                before=before,
                after=after,
            )
        await _stock(session, product, row.quantity, row.unit, now=now, actor=actor)
        report.costs_changed += await _cost(session, product, row, now, actor)
        report.for_sale += product.sellable
        report.not_for_sale += not product.sellable
    report.missing = await _clear_missing(session, touched, now, actor)
    links = await link_unlinked(session, touched, actor=actor)
    report.linked, report.website_known = links.linked, links.website_known
    report.unlinked = [_unlinked(p, "two website products fit: choose one") for p in links.ambiguous] + [
        _unlinked(p, "no website product") for p in links.missing
    ]
    warned = await session.execute(
        select(Product)
        .where(
            Product.id.in_(touched), Product.link_warning.is_not(None), Product.cms_product_id.is_not(None)
        )
        .order_by(Product.sku)
    )
    report.link_warnings = [f"{p.sku} ({p.erp_description}): {p.link_warning}" for p in warned.scalars()]
    report.cms_products = await _send_packings_to_cms(session, touched, actor)
    report.cms_new_products = await _new_products_to_cms(session, links.missing, actor)  # #173
    report.website_not_in_erp = await _website_not_in_erp(session)
    after = {  # #288: the import history reads this record (with the file name and the error count)
        **{
            k: v
            for k, v in summary(report).items()
            if k not in ("errors", "unlinked", "link_warnings", "no_category_rows", "website_not_in_erp")
        },
        "errors_count": len(report.errors),
        "file_name": file_name,
    }
    await record(session, actor, "catalogue.erp_imported", "catalogue", "erp", after=after)
    await _tell_admin_and_manager(session, report, actor)
    return report


async def _new_products_to_cms(session: AsyncSession, missing: list[Product], actor: Actor) -> int:
    """#173 (16 Dec, Hamthan): every for-sale ERP item with no website product goes to the CMS as a draft
    product of its own (its name, unit and packing; never a code, stock, cost or price), which the manager
    checks and publishes; publishing links the item (`mirror_product`). Sent once per item: an item already
    proposed waits for the manager."""
    sent = 0
    for p in missing:
        if not p.sellable or (p.spec or {}).get("_cms_proposed"):
            continue
        key = website_key(p.sku)
        p.spec = {**(p.spec or {}), "_website": True, "_cms_proposed": key}
        fields: dict[str, str | int | bool] = {"unit": p.unit}
        if p.erp_packing:
            fields["packing"] = p.erp_packing
        content = ProductContentChanged(
            code=p.sku,
            name=p.name,
            category_code=p.category_code,
            category_name=None,
            fields=fields,
            cleared=[],
            cms_product_id=key,
        )
        await record(
            session,
            actor,
            "catalogue.erp_item_to_cms",
            "product",
            p.id,
            after={"cms_product_id": key},
            emit=Emit(ev.CATALOGUE_PRODUCT_CONTENT, "product", p.id, content),
        )
        sent += 1
    return sent


async def _website_not_in_erp(session: AsyncSession) -> list[str]:
    """#173: the published website products that no ERP item is linked to (a warning: the website and the
    ERP must match)."""
    linked = select(Product.id).where(
        func.lower(Product.cms_product_id) == func.lower(WebsiteProduct.cms_id),
        Product.erp_part_no.is_not(None),
    )
    rows = await session.execute(
        select(WebsiteProduct.cms_id, WebsiteProduct.name)
        .where(WebsiteProduct.published.is_(True), ~linked.exists())
        .order_by(WebsiteProduct.cms_id)
    )
    return [f"{cms_id} ({name})" for cms_id, name in rows.tuples()]


async def _send_packings_to_cms(session: AsyncSession, touched: list[uuid.UUID], actor: Actor) -> int:
    """4 Dec (the owner): the ERP import also updates the CMS. Each website product an imported item is
    linked to gets its sellable packings sent to the CMS (`catalogue.erp_packings_changed.v1`), which saves
    them as a draft of that product. Descriptive only: no price, cost or stock leaves the CRM."""
    rows = await session.execute(
        select(Product.cms_product_id, Product.erp_packing)
        .where(Product.id.in_(touched), Product.cms_product_id.is_not(None))
        .where(Product.sellable, Product.is_active, Product.erp_packing.is_not(None))
        .order_by(Product.cms_product_id, Product.erp_packing)
    )
    packings: dict[str, list[str]] = {}
    for cms_id, packing in rows.tuples():
        if cms_id and packing and packing not in packings.setdefault(cms_id, []):
            packings[cms_id].append(packing)
    for cms_id, packs in packings.items():
        await record(
            session,
            actor,
            "catalogue.erp_packings_sent",
            "website_product",
            cms_id,
            after={"packings": packs},
            emit=Emit(
                ev.ERP_PACKINGS_CHANGED,
                "website_product",
                cms_id,
                ErpPackingsChanged(cms_product_id=cms_id, packings=packs),
            ),
        )
    return len(packings)


def _unlinked(p: Product, reason: str) -> Unlinked:
    return Unlinked(p.sku, item_name(p.erp_description or p.name, p.brand), p.brand, p.erp_packing, reason)


def _erp_fields(p: Product) -> dict[str, object]:
    """What the import sets on an item (#105 keeps the old and the new values; never a cost)."""
    return {
        "sku": p.sku,
        "erp_part_no": p.erp_part_no,
        "brand": p.brand,
        "erp_packing": p.erp_packing,
        "erp_description": p.erp_description,
        "sellable": p.sellable,
    }


async def _item(session: AsyncSession, row: ErpRow, report: ErpReport) -> tuple[Product, str]:
    """The CRM product of an ERP item, and how it was found ("updated", "rekeyed", "created"): by its key;
    else an item of the old import with the same description and unit (re-keyed, its code kept); else a new,
    not yet quotable product."""
    keyed = select(Product).where(
        Product.erp_part_no == row.part_no,
        func.coalesce(Product.brand, "") == (row.brand or ""),
        Product.erp_packing == row.unit,
    )
    if (product := (await session.execute(keyed.with_for_update())).scalar_one_or_none()) is not None:
        report.updated += 1
        return product, "updated"
    old = (
        select(Product)
        .where(
            Product.erp_part_no.is_(None),
            func.upper(Product.erp_description) == row.description.upper(),
            func.upper(Product.erp_packing) == row.unit,
        )
        .order_by(Product.created_at, Product.id)
        .limit(1)
    )
    if (product := (await session.execute(old.with_for_update())).scalar_one_or_none()) is not None:
        report.rekeyed += 1
        return product, "rekeyed"
    sale = for_sale(row.part_no, row.description)
    product = Product(
        sku=await _free_code(session, item_code(row.part_no, row.brand, row.unit), row),
        name=item_name(row.description, row.brand),
        category_code=await _category(session, *(_FOR_SALE if sale else _NOT_FOR_SALE)),
        unit=measure(row.unit),
        carton_qty=pieces_per_pack(row.unit),
        is_quotable=False,  # D8: no approved price yet; the manager prices it in the product workbook
        is_active=sale,
        sellable=sale,
        spec={},
    )
    session.add(product)
    report.created += 1
    return product, "created"


async def _free_code(session: AsyncSession, code: str, row: ErpRow) -> str:
    """`8342 - 03` and `8342-03` would make the same code: the second gets a short hash of its exact key."""
    taken = await session.scalar(select(func.count()).where(func.upper(Product.sku) == code.upper()))
    return code if not taken else f"{code[: MAX_CODE - 9].rstrip('-')}-{digest('|'.join(row.key))}"


async def _category(session: AsyncSession, code: str, name: str) -> str:
    if await session.get(ProductCategory, code) is None:
        session.add(ProductCategory(code=code, name=name))
        await session.flush()
    return code


async def _stock(
    session: AsyncSession, product: Product, quantity: Decimal, unit: str, *, now: datetime, actor: Actor
) -> None:
    """#105: the ERP's stock of the item (in the ERP unit); a change records who ran the import, old and
    new."""
    item = (
        await session.execute(select(StockItem).where(StockItem.product_id == product.id).with_for_update())
    ).scalar_one_or_none()
    if item is None:
        item = StockItem(
            item_type="finished", product_id=product.id, quantity=quantity, unit=unit, source="erp"
        )
        session.add(item)
        await session.flush()
        await record(session, actor, "stock.erp_set", "stock_item", item.id, after={"quantity": quantity})
        return
    before = item.quantity
    item.quantity, item.unit, item.source, item.updated_at = quantity, unit, "erp", now
    if before != quantity:
        await record(
            session,
            actor,
            "stock.erp_set",
            "stock_item",
            item.id,
            before={"quantity": before},
            after={"quantity": quantity},
        )


async def _clear_missing(session: AsyncSession, seen: list[uuid.UUID], now: datetime, actor: Actor) -> int:
    """An ERP item of an earlier import that the stock list no longer has: none in stock (never "can supply"
    from a stale number, #91). That includes an item of the old file layout (before the PartNo, live test
    2 Dec) that no row of the new list re-keyed: only the ERP import sets `erp_description`."""
    gone = (
        await session.execute(
            select(Product)
            .join(StockItem, StockItem.product_id == Product.id)
            .where(Product.erp_description.is_not(None), Product.id.not_in(seen), StockItem.quantity != 0)
        )
    ).scalars()
    count = 0
    for product in gone:
        await _stock(session, product, Decimal(0), product.erp_packing or product.unit, now=now, actor=actor)
        count += 1
    return count


async def _cost(session: AsyncSession, product: Product, row: ErpRow, now: datetime, actor: Actor) -> int:
    """#112: the ERP cost per ERP unit, kept for the manager and the MD only; a new row when it changes, so
    the history says who imported which cost when (#105). The amount never goes to the audit log."""
    if row.cost is None:
        return 0
    last = (
        await session.execute(
            select(ErpCost)
            .where(ErpCost.product_id == product.id)
            .order_by(ErpCost.imported_at.desc(), ErpCost.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last is not None and last.cost_per_unit == row.cost and last.erp_unit == row.unit:
        return 0
    session.add(
        ErpCost(
            product_id=product.id,
            cost_per_unit=row.cost,
            erp_unit=row.unit,
            imported_at=now,
            imported_by=actor.id,
        )
    )
    return 1


async def _tell_admin_and_manager(session: AsyncSession, report: ErpReport, actor: Actor) -> None:
    """#92: the for-sale items the import could not link, and the links to confirm (#110), go to the admin
    and the manager (who set links by hand), once per distinct list."""
    if not report.unlinked and not report.link_warnings:
        return
    people = [await staff.manager_user(session)]
    admins = await session.execute(select(User).where(User.role == "admin", User.is_active).order_by(User.id))
    people += list(admins.scalars())
    choose = sum(u.reason.startswith("two") for u in report.unlinked)
    text = (
        f"ERP import: {len(report.unlinked)} for-sale items have no website link ({choose} fit two products: "
        f"choose one); {len(report.link_warnings)} links to confirm with Arifa. See the import report."
    )
    listed = digest("|".join(sorted(u.sku for u in report.unlinked) + sorted(report.link_warnings)))
    await record(
        session,
        actor,
        "catalogue.erp_links_reported",
        "catalogue",
        "erp",
        after={"unlinked": len(report.unlinked), "link_warnings": len(report.link_warnings)},
        emit=Emit(
            ev.STAFF_NOTICE,
            "catalogue",
            "erp",
            StaffNotice(
                deal_ref=None,
                notify=tuple({u.id: staff.staff_contact(u) for u in people}.values()),
                text=text,
                key=f"erp-links:{listed}",
            ),
        ),
    )


def summary(report: ErpReport) -> dict[str, object]:
    return {
        "rows": report.rows,
        "created": report.created,
        "updated": report.updated,
        "rekeyed": report.rekeyed,
        "for_sale": report.for_sale,
        "not_for_sale": report.not_for_sale,
        "missing_now_zero": report.missing,
        "costs_changed": report.costs_changed,
        "linked_to_website": report.linked,
        "website_products_known": report.website_known,
        "cms_products_updated": report.cms_products,
        "unlinked": [
            {
                "sku": u.sku,
                "description": u.description,
                "brand": u.brand,
                "packing": u.packing,
                "reason": u.reason,
            }
            for u in report.unlinked
        ],
        "link_warnings": report.link_warnings,
        "errors": report.errors,
        "no_category": report.no_category,
        "no_category_rows": report.no_category_rows,
        "cms_new_products": report.cms_new_products,
        "website_not_in_erp": report.website_not_in_erp,
    }
