"""Step 13 of the 16 Dec build plan (WP-H12d), the CRM's part: a staff member links their Telegram (#149);
the English of a message not written in English, beside the original (#323); one win-back message after
LOST, drafted by the AI and sent only when the salesperson approves it (#232)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import SALES_ID, Seed, assign, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_flow_db import _noop, outbox
from test_handover_db import SARA

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch, OutboundRequest, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.events import Event
from kx.core.settings import LogicalDb
from kx.core.signed import staff_link_token
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.deals import winback
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.inbox import service as inbox
from kx.crm.jobs import CrmRuntime, dispatch
from kx.crm.retention.service import anonymise_contact

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
SECRET = "link-secret-for-tests"
ARABIC = "نحتاج ٥٠٠٠٠ زجاجة ٥٠٠ مل، ما هو السعر؟"
ENGLISH = "We need 50,000 bottles of 500 ml; what is the price?"


def _linked(payload: str, chat: str) -> Event:
    return Event(
        event_type=ev.STAFF_TELEGRAM_LINKED,
        aggregate_type="telegram_chat",
        aggregate_id=chat,
        payload={"payload": payload, "chat_id": chat, "profile_name": "Sara"},
    )


async def test_a_staff_member_links_their_telegram_and_is_told_there(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """#149 (16 Dec): the CRM's link reaches the bot; the CRM checks it and keeps the chat as Sara's alert
    channel; the confirmation goes to that chat only (not WhatsApp or email)."""
    linked_deps = replace(deps, link_secret=SECRET, telegram_bot="ArifaPackBot")
    chat = str(uuid.uuid4().int)[:9]
    payload = staff_link_token(SECRET, SALES_ID, now=datetime.now(UTC))
    await dispatch(CrmRuntime(databases, linked_deps, publish=_noop), _linked(payload, chat))
    async with databases.transaction(CRM) as s:
        sara = await s.get(m.User, SALES_ID)
        assert sara is not None and sara.telegram_chat_id == chat
    notices = [
        n
        for n in await outbox(databases, ev.STAFF_NOTICE)
        if n["key"].startswith(f"telegram-linked:{SALES_ID}")
    ]
    ((contact,),) = [n["notify"] for n in notices]
    assert (contact["telegram"], contact["whatsapp"], contact["email_alerts"]) == (chat, None, False)
    forged = staff_link_token("another-secret", SALES_ID, now=datetime.now(UTC))
    await dispatch(CrmRuntime(databases, linked_deps, publish=_noop), _linked(forged, "999999999"))
    async with databases.transaction(CRM) as s:
        sara = await s.get(m.User, SALES_ID)
        assert sara is not None and sara.telegram_chat_id == chat  # a forged link changes nothing
        sara.telegram_chat_id = None  # leave Sara as the other tests expect her


async def _line(databases: Databases, deal_id: uuid.UUID, kind: str) -> m.TimelineEvent:
    async with databases.transaction(CRM) as s:
        stmt = select(m.TimelineEvent).where(m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == kind)
        return (await s.execute(stmt.order_by(m.TimelineEvent.id.desc()).limit(1))).scalar_one()


async def test_a_message_not_in_english_asks_for_its_english_which_is_kept_once(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """#323 (16 Dec): a line in Arabic asks the agents for its English (one event, written with the line); an
    English line asks for nothing. The English is stored once, and only beside the text it translates."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.record_message(deal_id, "in", "web_chat", ARABIC, AiRole.ORCHESTRATOR)
    await gw.record_message(deal_id, "out", "web_chat", "We have 500 ml bottles.", AiRole.PRODUCT)
    line = await _line(databases, deal_id, "message_in")
    (asked,) = await outbox(databases, ev.MESSAGE_RECORDED, deal_id)
    assert (asked["line_id"], asked["direction"], asked["text"], asked["language"]) == (
        line.id,
        "in",
        ARABIC,
        "en",
    )
    assert await gw.save_english(line.id, ARABIC, ENGLISH) is True
    assert await gw.save_english(line.id, ARABIC, "a second translation") is False  # stored once
    assert (
        await gw.save_english(line.id, "[removed under retention policy]", ENGLISH) is False
    )  # not its text
    assert (await _line(databases, deal_id, "message_in")).summary_en == ENGLISH


