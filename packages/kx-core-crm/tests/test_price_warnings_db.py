"""27 Dec (live test): the price-list screen says beside a tier what looks wrong with it."""

from __future__ import annotations

import uuid

import httpx
import pytest
from conftest import CATEGORY, MGR_ID, SALES_ID, Seed
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core.auth import Role

pytestmark = pytest.mark.db
Api = tuple[httpx.AsyncClient, Auth]


async def test_a_dearer_bigger_order_and_a_gap_are_said_on_their_tiers(api: Api, seed: Seed) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    made = await client.post(
        "/v1/products",
        json={"code": f"ROLL-{uuid.uuid4().hex[:6]}", "name": "Roll", "category_code": CATEGORY},
    )
    assert made.status_code == 201, made.text
    path = f"/v1/products/{made.json()['id']}/price-tiers"
    for lo, hi, price in (("1", "500", "40"), ("600", None, "5555")):
        r = await client.post(path, json={"min_qty": lo, "max_qty": hi, "list_price": price})
        assert r.status_code == 201, r.text
    auth.as_(Role.SALES, SALES_ID)
    first, second = (await client.get(path)).json()
    assert first["warning"] is None
    assert second["warning"].startswith("a bigger order costs more: AED 5555")
    assert "no price for 501 to 599" in second["warning"]
