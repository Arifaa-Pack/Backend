"""3 Dec: Hamthan's answers to OPEN_QUESTIONS #126 ... #142 (docs/V1_CHANGE_PLAN.md WP-E14 ... WP-E20).

* #129-#131 (rule A): a list-price quote goes out with no end date and a message that names the day of its prices.
* #126: a product without a price warns the manager and the MD; the manager sees every unpriced item.
* #128: a deal waiting at READY_TO_CLOSE reminds the salesperson after 2 working days, the manager after 4.
* #132: a buyer's deletion request removes their stored files too.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D

import httpx
import pytest
from conftest import MGR_ID, SALES_ID, FakeUploader, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.core.timewindow import Window
from kx.crm import models as m
from kx.crm.deals import closing
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.retention import service as retention

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
Api = tuple[httpx.AsyncClient, Auth]
AI = AiRole.QUOTATION


# ---------------------------------------------------------------- #129-#131 rule A on a real send
async def test_a_list_price_quote_goes_out_without_an_end_date(databases: Databases, deps: CrmDeps) -> None:
    deal_id = await sara_deal(databases, deps)
    approved = await approve_and_send(databases, deps, deal_id, SARA)
    async with databases.transaction(CRM) as s:
        version = (
            await s.execute(
                select(m.QuoteVersion)
                .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                .where(m.Quote.deal_id == deal_id)
            )
        ).scalar_one()
    assert version.status == "sent" and version.valid_until is None
    body = str(approved.get("body") or "")
    assert "at our prices of" in body and "valid until" not in body


# ---------------------------------------------------------------- #126 every product has a price
async def _unpriced_product(dbs: Databases) -> m.Product:
    tag = uuid.uuid4().hex[:6].upper()
    async with dbs.transaction(CRM) as s:
        product = m.Product(
            sku=f"NP{tag}-ARF",
            name="1100 ML ALUMINIUM CONTAINER",
            category_code="ALU_CONTAINER",
            unit="pcs",
            is_quotable=True,
            sellable=True,
            spec={},
        )
        s.add(product)
        await s.flush()
        return product


async def test_a_product_without_a_price_warns_the_manager_and_the_md(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    product = await _unpriced_product(databases)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(
            product_sku=product.sku, quantity=D(5000), needed_by=date(2027, 1, 31), delivery_country="AE"
        ),
        AI,
    )
    await gw.set_contact(deal_id, ContactPatch(name="Ahmed"), AiRole.CONTACT_CAPTURE)
    assert (await gw.try_qualify(deal_id, AiRole.LEAD_QUALIFICATION)).qualified
    await gw.request_quote(deal_id, AI)  # the AI's quotation tool: "Pricing needed" + the warning
    notices = [
        n
        for n in await outbox(databases, ev.STAFF_NOTICE, deal_id)
        if str(n.get("key", "")).startswith(f"price-missing:{product.id}:")
    ]
    assert len(notices) == 1 and product.sku in notices[0]["text"]
    assert {str(MGR_ID)} <= {str(who.get("user_ref")) for who in notices[0]["notify"]}
    await gw.request_quote(deal_id, AI)  # asked again the same day: one warning (the notice key)
    keys = {n["key"] for n in await outbox(databases, ev.STAFF_NOTICE, deal_id)}
    assert len([k for k in keys if k.startswith("price-missing:")]) == 1

    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    r = await client.get("/v1/products/unpriced")
    assert r.status_code == 200, r.text
    rows = {x["sku"]: x for x in r.json()}
    assert rows[product.sku]["why"] == "no_price_tiers"
    auth.as_(Role.SALES, SALES_ID)
    assert (await client.get("/v1/products/unpriced")).status_code == 403


# ---------------------------------------------------------------- #128 READY_TO_CLOSE reminders
def _monday_10_dubai() -> datetime:
    return datetime(2030, 3, 4, 6, 0, tzinfo=UTC)  # Monday 10:00 in Dubai


async def _ready_since(dbs: Databases, deps: CrmDeps, since: datetime) -> uuid.UUID:
    deal_id = await sara_deal(dbs, deps)
    async with dbs.transaction(CRM) as s:
        await s.execute(
            update(m.Deal).where(m.Deal.id == deal_id).values(stage=DealStage.READY_TO_CLOSE.value)
        )
        s.add(
            m.StageHistory(
                deal_id=deal_id,
                from_stage="NEGOTIATION",
                to_stage=DealStage.READY_TO_CLOSE.value,
                actor_type="system",
                actor_id="test",
                at=since,
            )
        )
    return deal_id


async def _closing_tasks(dbs: Databases, deal_id: uuid.UUID) -> list[m.Task]:
    async with dbs.transaction(CRM) as s:
        stmt = select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == closing.CLOSING_TASK)
        return list((await s.execute(stmt)).scalars())


async def _sweep(dbs: Databases, deps: CrmDeps, at: datetime) -> int:
    async with dbs.transaction(CRM) as s:
        return await closing.remind_closing(s, deps, at)


def test_two_working_days_skip_the_weekend() -> None:
    w = Window(time(8), time(22), "Asia/Dubai", frozenset({1, 2, 3, 4, 5}))
    monday = _monday_10_dubai()
    assert closing.after_working_days(w, monday, 2) == monday + timedelta(days=2)  # Wednesday 10:00
    thursday = monday + timedelta(days=3, hours=5)  # 15:00
    # Thursday 15:00 Dubai: 7 h on Thursday, 14 h on Friday, 7 h on Monday (the weekend is not counted)
    assert closing.after_working_days(w, thursday, 2) == thursday + timedelta(days=4)  # Monday 15:00


async def test_a_deal_waiting_at_ready_to_close_is_reminded(databases: Databases, deps: CrmDeps) -> None:
    since = _monday_10_dubai()
    deal_id = await _ready_since(databases, deps, since)
    await _sweep(databases, deps, since + timedelta(days=1))
    assert await _closing_tasks(databases, deal_id) == []  # one working day: nothing yet
    await _sweep(databases, deps, since + timedelta(days=2, minutes=1))
    (task,) = await _closing_tasks(databases, deal_id)
    assert task.status == "open" and not (task.payload or {}).get("manager_told")
    await _sweep(databases, deps, since + timedelta(days=2, minutes=2))
    assert len(await _closing_tasks(databases, deal_id)) == 1  # a second run adds nothing
    await _sweep(databases, deps, since + timedelta(days=4, minutes=1))
    (task,) = await _closing_tasks(databases, deal_id)
    assert (task.payload or {}).get("manager_told") is True
    keys = {n["key"] for n in await outbox(databases, ev.STAFF_NOTICE, deal_id)}
    assert {f"closing-reminder:{task.id}", f"closing-reminder-manager:{task.id}"} <= keys
    async with databases.transaction(CRM) as s:  # the deal moves on: the reminder is done by itself
        await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(stage=DealStage.WON.value))
    await _sweep(databases, deps, since + timedelta(days=5))
    (task,) = await _closing_tasks(databases, deal_id)
    assert task.status == "done"


async def test_a_payment_closes_the_reminder(databases: Databases, deps: CrmDeps) -> None:
    since = _monday_10_dubai()
    deal_id = await _ready_since(databases, deps, since)
    await _sweep(databases, deps, since + timedelta(days=2, minutes=1))
    async with databases.transaction(CRM) as s:
        s.add(  # stamped on the test clock (the default is the real date, before the 2030 test dates)
            m.Payment(
                deal_id=deal_id,
                confirmed_by=MGR_ID,
                confirmed_at=since + timedelta(days=2, hours=1),
                amount=D("100.00"),
                currency="AED",
            )
        )
    await _sweep(databases, deps, since + timedelta(days=3))
    (task,) = await _closing_tasks(databases, deal_id)
    assert task.status == "done"


# ---------------------------------------------------------------- #132 the buyer's files are deleted
async def test_a_deletion_request_removes_the_buyers_files(databases: Databases, deps: CrmDeps) -> None:
    store = FakeUploader()
    own = dataclasses.replace(deps, uploader=store)
    deal_id = await sara_deal(databases, own)
    await approve_and_send(databases, own, deal_id, SARA)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        contact = await deals.contact_of(s, deal)
        sent = (
            await s.execute(
                select(m.QuoteVersion.pdf_s3_key)
                .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                .where(m.Quote.deal_id == deal_id)
            )
        ).scalar_one()
        assert sent is not None and sent in store.objects
        await retention.anonymise_contact(s, contact, "buyer_request", own.now())
        removed = await retention.erase_files(s, own, contact, own.now())
    assert removed >= 1 and sent not in store.objects
    async with databases.transaction(CRM) as s:
        left = (
            await s.execute(
                select(m.QuoteVersion.pdf_s3_key, m.QuoteVersion.total)
                .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                .where(m.Quote.deal_id == deal_id)
            )
        ).one()
    assert left[0] is None and left[1] > 0  # the file is gone, the numbers stay
