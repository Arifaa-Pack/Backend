"""4 Dec (the owner): every delete is a soft delete; the manager and the MD see what was deleted, by whom, when,
why, and restore it; the MD is never deleted."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import httpx
import pytest
from conftest import MD_ID, MGR_ID, SALES_ID, Seed, new_phone
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_flow_db import outbox

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ChangeField, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import Conflict, NotFound, RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import AuditEvent, Product, Task
from kx.crm.trash import service as trash

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
MANAGER = Actor("user", str(MGR_ID))


async def test_a_deleted_deal_is_hidden_listed_and_restored(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    phone = new_phone()
    deal_id = await gw.resolve_deal("whatsapp", phone, None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="8325 container", quantity=D(5000)), AiRole.CONCIERGE
    )
    async with databases.transaction(CRM) as s:
        await trash.delete(s, "deal", deal_id, actor=MANAGER, reason="duplicate enquiry", now=deps.now())
    # 27 Dec: its queued follow-ups are cancelled as well; before, the buyer still got them
    (stopped,) = await outbox(databases, ev.DEAL_FOLLOWUPS_STOPPED, deal_id)
    assert (stopped["reason"], stopped["cadence_only"]) == ("paused", False)
    assert await gw.resolve_deal("whatsapp", phone, None) != deal_id  # the AI never lands on it again
    async with databases.transaction(CRM) as s:
        items = await trash.deleted_items(s, "deal", 50)
        mine = next(i for i in items if i.id == deal_id)
        assert (mine.reason, mine.deleted_by, mine.how) == ("duplicate enquiry", str(MGR_ID), "screen")
        assert mine.deleted_by_name  # the manager's name
        with pytest.raises(Conflict):
            await trash.delete(s, "deal", deal_id, actor=MANAGER, reason=None, now=deps.now())
    async with databases.transaction(CRM) as s:
        await trash.restore(s, "deal", deal_id, actor=MANAGER)
        actions = (
            (await s.execute(select(AuditEvent.action).where(AuditEvent.entity_id == str(deal_id))))
            .scalars()
            .all()
        )
    assert "deal.deleted" in actions and "deal.restored" in actions


async def test_nobody_is_asked_to_work_on_a_deleted_deal(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """27 Dec: the open card and task of a deleted deal leave the inbox, the change request list and its
    counts, and the dashboard; restoring the deal brings them back."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    line = RequirementPatch(product_text="8325 container", quantity=D(5000))
    await gw.update_requirement(deal_id, line, AiRole.CONCIERGE)
    async with databases.transaction(CRM) as s:
        (await deals.get_deal(s, deal_id, lock=True)).owner_user_id = SALES_ID
        s.add(Task(deal_id=deal_id, kind="phone_unreached", assigned_user_id=SALES_ID, payload={}))
    asked = (ChangeField(field="delivery_time", requested="5 days"),)
    await gw.raise_change_request(deal_id, "delivery", "In 5 days?", asked, AiRole.ORCHESTRATOR)

    async def work() -> tuple[int, int, int, int]:
        auth.as_(Role.SALES, SALES_ID)
        items = [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]
        one = {"deal_id": str(deal_id)}
        cards = (await client.get("/v1/change-requests", params=one)).json()
        counts = (await client.get("/v1/change-requests/counts", params=one)).json()
        board = (await client.get("/v1/dashboards/salesperson")).json()
        return len(items), len(cards), counts["open"], board["waiting_for_me"]

    items, cards, opened, waiting = before = await work()
    assert (items, cards, opened) == (2, 1, 1)
    auth.as_(Role.MANAGER, MGR_ID)
    assert (await client.delete(f"/v1/deals/{deal_id}")).status_code == 200
    assert await work() == (0, 0, 0, waiting - 2)
    auth.as_(Role.MANAGER, MGR_ID)
    assert (await client.post(f"/v1/deleted/deal/{deal_id}/restore")).status_code == 200
    assert await work() == before


async def test_a_deleted_line_leaves_the_deal(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="cling film", quantity=D(50)), AiRole.CONCIERGE
    )
    line = (await gw.deal_context(deal_id)).requirements[0].requirement_id
    async with databases.transaction(CRM) as s:
        await trash.delete(
            s, "requirement", line, actor=Actor("user", str(SALES_ID)), reason="wrong item", now=deps.now()
        )
    assert (await gw.deal_context(deal_id)).requirements == ()


async def test_a_contact_with_open_deals_and_the_md_are_kept(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    async with databases.transaction(CRM) as s:
        contact = await deals.contact_of(s, await deals.get_deal(s, deal_id))
        with pytest.raises(Conflict):
            await trash.delete(s, "contact", contact.id, actor=MANAGER, reason=None, now=deps.now())
        with pytest.raises(RuleViolation):
            await trash.delete(s, "user", MD_ID, actor=MANAGER, reason=None, now=deps.now())
        with pytest.raises(NotFound):
            await trash.delete(s, "invoice", uuid.uuid4(), actor=MANAGER, reason=None, now=deps.now())


async def test_a_deleted_product_is_off_for_the_ai_until_restored(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    async with databases.transaction(CRM) as s:
        # BE-03 (19 Dec): a product on an open deal is never deleted, and the seed's product is on the deals of
        # earlier tests: this test uses a fresh product of the same category
        seeded = (await s.execute(select(Product).where(Product.sku == seed.product_sku))).scalar_one()
        product = Product(
            sku=f"DEL-{uuid.uuid4().hex[:8]}", name="Old tray", category_code=seeded.category_code, unit="pcs"
        )
        s.add(product)
        await s.flush()
        await trash.delete(s, "product", product.id, actor=MANAGER, reason="discontinued", now=deps.now())
        assert product.is_active is False
        await trash.restore(s, "product", product.id, actor=MANAGER)
        assert product.is_active is True and product.deleted_at is None
