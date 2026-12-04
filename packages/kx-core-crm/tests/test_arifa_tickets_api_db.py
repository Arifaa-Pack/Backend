"""The 2 Dec Postman run's bug tickets (ARIFA-001 ... 013, "Arifaa API — Bug Tickets" by Fathima Nishath), the
CRM ones, through the staff API on real Postgres. ARIFA-003, 012 and 013 are not bugs (SRS §15.3 / §3, #105 and
#34, D-5); ARIFA-004 and 005 were fixed by WP-E28; ARIFA-001 (CMS) and 011 (auth) are in their own suites."""

from __future__ import annotations

import uuid
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import LIST_CATEGORY, MGR_ID, SALES_ID
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core.auth import Role
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
Api = tuple[httpx.AsyncClient, Auth]
UNKNOWN = "00000000-0000-4000-8000-000000000000"


async def _product(databases: Databases) -> uuid.UUID:
    pid = uuid.uuid4()
    async with databases.transaction(LogicalDb.CRM) as s:
        s.add(
            m.Product(
                id=pid,
                sku=f"ARIFA-{pid.hex[:8]}",
                name="Aluminium container 450 ml",
                category_code=LIST_CATEGORY,
            )
        )
    return pid


def _reason(r: httpx.Response) -> Any:
    assert r.status_code == 422, r.text
    return r.json().get("reason")


async def test_arifa_002_an_overlapping_tier_is_refused_naming_the_tier(
    api: Api, databases: Databases
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    pid = await _product(databases)
    url = f"/v1/products/{pid}/price-tiers"
    first = {"min_qty": 1000, "max_qty": 9999, "list_price": "0.60", "min_price": "0.50"}
    assert (await client.post(url, json=first)).status_code == 201
    r = await client.post(
        url, json={"min_qty": 5000, "max_qty": 20000, "list_price": "0.55", "min_price": "0.45"}
    )
    assert _reason(r) == "tier_overlap" and "1,000 - 9,999" in r.json()["detail"]
    tiers = (await client.get(url)).json()
    assert [(D(t["min_qty"]), D(t["list_price"])) for t in tiers] == [(D(1000), D("0.60"))]  # nothing saved


async def test_arifa_006_lead_days_min_above_max_is_a_422(api: Api, databases: Databases) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    pid = await _product(databases)
    r = await client.patch(
        f"/v1/products/{pid}", json={"default_lead_days_min": 30, "default_lead_days_max": 10}
    )
    assert _reason(r) == "lead_days"


async def test_arifa_009_a_period_ending_before_it_starts_is_refused(api: Api) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    r = await client.get(
        "/v1/dashboards/manager", params={"period_from": "2026-11-30", "period_to": "2026-11-01"}
    )
    assert _reason(r) == "period"


async def test_arifa_010_an_unknown_product_is_a_404(api: Api) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    for path in ("price-tiers", "history"):
        assert (await client.get(f"/v1/products/{UNKNOWN}/{path}")).status_code == 404, path


async def test_arifa_004_an_unknown_payment_field_is_refused(api: Api) -> None:
    """`received_on` instead of `paid_on` was dropped silently (the payment got today's date)."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    body = {"amount": "100", "currency": "AED", "received_on": "2026-11-20"}
    r = await client.post(f"/v1/deals/{uuid.uuid4()}/payments", json=body)
    assert r.status_code == 422 and "received_on" in r.text
