"""WP-D12: the ERP items as staff manage them.

* #80: the manager's for-sale switch. The import decides "for sale" by rule (PartNo PM / RM, the packing and
  raw-material words); the manager can switch any item on or off, and the switch survives later imports.
* #92 / #110: website links. The admin or the manager sets a link the system could not make (or changes one);
  doing so confirms it, so its warning ("link to confirm with Arifa") goes.
* The list behind the catalogue screen: every ERP item with its link, its warning and its stock (in the ERP
  unit; staff only, never shown to buyers, #91). No cost here (#112: the manager / MD cost view).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import NotFound, RuleViolation
from kx.crm._shared.journal import Actor, record
from kx.crm.catalogue.items import for_sale, item_name
from kx.crm.models import Product, StockItem, WebsiteProduct


@dataclass(frozen=True, slots=True)
class ErpItem:
    sku: str
    part_no: str | None
    description: str
    brand: str | None
    packing: str | None
    unit: str
    for_sale: bool
    for_sale_override: bool | None  # None: the import's rule decides
    cms_product_id: str | None
    link_warning: str | None
    link_manual: bool  # the link (or "no link") was set by a person: the matcher leaves it
    stock: Decimal | None  # in the ERP unit; None = the ERP never listed it
    category: str | None = None  # #283: the file's Category column
    excel: dict[str, str] = field(default_factory=dict)  # #287: the row as the file wrote it


async def list_items(
    session: AsyncSession,
    *,
    unlinked: bool = False,
    warnings: bool = False,
    sale: bool | None = None,
    sku: str | None = None,
) -> list[ErpItem]:
    """ERP items (those with a part number). `unlinked`: for-sale items with no website product; `warnings`:
    links still to confirm; `sale`: only items for sale (True) or not (False); `sku`: that one item."""
    q = (
        select(Product, func.sum(StockItem.quantity))
        .outerjoin(StockItem, StockItem.product_id == Product.id)
        .where(Product.erp_part_no.is_not(None))
        .group_by(Product.id)
        .order_by(Product.erp_part_no, Product.brand, Product.erp_packing)
    )
    if unlinked:
        q = q.where(Product.cms_product_id.is_(None), Product.sellable.is_(True))
    if warnings:
        q = q.where(Product.link_warning.is_not(None))
    if sale is not None:
        q = q.where(Product.sellable.is_(sale))
    if sku is not None:
        q = q.where(Product.sku == sku)
    return [
        ErpItem(
            sku=p.sku,
            part_no=p.erp_part_no,
            description=item_name(p.erp_description or p.name, p.brand),
            brand=p.brand,
            packing=p.erp_packing,
            unit=p.unit,
            for_sale=p.sellable,
            for_sale_override=p.for_sale_override,
            cms_product_id=p.cms_product_id,
            link_warning=p.link_warning,
            link_manual=p.link_manual,
            stock=stock,
            category=p.erp_category,
            excel={str(k): str(v) for k, v in (p.erp_raw or {}).items()},
        )
        for p, stock in (await session.execute(q)).all()
    ]


async def _product(session: AsyncSession, sku: str) -> Product:
    product = (
        await session.execute(select(Product).where(func.upper(Product.sku) == sku.upper()).with_for_update())
    ).scalar_one_or_none()
    if product is None:
        raise NotFound(f"product {sku} not found")
    return product


async def set_for_sale(session: AsyncSession, sku: str, value: bool | None, actor: Actor) -> Product:
    """#80: switch an item on (True) or off (False) for sale, or back to the import's rule (None). An item off
    sale is also inactive: never quoted, linked to the website or shown to buyers."""
    product = await _product(session, sku)
    before = {"sellable": product.sellable, "for_sale_override": product.for_sale_override}
    rule = for_sale(product.erp_part_no or "", product.erp_description or product.name)
    product.for_sale_override = value
    product.sellable = rule if value is None else value
    product.is_active = product.sellable
    await session.flush()
    await record(
        session,
        actor,
        "catalogue.for_sale_set",
        "product",
        product.id,
        before=before,
        after={"sellable": product.sellable, "for_sale_override": value},
    )
    return product


async def set_link(session: AsyncSession, sku: str, cms_product_id: str | None, actor: Actor) -> Product:
    """#92: the admin or the manager links an ERP item to its website product (or unlinks it: None). A person
    deciding the link confirms it: a #110 warning goes."""
    product = await _product(session, sku)
    if cms_product_id is not None and await session.get(WebsiteProduct, cms_product_id) is None:
        raise RuleViolation(f"no website product {cms_product_id!r} (the CMS has not published it)")
    before = {"cms_product_id": product.cms_product_id, "link_warning": product.link_warning}
    product.cms_product_id, product.link_warning = cms_product_id, None
    product.link_manual = True  # the matcher never undoes a person's decision, a link or "no link"
    await session.flush()
    await record(
        session,
        actor,
        "catalogue.variant_linked",
        "product",
        product.id,
        before=before,
        after={"cms_product_id": cms_product_id, "link_warning": None, "link_manual": True},
    )
    return product
