"""28 Dec (Hamthan's live test, fix.md 4-8, 12, 32, 34) on real Postgres: everything the buyer asks that a
person answers is one request with one name, on the Requests page, in the Inbox and in the alerts.

* A price below the minimum: only the manager or the MD answers it, and the AI tells the buyer at once.
* A question: the AI answers at once from the product details; the salesperson and the manager both see the
  chat before it and the AI's answer, and confirm or correct it.
* "Any update?" counts on the request, with the buyer's words, and reaches the people who answer it.

The §23 product of `test_price_list_db` (units of 500 pcs; 100 units and more AED 125.00, minimum 115.00).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import MGR_ID, SALES_ID
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_buyer_changes_db import CLOSER, _agree, _cards, _ordered, _quoted
from test_flow_db import approve_and_send, outbox
from test_price_list_db import CRM, K, units_of_500  # noqa: F401 - the units fixture

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import ChangeField, OrderChange, TeamQuestion
from kx.core.db import Databases
from kx.core.events import Event
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.notifications.alerts import on_staff_alert

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
Api = tuple[httpx.AsyncClient, Auth]
QUESTION = "Is the foil food safe?"
AI_SAID = "Yes, it is made for food packaging."


async def _sent(dbs: Databases, deps: CrmDeps) -> uuid.UUID:
    """Sara's deal: 100 units at AED 125.00, sent."""
    deal_id = await sara_deal(dbs, deps)
    await approve_and_send(dbs, deps, deal_id)
    return deal_id


async def _asked_too_low(dbs: Databases, deps: CrmDeps) -> tuple[uuid.UUID, m.ChangeRequest]:
    """The buyer insists on AED 100.00: a price request."""
    gw = CrmGatewayImpl(dbs, deps)
    deal_id = await _sent(dbs, deps)
    for words in ("AED 100 per unit", "100, that is my final offer"):
        verdict = await gw.evaluate_counter(deal_id, D("100.00"), None, "telegram", words=words)
    assert verdict.kind is K.NEEDS_MANAGER
    (card,) = await _cards(dbs, deal_id)
    return deal_id, card


async def _question(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID, ai_answer: str | None) -> uuid.UUID:
    return await CrmGatewayImpl(dbs, deps).raise_change_request(
        deal_id,
        "question",
        QUESTION,
        (ChangeField(field="question", requested=QUESTION),),
        CLOSER,
        ai_answer=ai_answer,
        chat_before="Your quotation is on its way. Is there anything else you want to know?",
    )


async def _bell(dbs: Databases, deps: CrmDeps, event_type: str, payload: dict[str, Any]) -> None:
    async with dbs.transaction(CRM) as s:
        await on_staff_alert(
            s,
            deps,
            Event(event_type=event_type, aggregate_type="deal", aggregate_id="x", payload=payload),
        )


# ---------------------------------------------------------------- a price below the minimum (4, 5, 6)
async def test_only_the_manager_or_the_md_answers_a_price(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    url = f"/v1/change-requests/{card.id}"
    auth.as_(Role.SALES, SALES_ID)
    listed = (await client.get("/v1/change-requests", params={"deal_id": str(deal_id)})).json()
    (seen,) = listed
    title = "Price request: AED 100.00 per unit for 100 units (50,000 pcs)"
    assert (seen["title"], seen["type"], seen["waits_for"], seen["actions"]) == (title, "price", "team", [])
    assert seen["assigned_to_name"] == "The Manager"  # who has it: a salesperson can't list the staff
    assert seen["buyer_text"] == "100, that is my final offer"  # the first ask got our counter-offer
    ask = {k: seen["ask"][k] for k in ("unit_price", "quantity", "quoted_price", "offer_price")}
    assert ask == {"unit_price": "100", "quantity": "100", "quoted_price": "125", "offer_price": "121.67"}
    accept = {"unit_price": "100", "quantity": "100", "accept": True}
    assert (await client.post(f"{url}/price", json=accept)).status_code == 403
    assert (await client.post(f"{url}/price/decline", json={"reason": "no"})).status_code == 403
    for other in ("start", "decline"):  # the salesperson's own buttons do not answer a price either
        refused = await client.post(f"{url}/{other}", json={"reason": "no"})
        assert (refused.status_code, refused.json()["reason"]) == (422, "price_request")

    auth.as_(Role.MANAGER, MGR_ID)
    seen = (await client.get(url)).json()
    assert seen["actions"] == ["accept_price", "offer_price", "decline_price"]
    # the buyer asks something else while the manager reads: an old figure is not accepted
    await gw.evaluate_counter(deal_id, D("98.00"), None, "telegram", words="or 98 each")
    late = await client.post(f"{url}/price", json=accept)
    assert (late.status_code, late.json()["reason"]) == (409, "ask_changed")
    done = await client.post(f"{url}/price", json={**accept, "unit_price": "98"})
    assert done.status_code == 200, done.text
    assert (done.json()["status"], done.json()["answer"], done.json()["actions"]) == (
        "resolved",
        "AED 98.00 per unit for 100 units (50,000 pcs)",
        [],
    )
    (told,) = await outbox(databases, ev.SPECIAL_PRICE_SET, deal_id)  # the AI tells the buyer
    assert (D(told["unit_price"]), D(told["quantity"])) == (D("98.00"), D(100))
    ctx = await gw.deal_context(deal_id)
    assert ctx.open_request is None and ctx.latest_offer == D("98.00")
    again = await client.post(f"{url}/price", json={"unit_price": "97"})
    assert (again.status_code, again.json()["reason"]) == (409, "already_closed")
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(100), D("98.00"))]


