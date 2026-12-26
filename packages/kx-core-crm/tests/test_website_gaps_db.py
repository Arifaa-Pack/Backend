"""#381 (26 Dec, Hamthan's pick): a priced item the website does not show is seen by the staff.

Live tests of 23 Dec: the 8325 had a price, but its page was not published, so the AI told every buyer that we
have no such product, and nobody here knew.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from conftest import SALES_ID
from sqlalchemy import select
from test_api_db import api as api  # noqa: PLC0414

from kx.core.auth import Role
from kx.core.db import Databases
from kx.core.event_payloads import ProductPublished
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.catalogue.erp_items import set_link
from kx.crm.catalogue.service import mirror_product
from kx.crm.catalogue.website_gaps import not_on_website, tell_new_gaps
from kx.crm.pricing.price_list_service import add_tier

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
NOW = datetime.now(UTC)


async def _item(databases: Databases, page: str | None, *, priced: bool = True) -> m.Product:
    """An ERP item for sale, linked to a website product or to none."""
    code = f"GAP-{uuid.uuid4().hex[:8].upper()}"
    async with databases.transaction(CRM) as s:
        category = (await s.execute(select(m.ProductCategory.code).limit(1))).scalar_one()
        item = m.Product(
            id=uuid.uuid7(),
            sku=code,
            name=code,
            category_code=category,
            cms_product_id=page,
            is_quotable=False,
        )
        s.add(item)
        await s.flush()
        if priced:
            await add_tier(
                s,
                item.id,
                min_qty=Decimal(1),
                max_qty=None,
                list_price=Decimal("50"),
                min_price=None,
                valid_from=None,
                now=NOW,
                actor=Actor.system("test"),
            )
    return item


async def _publish(databases: Databases, page: str, *, on: bool = True) -> None:
    async with databases.transaction(CRM) as s:
        event = ProductPublished(code=page.upper(), cms_id=page, name=f"Tray {page}", ref=page, published=on)
        await mirror_product(s, event, NOW)


async def _gaps(databases: Databases) -> dict[str, str]:
    async with databases.transaction(CRM) as s:
        return {g.product.sku: g.why for g in await not_on_website(s, NOW + timedelta(minutes=1))}


async def _told(databases: Databases, at: datetime) -> list[str]:
    """The texts of the notices one morning run sent."""
    async with databases.transaction(CRM) as s:
        before = set((await s.execute(select(m.OutboxEvent.id))).scalars())
    async with databases.transaction(CRM) as s:
        await tell_new_gaps(s, at)
    async with databases.transaction(CRM) as s:
        rows = (await s.execute(select(m.OutboxEvent))).scalars()
        return [r.payload["text"] for r in rows if r.id not in before and "text" in r.payload]


async def test_a_priced_item_needs_a_published_page(databases: Databases, seed: Any) -> None:
    page = f"ac-{uuid.uuid4().hex[:6]}"
    await _publish(databases, f"{page}-other")  # the website shows something: this is no empty CMS
    await _publish(databases, page)
    shown, unpriced = await _item(databases, page), await _item(databases, None, priced=False)
    never, unlinked = await _item(databases, f"{page}-x"), await _item(databases, None)
    gaps = await _gaps(databases)
    assert shown.sku not in gaps and unpriced.sku not in gaps
    assert gaps[never.sku] == "not_published" and gaps[unlinked.sku] == "not_linked"
    await _publish(databases, page, on=False)  # taken off the website, still priced: the 8325
    assert (await _gaps(databases))[shown.sku] == "not_published"


async def test_an_item_kept_off_the_website_on_purpose_is_no_gap(databases: Databases, seed: Any) -> None:
    await _publish(databases, f"ac-{uuid.uuid4().hex[:6]}")
    item = await _item(databases, None)
    assert item.sku in await _gaps(databases)
    async with databases.transaction(CRM) as s:
        await set_link(s, item.sku, None, Actor.system("test"))  # a person: "it has no website product"
    assert item.sku not in await _gaps(databases)


async def test_the_staff_hear_of_each_item_once_until_it_is_back(databases: Databases, seed: Any) -> None:
    page = f"ac-{uuid.uuid4().hex[:6]}"
    await _publish(databases, page)
    item = await _item(databases, page)
    start = datetime.now(UTC) + timedelta(minutes=1)
    await _told(databases, start)  # whatever other tests left behind
    await _publish(databases, page, on=False)
    (text,) = await _told(databases, start + timedelta(days=1))
    assert text.startswith("1 priced item is not on the website, so the AI cannot offer it to buyers:")
    assert f"{item.sku} (its page {page} is not published)" in text
    assert not await _told(databases, start + timedelta(days=2))
    await _publish(databases, page)
    assert not await _told(databases, start + timedelta(days=3))  # back on the website: forgotten
    await _publish(databases, page, on=False)
    assert len(await _told(databases, start + timedelta(days=4))) == 1


async def test_the_product_rows_carry_the_warning(api: Any, databases: Databases, seed: Any) -> None:
    client, auth = api
    page = f"ac-{uuid.uuid4().hex[:6]}"
    await _publish(databases, page)
    good, bad = await _item(databases, page), await _item(databases, None)
    auth.as_(Role.SALES, SALES_ID)
    rows = {r["sku"]: r["website_warning"] for r in (await client.get("/v1/products")).json()}
    assert rows[good.sku] is None and rows[bad.sku] == "not_linked"
    one = (await client.get(f"/v1/products/{bad.id}")).json()
    assert one["website_warning"] == "not_linked"
