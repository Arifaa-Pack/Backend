"""The frontend team's backend requests (19 Dec, docs/handoff/FRONTEND_REQUESTS_19DEC.md): usability only."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from conftest import new_phone
from sqlalchemy import update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core.contracts import AiRole, ChangeField, ContactPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("cost_mode")]
CRM = LogicalDb.CRM


async def test_a_companys_deals_and_when_each_deal_started(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-13: the company's deals (contact_id was there, #180); BE-26: created_at on the list and the deal."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    ours, other = (
        await gw.resolve_deal("whatsapp", new_phone(), None),
        await gw.resolve_deal("whatsapp", new_phone(), None),
    )
    company_id = uuid.uuid4()
    async with databases.transaction(CRM) as s:
        s.add(m.Company(id=company_id, name=f"Najd Packaging {company_id.hex[:6]}"))
        await s.flush()
        await s.execute(update(m.Deal).where(m.Deal.id == ours).values(company_id=company_id))
    page: dict[str, Any] = (
        await client.get("/v1/deals", params={"company_id": str(company_id), "limit": 100})
    ).json()
    assert [d["id"] for d in page["items"]] == [str(ours)] and str(other) not in str(page)
    assert page["items"][0]["created_at"]
    assert (await client.get(f"/v1/deals/{ours}")).json()["created_at"]


async def test_requests_and_the_inbox_name_the_buyer_and_company(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-23: the buyer's name and company on each request card and inbox item."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.set_contact(deal_id, ContactPatch(name="Faisal Al-Harbi"), AiRole.CONTACT_CAPTURE)
    company_id = uuid.uuid4()
    async with databases.transaction(CRM) as s:
        s.add(m.Company(id=company_id, name="Najd Packaging Trading"))
        await s.flush()
        await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(company_id=company_id))
    fields = (ChangeField(field="delivery_time", requested="5 days"),)
    await gw.raise_change_request(
        deal_id, "delivery", "Can you deliver in 5 days?", fields, AiRole.ORCHESTRATOR
    )
    cards = (await client.get("/v1/change-requests", params={"deal_id": str(deal_id)})).json()
    assert [(c["buyer_name"], c["company_name"], c["buyer_identified"]) for c in cards] == [
        ("Faisal Al-Harbi", "Najd Packaging Trading", True)
    ]
    one = (await client.get(f"/v1/change-requests/{cards[0]['id']}")).json()
    assert one["buyer_name"] == "Faisal Al-Harbi"
    items = [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]
    assert all(i["buyer_name"] == "Faisal Al-Harbi" for i in items)
