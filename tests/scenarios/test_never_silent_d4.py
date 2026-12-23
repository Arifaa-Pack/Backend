"""D65 / D66 (WP-D4; OPEN_QUESTIONS #113, #101, #102, #7, #117): the AI is never silent.

An open request (below the minimum, a review) keeps the AI talking with a holding line; a channel a person took
over is quiet there only, with a holding line after the fallback working hours; READY_TO_CLOSE takes over the
final quote's channel; the reply clock counts working hours; only the manager or MD declines a special price.
CRM + automation + the real router on the real databases, with the scenario world's fake clock.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from kx.agents.roles.registry import GraphName
from kx.agents.router.service import route
from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.followups import CADENCE_REASONS
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.deals import takeover
from kx.crm.negotiation import service as negotiation

from .test_scenarios_v1 import MGR, SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()
DUBAI = ZoneInfo("Asia/Dubai")


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))  # Monday 9 Nov 2026, 10:00 Dubai


async def sent_deal(w: World) -> uuid.UUID:
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    return deal


def pending(w: World, deal: uuid.UUID) -> set[str]:
    return {a.reason for a, _ in w.scheduler.followups if a.deal_ref == deal}


async def tasks(w: World, deal: uuid.UUID, kind: str) -> list[m.Task]:
    async with w.dbs.transaction(CRM) as s:
        rows = await s.execute(select(m.Task).where(m.Task.deal_id == deal, m.Task.kind == kind))
        return list(rows.scalars())


async def test_below_minimum_is_an_open_request_and_the_ai_keeps_talking(world: World) -> None:
    w = world
    deal = await sent_deal(w)
    await w.gw.pause_ai(deal, "below_range", AiRole.DEAL_CLOSER)
    await w.gw.pause_ai(deal, "below_range", AiRole.DEAL_CLOSER)  # asked twice: still one request
    await w.pump()
    ctx = await w.gw.deal_context(deal)
    assert ctx.ai_enabled and ctx.open_request == "special_price"  # never silent (#113)
    # #251 (16 Dec): every message after the quote goes to the deal graph, on every channel; its reading
    # decides whether the message is about the open request (then the holding line) or not
    for channel in ("whatsapp", "web_chat"):
        rt = route(ctx, channel=channel)
        assert (rt.action, rt.graph) == ("reply", GraphName.DEAL)
    (task,) = await tasks(w, deal, "below_range_review")
    assert pending(w, deal) == set()  # the scheduled follow-ups wait while the request is open
    (ticket,) = [t for _, t, _ in w.scheduler.ladder if t.deal_ref == deal and t.kind == "below_range"]
    assert ticket.ref == task.id and len(ticket.remind_at) == 2  # 30 min reminder, 60 min call, 120 manager


async def test_the_reply_clock_counts_working_hours_only(world: World) -> None:
    """#102: a request at 21:40 Dubai is due at 08:40 the next morning (alert hours 08:00-22:00)."""
    w = world
    deal = await sent_deal(w)
    w.now = dubai(2026, 11, 10, 21, 40)
    await w.gw.pause_ai(deal, "below_range", AiRole.DEAL_CLOSER)
    (task,) = await tasks(w, deal, "below_range_review")
    assert task.due_at is not None
    assert task.due_at.astimezone(DUBAI).strftime("%d %H:%M") == "11 08:40"


async def test_only_the_manager_declines_and_the_salesperson_tells_the_buyer(world: World) -> None:
    w = world
    deal = await sent_deal(w)
    await w.gw.pause_ai(deal, "below_range", AiRole.DEAL_CLOSER)
    async with w.dbs.transaction(CRM) as s:
        await negotiation.decline_special_price(
            s, w.deps, deal, "Below our cost at this volume", actor=Actor.user(MGR)
        )
    await w.pump()
    (tell,) = await tasks(w, deal, "tell_buyer_decline")
    assert tell.assigned_user_id == C.SALES_ID and "cost" in tell.payload["reason"]
    ctx = await w.gw.deal_context(deal)
    assert ctx.open_request is None and route(ctx, channel="whatsapp").action == "reply"
    assert pending(w, deal) == set(CADENCE_REASONS)  # the follow-ups start again
    async with w.dbs.transaction(CRM) as s:
        with pytest.raises(RuleViolation):  # nothing open any more
            await negotiation.decline_special_price(s, w.deps, deal, "again", actor=Actor.user(MGR))


