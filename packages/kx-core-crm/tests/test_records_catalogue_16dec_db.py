"""Step 12 of the 16 Dec build plan (WP-H12c, Hamthan's 15-16 Dec decisions): records, catalogue and CMS.

* #207 / #204: the v2 material-rate routes answer 404 while v1 runs price-list mode; no materials on the
  dashboard.
* #264: the feature switches with their purpose and default; the four unused ones are gone.
* #211: one company by id.
* #205 / #213: add one product, checked like a workbook row; its text goes to the CMS as a draft.
* #199: a deleted record in full: its details, who deleted it, when, why, and its whole history.
* #287 / #283 / #288: the ERP items as the file wrote them, the Category column and its warning, the
  product's packing items, and the import history.
"""

from __future__ import annotations

import pathlib
import uuid
from typing import Any

import httpx
import pytest
from conftest import MGR_ID
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_flow_db import outbox

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
SAMPLE = (pathlib.Path(__file__).parent / "erp_sample.tsv").read_bytes()
CONTAINER = "8325-01-ARF-1X1000-PCS"


# ---------------------------------------------------------------- #207 / #204 the v2 routes in v1
async def test_the_v2_material_rate_routes_are_hidden_in_v1(api: tuple[httpx.AsyncClient, Auth]) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    for path in ("/v1/price-proposals", "/v1/materials/freshness"):
        assert (await client.get(path)).status_code == 404, path
    summary = (await client.get("/v1/dashboard/summary")).json()
    assert "materials" not in summary and "deals_by_stage" in summary


# ---------------------------------------------------------------- #264 the feature switches
async def test_the_feature_switches_say_what_they_do(api: tuple[httpx.AsyncClient, Auth]) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    flags = {f["key"]: f for f in (await client.get("/v1/feature-flags")).json()}
    assert "price_scraping" not in flags and "news_digest" not in flags
    assert flags["ai_enabled"]["default"] is True and "AI" in flags["ai_enabled"]["purpose"]


# ---------------------------------------------------------------- #211 one company
async def test_one_company_by_id(api: tuple[httpx.AsyncClient, Auth]) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    made = (await client.post("/v1/companies", json={"name": f"Gulf Trays {uuid.uuid4().hex[:6]}"})).json()
    got = await client.get(f"/v1/companies/{made['id']}")
    assert got.status_code == 200 and got.json()["name"] == made["name"]
    assert (await client.get(f"/v1/companies/{uuid.uuid4()}")).status_code == 404


# ---------------------------------------------------------------- #205 / #213 add one product
async def test_add_one_product_like_a_workbook_row(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    code = f"T205-{uuid.uuid4().hex[:6]}".upper()
    body = {
        "code": code,
        "name": "Aluminium tray 450 ml",
        "category_code": "ALUMINIUM",
        "category_name": "Aluminium",
        "moq": 5,
        "shortDescription": "A deep tray for ovens.",
    }
    r = await client.post("/v1/products", json=body)
    assert r.status_code == 201, r.text
    assert (r.json()["sku"], r.json()["is_quotable"]) == (code, False)  # quotable once priced
    drafts = await outbox(databases, ev.CATALOGUE_PRODUCT_CONTENT)
    assert any(d.get("code") == code for d in drafts)  # its text goes to the CMS as a draft
    again = await client.post("/v1/products", json=body)
    assert again.status_code == 409 and again.json()["reason"] == "product_exists"
    priced = await client.post(
        "/v1/products", json={**body, "code": f"{code}-B", "shortDescription": "Only AED 2 each!"}
    )
    assert priced.status_code == 422 and priced.json()["reason"] == "product_invalid"


# ---------------------------------------------------------------- #199 deleted items in full
async def test_a_deleted_record_shows_its_details_and_whole_history(
    api: tuple[httpx.AsyncClient, Auth],
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    made = (await client.post("/v1/companies", json={"name": f"Old Name {uuid.uuid4().hex[:6]}"})).json()
    await client.patch(f"/v1/companies/{made['id']}", json={"name": made["name"] + " LLC"})
    r = await client.request("DELETE", f"/v1/companies/{made['id']}", json={"reason": "duplicate"})
    assert r.status_code == 200, r.text
    detail = (await client.get(f"/v1/deleted/company/{made['id']}")).json()
    assert detail["details"]["name"] == made["name"] + " LLC" and detail["reason"] == "duplicate"
    actions = [h["action"] for h in detail["history"]]
    assert actions == ["company.created", "company.updated", "company.deleted"]
    assert detail["history"][1]["actor_name"] == "The Manager"  # who changed what before
    assert (await client.get(f"/v1/deleted/company/{uuid.uuid4()}")).status_code == 404


# ---------------------------------------------------------------- #287 / #283 / #288 the ERP screen
async def test_erp_items_keep_the_files_own_names_and_the_import_history_lists_it(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    lines = SAMPLE.decode().split("\r\n")  # a Category column on every row, filled on the 8325 container only
    with_category = "\r\n".join(
        line + ("\tCategory" if i == 0 else "\t8325 Container" if line.startswith("8325-01\t") else "\t")
        if line
        else line
        for i, line in enumerate(lines)
    ).encode()
    r = await client.post(
        "/v1/catalogue/erp-import", params={"file_name": "stock 16 Dec.tsv"}, content=with_category
    )
    body = r.json()
    assert r.status_code == 200 and body["no_category"] == body["rows"] - 1  # #283: one row has a category
    assert body["no_category_rows"] and all(line.startswith("line ") for line in body["no_category_rows"])
    items = {i["sku"]: i for i in (await client.get("/v1/catalogue/erp-items")).json()}
    container = items[CONTAINER]
    assert container["category"] == "8325 Container"
    assert container["excel"] == {
        "PartNo": "8325-01",
        "Item Description": "8325 ALUMINIUM CONTAINER",
        "Brand": "ARF",
        "Unit": "1*1000 PCS",
        "Quantity": "50",
        "Category": "8325 Container",
    }
    assert "CostPrice" not in container["excel"]  # #112: never the cost
    async with databases.transaction(CRM) as s:
        product_id = (await s.execute(select(m.Product.id).where(m.Product.sku == CONTAINER))).scalar_one()
    page = (await client.get(f"/v1/products/{product_id}")).json()
    assert page["erp_category"] == "8325 Container"
    packing: list[dict[str, Any]] = page["packing_items"]
    assert any("OUTER CTN 8325" in p["description"] for p in packing)  # the outer carton, not for sale
    runs = (await client.get("/v1/catalogue/imports")).json()
    latest = runs[0]
    assert (latest["kind"], latest["file_name"], latest["by_name"]) == (
        "erp",
        "stock 16 Dec.tsv",
        "The Manager",
    )
    assert latest["rows"] == body["rows"] and latest["errors"] == 0
