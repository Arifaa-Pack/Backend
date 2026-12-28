"""D70 (WP-D8; OPEN_QUESTIONS #14, #23, #105, decided 1 Dec): the MD is the master user, special prices alert
the manager AND the MD, and going Away gives the open deals to the backup for good.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal as D

import pytest

from kx.core import events as ev
from kx.core.db import Databases
from kx.crm._shared.journal import Actor
from kx.crm.assignment import service as assignment
from kx.crm.deals import service as deal_svc
from kx.crm.quotes import service as quotes

from .test_scenarios_v1 import MD, MGR, SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))


async def test_the_md_approves_any_quote_without_a_takeover(world: World) -> None:
    """#105: before 1 Dec the MD could approve only a deal it had taken over."""
    w = world
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    approval = await decide(w, deal, MD)
    assert approval.status == "approved"
    assert await w.issued(deal) == [(1, "initial")]


async def test_a_special_price_alerts_the_md_too_and_the_md_may_approve_it(world: World) -> None:
    """#14: whoever proposes a special price, the manager and the MD are both alerted."""
    w = world
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    seen = len(w.events)
    async with w.dbs.transaction(CRM) as s:  # Sara proposes a price below the minimum
        await quotes.revise_quote(
            s,
            w.deps,
            deal,
            quotes.QuoteEdits(lines=(quotes.LineEdit(1, unit_price=D("0.20"), quantity=D(50_000)),)),
            Actor.user(SARA),
        )
    await w.pump()
    assert (await w.open_approval(deal)).kind == "special_price"
    notices = [e for e in w.events[seen:] if e.event_type == ev.STAFF_NOTICE]
    assert any(n["name"] == "The MD" for e in notices for n in e.payload["notify"])
    await decide(w, deal, MD)  # the MD decides it without taking the deal over
    assert (await w.open_approval(deal)).kind != "special_price"


async def test_a_price_below_the_minimum_is_the_managers_or_the_mds(world: World) -> None:
    """28 Dec (Hamthan): only they answer it; the salesperson sees it."""
    w = world
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    seen = len(w.events)
    for words in ("0.20?", "0.20 is my final price"):
        await w.gw.evaluate_counter(deal, D("0.20"), None, "whatsapp", words=words)
    await w.pump()
    (asked,) = [e.payload for e in w.events[seen:] if e.event_type == ev.NEGOTIATION_PAUSED]
    assert [n["name"] for n in asked["alert"]] == ["The Manager"] and asked["escalate_to"]["name"] == "The MD"
    assert {n["name"] for n in asked["notify"]} == {"Sara", "The MD"}


async def test_away_gives_the_open_deals_to_the_backup_for_good(world: World) -> None:
    """#23: the backup becomes the owner and keeps the deals when the salesperson returns."""
    w = world
    deal = await w.new_lead(qty=50_000)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        assert d.owner_user_id == C.SALES_ID
        await assignment.set_availability(
            s, w.deps, C.SALES_ID, is_away=True, backup_user_id=C.SALES2_ID, p=MGR
        )
    async with w.dbs.transaction(CRM) as s:
        assert (await deal_svc.get_deal(s, deal)).owner_user_id == C.SALES2_ID
        await assignment.set_availability(s, w.deps, C.SALES_ID, is_away=False, backup_user_id=None, p=MGR)
    async with w.dbs.transaction(CRM) as s:
        assert (await deal_svc.get_deal(s, deal)).owner_user_id == C.SALES2_ID  # it stays with the backup
    rows = await w.sql(
        "SELECT payload->>'reason' FROM crm.outbox_events WHERE event_type = :t AND payload->>'deal_ref' = :d",
        t=ev.DEAL_ASSIGNED,
        d=str(deal),
    )
    assert ("backup",) in rows
