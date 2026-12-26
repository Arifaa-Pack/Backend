"""WP-D12 over HTTP: the ERP import, the ERP items list, the manager's for-sale switch (#80), website links
(#92 / #110) and the ERP cost (#112: the manager and the MD only, signed in with MFA; never the admin or a
salesperson)."""

from __future__ import annotations

import pathlib
import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest
from conftest import MD_ID, MGR_ID, SALES_ID
from sqlalchemy import select
from test_api_db import Auth, api  # noqa: F401 - the HTTP client fixture

from kx.core.auth import Role
from kx.core.settings import LogicalDb
from kx.crm.models import Product, ProductPriceTier

pytestmark = pytest.mark.db
SAMPLE = (pathlib.Path(__file__).parent / "erp_sample.tsv").read_bytes()
CONTAINER = "8325-01-ARF-1X1000-PCS"  # 40.00 a unit of 1,000 pcs in the sample (#362: the sale unit too)


async def _import(client: httpx.AsyncClient, auth: Auth) -> dict[str, Any]:
    auth.as_(Role.MANAGER, MGR_ID)
    r = await client.post("/v1/catalogue/erp-import", content=SAMPLE)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


async def test_the_import_reports_on_the_appsoft_layout(
    api: tuple[httpx.AsyncClient, Auth],  # noqa: F811 - the imported fixture
) -> None:
    client, auth = api
    dry = await client.post("/v1/catalogue/erp-import", params={"dry_run": True}, content=SAMPLE)
    assert dry.status_code == 200 and dry.json()["saved"] is False
    body = await _import(client, auth)
    assert (body["rows"], body["for_sale"], body["not_for_sale"], body["errors"]) == (28, 21, 7, [])
    assert body["saved"] is True and "unlinked" in body and "link_warnings" in body
    assert not any("cost" in key and key != "costs_changed" for key in body)  # #112: no cost in the report
    auth.as_(Role.SALES, SALES_ID)
    assert (await client.post("/v1/catalogue/erp-import", content=SAMPLE)).status_code == 403


async def test_the_erp_cost_is_for_the_manager_and_the_md_only(
    api: tuple[httpx.AsyncClient, Auth],  # noqa: F811 - the imported fixture
    databases: Any,
) -> None:
    client, auth = api
    await _import(client, auth)
    async with databases.transaction(LogicalDb.CRM) as s:  # a price list whose minimum is below the ERP cost
        product = (await s.execute(select(Product).where(Product.sku == CONTAINER))).scalar_one()
        s.add(  # #362: per unit of 1,000 pcs, as the price list import saves it
            ProductPriceTier(
                product_id=product.id,
                min_qty=Decimal(1),
                max_qty=None,
                list_price=Decimal("50.00"),
                min_price=Decimal("35.00"),
                currency="AED",
                pieces_per_unit=1000,
            )
        )
    for role, user in ((Role.SALES, SALES_ID), (Role.ADMIN, uuid.uuid4())):
        auth.as_(role, user)
        assert (await client.get("/v1/catalogue/erp-costs")).status_code == 403
    auth.as_(Role.MANAGER, MGR_ID, mfa=False)  # no second step (an old session; #333)
    assert (await client.get("/v1/catalogue/erp-costs")).status_code in {401, 403}

    for role, user in ((Role.MANAGER, MGR_ID), (Role.MD, MD_ID)):
        auth.as_(role, user)
        r = await client.get("/v1/catalogue/erp-costs")
        assert r.status_code == 200, r.text
        body = r.json()
        line = next(i for i in body["items"] if i["sku"] == CONTAINER)
        # #362: the cost per sale unit (1,000 pcs) beside the price list's minimum per unit
        assert Decimal(line["cost_per_pack"]) == 40 and Decimal(line["cost_per_unit"]) == 40
        assert line["pieces_per_unit"] == 1000
        assert Decimal(line["stock"]) == 50 and Decimal(line["stock_value"]) == 2000
        assert Decimal(line["lowest_minimum"]) == 35 and line["below_cost"] is True
        assert body["below_cost"] >= 1 and Decimal(body["stock_value"]) >= 2000
    only = (await client.get("/v1/catalogue/erp-costs", params={"below_cost_only": True})).json()
    assert only["items"] and all(i["below_cost"] for i in only["items"])


async def test_erp_items_the_for_sale_switch_and_links(
    api: tuple[httpx.AsyncClient, Auth],  # noqa: F811 - the imported fixture
) -> None:
    client, auth = api
    await _import(client, auth)
    auth.as_(Role.SALES, SALES_ID)
    assert (await client.get("/v1/catalogue/erp-items")).status_code == 403
    auth.as_(Role.ADMIN, uuid.uuid4())
    off = (await client.get("/v1/catalogue/erp-items", params={"for_sale": False})).json()
    assert {i["part_no"] for i in off} >= {"8325PM-01", "SCRAP-03", "3012"} and not any(
        i["for_sale"] for i in off
    )
    assert not any("cost" in key for i in off for key in i)  # #112: the cost is not on the catalogue screen
    url = "/v1/catalogue/products/CRYSTAL24CM-ARF-1X5-PCS/for-sale"
    assert (await client.put(url, json={"for_sale": False})).status_code == 403  # the switch is the manager's

    auth.as_(Role.MANAGER, MGR_ID)
    r = await client.put(url, json={"for_sale": False})
    assert r.status_code == 200 and (r.json()["for_sale"], r.json()["for_sale_override"]) == (False, False)
    r = await client.put(url, json={"for_sale": None})
    assert (r.json()["for_sale"], r.json()["for_sale_override"]) == (True, None)  # back to the rule
    missing = await client.put("/v1/catalogue/products/NOPE-1/for-sale", json={"for_sale": True})
    assert missing.status_code == 404

    link = "/v1/catalogue/products/CRYSTAL24CM-ARF-1X5-PCS/website-link"
    assert (await client.put(link, json={"cms_product_id": "not-on-the-website"})).status_code == 422
    assert (await client.put(link, json={"cms_product_id": None})).status_code == 204
