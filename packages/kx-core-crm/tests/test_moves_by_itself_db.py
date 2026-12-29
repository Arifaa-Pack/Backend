"""28 Dec (Hamthan, fix.md 45 and 46) on real Postgres.

45: "the system moves the deal, not the AI". Everything deal 097 needed was saved at 18:46 and it stayed in New,
because only the AI could move it. Now every save looks at the whole list, whoever made it, and the last detail
moves the deal and prepares its quotation; what cannot be completed is reported to the salesperson.

46: one channel per buyer. "no no contact me email" reaches all their deals, the follow-ups planned before it
and the Requirement Summary, and each deal's history says so in the buyer's own words.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import LIST_SKU, MGR_ID, SALES_ID, assign, complete, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_e2e_fixes_3dec_db import open_tasks, qualified_event, versions
from test_flow_db import outbox

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.event_payloads import MessageStatus, make_event
from kx.core.settings import LogicalDb
from kx.crm import jobs as crm_jobs
from kx.crm import models as m
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.LEAD_QUALIFICATION
Api = tuple[httpx.AsyncClient, Auth]
Save = Callable[[], Awaitable[Any]]
WHAT = RequirementPatch(product_sku=LIST_SKU, quantity=D(50_000))
WHEN = RequirementPatch(needed_by=date(2099, 1, 31))
WHERE = RequirementPatch(delivery_city="Salem")  # no country, as on 097: a city is enough


def _email() -> str:
    return f"{uuid.uuid4().hex[:10]}@buyer.ae"


async def _stage(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> DealStage:
    return (await gw.deal_context(deal_id)).stage


async def _lines(dbs: Databases, deal_id: uuid.UUID, starts: str) -> list[str]:
    async with dbs.transaction(CRM) as s:
        rows = await s.scalars(
            select(m.TimelineEvent.summary)
            .where(m.TimelineEvent.deal_id == deal_id)
            .order_by(m.TimelineEvent.id)
        )
        return [r for r in rows if r and r.startswith(starts)]


async def _name_the_item(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> None:
    """The described product gets its catalogue item and quantity, on its own line (as the AI saves it)."""
    (line,) = (await gw.deal_context(deal_id)).requirements
    await gw.update_requirement(deal_id, WHAT.model_copy(update={"requirement_id": line.requirement_id}), AI)


async def _complete_but_the_name(gw: CrmGatewayImpl) -> uuid.UUID:
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    for patch in (WHAT, WHEN, WHERE):
        await gw.update_requirement(deal_id, patch, AI)
    await gw.set_contact(deal_id, ContactPatch(preferred_channel="whatsapp"), AI)
    return deal_id


# ---------------------------------------------------------------- 45: the last detail moves it
@pytest.mark.parametrize("first", range(5))
async def test_the_last_detail_moves_the_deal_whichever_it_is(
    databases: Databases, deps: CrmDeps, first: int
) -> None:
    """A website visitor's details in every rotation; without the last one the deal stays in New."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(deal_id, RequirementPatch(product_text="foil containers"), AI)
    reach = ContactPatch(email=_email(), preferred_channel="email")
    saves: list[Save] = [
        lambda: _name_the_item(gw, deal_id),
        lambda: gw.update_requirement(deal_id, WHEN, AI),
        lambda: gw.update_requirement(deal_id, WHERE, AI),
        lambda: gw.set_contact(deal_id, ContactPatch(name="Lopozii"), AI),
        lambda: gw.set_contact(deal_id, reach, AI),
    ]
    for save in saves[first:] + saves[:first]:
        assert await _stage(gw, deal_id) is DealStage.NEW
        await save()
    ctx = await gw.deal_context(deal_id)
    assert (ctx.stage, ctx.missing_fields) == (DealStage.QUALIFIED, ())
    assert len(await outbox(databases, ev.DEAL_QUALIFIED, deal_id)) == 1
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None and deal.qualification == "full" and deal.owner_user_id is not None


