"""#319 / #320 / #198 / #321 / #193 / #327 / #223 (16 Dec, Hamthan): the automatic stage flow.

QUALIFIED, then the quote drafted ("Quotation in progress", still QUALIFIED); QUOTATION only when the approved
quote is sent; NEGOTIATION when the buyer replies after receiving it; a revised quote keeps NEGOTIATION; no
PAYMENT stage: WON straight from READY_TO_CLOSE, with the advance if any, and a WON deal takes payments.
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import SALES_ID
from sqlalchemy import select
from test_approvals_db import sara_deal
from test_e2e_fixes_3dec_db import buyer_writes
from test_flow_db import approve_and_send
from test_price_list_db import list_deal
from test_won_lost_db import agreed_deal

from kx.core.auth import Principal, Role
from kx.core.contracts import AiRole, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.orders import service as orders

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
SARA = Principal(str(SALES_ID), SALES_ID, Role.SALES, mfa=True, is_human=True)


async def stage(dbs: Databases, deal_id: uuid.UUID) -> DealStage:
    async with dbs.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        return DealStage(deal.stage)


async def badge(dbs: Databases, deal_id: uuid.UUID) -> bool:
    async with dbs.transaction(CRM) as s:
        return deal_id in await deal_svc.quotation_in_progress(s, [deal_id])


async def test_quotation_only_once_sent_and_negotiation_on_the_buyers_reply(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id = await sara_deal(databases, deps)  # qualified, Sara's, the quote drafted (Approval 1 next)
    assert await stage(databases, deal_id) is DealStage.QUALIFIED and await badge(databases, deal_id)  # #320
    await approve_and_send(databases, deps, deal_id, SARA)
    assert await stage(databases, deal_id) is DealStage.QUOTATION and not await badge(databases, deal_id)
    await buyer_writes(databases, deps, deal_id, "Thanks, we will check it")  # #198: any reply counts
    assert await stage(databases, deal_id) is DealStage.NEGOTIATION


async def test_a_quote_approved_but_not_sent_never_counts(databases: Databases, deps: CrmDeps) -> None:
    """#198: only a quote that reached the buyer moves the deal; the stage button refuses QUOTATION before."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        with pytest.raises(RuleViolation) as refused:
            await deal_svc.move_stage(s, deal, DealStage.QUOTATION, Actor.user(SARA), now=deps.now())
    assert refused.value.extra["reason"] == "needs_quote_sent"


async def test_no_payment_stage_won_with_the_advance_and_a_later_balance(
    databases: Databases, deps: CrmDeps
) -> None:
    """#321 / #193: payments in READY_TO_CLOSE and on a WON deal; the stage never moves for a payment."""
    early = await sara_deal(databases, deps)  # the quote not sent yet
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as refused:
            await orders.record_payment(s, deps, early, Actor.user(SARA), amount=D(100), currency="AED")
    assert refused.value.extra["reason"] == "stage"
    deal_id = await agreed_deal(databases, deps)  # the final quote approved and sent: READY_TO_CLOSE
    assert await stage(databases, deal_id) is DealStage.READY_TO_CLOSE
    async with databases.transaction(CRM) as s:
        await orders.record_payment(s, deps, deal_id, Actor.user(SARA), amount=D(5000), currency="AED")
    assert await stage(databases, deal_id) is DealStage.READY_TO_CLOSE  # no PAYMENT stage
    async with databases.transaction(CRM) as s:
        await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        await orders.record_payment(s, deps, deal_id, Actor.user(SARA), amount=D(1000), currency="AED")
        paid = list(await s.scalars(select(m.Payment.amount).where(m.Payment.deal_id == deal_id)))
    assert await stage(databases, deal_id) is DealStage.WON
    assert sorted(paid) == [D(1000), D(5000)]  # the balance on the WON deal


async def test_a_separate_order_opens_its_own_deal(databases: Databases, deps: CrmDeps) -> None:
    """#223: the same product as a separate order (another branch) is a new deal, not the old one."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    line = (await gw.deal_context(deal_id)).requirements[0]
    same = RequirementPatch(product_sku=line.product_sku, quantity=D(10_000))
    assert await gw.open_deal(deal_id, same, AiRole.LEAD_QUALIFICATION) == deal_id  # one deal per product
    other = await gw.open_deal(deal_id, same, AiRole.LEAD_QUALIFICATION, separate_order=True)
    assert other != deal_id and await stage(databases, other) is DealStage.NEW
