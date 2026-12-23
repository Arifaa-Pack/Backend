"""§10 / D68 against Postgres: one open "Pricing needed" task per deal.

Live test 2 Dec (Claude): the buyer asked for the quotation in two turns and the salesperson got two tasks for the
same deal. A second request while the first task is open returns that task; once it is done, a new request makes a
new task.
"""

from __future__ import annotations

import pytest
from conftest import Seed, new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import service as quotes

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
AI = Actor.ai(AiRole.QUOTATION)


async def test_a_second_request_reuses_the_open_pricing_task(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    deal = await CrmGatewayImpl(databases, deps).resolve_deal("whatsapp", new_phone(), None)
    async with databases.transaction(CRM) as s:
        first = await quotes.pricing_needed(s, deps, deal, "items priced by the sales team", AI)
    async with databases.transaction(CRM) as s:
        again = await quotes.pricing_needed(s, deps, deal, "asked again", AI)
    assert again.id == first.id
    async with databases.transaction(CRM) as s:
        tasks = (await s.execute(select(m.Task).where(m.Task.deal_id == deal))).scalars().all()
        assert [t.kind for t in tasks] == ["pricing_needed"]
        tasks[0].status = "done"  # the salesperson priced it
    async with databases.transaction(CRM) as s:
        later = await quotes.pricing_needed(s, deps, deal, "a new request", AI)
    assert later.id != first.id
