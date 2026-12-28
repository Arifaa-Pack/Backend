"""D65 / D66 (WP-D4; OPEN_QUESTIONS #113, #101, #102, #7, #117): the AI is never silent.

An open request (below the minimum, a review) keeps the AI talking with a holding line; a channel a person took
over is quiet there only, with a holding line after the fallback working hours; the reply clock counts working
hours; only the manager or MD answers a price below the minimum, and the AI tells the buyer (28 Dec).
CRM + automation + the real router on the real databases, with the scenario world's fake clock.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from kx.agents.roles.registry import GraphName
from kx.agents.router.service import route
from kx.core import events as ev
from kx.core.contracts import AiRole, CounterVerdictKind
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.followups import CADENCE_REASONS
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.deals import takeover
from kx.crm.negotiation import reviews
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


async def too_low(w: World, deal: uuid.UUID, *words: str) -> m.ChangeRequest:
    """The buyer insists below the minimum: countered first, then the price is the manager's to answer."""
    for said in words or ("0.20?", "0.20 is my final price"):
        verdict = await w.gw.evaluate_counter(deal, D("0.20"), None, "whatsapp", words=said)
    assert verdict.kind is CounterVerdictKind.NEEDS_MANAGER
    await w.pump()
    async with w.dbs.transaction(CRM) as s:
        held = select(m.ChangeRequest).where(m.ChangeRequest.deal_id == deal, m.ChangeRequest.type == "price")
        return (await s.scalars(held)).one()


async def test_below_minimum_is_an_open_request_and_the_ai_keeps_talking(world: World) -> None:
    w = world
    deal = await sent_deal(w)
    await too_low(w, deal)
    card = await too_low(w, deal, "0.20!!")  # asked again: still one request
    ctx = await w.gw.deal_context(deal)
    assert ctx.ai_enabled and ctx.open_request == "special_price"  # never silent (#113)
    # #251 (16 Dec): every message after the quote goes to the deal graph, on every channel; its reading
    # decides whether the message is about the open request (then the holding line) or not
    for channel in ("whatsapp", "web_chat"):
        rt = route(ctx, channel=channel)
        assert (rt.action, rt.graph) == ("reply", GraphName.DEAL)
    assert pending(w, deal) == set()  # the scheduled follow-ups wait while the request is open
    (ticket,) = [t for _, t, _ in w.scheduler.ladder if t.deal_ref == deal and t.kind == "below_range"]
    # 30 min reminder, 60 min call: the manager's; at 120 min the MD
    assert ticket.ref == card.alert_ref and len(ticket.remind_at) == 2
    assert ticket.approver.user_ref == C.MGR_ID and ticket.escalate_to is not None
    assert ticket.escalate_to.user_ref == C.MD_ID


async def test_the_reply_clock_counts_working_hours_only(world: World) -> None:
    """#102: a request at 21:40 Dubai is due at 08:40 the next morning (alert hours 08:00-22:00)."""
    w = world
    deal = await sent_deal(w)
    w.now = dubai(2026, 11, 10, 21, 40)
    card = await too_low(w, deal)
    assert card.sla_due_at.astimezone(DUBAI).strftime("%d %H:%M") == "11 08:40"


async def test_only_the_manager_declines_and_the_ai_tells_the_buyer(world: World) -> None:
    """28 Dec (decision 5): at once; before, the salesperson got a task to do it."""
    w = world
    deal = await sent_deal(w)
    await too_low(w, deal)
    seen = len(w.events)
    async with w.dbs.transaction(CRM) as s:
        await negotiation.decline_special_price(
            s, w.deps, deal, "Below our cost at this volume", actor=Actor.user(MGR)
        )
    await w.pump()
    (told,) = [e.payload for e in w.events[seen:] if e.event_type == ev.CHANGE_REQUEST_CLOSED]
    assert (told["type"], told["status"]) == ("price", "declined") and "cost" in told["decline_reason"]
    assert await tasks(w, deal, "tell_buyer_decline") == []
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
        await reviews.resume_ai(s, w.deps, d, Actor.user(SARA))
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