async def test_the_ai_tells_the_buyer_a_declined_price_at_once(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    url = f"/v1/change-requests/{card.id}/price/decline"
    named = await client.post(url, json={"reason": "AED 118 is the lowest"})
    assert (named.status_code, named.json()["reason"]) == (422, "price_in_reason")
    done = await client.post(url, json={"reason": "The material got more expensive"})
    assert (done.status_code, done.json()["status"]) == (200, "declined")
    (told,) = await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id)
    assert (told["type"], told["status"], told["decline_reason"]) == (
        "price",
        "declined",
        "The material got more expensive",
    )
    assert told["what"] == "AED 100.00 per unit for 100 units (50,000 pcs)"
    ctx = await gw.deal_context(deal_id)  # nobody holds the buyer any more, and our last offer stands
    assert ctx.open_request is None and ctx.latest_offer == D("121.67")
    async with databases.transaction(CRM) as s:
        assert (
            "tell_buyer_decline"
            not in (await s.execute(select(m.Task.kind).where(m.Task.deal_id == deal_id))).scalars().all()
        )


async def test_a_price_with_a_quantity_is_one_request_and_one_answer(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    for words in ("100 each if I take 140", "100 and 140 units, final"):
        await gw.evaluate_counter(deal_id, D("100.00"), D(140), "telegram", words=words)
    price = next(c for c in await _cards(databases, deal_id) if c.type == "price")
    auth.as_(Role.MANAGER, MGR_ID)
    listed = (await client.get("/v1/change-requests", params={"deal_id": str(deal_id)})).json()
    assert [c["id"] for c in listed] == [str(price.id)]
    assert listed[0]["title"] == "Price request: AED 100.00 per unit for 140 units (70,000 pcs)"
    counted = await client.get("/v1/change-requests/counts", params={"deal_id": str(deal_id)})
    assert counted.json()["open"] == 1
    body = {"unit_price": "100", "quantity": "140", "accept": True}
    assert (await client.post(f"/v1/change-requests/{price.id}/price", json=body)).status_code == 200
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and ctx.order.complete
    assert [(ln.quantity, ln.unit_price) for ln in ctx.order.lines] == [(D(140), D("100.00"))]
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(140), D("100.00"))]


