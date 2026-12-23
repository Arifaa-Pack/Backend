"""WP-E32 (4 Dec full SRS review) on real Postgres: follow-ups and buyer data (§16, §22, #128, #132)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from test_approvals_db import sara_deal
from test_change_requests_db import raise_delivery
from test_flow_db import SARA, approve_and_send, outbox

from kx.core import events as ev
from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deals import lost_proposals
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.retention import service as retention

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM


def test_follow_ups_go_on_the_buyers_channel_telegram_first() -> None:
    """§16 (1 Dec) "the buyer's channel (WhatsApp, email or Telegram)", chosen like the quote's (#127): before,
    only WhatsApp or email, so a Telegram buyer got no follow-up."""
    telegram_buyer = m.Contact(telegram_chat_id="tg:987654321", phone_e164="+971501234567")
    assert deals.followup_channel(telegram_buyer) == "telegram"
    assert deals.followup_channel(m.Contact(phone_e164="+971501234567")) == "whatsapp"
    assert deals.followup_channel(m.Contact(email="a@b.example")) == "email"
    prefers_email = m.Contact(telegram_chat_id="tg:1", email="a@b.example", preferred_channel="email")
    assert deals.followup_channel(prefers_email) == "email"


async def test_no_ai_follow_up_after_the_final_quote(databases: Databases, deps: CrmDeps) -> None:
    """§16: READY_TO_CLOSE stops follow-ups for good; the AI's tool used to go through whatever the stage."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    await approve_and_send(databases, deps, deal_id, SARA)
    before = len(await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id))
    await gw.schedule_follow_up(deal_id, datetime.now(UTC) + timedelta(days=3), "buyer asked")
    assert len(await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id)) == before


async def test_a_reply_in_the_website_chat_restarts_the_follow_ups(
    databases: Databases, deps: CrmDeps
) -> None:
    """§16 "the buyer replies -> the pending follow-ups are cancelled" (D63): the website chat and calls too."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.record_message(
        deal_id, "in", "web_chat", "Thanks, I am checking with my boss", AiRole.COMMUNICATION
    )
    async with databases.transaction(CRM) as s:
        assert (await deals.get_deal(s, deal_id)).followup_fresh_at is not None


async def test_a_dismissed_lost_proposal_does_not_come_back(databases: Databases, deps: CrmDeps) -> None:
    """§16: the salesperson dismissed it ("the deal stays open"); before, it was proposed again every morning."""
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    later = replace(deps, clock=lambda: datetime.now(UTC) + timedelta(days=39))
    async with databases.transaction(CRM) as s:
        await lost_proposals.propose_lost(s, later)
        (task,) = (
            await s.execute(select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == "lost_proposal"))
        ).scalars()
        task.status, task.done_at = "done", datetime.now(UTC)
    the_day_after = replace(deps, clock=lambda: datetime.now(UTC) + timedelta(days=40))
    async with databases.transaction(CRM) as s:
        await lost_proposals.propose_lost(s, the_day_after)
        rows = (
            await s.execute(select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == "lost_proposal"))
        ).scalars()
        assert len(list(rows)) == 1


async def test_deleting_the_buyers_data_removes_their_words_everywhere(
    databases: Databases, deps: CrmDeps
) -> None:
    """#132: "deals, quotes and orders keep only their numbers and amounts, with no personal data". Before,
    the change request's exact words, task payloads, other timeline lines and the LOST note stayed."""
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    cr = await raise_delivery(databases, deps, deal_id)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        s.add(m.Task(deal_id=deal_id, kind="optout_review", payload={"buyer_text": "Ahmed here, stop pls"}))
        s.add(
            m.TimelineEvent(
                deal_id=deal_id,
                contact_id=deal.primary_contact_id,
                kind="note",
                summary="Website enquiry from Ahmed, +971 50 123 4567",
                actor_type="buyer",
            )
        )
        deal.lost_note = "Ahmed went with a cousin's company"
        contact = await s.get(m.Contact, deal.primary_contact_id)
        assert contact is not None
        await retention.anonymise_contact(s, contact, "buyer_request", datetime.now(UTC))
    async with databases.transaction(CRM) as s:
        card = await s.get(m.ChangeRequest, cr.id)
        assert card is not None and card.buyer_text == retention.REMOVED and card.buyer_text_en is None
        tasks = (await s.execute(select(m.Task).where(m.Task.deal_id == deal_id))).scalars()
        assert all("buyer_text" not in (t.payload or {}) for t in tasks)
        notes = (
            await s.execute(
                select(m.TimelineEvent.summary).where(
                    m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind.in_(("note", "change_request"))
                )
            )
        ).scalars()
        assert all("Ahmed" not in n for n in notes)
        assert (await deals.get_deal(s, deal_id)).lost_note is None