async def test_a_taken_over_channel_is_quiet_then_holds_after_12_working_hours(world: World) -> None:
    w = world
    deal = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        await takeover.take_over(s, d, ("whatsapp",), Actor.user(SARA), "manual", now=w.now)
    await w.pump()
    assert pending(w, deal) == set()  # follow-ups stop while a person has the channel
    ctx = await w.gw.deal_context(deal)
    assert ctx.ai_enabled and ctx.quiet_channels == ("whatsapp",) and ctx.fallback_channels == ()
    assert route(ctx, channel="whatsapp").reason == "taken_over"
    assert route(ctx, channel="email").action == "reply"  # the other channel: as usual
    buyer_at = w.now + timedelta(minutes=5)
    async with w.dbs.transaction(CRM) as s:
        s.add(
            m.TimelineEvent(
                deal_id=deal,
                kind="message_in",
                summary="hello?",
                channel="whatsapp",
                direction="in",
                actor_type="buyer",
                at=buyer_at,
            )
        )
    w.now = buyer_at + timedelta(hours=11)  # 11 working hours later: still quiet
    assert (await w.gw.deal_context(deal)).quiet_channels == ("whatsapp",)
    w.now = buyer_at + timedelta(hours=22, minutes=1)  # 10:05 + 12 working hours = Tue 08:05 (08:00-22:00)
    ctx = await w.gw.deal_context(deal)
    assert ctx.fallback_channels == ("whatsapp",)
    assert route(ctx, channel="whatsapp").reason == "takeover_fallback"
    async with w.dbs.transaction(CRM) as s:  # Sara replies: quiet again
        s.add(
            m.TimelineEvent(
                deal_id=deal,
                kind="message_out",
                summary="Sara: on it",
                channel="whatsapp",
                direction="out",
                actor_type="user",
                at=w.now,
            )
        )
    assert (await w.gw.deal_context(deal)).quiet_channels == ("whatsapp",)
    async with w.dbs.transaction(CRM) as s:  # the salesperson resumes the AI: follow-ups start again
        d = await deal_svc.get_deal(s, deal, lock=True)
        await negotiation.resume_ai(s, w.deps, d, Actor.user(SARA))
    await w.pump()
    ctx = await w.gw.deal_context(deal)
    assert ctx.quiet_channels == () and pending(w, deal) == set(CADENCE_REASONS)


async def test_ready_to_close_takes_no_channel_over(world: World) -> None:
    """19 Dec (Hamthan, after his live Telegram test: "the chat must not freeze; take over should not be
    automatic"): the handover marks the deal for the salesperson once; no channel goes quiet (before: the
    final quote's channel, #7), so the buyer still gets answers on every channel."""
    w = world
    deal = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        await deal_svc.hand_over(s, d, Actor.user(SARA), w.now)
        await deal_svc.hand_over(s, d, Actor.user(SARA), w.now)  # idempotent
        rows = await takeover.taken_over(s, d)
        lines = list(
            await s.scalars(
                select(m.TimelineEvent.id).where(
                    m.TimelineEvent.deal_id == deal, m.TimelineEvent.kind == "handover"
                )
            )
        )
    assert rows == [] and len(lines) == 1
    ctx = await w.gw.deal_context(deal)
    assert ctx.ai_enabled and ctx.quiet_channels == ()
    assert route(ctx, channel="whatsapp").action == route(ctx, channel="email").action == "reply"


async def test_the_website_chat_is_never_taken_over_and_opt_out_stays_silent(world: World) -> None:
    w = world
    deal = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        with pytest.raises(RuleViolation):
            await takeover.take_over(s, d, ("web_chat",), Actor.user(SARA), "manual", now=w.now)
    await w.gw.record_opt_out(
        deal, scope="all", exact_words="STOP", reason=None, decided_by="rule", actor=AiRole.COMMUNICATION
    )
    ctx = await w.gw.deal_context(deal)
    assert not ctx.ai_enabled and route(ctx, channel="web_chat").action == "silent"  # §8.1
