"""27 Dec (Hamthan): the stock goes down when a deal is WON, by what the final quotation sells, in the stock's
own unit; a cancelled order gives back exactly what it took. It never goes below zero: the rest is made."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from sqlalchemy import delete, select, update
from test_flow_db import SARA
from test_won_lost_db import agreed_deal

from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deps import CrmDeps
from kx.crm.orders import service as orders

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM


async def _sold(databases: Databases, deps: CrmDeps) -> tuple[uuid.UUID, uuid.UUID, D]:
    """An agreed deal, its product, and the pieces its final quotation sells."""
    deal_id = await agreed_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        line = (
            await s.scalars(
                select(m.QuoteLine)
                .join(m.QuoteVersion, m.QuoteVersion.id == m.QuoteLine.quote_version_id)
                .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                .where(m.Quote.deal_id == deal_id, m.QuoteLine.line_type == "product")
                .order_by(m.QuoteVersion.version_no.desc())
            )
        ).first()
    assert line is not None and line.product_id is not None
    return deal_id, line.product_id, line.quantity * line.pieces_per_unit


async def _stock(databases: Databases, product_id: uuid.UUID) -> D:
    async with databases.transaction(CRM) as s:
        held = await s.scalar(select(m.StockItem.quantity).where(m.StockItem.product_id == product_id))
    assert held is not None
    return held


async def _timeline(databases: Databases, deal_id: uuid.UUID) -> list[str]:
    async with databases.transaction(CRM) as s:
        rows = await s.scalars(select(m.TimelineEvent.summary).where(m.TimelineEvent.deal_id == deal_id))
        return [r for r in rows if r and r.startswith("Stock ")]


async def test_a_product_without_a_stock_row_is_won_all_the_same(databases: Databases, deps: CrmDeps) -> None:
    deal_id, product_id, _ = await _sold(databases, deps)
    async with databases.transaction(CRM) as s:
        row = select(m.StockItem.id).where(m.StockItem.product_id == product_id)  # an earlier test's
        await s.execute(delete(m.StockMovement).where(m.StockMovement.stock_item_id.in_(row)))
        await s.execute(delete(m.StockItem).where(m.StockItem.product_id == product_id))
        order = await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
    assert order.status == "in_production" and await _timeline(databases, deal_id) == []


@pytest.mark.parametrize("packs", [False, True])
async def test_a_won_deal_takes_its_stock_and_a_cancelled_order_gives_it_back(
    databases: Databases, deps: CrmDeps, packs: bool
) -> None:
    deal_id, product_id, pieces = await _sold(databases, deps)
    async with databases.transaction(CRM) as s:
        if packs:  # the ERP keeps its stock in packs: 1 = 500 pieces
            await s.execute(update(m.Product).where(m.Product.id == product_id).values(erp_part_no="8325-01"))
        unit = "1*500 PCS" if packs else "pcs"
        start = pieces / 500 + 10 if packs else pieces + 10
        item = await orders.set_stock(
            s, product_id=product_id, quantity=start, unit=unit, actor=Actor.user(SARA)
        )
        item.unit = unit  # the row of an earlier test keeps its own
    async with databases.transaction(CRM) as s:
        order = await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
    assert await _stock(databases, product_id) == D(10)
    (said,) = await _timeline(databases, deal_id)
    assert said.startswith("Stock reduced for order ") and "10 left" in said and "to make" not in said
    async with databases.transaction(CRM) as s:
        await orders.update_order_status(s, deps, order.id, "cancelled", Actor.user(SARA))
    assert await _stock(databases, product_id) == start
    assert any(line.startswith("Stock given back") for line in await _timeline(databases, deal_id))


async def test_the_stock_never_goes_below_zero_and_what_it_did_not_take_never_comes_back(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id, product_id, pieces = await _sold(databases, deps)
    async with databases.transaction(CRM) as s:
        few = pieces - 100
        item = await orders.set_stock(
            s, product_id=product_id, quantity=few, unit="pcs", actor=Actor.user(SARA)
        )
        item.unit = "pcs"  # the row of an earlier test keeps its own
    async with databases.transaction(CRM) as s:
        order = await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
    assert await _stock(databases, product_id) == D(0)
    assert "100 to make" in (await _timeline(databases, deal_id))[0]
    async with databases.transaction(CRM) as s:
        await orders.update_order_status(s, deps, order.id, "cancelled", Actor.user(SARA))
    assert await _stock(databases, product_id) == few