async def test_a_detail_of_the_buyer_counts_for_all_their_enquiries(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    first = await _complete_but_the_name(gw)
    second = await gw.open_deal(first, WHAT, AI, separate_order=True)
    for patch in (WHEN, WHERE):
        await gw.update_requirement(second, patch, AI)
    third = await gw.open_deal(first, RequirementPatch(product_text="paper cups"), AI)
    waits = {d.number: d.missing for d in (await gw.deal_context(first)).other_open_deals}
    assert sorted(waits.values(), key=len)[0] == ("contact_name",)

    await gw.set_contact(first, ContactPatch(name="Rohi"), AI)

    stages = [await _stage(gw, d) for d in (first, second, third)]
    assert stages == [DealStage.QUALIFIED, DealStage.QUALIFIED, DealStage.NEW]
    others = {d.number: d for d in (await gw.deal_context(first)).other_open_deals}
    cups = others[(await gw.deal_context(third)).number]
    assert "quantity" in cups.missing and "contact_name" not in cups.missing
    for deal_id in (first, second):
        assert len(await outbox(databases, ev.DEAL_QUALIFIED, deal_id)) == 1


async def test_a_complete_order_is_drafted_once(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _complete_but_the_name(gw)
    await gw.set_contact(deal_id, ContactPatch(name="Rohi"), AI)
    await qualified_event(databases, deps, deal_id)
    await qualified_event(databases, deps, deal_id)  # a replay
    assert [v.status for v in await versions(databases, deal_id)] == ["pending_approval"]
    assert await open_tasks(databases, deal_id, "pricing_needed") == []


async def test_a_complete_deal_without_a_quotation_does_not_stand_still(
    databases: Databases, deps: CrmDeps
) -> None:
    """29 Dec: the first draft of a deal failed (or it was QUALIFIED before the update): nothing made one until
    somebody pressed "Request quote". The next save does; not while a person is pricing it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _complete_but_the_name(gw)
    await gw.set_contact(deal_id, ContactPatch(name="Omar"), AI)
    assert await _stage(gw, deal_id) is DealStage.QUALIFIED and await versions(databases, deal_id) == []

    async with databases.transaction(CRM) as s:
        task = m.Task(deal_id=deal_id, kind="pricing_needed", payload={"why": "a special size"})
        s.add(task)
    await gw.set_contact(deal_id, ContactPatch(email=_email()), AI)
    assert await versions(databases, deal_id) == []  # our salesperson is on it
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Task).where(m.Task.id == task.id).values(status="done"))
    await gw.set_contact(deal_id, ContactPatch(company="ABC Foods"), AI)
    assert len(await versions(databases, deal_id)) == 1


async def test_after_a_stop_nothing_starts_by_itself(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _complete_but_the_name(gw)
    await gw.record_opt_out(
        deal_id,
        scope="all",
        exact_words="STOP",
        reason=None,
        decided_by="test",
        channel="whatsapp",
        actor=AI,
    )
    await gw.set_contact(deal_id, ContactPatch(name="Rohi"), AI)
    assert await _stage(gw, deal_id) is DealStage.NEW


# ---------------------------------------------------------------- 45: a colleague brings it
async def test_a_colleague_types_the_last_detail(api: Api, databases: Databases, deps: CrmDeps) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    deal_id = await _complete_but_the_name(gw)
    buyer = (await client.get(f"/v1/deals/{deal_id}")).json()["contact"]["id"]
    r = await client.patch(f"/v1/contacts/{buyer}", json={"full_name": "Rohi"})
    assert r.status_code == 200, r.text
    assert await _stage(gw, deal_id) is DealStage.QUALIFIED

    other = await gw.resolve_deal("whatsapp", new_phone(), None)  # here the city is what is missing
    await gw.update_requirement(other, WHAT, AI)
    await gw.update_requirement(other, WHEN, AI)
    await gw.set_contact(other, ContactPatch(name="Omar", preferred_channel="whatsapp"), AI)
    (line,) = (await gw.deal_context(other)).requirements
    url = f"/v1/deals/{other}/requirements/{line.requirement_id}"
    r = await client.patch(url, json={"delivery_city": "Sharjah"})
    assert r.status_code == 200, r.text
    assert await _stage(gw, other) is DealStage.QUALIFIED


async def test_a_deal_moved_by_hand_is_quoted_once_the_rest_is_there(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """#103 stays: a person may move it with less. What was missing comes later and nobody has to remember."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(deal_id, RequirementPatch(product_text="foil containers"), AI)
    version = (await client.get(f"/v1/deals/{deal_id}")).json()["version"]
    moved = {"to": "QUALIFIED", "expected_version": version}
    assert (await client.post(f"/v1/deals/{deal_id}/stage", json=moved)).status_code == 200
    await qualified_event(databases, deps, deal_id)
    assert await versions(databases, deal_id) == []
    assert len(await open_tasks(databases, deal_id, "pricing_needed")) == 1  # nobody else can price this yet

    await _name_the_item(gw, deal_id)
    await gw.update_requirement(deal_id, WHEN, AI)
    await gw.set_contact(deal_id, ContactPatch(name="Rohi"), AI)
    await complete(gw, deal_id)
    assert [v.status for v in await versions(databases, deal_id)] == ["pending_approval"]
    assert await open_tasks(databases, deal_id, "pricing_needed") == []


# ---------------------------------------------------------------- 45: it cannot be completed
async def test_a_custom_product_goes_to_the_salesperson_with_what_is_missing(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    why = "a 40 cm tray, not in our catalogue."
    told = await gw.price_by_hand(deal_id, why, AI)
    assert (told.qualified, told.missing_fields) == (False, ("product", "contact_phone_or_email"))
    await gw.update_requirement(deal_id, RequirementPatch(product_text="a 40 cm foil tray"), AI)
    told = await gw.price_by_hand(deal_id, why, AI)  # nobody could answer this buyer
    assert (told.qualified, told.missing_fields) == (False, ("contact_phone_or_email",))
    assert await _stage(gw, deal_id) is DealStage.NEW

    await gw.set_contact(deal_id, ContactPatch(email=_email()), AI)
    told = await gw.price_by_hand(deal_id, why, AI)
    assert (told.qualified, told.level) == (True, "basic")
    assert told.missing_fields == (
        "product_details",
        "quantity",
        "contact_name",
        "preferred_channel",
        "delivery_place",
        "needed_by",
    )
    await gw.price_by_hand(deal_id, why, AI)  # said again in a later turn: one task
    await qualified_event(databases, deps, deal_id)
    (task,) = await open_tasks(databases, deal_id, "pricing_needed")
    assert task.payload["reason"].startswith("a 40 cm tray, not in our catalogue. Still missing: ")
    assert "the delivery date" in task.payload["reason"]
    assert await _stage(gw, deal_id) is DealStage.QUALIFIED and await versions(databases, deal_id) == []


async def test_the_missing_detail_that_comes_after_all_is_quoted(databases: Databases, deps: CrmDeps) -> None:
    """The buyer would not say when; two days later they do. The product has a price: no one prices by hand."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    for patch in (WHAT, WHERE):
        await gw.update_requirement(deal_id, patch, AI)
    await gw.set_contact(deal_id, ContactPatch(name="Rohi", preferred_channel="whatsapp"), AI)
    told = await gw.price_by_hand(deal_id, "does not want to say when they need it", AI)
    assert (told.qualified, told.missing_fields) == (True, ("needed_by",))
    await qualified_event(databases, deps, deal_id)
    assert await versions(databases, deal_id) == []  # the task stands; no draft beside it
    await gw.update_requirement(deal_id, WHEN, AI)
    assert [v.status for v in await versions(databases, deal_id)] == ["pending_approval"]
    assert await open_tasks(databases, deal_id, "pricing_needed") == []


async def test_a_report_on_a_complete_order_holds_nothing_back(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _complete_but_the_name(gw)
    await gw.set_contact(deal_id, ContactPatch(name="Rohi"), AI)
    told = await gw.price_by_hand(deal_id, "wants it in another colour", AI)
    assert (told.qualified, told.missing_fields, told.level) == (True, (), "full")
    assert await open_tasks(databases, deal_id, "pricing_needed") == []
    assert await _lines(databases, deal_id, "The AI reported") == [
        "The AI reported: wants it in another colour."
    ]
    await qualified_event(databases, deps, deal_id)
    assert len(await versions(databases, deal_id)) == 1


# ---------------------------------------------------------------- 46: one channel per buyer
async def test_every_open_deal_shows_the_change_in_the_buyers_words(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    first = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(first, RequirementPatch(product_text="foil trays"), AI)
    second = await gw.open_deal(first, RequirementPatch(product_text="paper cups"), AI)
    said = ContactPatch(preferred_channel="telegram", consent_wording="i want in telegram")
    await gw.set_contact(first, said, AI)
    said = ContactPatch(preferred_channel="email", consent_wording="no no contact me email", email=_email())
    await gw.set_contact(second, said, AI)
    await gw.set_contact(first, said, AI)  # the same again changes nothing
    for deal_id in (first, second):
        assert await _lines(databases, deal_id, "Contact via") == [
            "Contact via: Telegram. The buyer said: i want in telegram",
            "Contact via: Telegram \u2192 Email. The buyer said: no no contact me email",
        ]
        assert (await gw.deal_context(deal_id)).contact.preferred_channel == "email"


async def test_a_colleagues_choice_is_in_the_history_too(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    auth.as_(Role.MANAGER, MGR_ID)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    buyer = (await client.get(f"/v1/deals/{deal_id}")).json()["contact"]["id"]
    r = await client.patch(f"/v1/contacts/{buyer}", json={"preferred_channel": "whatsapp"})
    assert r.status_code == 200 and r.json()["preferred_channel"] == "whatsapp", r.text
    assert await _lines(databases, deal_id, "Contact via") == ["Contact via: WhatsApp"]


@pytest.mark.parametrize("visitor_last", [True, False])
async def test_when_a_chat_is_joined_the_later_choice_counts(
    databases: Databases, deps: CrmDeps, visitor_last: bool
) -> None:
    """46.4: a channel chosen in a new website chat is kept when that chat is joined to the saved buyer, and an
    older one never brings back what they left behind."""
    gw, chat = CrmGatewayImpl(databases, deps), str(uuid.uuid4().int)[:10]
    saved = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(saved, ContactPatch(name="Mohhamed", email=_email()), AI)
    await gw.update_requirement(saved, RequirementPatch(product_text="foil trays"), AI)
    visit = uuid.uuid4()
    web = await gw.resolve_deal("web_chat", None, visit)
    here = gw.for_visit(visit)
    await here.update_requirement(web, RequirementPatch(product_text="paper cups"), AI)

    async def on_telegram() -> None:
        await gw.set_contact(saved, ContactPatch(preferred_channel="telegram"), AI)

    async def by_email() -> None:
        await here.set_contact(web, ContactPatch(preferred_channel="email"), AI)

    for choose in (on_telegram, by_email) if visitor_last else (by_email, on_telegram):
        await choose()
    assert (await gw.link_telegram(web, chat, AI)).ask_known
    assert await gw.answer_known(web, "yes", AI)
    wanted = "email" if visitor_last else "telegram"
    assert (await gw.deal_context(saved)).contact.preferred_channel == wanted


async def test_a_planned_message_goes_where_the_buyer_wants_it_today(
    databases: Databases, deps: CrmDeps
) -> None:
    gw, phone, email = CrmGatewayImpl(databases, deps), new_phone(), _email()
    deal_id = await gw.resolve_deal("whatsapp", phone, None)
    await gw.set_contact(deal_id, ContactPatch(email=email), AI)

    async def now() -> tuple[str, str] | None:
        found = await gw.buyer_address(deal_id)
        return None if found is None else (found.channel, found.address)

    assert await now() == ("whatsapp", phone)
    await gw.set_contact(deal_id, ContactPatch(preferred_channel="email"), AI)
    assert await now() == ("email", email)
    stop: dict[str, Any] = {"reason": None, "decided_by": "test", "actor": AI}
    await gw.record_opt_out(deal_id, scope="email", exact_words="no more mails", channel="email", **stop)
    assert await now() == ("whatsapp", phone)
    await gw.record_opt_out(deal_id, scope="whatsapp", exact_words="STOP", channel="whatsapp", **stop)
    assert await now() is None and await gw.buyer_address(uuid.uuid4()) is None


# ---------------------------------------------------------------- 46: the Requirement Summary follows it
async def _summaries(dbs: Databases, deal_id: uuid.UUID) -> list[tuple[Any, Any, Any]]:
    rows = await outbox(dbs, ev.DEAL_REQUIREMENT_SUMMARY, deal_id)
    return [(r["whatsapp"], r["email"], r["telegram"]) for r in rows]


@pytest.mark.parametrize(
    ("chosen", "gave_email", "opened", "goes"),
    [
        ("whatsapp", True, False, "whatsapp"),
        ("email", True, False, "email"),  # never on WhatsApp, although we have the number
        ("telegram", True, True, "telegram"),
        ("telegram", True, False, "email"),  # the link is not opened yet
        ("telegram", False, False, None),  # they read the order in the chat; nobody has to call them
        (None, True, False, "whatsapp"),  # no choice: the one that confirms the number (§8.2)
    ],
)
async def test_the_requirement_summary_goes_on_the_channel_they_chose(
    databases: Databases,
    deps: CrmDeps,
    chosen: Any,
    gave_email: bool,
    opened: bool,
    goes: str | None,
) -> None:
    gw, phone, email = CrmGatewayImpl(databases, deps), new_phone(), _email() if gave_email else None
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    chat = str(uuid.uuid4().int)[:10]
    await gw.update_requirement(deal_id, WHAT, AI)
    patch = ContactPatch(name="Mohhamed", phone=phone, email=email, preferred_channel=chosen)
    await gw.set_contact(deal_id, patch, AI)
    if opened:
        await gw.link_telegram(deal_id, chat, AI)
    await qualified_event(databases, deps, deal_id)
    sent = {
        "whatsapp": (phone, None, None),
        "email": (None, email, None),
        "telegram": (None, None, chat),
    }
    assert await _summaries(databases, deal_id) == ([] if goes is None else [sent[goes]])
    assert await open_tasks(databases, deal_id, "phone_unreached") == []


async def test_a_summary_that_did_not_arrive_on_telegram_goes_by_email(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    for email in (_email(), None):
        deal_id = await gw.resolve_deal("telegram", str(uuid.uuid4().int)[:10], None)
        await gw.update_requirement(deal_id, WHAT, AI)
        phone = None if email else new_phone()
        patch = ContactPatch(name="Mohhamed", email=email, phone=phone, preferred_channel="telegram")
        await gw.set_contact(deal_id, patch, AI)
        async with databases.transaction(CRM) as s:
            contact = await deals.contact_of(s, await deals.get_deal(s, deal_id))
        failed = MessageStatus(
            message_ref=uuid.uuid4(),
            status="failed",
            provider_message_id=None,
            error="undeliverable:blocked_by_user",
            at=deps.now(),
            contact_ref=contact.id,
            deal_ref=deal_id,
            channel="telegram",
            kind="summary_pdf",
        )
        async with databases.transaction(CRM) as s:
            await crm_jobs.on_message_status(
                s, deps, make_event(ev.MESSAGE_STATUS, "x", uuid.uuid4(), failed)
            )
        tasks = await open_tasks(databases, deal_id, "phone_unreached")
        if email:
            assert await _summaries(databases, deal_id) == [(None, email, None)] and tasks == []
        else:
            assert await _summaries(databases, deal_id) == []
            assert "did not reach the buyer on Telegram" in tasks[0].payload["why"]


async def test_the_owner_of_the_deal_sees_it_after_the_automatic_move(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """What the deal page shows: nothing is missing, and the move is the system's, with its reason."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _complete_but_the_name(gw)
    await assign(databases, deal_id, SALES_ID)
    auth.as_(Role.SALES, SALES_ID)
    page = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert (page["stage"], page["missing_fields"]) == ("NEW", ["contact_name"])
    await gw.set_contact(deal_id, ContactPatch(name="Rohi"), AI)
    await assign(databases, deal_id, SALES_ID)
    page = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert (page["stage"], page["missing_fields"], page["qualification"]) == ("QUALIFIED", [], "full")
