"""#124 (WP-D11, 2 Dec): "Delete this buyer's data" over HTTP. Only the manager or the MD, signed in with MFA,
may erase a buyer. Every channel is stopped first; then the person's details go, and their address hashes
travel to automation, which keeps them as the stop (the buyer is never contacted again)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from conftest import MGR_ID, SALES_ID, assign, new_phone
from sqlalchemy import select
from test_api_db import Auth, api  # noqa: F401 - the HTTP client fixture

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("cost_mode")]


async def _events(databases: Any, event_type: str, ref: str, value: str) -> list[dict[str, Any]]:
    async with databases.transaction(LogicalDb.CRM) as s:
        stmt = select(m.OutboxEvent.payload).where(
            m.OutboxEvent.event_type == event_type, m.OutboxEvent.payload[ref].astext == value
        )
        return list((await s.execute(stmt)).scalars())


async def test_only_a_manager_with_mfa_erases_a_buyer(
    api: tuple[httpx.AsyncClient, Auth],  # noqa: F811 - the imported fixture
    databases: Any,
    deps: CrmDeps,
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.set_contact(deal_id, ContactPatch(name="Omar"), AiRole.CONTACT_CAPTURE)
    await assign(databases, deal_id, SALES_ID)
    url, body = f"/v1/deals/{deal_id}/buyer/erase", {"words": "please delete my data"}

    auth.as_(Role.SALES, SALES_ID)  # the deal's own salesperson may not
    assert (await client.post(url, json=body)).status_code == 403
    auth.as_(Role.MANAGER, MGR_ID, mfa=False)  # no second step (an old session; #333)
    assert (await client.post(url, json=body)).status_code in {401, 403}
    auth.as_(Role.MANAGER, MGR_ID)
    assert (await client.post(url, json={"words": ""})).status_code == 422
    before = (await client.get(f"/v1/deals/{deal_id}")).json()["contact"]

    r = await client.post(url, json=body)
    assert r.status_code == 200
    contact = r.json()["contact"]
    assert contact["full_name"] is None and contact["phone_e164"] is None and contact["whatsapp_e164"] is None

    stops = await _events(databases, ev.CONSENT_OPTED_OUT, "deal_ref", str(deal_id))
    assert [p["scope"] for p in stops] == ["all"]  # every channel stopped before the data went
    gone = await _events(databases, ev.CONTACT_ANONYMISED, "contact_ref", before["id"])
    assert len(gone) == 1 and gone[0]["recipient_hashes"]  # automation keeps these as the stop

    again = await client.post(url, json=body)  # a second click changes nothing
    assert again.status_code == 200
    assert len(await _events(databases, ev.CONTACT_ANONYMISED, "contact_ref", before["id"])) == 1
    assert len(await _events(databases, ev.CONSENT_OPTED_OUT, "deal_ref", str(deal_id))) == 1