async def test_the_timeline_and_inbox_show_the_english_and_an_erased_buyer_loses_it(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    """#323: the salesperson reads the English next to the original on the deal timeline and in the inbox
    (a buyer message while the AI is off); erasing the buyer (retention) removes the English with the text."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Deal).where(m.Deal.id == deal_id).values(ai_enabled=False, ai_paused_at=None)
        )
    await gw.record_message(deal_id, "in", "whatsapp", ARABIC, AiRole.ORCHESTRATOR)
    line = await _line(databases, deal_id, "message_in")
    assert await gw.save_english(line.id, ARABIC, ENGLISH)
    auth.as_(Role.SALES, SALES_ID)
    shown = (await client.get(f"/v1/deals/{deal_id}/timeline")).json()["items"]
    assert [(i["summary"], i["summary_en"]) for i in shown if i["id"] == line.id] == [(ARABIC, ENGLISH)]
    inbox = [i for i in (await client.get("/v1/inbox")).json() if i["ref_id"] == str(line.id)]
    assert [(i["kind"], i["title"], i["title_en"]) for i in inbox] == [("buyer_message", ARABIC, ENGLISH)]
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        contact = await s.get(m.Contact, deal.primary_contact_id)
        assert contact is not None
        await anonymise_contact(s, contact, "test", deps.now())
    erased = await _line(databases, deal_id, "message_in")
    assert (erased.summary, erased.summary_en) == ("[removed under retention policy]", None)


@dataclass
class WindowClosed:
    """WhatsApp after 24 h of buyer silence: free text is refused, an approved template goes."""

    sent: list[OutboundRequest] = field(default_factory=list)

    async def send(self, request: OutboundRequest) -> uuid.UUID:
        if request.channel == "whatsapp" and request.template_name is None:
            raise RuleViolation("the 24-hour window is closed", reason="window_closed")
        self.sent.append(request)
        return uuid.uuid5(uuid.NAMESPACE_URL, request.idempotency_key)


async def _lost(databases: Databases, deps: CrmDeps, *, days: int, opted_out: bool = False) -> uuid.UUID:
    gw = CrmGatewayImpl(databases, deps)
    phone = new_phone()
    deal_id = await gw.resolve_deal("whatsapp", phone, None)
    await gw.set_contact(
        deal_id,
        ContactPatch(name="Omar Haddad", email=f"omar.{phone[-7:]}@buyer.example"),
        AiRole.CONTACT_CAPTURE,
    )
    await gw.update_requirement(deal_id, RequirementPatch(product_text="Honey jars"), AiRole.PRODUCT)  # #367
    await assign(databases, deal_id, SALES_ID)
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Deal)
            .where(m.Deal.id == deal_id)
            .values(
                stage="LOST",
                lost_at=deps.now() - timedelta(days=days),
                lost_reason="bought_competitor",
                lost_note="went with a local supplier",
                opted_out_at=deps.now() if opted_out else None,
            )
        )
    return deal_id


async def _task(databases: Databases, deal_id: uuid.UUID) -> m.Task | None:
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        return await winback.open_task(s, deal)


async def test_a_deal_lost_three_days_ago_gets_one_win_back_draft_the_salesperson_sends(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """#232 (16 Dec): the daily check opens one win-back task for the deal's salesperson and asks the AI for
    the draft (never twice, never after a full stop, never for a deal lost long ago); the draft alerts the
    salesperson; a price is refused; WhatsApp after 24 h of silence sends the approved win-back template."""
    sender = WindowClosed()
    wired = replace(deps, sender=sender)
    deal_id = await _lost(databases, wired, days=4)
    stopped = await _lost(databases, wired, days=4, opted_out=True)
    old = await _lost(databases, wired, days=12)
    async with databases.transaction(CRM) as s:
        assert await winback.propose(s, wired) >= 1
    async with databases.transaction(CRM) as s:
        assert await winback.propose(s, wired) == 0  # one per LOST
    assert await _task(databases, stopped) is None and await _task(databases, old) is None
    task = await _task(databases, deal_id)
    assert task is not None and winback.status_of(task) == "drafting"
    (due,) = await outbox(databases, ev.DEAL_WINBACK_DUE, deal_id)
    assert (due["task_ref"], due["channel"], due["lost_note"]) == (
        str(task.id),
        "whatsapp",
        "went with a local supplier",
    )
    gw = CrmGatewayImpl(databases, wired)
    draft = "We remember the honey jars you were looking for. If your plans change, we would be glad to help."
    assert await gw.save_winback(deal_id, task.id, draft) is True
    assert await gw.save_winback(deal_id, task.id, "a second draft") is False  # once
    notices = [
        n for n in await outbox(databases, ev.STAFF_NOTICE, deal_id) if n["key"] == f"winback:{task.id}"
    ]
    assert len(notices) == 1 and notices[0]["notify"][0]["user_ref"] == str(SALES_ID)
    async with databases.transaction(CRM) as s:
        items = [i for i in await inbox.inbox_for(s, SARA, wired.now()) if i.deal_id == deal_id]
    assert [(i.kind, i.ref_id) for i in items] == [("winback", str(task.id))]
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        with pytest.raises(RuleViolation) as priced:
            await winback.send(s, wired, deal, SARA, text="Come back: AED 0.20 a piece!")
    assert priced.value.extra["reason"] == "unapproved_price" and sender.sent == []
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        done = await winback.send(s, wired, deal, SARA, text=None)
        assert winback.status_of(done) == "sent"
    (request,) = sender.sent
    assert (request.template_name, request.template_params) == ("winback", ("Omar Haddad", draft))
    assert request.kind.value == "followup" and request.requested_by == f"user:{SALES_ID}"
    assert (await _line(databases, deal_id, "message_out")).summary == draft


async def test_the_salesperson_may_skip_the_win_back_or_write_it_while_the_ai_is_still_drafting(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """#232: nothing goes to the buyer without the salesperson: skipping closes the task; their own text may
    go before the AI's draft arrives (which then changes nothing); a deal reopened meanwhile drops it."""
    sender = WindowClosed()
    wired = replace(deps, sender=sender)
    skipped, own = await _lost(databases, wired, days=3), await _lost(databases, wired, days=5)
    reopened = await _lost(databases, wired, days=4)
    async with databases.transaction(CRM) as s:
        await winback.propose(s, wired)
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, own, lock=True)
        with pytest.raises(RuleViolation) as drafting:
            await winback.send(s, wired, deal, SARA, text=None)
    assert drafting.value.extra["reason"] == "drafting"
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, own, lock=True)
        await winback.send(s, wired, deal, SARA, text="Omar, if you need jars again, we are here to help.")
    task = await _task(databases, own)
    assert task is not None
    assert await CrmGatewayImpl(databases, wired).save_winback(own, task.id, "late draft") is False
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, skipped, lock=True)
        assert winback.status_of(await winback.skip(s, wired, deal, SARA)) == "skipped"
    assert [r.template_params[1] for r in sender.sent] == [
        "Omar, if you need jars again, we are here to help."
    ]
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, reopened, lock=True)
        await deal_svc.reopen(s, deal, Actor.user(SARA), now=wired.now(), reason="the buyer wrote again")
    dropped = await _task(databases, reopened)
    assert dropped is not None and winback.status_of(dropped) == "skipped"
