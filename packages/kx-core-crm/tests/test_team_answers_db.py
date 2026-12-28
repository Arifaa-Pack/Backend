"""26 Dec (Hamthan's picks) on real Postgres: what the AI promises has a task behind it.

#376 a question the AI could not answer is one card per deal, the salesperson answers it and the AI passes the
answer on; #378 a reminder the buyer asked for is a task for the salesperson, a message that goes out by itself
within a month, and an alert to the salesperson and the manager beyond it.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import LIST_SKU, MGR_ID, SALES_ID, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox
from test_not_delivered_db import email_of, report, stop, unreached

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import (
    AiRole,
    ChangeField,
    ContactPatch,
    DealStage,
    RequirementPatch,
    TeamQuestion,
)
from kx.core.db import Databases
from kx.core.errors import Conflict, RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.change_requests import service as change_requests
from kx.crm.contacts import consent
from kx.crm.deals import followups, reminders, takeover
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.LEAD_QUALIFICATION
SARA_ACTOR = Actor.user(SARA)
CAPACITY = "What is your monthly capacity?"
ANSWER = "We make about two million pieces a month."


async def _ask(gw: CrmGatewayImpl, deal_id: uuid.UUID, words: str) -> uuid.UUID:
    field = ChangeField(field="question", requested=words)
    return await gw.raise_change_request(deal_id, "question", words, (field,), AI)


async def _tasks(databases: Databases, deal_id: uuid.UUID) -> list[m.Task]:
    async with databases.transaction(CRM) as s:
        rows = await s.execute(
            select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == reminders.TASK_KIND)
        )
        return list(rows.scalars())


async def _due_alerts(databases: Databases, deal_id: uuid.UUID, now: datetime) -> int:
    """The alerts one sweep sends for this deal (the other tests' reminders are in the same database)."""
    before = len(await outbox(databases, ev.STAFF_NOTICE, deal_id))
    async with databases.transaction(CRM) as s:
        await reminders.announce_due(s, now)
    return len(await outbox(databases, ev.STAFF_NOTICE, deal_id)) - before


# ---------------------------------------------------------------- #376 questions
async def test_a_question_is_one_card_and_never_holds_the_price_talk(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    first = await _ask(gw, deal_id, CAPACITY)
    second = await _ask(gw, deal_id, "Do you have BRC?")
    third = await _ask(gw, deal_id, CAPACITY)  # asked again: nothing new on the card
    assert first == second == third
    async with databases.transaction(CRM) as s:
        card = await s.get(m.ChangeRequest, first)
        assert card is not None and card.assigned_to == SALES_ID
        assert [f["requested"] for f in card.fields] == [CAPACITY, "Do you have BRC?"]
        assert await takeover.open_request(s, await deals.get_deal(s, deal_id)) is None
    assert len(await outbox(databases, ev.CHANGE_REQUESTED, deal_id)) == 1
    new, again = await outbox(databases, ev.STAFF_NOTICE, deal_id)
    assert "the buyer asks too: Do you have BRC?" in new["text"]  # 28 Dec: at once, to both
    assert {n["user_ref"] for n in new["notify"]} == {str(SALES_ID), str(MGR_ID)}
    assert "asked again" in again["text"] and again["key"].startswith("again:")  # at most once an hour
    waiting = (await gw.deal_context(deal_id)).team_questions
    assert waiting == (TeamQuestion(asked=f"{CAPACITY}; Do you have BRC?"),)


async def test_a_new_quotation_never_closes_a_question(databases: Databases, deps: CrmDeps) -> None:
    """27 Dec (review): "Revise" on the deal page took the open question as the card it answers; approving the
    revision closed it, and the buyer never got the answer the AI had promised."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id)
    ref = await _ask(gw, deal_id, CAPACITY)
    async with databases.transaction(CRM) as s:
        edits = quotes.QuoteEdits(delivery_place="Dubai")
        revised = await quotes.revise_quote(s, deps, deal_id, edits, SARA_ACTOR)
        for close in (change_requests.link_revision, change_requests.resolve):
            with pytest.raises(RuleViolation) as refused:
                await close(s, deps, ref, revised.id, SARA)
            assert refused.value.extra["reason"] == "question_needs_answer"
    await approve_and_send(databases, deps, deal_id)
    async with databases.transaction(CRM) as s:
        card = await s.get(m.ChangeRequest, ref)
        assert card is not None and card.status == "open"
        answered = await change_requests.answer(s, deps, ref, ANSWER, SARA)
        assert answered.status == "resolved"


async def test_the_salespersons_answer_reaches_the_buyer_and_stays_a_fact(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    ref = await _ask(gw, deal_id, CAPACITY)
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as price:
            await change_requests.answer(s, deps, ref, "Two million, at AED 0.20 each.", SARA)
    assert price.value.extra["reason"] == "price_in_answer"
    async with databases.transaction(CRM) as s:
        done = await change_requests.answer(s, deps, ref, f" {ANSWER} ", SARA)
        assert (done.status, done.answer, done.resolved_version_id) == ("resolved", ANSWER, None)
    closed = (await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id))[-1]
    assert (closed["status"], closed["question"], closed["answer"]) == ("resolved", CAPACITY, ANSWER)
    assert (await gw.deal_context(deal_id)).team_questions == (TeamQuestion(asked=CAPACITY, answer=ANSWER),)
    async with databases.transaction(CRM) as s:
        with pytest.raises(Conflict):
            await change_requests.answer(s, deps, ref, "again", SARA)
    later = replace(deps, clock=lambda: datetime.now(UTC) + timedelta(days=31))
    assert (await CrmGatewayImpl(databases, later).deal_context(deal_id)).team_questions == ()


async def test_a_price_or_quantity_request_ends_with_a_quotation_or_a_no(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: "Answer" closed the buyer's request for 544 units, and nobody made the quotation."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    for kind, field in (("quantity", "quantity"), ("other", "price")):
        asked = (ChangeField(field=field, requested="544 units for 40,000"),)
        ref = await gw.raise_change_request(deal_id, kind, "544 units for 40,000", asked, AI)  # type: ignore[arg-type]
        async with databases.transaction(CRM) as s:
            with pytest.raises(RuleViolation) as refused:
                await change_requests.answer(s, deps, ref, "Yes, we can do that.", SARA)
        assert refused.value.extra["reason"] == "needs_revision" and "Revise quote" in refused.value.detail
        async with databases.transaction(CRM) as s:
            assert (await change_requests.decline(s, deps, ref, "Too low for us", SARA)).status == "declined"


async def test_an_answer_never_names_an_item_we_do_not_sell(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    ref = await _ask(gw, deal_id, "Do you have a wider foil?")
    async with databases.transaction(CRM) as s:
        part = "30CMINNER-01-ALFAS-PIECES"
        category = await s.scalar(select(m.Product.category_code).limit(1))
        s.add(m.Product(sku=part, name="Inner box", category_code=category, sellable=False, is_active=False))
        await s.flush()
        for text in (f"Yes, take {part}.", "Yes, the 99821 container fits."):
            with pytest.raises(RuleViolation) as refused:
                await change_requests.answer(s, deps, ref, text, SARA)
            assert refused.value.extra["reason"] == "not_in_catalogue"
        told = await change_requests.answer(s, deps, ref, f"Yes, the {LIST_SKU}, 10,000 in 5 days.", SARA)
        assert told.status == "resolved"
        await s.rollback()


# ---------------------------------------------------------------- 27 Dec: the salesperson first
async def test_the_salesperson_can_ask_the_manager_for_help_on_a_request(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """The manager hears of a question at once (28 Dec, decision 6), and again when the salesperson asks."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    ref = await _ask(gw, deal_id, CAPACITY)
    raised = (await outbox(databases, ev.CHANGE_REQUESTED, deal_id))[-1]
    assert raised["assigned_to"]["user_ref"] == str(SALES_ID)
    assert [n["user_ref"] for n in raised["notify"]] == [str(MGR_ID)]
    assert raised["escalate_to"]["user_ref"] == str(MGR_ID)  # after 2 working hours without an answer
    assert await outbox(databases, ev.STAFF_NOTICE, deal_id) == []
    auth.as_(Role.SALES, SALES_ID)
    asked = await client.post(f"/v1/change-requests/{ref}/ask-manager", json={"note": "Is it a secret?"})
    assert asked.status_code == 200 and asked.json()["status"] == "open" and asked.json()["escalated_at"]
    (notice,) = await outbox(databases, ev.STAFF_NOTICE, deal_id)
    assert [n["user_ref"] for n in notice["notify"]] == [str(MGR_ID)]
    assert CAPACITY in notice["text"] and "Is it a secret?" in notice["text"] and "Sara" in notice["text"]
    again = await client.post(f"/v1/change-requests/{ref}/ask-manager", json={})
    assert (again.status_code, again.json()["reason"]) == (409, "already_escalated")
    auth.as_(Role.MANAGER, MGR_ID)
    done = await client.post(f"/v1/change-requests/{ref}/answer", json={"answer": ANSWER})
    assert done.status_code == 200 and done.json()["status"] == "resolved"


async def test_the_manager_is_told_at_once_only_about_a_price_or_quantity_out_of_range(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await gw.pause_ai(deal_id, "human_requested", AI)
    review = (await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id))[-1]
    assert [a["user_ref"] for a in review["alert"]] == [str(SALES_ID)] and review["notify"] == []
    assert review["escalate_to"]["user_ref"] == str(MGR_ID) and len(review["remind_at"]) == 1
    printing = (ChangeField(field="printing", requested="our logo"),)
    await gw.raise_change_request(deal_id, "printing", "with our logo", printing, AI)
    assert (await outbox(databases, ev.CHANGE_REQUESTED, deal_id))[-1]["notify"] == []
    other_deal = await sara_deal(databases, deps)
    too_many = (ChangeField(field="quantity", requested="9,000,000 pcs"),)
    await gw.raise_change_request(other_deal, "quantity", "9 million pieces", too_many, AI)
    (raised,) = await outbox(databases, ev.CHANGE_REQUESTED, other_deal)
    assert [n["user_ref"] for n in raised["notify"]] == [str(MGR_ID)] and "9,000,000 pcs" in raised["detail"]


async def test_an_answer_the_salesperson_gave_already_is_not_sent_again(
    databases: Databases, deps: CrmDeps, api: tuple[httpx.AsyncClient, Auth]
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    ref = await _ask(gw, deal_id, CAPACITY)
    client, who = api
    who.as_(Role.SALES, SALES_ID)
    body = {"answer": ANSWER, "tell_buyer": False}
    done = await client.post(f"/v1/change-requests/{ref}/answer", json=body)
    assert done.status_code == 200 and done.json()["answer"] == ANSWER
    closed = (await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id))[-1]
    assert closed["answer"] is None
    assert (await gw.deal_context(deal_id)).team_questions[0].answer == ANSWER  # the AI knows it all the same


# ---------------------------------------------------------------- #378 reminders
async def test_a_reminder_within_a_month_is_a_message_and_a_task(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    for days in (7, 9):  # the buyer names another day: the reminder moves, no second one
        due = datetime.now(UTC) + timedelta(days=days)
        assert await gw.schedule_follow_up(deal_id, due, "wants to decide") == "scheduled"
    (task,) = await _tasks(databases, deal_id)
    assert (task.assigned_user_id, task.due_at, task.status) == (SALES_ID, due, "open")
    event = (await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id))[-1]
    assert event["reason"] == "custom" and event["address"]  # may be our first message on that channel
    assert await _due_alerts(databases, deal_id, due + timedelta(minutes=5)) == 0  # it goes out by itself


async def test_a_call_and_a_far_reminder_are_told_to_people(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    messages = len(await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id))
    soon = datetime.now(UTC) + timedelta(days=2)
    assert await gw.schedule_follow_up(deal_id, soon, "discuss lids", call=True) == "team_told"
    notice = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert "asked for a call on" in notice["text"] and [n["user_ref"] for n in notice["notify"]] == [
        str(SALES_ID)
    ]
    far = datetime.now(UTC) + timedelta(days=90)
    assert await gw.schedule_follow_up(deal_id, far, "new branch opens") == "team_told"
    notice = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert "more than a month ahead" in notice["text"]
    assert {n["user_ref"] for n in notice["notify"]} == {str(SALES_ID), str(MGR_ID)}
    assert len(await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id)) == messages  # nothing by itself
    assert await _due_alerts(databases, deal_id, far - timedelta(minutes=1)) == 0
    assert await _due_alerts(databases, deal_id, far + timedelta(minutes=1)) == 1  # the day has come
    assert await _due_alerts(databases, deal_id, far + timedelta(minutes=6)) == 0  # once


async def test_a_reminder_moved_to_a_call_cancels_the_message_of_the_old_day(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: "write to me on Tuesday", then "no, call me instead": the message still went out on Tuesday."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    now = datetime.now(UTC)
    assert await gw.schedule_follow_up(deal_id, now + timedelta(days=5), "decide") == "scheduled"
    assert await outbox(databases, ev.DEAL_FOLLOWUPS_STOPPED, deal_id) == []
    assert await gw.schedule_follow_up(deal_id, now + timedelta(days=3), "decide", call=True) == "team_told"
    (stopped,) = await outbox(databases, ev.DEAL_FOLLOWUPS_STOPPED, deal_id)
    assert (stopped["reminder_only"], stopped["reason"]) == (True, "reminder_moved")  # our own days stay
    assert await gw.schedule_follow_up(deal_id, now + timedelta(days=4), "decide", call=True) == "team_told"
    assert len(await outbox(databases, ev.DEAL_FOLLOWUPS_STOPPED, deal_id)) == 1  # no message left to cancel


async def test_the_salesperson_hears_every_new_day_of_the_same_reminder(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: the call on Monday was not answered and moved to Thursday. Thursday's alert had Monday's key,
    so it was dropped as a repeat."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    monday, thursday = (datetime.now(UTC) + timedelta(days=d) for d in (2, 5))
    keys = []
    for due in (monday, thursday):
        await gw.schedule_follow_up(deal_id, due, "discuss lids", call=True)
        assert await _due_alerts(databases, deal_id, due + timedelta(minutes=1)) == 1
        keys.append((await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]["key"])
    assert len(set(keys)) == 2


async def test_nobody_is_asked_to_call_about_a_deleted_or_stopped_deal(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    due = datetime.now(UTC) + timedelta(days=2)
    for gone in ("deleted_at", "opted_out_at"):
        deal_id = await sara_deal(databases, deps)
        await gw.schedule_follow_up(deal_id, due, "discuss lids", call=True)
        async with databases.transaction(CRM) as s:
            await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values({gone: datetime.now(UTC)}))
        assert await _due_alerts(databases, deal_id, due + timedelta(minutes=1)) == 0


async def test_a_reminder_goes_on_a_channel_the_buyer_did_not_stop(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: the AI promised a message on WhatsApp, which the buyer had stopped; on the day it was refused
    and nobody knew (#147: a stop counts only on the channel it was said on)."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await stop(databases, deal_id, "whatsapp")
    due = datetime.now(UTC) + timedelta(days=3)
    assert await gw.schedule_follow_up(deal_id, due, "check with the boss") == "team_told"
    notice = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert "stopped our messages on every channel" in notice["text"]
    email = await email_of(databases, deps, deal_id)
    assert await gw.schedule_follow_up(deal_id, due, "check with the boss") == "scheduled"
    event = (await outbox(databases, ev.DEAL_NEXT_ACTION_SET, deal_id))[-1]
    assert (event["preferred_channel"], event["address"]) == ("email", email)


async def test_a_reminder_that_did_not_arrive_becomes_the_salespersons(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: the buyer was promised a message; when it is refused the salesperson hears it, once."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    due = datetime.now(UTC) + timedelta(days=3)
    assert await gw.schedule_follow_up(deal_id, due, "check with the boss") == "scheduled"
    await report(databases, deps, deal_id, "whatsapp", "followup", "blocked:template")  # our own: no alert
    assert await unreached(databases, deal_id) == []
    await report(databases, deps, deal_id, "whatsapp", "buyer_reminder", "blocked:opt_out")
    (task,) = await unreached(databases, deal_id)
    assert "the reminder the buyer asked for on WhatsApp did not arrive" in task.payload["why"]
    (asked,) = await _tasks(databases, deal_id)
    assert (asked.status, asked.payload["by_itself"]) == ("open", False)
    assert await _due_alerts(databases, deal_id, due + timedelta(minutes=5)) == 0  # told already


@pytest.mark.parametrize("how", ["paused", "unclear_stop", "closed"])
async def test_a_reminder_whose_message_was_cancelled_is_told_when_it_is_due(
    databases: Databases, deps: CrmDeps, how: str
) -> None:
    """27 Dec: a pause, an unclear stop or a closed deal cancels every queued message, the buyer's own too.
    The day the buyer named then passed in silence."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    due = datetime.now(UTC) + timedelta(days=3)
    assert await gw.schedule_follow_up(deal_id, due, "check with the boss") == "scheduled"
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        if how == "paused":
            await followups.pause(s, deal, SARA_ACTOR, deps.now())
        elif how == "unclear_stop":
            await consent.flag_unclear_stop(s, deps, deal, words="not now", live=True, actor=SARA_ACTOR)
        else:
            await deals.move_stage(
                s, deal, DealStage.LOST, SARA_ACTOR, now=deps.now(), lost_reason="price_too_high"
            )
    assert await _due_alerts(databases, deal_id, due + timedelta(minutes=5)) == 1


async def test_when_follow_ups_are_off_the_salesperson_is_told_instead(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Deal).where(m.Deal.id == deal_id).values(followups_paused_at=datetime.now(UTC))
        )
    due = datetime.now(UTC) + timedelta(days=3)
    assert await gw.schedule_follow_up(deal_id, due, "check with the boss") == "team_told"
    notice = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert "Automatic follow-ups are off" in notice["text"]


async def test_nothing_is_set_without_an_address_or_for_a_time_that_has_passed(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    visitor = uuid.uuid4()
    deal_id = await gw.resolve_deal("web_chat", None, visitor)
    await gw.update_requirement(deal_id, RequirementPatch(product_text="8325 container"), AI)
    due = datetime.now(UTC) + timedelta(days=3)
    assert await gw.schedule_follow_up(deal_id, due, "next week") == "no_address"
    assert await _tasks(databases, deal_id) == []
    with pytest.raises(RuleViolation) as past:
        await gw.schedule_follow_up(deal_id, datetime.now(UTC) - timedelta(hours=1), "x")
    assert past.value.extra["reason"] == "past_time"
    await gw.set_contact(deal_id, ContactPatch(phone=new_phone()), AI)
    assert await gw.schedule_follow_up(deal_id, due, "next week") == "scheduled"


async def test_the_inbox_shows_questions_and_reminders_and_a_reminder_is_done_by_hand(
    databases: Databases, deps: CrmDeps, api: tuple[httpx.AsyncClient, Auth]
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await _ask(gw, deal_id, CAPACITY)
    await gw.schedule_follow_up(deal_id, datetime.now(UTC) + timedelta(days=2), "discuss lids", call=True)
    client, who = api
    who.as_(Role.SALES, SALES_ID)
    items = [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]
    titles = {i["kind"]: i for i in items}
    assert titles["change_request"]["title"].startswith(f"Question: {CAPACITY}")
    assert titles["callback"]["title"].startswith("The buyer asked for a call, ")
    done = await client.post(f"/v1/tasks/{titles['callback']['ref_id']}/done")
    assert done.status_code == 200
    (task,) = await _tasks(databases, deal_id)
    assert task.status == "done"
