"""WP-H12 a, step 10 (16 Dec): the CRM side of the stop and deletion decisions, the kill switch per channel and
the manager's rights.

* #303: a confirmed data-deletion request hides the buyer and their deals at once (a soft delete the manager
  can restore), tells the manager the erase date, reminds them the day before and erases the buyer for good
  after 30 days; restoring the buyer cancels the erase and brings their deals back.
* #278: each channel has its own switch next to the ladder.
* #168: the manager also sets the kill switch, and takes a deal over and hands it back.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from conftest import MGR_ID, SALES_ID, Seed, assign, new_phone
from fastapi import FastAPI
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core import events as ev
from kx.core.auth import Role, current_principal
from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import install_problem_handlers
from kx.core.killswitch import KillSwitchLadder
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared import trash
from kx.crm.api import build_router
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.retention.service import requested_erasures

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("cost_mode")]
Api = tuple[httpx.AsyncClient, Auth]
CRM = LogicalDb.CRM
ROLE = AiRole.COMMUNICATION


class MemoryRedis:
    """The five calls the kill-switch ladder makes, in memory."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str) -> None:
        self.data[key] = value

    async def delete(self, *keys: str) -> int:
        return sum(self.data.pop(k, None) is not None for k in keys)

    async def exists(self, *keys: str) -> int:
        return sum(k in self.data for k in keys)

    async def mget(self, keys: list[str]) -> list[str | None]:
        return [self.data.get(k) for k in keys]


@pytest.fixture
async def ops(
    databases: Any, seed: Seed, deps: CrmDeps
) -> AsyncIterator[tuple[httpx.AsyncClient, Auth, CrmDeps]]:
    wired = replace(deps, kill_switch=KillSwitchLadder(MemoryRedis(), "pack"))  # type: ignore[arg-type]
    app = FastAPI()
    app.include_router(build_router(databases, wired), prefix="/v1")
    install_problem_handlers(app)
    auth = Auth()
    app.dependency_overrides[current_principal] = lambda: auth.principal
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        yield client, auth, wired


async def buyer_asks_to_be_deleted(gw: CrmGatewayImpl) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.set_contact(deal, ContactPatch(name="Erase Me", email=f"{uuid.uuid4().hex[:8]}@b.ae"), ROLE)
    second = await gw.open_deal(deal, RequirementPatch(product_text="Paper cups"), ROLE)
    contact = (await gw.deal_context(deal)).contact.contact_id
    await gw.record_opt_out(
        deal,
        scope="all",
        exact_words="yes, delete it",
        reason=None,
        decided_by="buyer_confirmed:delete",
        actor=ROLE,
        deletion_request=True,
        channel="whatsapp",
    )
    return contact, deal, second


async def test_a_confirmed_deletion_hides_now_reminds_the_day_before_and_erases_after_30_days(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    contact_id, *_ = await buyer_asks_to_be_deleted(gw)
    async with databases.transaction(CRM) as s:
        contact = await s.get(m.Contact, contact_id)
        deals = list(await s.scalars(select(m.Deal).where(m.Deal.primary_contact_id == contact_id)))
        notices = list(
            await s.scalars(select(m.OutboxEvent.payload).where(m.OutboxEvent.event_type == ev.STAFF_NOTICE))
        )
    assert contact is not None and contact.deleted_at is not None and contact.erase_after is not None
    assert timedelta(days=29, hours=23) < contact.erase_after - contact.deleted_at <= timedelta(days=30)
    assert len(deals) == 2 and all(d.delete_reason == trash.DELETION_REASON for d in deals)
    assert any("erased for good on" in str(n.get("text")) for n in notices)  # the manager hears the date
    async with databases.transaction(CRM) as s:
        await requested_erasures(s, deps)
        contact = await s.get(m.Contact, contact_id)
        assert contact is not None and contact.erase_reminded_at is None  # 30 days away: nothing yet
        contact.erase_after = deps.now() + timedelta(hours=12)  # the day before
    async with databases.transaction(CRM) as s:
        await requested_erasures(s, deps)
        await requested_erasures(s, deps)  # one reminder only
        contact = await s.get(m.Contact, contact_id)
        assert contact is not None and contact.erase_reminded_at is not None
        reminders = list(
            await s.scalars(
                select(m.AuditEvent.id).where(
                    m.AuditEvent.entity_id == str(contact_id), m.AuditEvent.action == "contact.erase_reminder"
                )
            )
        )
        assert len(reminders) == 1
        contact.erase_after = deps.now() - timedelta(minutes=1)  # the day
    async with databases.transaction(CRM) as s:
        await requested_erasures(s, deps)
        contact = await s.get(m.Contact, contact_id)
    assert contact is not None and contact.anonymised_at is not None and contact.full_name is None
    assert contact.erase_after is None  # done


async def test_restoring_the_buyer_cancels_the_erase_and_brings_their_deals_back(
    api: Api, databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    contact_id, deal, second = await buyer_asks_to_be_deleted(gw)
    auth.as_(Role.MANAGER, MGR_ID)
    restored = await client.post(f"/v1/deleted/contact/{contact_id}/restore")
    assert restored.status_code == 200, restored.text
    async with databases.transaction(CRM) as s:
        contact = await s.get(m.Contact, contact_id)
        rows = {d.id: d for d in await s.scalars(select(m.Deal).where(m.Deal.id.in_([deal, second])))}
    assert contact is not None and contact.deleted_at is None and contact.erase_after is None
    assert all(d.deleted_at is None for d in rows.values()) and len(rows) == 2
    async with databases.transaction(CRM) as s:
        await requested_erasures(s, deps)
        contact = await s.get(m.Contact, contact_id)
    assert contact is not None and contact.anonymised_at is None  # never erased


async def test_each_channel_has_its_own_switch_and_the_manager_sets_it(
    ops: tuple[httpx.AsyncClient, Auth, CrmDeps],
) -> None:
    client, auth, wired = ops
    assert wired.kill_switch is not None
    auth.as_(Role.MANAGER, MGR_ID)
    off = await client.put("/v1/admin/kill-switch/channels/web_chat", json={"off": True})
    assert off.status_code == 200, off.text
    assert off.json()["channels"]["web_chat"] is True and off.json()["level"] == "off"
    assert await wired.kill_switch.engaged("web_chat") and not await wired.kill_switch.engaged("whatsapp")
    level = await client.put("/v1/admin/kill-switch", json={"level": "marketing"})
    assert level.status_code == 200 and level.json()["channels"]["web_chat"] is True  # #168: the manager too
    on = await client.put("/v1/admin/kill-switch/channels/web_chat", json={"off": False})
    assert on.json()["channels"]["web_chat"] is False and not await wired.kill_switch.engaged("web_chat")
    assert (await client.put("/v1/admin/kill-switch/channels/fax", json={"off": True})).status_code == 422
    auth.as_(Role.SALES, SALES_ID)
    refused = await client.put("/v1/admin/kill-switch/channels/email", json={"off": True})
    assert refused.status_code == 403


async def test_the_manager_takes_a_deal_over_and_hands_it_back(
    api: Api, databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await assign(databases, deal, SALES_ID)
    auth.as_(Role.SALES, SALES_ID)
    assert (await client.post(f"/v1/deals/{deal}/takeover")).status_code == 403
    auth.as_(Role.MANAGER, MGR_ID)
    taken = await client.post(f"/v1/deals/{deal}/takeover")
    assert taken.status_code == 200, taken.text
    assert taken.json()["taken_over_by"] == str(MGR_ID)
    back = await client.post(f"/v1/deals/{deal}/handback")
    assert back.status_code == 200 and back.json()["taken_over_by"] is None