async def test_another_price_for_another_quantity_moves_the_order_to_it(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The manager may say "110, but for 200 units": the summary shows both before any yes."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    too_high = await client.post(f"/v1/change-requests/{card.id}/price", json={"unit_price": "122"})
    assert (too_high.status_code, too_high.json()["reason"]) == (422, "above_offer")
    body = {"unit_price": "110", "quantity": "200"}
    assert (await client.post(f"/v1/change-requests/{card.id}/price", json=body)).status_code == 200
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None
    assert [(ln.quantity, ln.unit_price) for ln in ctx.order.lines] == [(D(200), D("110.00"))]


async def test_a_refused_price_leaves_the_quantity_to_the_salesperson(
    databases: Databases, deps: CrmDeps, api: Api
) -> None:
    """5 units are below the minimum order. While the manager decides the price they are in that request; once
    it is refused somebody still has to answer the quantity."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    more = await gw.change_order(deal_id, OrderChange(quantity=D(5)), "and only 5 units", CLOSER)
    assert more.kind == "noted" and await outbox(databases, ev.CHANGE_REQUESTED, deal_id) == []
    auth.as_(Role.MANAGER, MGR_ID)
    done = await client.post(f"/v1/change-requests/{card.id}/price/decline", json={"reason": "Too few"})
    assert done.status_code == 200, done.text
    (asked,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)
    assert asked["assigned_to"]["user_ref"] == str(SALES_ID) and asked["type"] == "quantity"
    assert "5 units (2,500 pcs)" in asked["detail"]


async def test_the_buyers_own_better_price_closes_the_request(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    back = await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram", words="ok, 118 then")
    assert back.kind is not K.NEEDS_MANAGER
    async with databases.transaction(CRM) as s:
        held = await s.get(m.ChangeRequest, card.id)
        assert held is not None and held.status == "withdrawn"
    assert await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id) == []  # nothing to tell the buyer


# ---------------------------------------------------------------- a question (decision 6)
async def test_a_question_reaches_both_with_the_chat_and_the_ais_answer(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    ref = await _question(databases, deps, deal_id, AI_SAID)
    (raised,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)
    assert raised["assigned_to"]["user_ref"] == str(SALES_ID)
    assert [n["user_ref"] for n in raised["notify"]] == [str(MGR_ID)]
    for said in (
        "Buyer: ",
        'We wrote before: "Your quotation is on its way.',
        f'The buyer wrote: "{QUESTION}"',
        f'The AI answered: "{AI_SAID}"',
        "confirm it, or give the right one",
    ):
        assert said in raised["detail"]
    auth.as_(Role.SALES, SALES_ID)
    card = (await client.get(f"/v1/change-requests/{ref}")).json()
    assert (card["title"], card["ai_answer"]) == (f"Question: {QUESTION}", AI_SAID)
    assert card["chat_before"].startswith("Your quotation is on its way.")
    assert card["actions"] == ["confirm_answer", "answer", "decline", "ask_manager"]
    assert (await gw.deal_context(deal_id)).open_request is None  # a question never holds the price talk

    done = await client.post(f"/v1/change-requests/{ref}/confirm", json={})
    assert (done.status_code, done.json()["status"], done.json()["answer"]) == (200, "resolved", AI_SAID)
    (told,) = await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id)
    assert (told["type"], told["question"], told["answer"], told["confirmed"]) == (
        "question",
        QUESTION,
        AI_SAID,
        True,
    )
    known = (await gw.deal_context(deal_id)).team_questions
    assert known == (TeamQuestion(asked=QUESTION, answer=AI_SAID),)  # a fact from now on


async def test_the_ais_answer_is_corrected_or_missing(api: Api, databases: Databases, deps: CrmDeps) -> None:
    client, auth = api
    deal_id = await _sent(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    ref = await _question(databases, deps, deal_id, AI_SAID)
    right = "Yes, and we send the food-grade certificate with the order."
    done = await client.post(f"/v1/change-requests/{ref}/answer", json={"answer": right})
    assert (done.status_code, done.json()["answer"], done.json()["ai_answer"]) == (200, right, AI_SAID)
    (told,) = await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id)
    assert (told["answer"], told["confirmed"]) == (right, False)

    ref = await _question(databases, deps, deal_id, None)  # the AI did not know
    refused = await client.post(f"/v1/change-requests/{ref}/confirm", json={})
    assert (refused.status_code, refused.json()["reason"]) == (422, "no_ai_answer")
    card = (await client.get(f"/v1/change-requests/{ref}")).json()
    assert card["actions"] == ["answer", "decline"]


async def test_what_was_declined_is_known_until_they_ask_for_it_again(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """fix.md 15: a website visitor we cannot write to hears it at their next message."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)

    async def wants(words: str) -> uuid.UUID:
        fields = (ChangeField(field="printing", requested=words),)
        return await gw.raise_change_request(deal_id, "printing", words, fields, CLOSER)

    ref = await wants("our logo on the lid")
    reason = {"reason": "We print from 50,000 pcs."}
    assert (await client.post(f"/v1/change-requests/{ref}/decline", json=reason)).status_code == 200
    (known,) = (await gw.deal_context(deal_id)).team_questions
    assert "our logo on the lid" in known.asked and known.answer == "Not possible. We print from 50,000 pcs."
    await wants("a small logo then")
    assert (await gw.deal_context(deal_id)).team_questions == ()  # our team looks at it again


# ---------------------------------------------------------------- "any update?" (8)
async def test_asking_again_counts_and_reaches_who_answers(databases: Databases, deps: CrmDeps) -> None:
    """Before, only the salesperson heard it, without the buyer's words, and nothing showed it."""
    deal_id, card = await _asked_too_low(databases, deps)
    await _question(databases, deps, deal_id, AI_SAID)
    quiet = len(await outbox(databases, ev.STAFF_NOTICE, deal_id))
    start = deps.now()
    for minutes, words in ((0, "any update?"), (5, "hello??"), (70, "still waiting")):
        later = replace(deps, clock=lambda m=minutes: start + timedelta(minutes=m))  # type: ignore[misc]
        gw = CrmGatewayImpl(databases, later)
        await gw.realert(deal_id, "open_request", "telegram", CLOSER, words=words)
    held = next(c for c in await _cards(databases, deal_id) if c.id == card.id)
    assert held.asked_again == 3 and held.asked_again_at is not None  # the price first, not the question
    assert held.buyer_text.endswith("any update?\nhello??\nstill waiting")
    told = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[quiet:]
    assert len(told) == 3 and all("the buyer asked again" in t["text"] for t in told)
    assert {n["user_ref"] for n in told[0]["notify"]} == {str(MGR_ID), str(SALES_ID)}
    assert "any update?" in told[0]["detail"]
    hours = {f"{start + timedelta(minutes=m):%Y%m%d%H}" for m in (0, 5, 70)}
    assert len({t["key"] for t in told}) == len(hours)  # each person at most once an hour


# ---------------------------------------------------------------- the bell opens the request (4)
async def test_every_notification_of_a_request_opens_it(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id, card = await _asked_too_low(databases, deps)
    ref = await _question(databases, deps, deal_id, AI_SAID)
    (paused,) = await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id)
    (raised,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)
    await _bell(databases, deps, ev.NEGOTIATION_PAUSED, paused)
    await _bell(databases, deps, ev.CHANGE_REQUESTED, raised)
    for role, person in ((Role.MANAGER, MGR_ID), (Role.SALES, SALES_ID)):
        auth.as_(role, person)
        rows = (await client.get("/v1/notifications")).json()
        items = rows["items"] if isinstance(rows, dict) else rows
        mine = {n["title"]: n["request_id"] for n in items if n["deal_id"] == str(deal_id)}
        number = paused["deal_number"]
        assert mine == {
            f"Price request: AED 100.00 per unit for 100 units (50,000 pcs) ({number})": str(card.id),
            f"Question: {QUESTION} ({number})": str(ref),
        }


# ---------------------------------------------------------------- who acts next (32)
async def test_a_change_that_waits_for_the_buyer_is_on_the_requests_page_only(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    asked = await gw.change_order(deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    assert _ordered(asked) == [(D(120), D("125.00"))]
    auth.as_(Role.SALES, SALES_ID)

    async def listed(**params: str) -> list[dict[str, Any]]:
        r = await client.get("/v1/change-requests", params={"deal_id": str(deal_id), **params})
        return list(r.json())

    (card,) = await listed(waits_for="buyer")
    assert (card["title"], card["waits_for"]) == ("Change request: quantity", "buyer")
    assert card["actions"] == ["revise", "decline"]  # nothing to ask the manager yet
    assert await listed(waits_for="team") == []
    inbox = (await client.get("/v1/inbox")).json()
    assert [i for i in inbox if i["deal_id"] == str(deal_id) and i["kind"] == "change_request"] == []
    await _agree(gw, deal_id)
    (card,) = await listed(waits_for="approval")
    assert card["actions"][0] == "approve" and card["revision"]["kind"] == "final"
    done = await client.post(
        f"/v1/approvals/{card['revision']['approval_id']}/decision", json={"decision": "approve"}
    )
    assert done.status_code == 200, done.text
    assert await listed() == [] and (await listed(status="closed"))[0]["status"] == "resolved"


async def test_the_timestamps_say_since_when_somebody_has_to_act(databases: Databases, deps: CrmDeps) -> None:
    """The two hours to the manager count from when a person had to act, not from the buyer's first change."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    (card,) = await _cards(databases, deal_id)
    later = replace(deps, clock=lambda: deps.now() + timedelta(hours=5))
    asked = await CrmGatewayImpl(databases, later).change_order(
        deal_id, OrderChange(quantity=D(5)), "no, 5 units", CLOSER
    )
    assert asked.kind == "person"
    (same,) = await _cards(databases, deal_id)
    assert same.id == card.id and same.waits_for == "team"
    assert same.waits_since - card.waits_since >= timedelta(hours=4, minutes=59)
    (raised,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)
    assert datetime.fromisoformat(raised["escalate_at"]) > same.waits_since
