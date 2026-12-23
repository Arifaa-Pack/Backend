"""#112 (WP-D12, decided 27 Nov): the ERP cost, for the manager and the MD only.

The ERP import keeps `CostPrice` per ERP unit (`erp_costs`, a new row each time it changes). The backend turns
it into a cost per piece (or kg): the cost per pack divided by what the pack holds (`1*1000 PCS` -> / 1000,
#114), and compares it with the item's minimum price (its current price list, the same rule the quote uses).
The stock value is the cost per ERP unit times the ERP stock. Read only through manager / MD routes: never in
`DealContext`, `VariantView`, buyer documents, approval summaries a salesperson sees, or AI tools (CLAUDE.md).
The cost recipe (`product_costings`) stays the pricing source.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.catalogue.items import per_base_unit
from kx.crm.models import ErpCost, Product, StockItem
from kx.crm.pricing import api as pricing


@dataclass(frozen=True, slots=True)
class ItemCost:
    product_id: uuid.UUID
    sku: str
    part_no: str | None
    description: str
    brand: str | None
    packing: str
    unit: str  # what a buyer orders in: pcs or kg
    cost_per_pack: Decimal  # AED per ERP unit, as the ERP keeps it
    cost_per_unit: Decimal  # AED per piece (or kg)
    stock: Decimal  # in the ERP unit
    stock_value: Decimal  # AED: cost per ERP unit x stock
    lowest_minimum: Decimal | None  # AED per piece (or kg), the item's current price list; None = no prices
    below_cost: bool  # the price list allows a price below the ERP cost
    imported_at: datetime
    imported_by: str


async def latest_costs(
    session: AsyncSession, product_ids: Collection[uuid.UUID] | None = None
) -> dict[uuid.UUID, ErpCost]:
    """The current ERP cost of each item (its newest row)."""
    q = (
        select(ErpCost)
        .distinct(ErpCost.product_id)
        .order_by(ErpCost.product_id, ErpCost.imported_at.desc(), ErpCost.id.desc())
    )
    if product_ids is not None:
        q = q.where(ErpCost.product_id.in_(list(product_ids)))
    return {c.product_id: c for c in (await session.execute(q)).scalars()}


async def item_costs(session: AsyncSession, *, now: datetime) -> list[ItemCost]:
    """Every ERP item with a cost: cost per pack and per piece, stock value, and the lowest minimum price of
    its current price list (flagged when below the cost)."""
    costs = await latest_costs(session)
    if not costs:
        return []
    ids = list(costs)
    products = {
        p.id: p for p in (await session.execute(select(Product).where(Product.id.in_(ids)))).scalars()
    }
    stock_rows = await session.execute(
        select(StockItem.product_id, func.sum(StockItem.quantity))
        .where(StockItem.product_id.in_(ids))
        .group_by(StockItem.product_id)
    )
    stock: dict[uuid.UUID | None, Decimal] = {pid: Decimal(q or 0) for pid, q in stock_rows.all()}
    floors = await lowest_minimums(session, products.values(), now)
    out = []
    for pid, c in costs.items():
        p = products[pid]
        per_unit = per_base_unit(c.cost_per_unit, c.erp_unit)
        on_hand = stock.get(pid, Decimal(0))
        floor = floors.get(pid)
        out.append(
            ItemCost(
                product_id=pid,
                sku=p.sku,
                part_no=p.erp_part_no,
                description=p.erp_description or p.name,
                brand=p.brand,
                packing=c.erp_unit,
                unit=p.unit,
                cost_per_pack=c.cost_per_unit,
                cost_per_unit=per_unit,
                stock=on_hand,
                stock_value=c.cost_per_unit * on_hand,
                lowest_minimum=floor,
                below_cost=floor is not None and floor < per_unit,
                imported_at=c.imported_at,
                imported_by=c.imported_by,
            )
        )
    return sorted(out, key=lambda i: (not i.below_cost, i.sku))


async def lowest_minimums(
    session: AsyncSession, products: Collection[Product], now: datetime
) -> dict[uuid.UUID, Decimal]:
    """AED per piece: the lowest minimum of each product's current price list (the tier's own minimum, else
    the list price less the category %, the rule the quote uses)."""
    tiers = await pricing.current_tiers_many(session, [p.id for p in products], now)
    pct: dict[str, Decimal | None] = {}
    out: dict[uuid.UUID, Decimal] = {}
    for p in products:
        if not tiers.get(p.id):
            continue
        if p.category_code not in pct:
            pct[p.category_code] = await pricing.category_min_pct(session, p.category_code)
        out[p.id] = min(
            pricing.min_price_for(
                pricing.TierPrice(t.list_price, t.min_price, t.tier_id), pct[p.category_code]
            )
            for t in tiers[p.id]
        )
    return out


async def below_cost(session: AsyncSession, lines: Sequence[tuple[uuid.UUID, Decimal]]) -> list[uuid.UUID]:
    """#112: the products of quote lines priced (AED per piece) below their ERP cost per piece."""
    costs = await latest_costs(session, {pid for pid, _ in lines})
    return [
        pid
        for pid, unit_aed in lines
        if (c := costs.get(pid)) is not None and unit_aed < per_base_unit(c.cost_per_unit, c.erp_unit)
    ]
