"""D62 / D63 (WP-D1, WP-D2; OPEN_QUESTIONS #32, #97, #98): when follow-ups run, restart and stop.

CRM + automation together on the real databases with the scenario world's fake clock and job table (one
pending follow-up per deal and reason, like `automation.scheduled_jobs`).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta

import pytest

from kx.core import events as ev
from kx.core.contracts import AiRole, DealStage
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import MessageReceived, make_event
from kx.core.followups import CADENCE_REASONS
from kx.crm import jobs as crm_jobs
from kx.crm._shared.journal import Actor
from kx.crm.deals import followups
from kx.crm.deals import service as deal_svc

from .test_scenarios_v1 import MGR, SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))  # Monday 9 Nov 2026


async def sent_deal(w: World) -> tuple[uuid.UUID, datetime]:
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    [(sent_at,)] = await w.sql(
        "SELECT max(g.consumed_at) FROM crm.quote_send_grants g JOIN crm.quote_versions v ON v.id = "
        "g.quote_version_id JOIN crm.quotes q ON q.id = v.quote_id WHERE q.deal_id = :d",
        d=deal,
    )
    return deal, sent_at


def pending(w: World, deal: uuid.UUID) -> dict[str, datetime]:
    return {a.reason: at for a, at in w.scheduler.followups if a.deal_ref == deal}


async def buyer_writes(w: World, deal: uuid.UUID, at: datetime, text: str = "still thinking") -> None:
    event = make_event(
        ev.MESSAGE_RECEIVED,
        "inbound_message",
        uuid.uuid4(),
        MessageReceived(
            message_ref=uuid.uuid4(),
            thread_ref=uuid.uuid4(),
            channel="whatsapp",
            from_address_hash="x" * 64,
            contact_ref=None,
            deal_ref=deal,
            text=text,
            received_at=at,
            provider_message_id=f"wamid.{uuid.uuid4().hex}",
        ),
    )
    async with w.dbs.transaction(CRM) as s:
        await crm_jobs.on_message_received(s, w.deps, event)
    await w.pump()


async def test_a_sent_quote_keeps_all_five_follow_ups(world: World) -> None:
    """#97: before 1 Dec only one follow-up survived; now days 2/5/10/17/24 all stay queued."""
    w = world
    deal, _ = await sent_deal(w)
    assert sorted(pending(w, deal)) == sorted(CADENCE_REASONS)


async def test_a_reply_starts_the_one_fresh_sequence_from_the_buyers_last_message(world: World) -> None:
    w = world
    deal, sent_at = await sent_deal(w)
    first_d2 = pending(w, deal)["followup_d2"]
    reply = sent_at + timedelta(days=1, hours=2)
    w.now = reply
    await buyer_writes(w, deal, reply)
    fresh = pending(w, deal)
    assert sorted(fresh) == sorted(CADENCE_REASONS)
    assert fresh["followup_d2"] > first_d2 and fresh["followup_d2"] >= reply + timedelta(days=2)
    # a live chat minutes later does not re-plan five follow-ups
    w.now = reply + timedelta(minutes=5)
    await buyer_writes(w, deal, w.now, "and the lid?")
    assert pending(w, deal) == fresh
    # a later reply while the fresh sequence runs: it restarts from the buyer's last message
    later = reply + timedelta(days=3)
    w.now = later
    await buyer_writes(w, deal, later)
    assert pending(w, deal)["followup_d2"] >= later + timedelta(days=2)


async def test_once_the_fresh_sequence_ran_out_only_the_salesperson_restarts(world: World) -> None:
    w = world
    deal, sent_at = await sent_deal(w)
    reply = sent_at + timedelta(days=1)
    w.now = reply
    await buyer_writes(w, deal, reply)
    w.scheduler.followups = []  # all five were sent
    w.now = reply + timedelta(days=30)
    await buyer_writes(w, deal, w.now, "ok thanks")
    assert pending(w, deal) == {}  # no second fresh sequence for this quote
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        await followups.resume(s, await w.deps.settings.get(s), d, Actor.user(SARA), w.now)
    await w.pump()
    assert pending(w, deal)["followup_d2"] >= w.now + timedelta(days=2)


async def test_pause_cancels_everything_and_a_reply_does_not_restart(world: World) -> None:
    w = world
    deal, sent_at = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        await followups.pause(s, d, Actor.user(MGR), w.now)
    await w.pump()
    assert pending(w, deal) == {}
    w.now = sent_at + timedelta(days=1)
    await buyer_writes(w, deal, w.now)
    assert pending(w, deal) == {}  # paused: only "Resume follow-ups" starts them
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        assert d.followups_paused_at is not None
        await followups.resume(s, await w.deps.settings.get(s), d, Actor.user(SARA), w.now)
        assert d.followups_paused_at is None
    await w.pump()
    assert sorted(pending(w, deal)) == sorted(CADENCE_REASONS)


@pytest.mark.parametrize("stage", [DealStage.READY_TO_CLOSE, DealStage.LOST])
async def test_ready_to_close_and_lost_stop_them(world: World, stage: DealStage) -> None:
    w = world
    deal, _ = await sent_deal(w)
    if stage is DealStage.READY_TO_CLOSE:  # #104: only through Approval 2 of the final quote
        await w.gw.read_back_terms(deal, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
        await w.gw.mark_agreed(deal, AiRole.DEAL_CLOSER)
        await w.pump()
        await decide(w, deal, SARA)
    else:
        async with w.dbs.transaction(CRM) as s:
            d = await deal_svc.get_deal(s, deal, lock=True)
            await deal_svc.move_stage(s, d, stage, Actor.user(MGR), now=w.now, lost_reason="budget")
    await w.pump()
    assert pending(w, deal) == {}
    w.now += timedelta(days=1)
    await buyer_writes(w, deal, w.now)
    assert pending(w, deal) == {}  # a reply after READY_TO_CLOSE / LOST starts nothing
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        with pytest.raises(RuleViolation):
            await followups.resume(s, await w.deps.settings.get(s), d, Actor.user(SARA), w.now)
