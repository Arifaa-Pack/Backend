"""19 Dec (Hamthan, after his live Telegram test) on real Postgres: the terms are confirmed twice, then the order
is locked.

* The AI's final quote (`mark_agreed`) is refused until the AI read the terms back on the current quote
  (`read_back_terms`); the staff's own fallback needs no read-back (#138).
* A new negotiation round or a change of the order replaces the summary shown earlier (28 Dec, fix.md 28).
* While the final quote waits for Approval 2 the order is locked: no new round, no second read-back.
* The AI sees where the agreement stands, the latest offer and the salesperson's work phone (Q1).
"""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from conftest import SALES_ID
from test_stage_gates_api_db import _sent_deal

from kx.core.contracts import AiRole, DealStage
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.DEAL_CLOSER


async def test_the_final_quote_waits_for_the_buyers_yes_to_the_terms_read_back(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent_deal(databases, deps)  # 50,000 x AED 0.25
    with pytest.raises(RuleViolation) as refused:  # "ok" in the same turn no longer drafts the final
        await gw.mark_agreed(deal_id, AI)
    assert refused.value.extra["reason"] == "terms_not_read_back"

    await gw.read_back_terms(deal_id, AI)
    ctx = await gw.deal_context(deal_id)
    assert (ctx.agreement, ctx.latest_offer) == ("to_confirm", D("0.25"))
    assert ctx.latest_offer_quantity == D(50_000)
    assert ctx.salesperson_phone == "+971501110003"  # the deal's salesperson's work phone (Q1)

    await gw.mark_agreed(deal_id, AI)  # the buyer's yes
    ctx = await gw.deal_context(deal_id)
    assert (ctx.agreement, ctx.stage) == ("locked", DealStage.QUOTATION)  # locked before Approval 2
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None and deal.order_check is not None
        assert deal.order_check["kind"] == "final" and deal.order_check["confirmed_at"]
        assert deal.owner_user_id == SALES_ID
        (line,) = (
            await s.execute(
                m.TimelineEvent.__table__.select().where(
                    m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == "agreement"
                )
            )
        ).all()
    assert line.summary.startswith("The AI showed the order and asked for a clear yes: 50,000 pcs of ")
    assert "at AED 0.25 per piece; total before VAT AED 12,500.00" in line.summary


async def test_a_new_round_replaces_the_terms_read_back(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent_deal(databases, deps)
    await gw.read_back_terms(deal_id, AI)
    await gw.evaluate_counter(deal_id, D("0.22"), None, "telegram")  # the buyer wants less now
    assert (await gw.deal_context(deal_id)).agreement is None
    with pytest.raises(RuleViolation) as refused:
        await gw.mark_agreed(deal_id, AI)
    assert refused.value.extra["reason"] == "terms_not_read_back"


async def test_a_locked_order_takes_no_new_round_and_no_second_agreement(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent_deal(databases, deps)
    await gw.read_back_terms(deal_id, AI)
    await gw.mark_agreed(deal_id, AI)  # the final quote now waits for Approval 2
    with pytest.raises(RuleViolation) as refused:
        await gw.evaluate_counter(deal_id, D("0.22"), None, "telegram")
    assert refused.value.extra["reason"] == "order_locked"
    with pytest.raises(RuleViolation) as again:
        await gw.read_back_terms(deal_id, AI)
    assert again.value.extra["reason"] == "order_locked"
