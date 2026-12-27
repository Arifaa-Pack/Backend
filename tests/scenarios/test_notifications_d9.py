"""D71 (WP-D9; OPEN_QUESTIONS #2, decided 1 Dec): staff notifications in the CRM (the bell) and the browser
(Web Push, payload-less). Staff-alert events become one notification per person; browsers are woken; a gone
subscription is removed.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace

import pytest
from sqlalchemy import select, update

from kx.core.db import Databases
from kx.crm import jobs as crm_jobs
from kx.crm import models as m
from kx.crm.notifications import service as notifications

from .test_scenarios_v1 import request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()


class FakePush:
    public_key = "BPUBLIC"

    def __init__(self, status: int = 201) -> None:
        self.status = status
        self.sent: list[str] = []

    async def push(self, endpoint: str) -> int:
        self.sent.append(endpoint)
        return self.status


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))


async def alerts(w: World, push: FakePush, since: int = 0) -> None:
    """Run the CRM's own staff-alert handler on what the CRM emitted (the bus does this in production)."""
    deps = replace(w.deps, push=push)
    for event in w.events[since:]:
        handler = crm_jobs.HANDLERS.get(event.event_type)
        if handler is crm_jobs.on_staff_alert:
            async with w.dbs.transaction(CRM) as s:
                await handler(s, deps, event)


async def test_an_approval_alert_reaches_the_bell_and_the_browser_once(world: World) -> None:
    w = world
    endpoint = f"https://push.example.com/{uuid.uuid4()}"
    async with w.dbs.transaction(CRM) as s:
        await s.execute(
            update(m.User)
            .where(m.User.id == C.SALES_ID)
            .values(alert_channels=["in_app", "browser", "whatsapp"])
        )
        await notifications.subscribe(s, C.SALES_ID, endpoint, "test browser")
    deal = await w.new_lead(qty=50_000)
    seen = len(w.events)
    await request_quote(w, deal)
    push = FakePush()
    await alerts(w, push, seen)
    await alerts(w, push, seen)  # a redelivered event adds nothing and wakes nobody twice
    async with w.dbs.transaction(CRM) as s:
        rows, unread = await notifications.list_for(s, C.SALES_ID, unread_only=True)
        mine = [n for n in rows if n.deal_id == deal]
        assert [n.kind for n in mine] == ["approval"] and "Quotation to approve on D-" in mine[0].title
        assert push.sent == [endpoint] and unread >= 1
        assert await notifications.mark_read(s, C.SALES_ID, w.now, [mine[0].id]) == 1
        rows, _ = await notifications.list_for(s, C.SALES_ID, unread_only=True)
        assert mine[0].id not in {n.id for n in rows}


async def test_a_subscription_the_push_service_dropped_is_removed(world: World) -> None:
    w = world
    endpoint = f"https://push.example.com/{uuid.uuid4()}"
    async with w.dbs.transaction(CRM) as s:
        await notifications.subscribe(s, C.MGR_ID, endpoint, None)
        await s.execute(
            update(m.User)
            .where(m.User.id == C.MGR_ID)
            .values(alert_channels=["in_app", "browser", "whatsapp"])
        )
        made = await notifications.notify_staff(
            s,
            replace(w.deps, push=FakePush(410)),
            [C.MGR_ID],
            kind="notice",
            title="x",
            dedup_key=str(uuid.uuid4()),
        )
        assert made == 1
        gone = await s.scalar(select(m.PushSubscription).where(m.PushSubscription.endpoint == endpoint))
        assert gone is None
