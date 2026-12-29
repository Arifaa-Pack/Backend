"""28 Dec (Hamthan, fix.md 1-3, 26, 47) on real Postgres: a visitor is never joined to a saved buyer on a guess.

The live test: Eddie, a new website visitor, opened his link from the Telegram account of Sophina, a saved buyer.
His enquiry moved to her record, his chat showed her foil enquiry with its price, and his email replaced hers."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from conftest import MGR_ID, SALES_ID, assign, ensure_seed, new_phone
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_flow_db import outbox

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deals import service as deals
from kx.crm.deals import visitors
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
AI = AiRole.ORCHESTRATOR


def _chat() -> str:
    return str(uuid.uuid4().int)[:10]


def _email() -> str:
    return f"{uuid.uuid4().hex[:10]}@buyer.ae"


async def _buyer(databases: Databases, deal_id: uuid.UUID) -> m.Contact:
    async with databases.transaction(CRM) as s:
        return await deals.contact_of(s, await deals.get_deal(s, deal_id))


async def _notes(databases: Databases, deal_id: uuid.UUID) -> str:
    async with databases.transaction(CRM) as s:
        rows = await s.scalars(select(m.TimelineEvent.summary).where(m.TimelineEvent.deal_id == deal_id))
        return "\n".join(r for r in rows if r)


async def _saved(gw: CrmGatewayImpl, chat: str, *, name: str = "Sophina") -> tuple[uuid.UUID, str]:
    """A buyer known on Telegram, with an email and a foil enquiry."""
    deal, email = await gw.resolve_deal("telegram", chat, None), _email()
    await gw.set_contact(deal, ContactPatch(name=name, email=email), AI)
    await gw.update_requirement(deal, RequirementPatch(product_text="Foil roll 60 kg"), AI)
    return deal, email


async def _visit(gw: CrmGatewayImpl, *, product: str | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    visit = uuid.uuid4()
    deal = await gw.resolve_deal("web_chat", None, visit)
    if product:
        await gw.for_visit(visit).update_requirement(deal, RequirementPatch(product_text=product), AI)
    return visit, deal


# ---------------------------------------------------------------- the link (1, 2)
async def test_another_name_and_contact_is_a_separate_buyer_at_once(
    databases: Databases, deps: CrmDeps
) -> None:
    """Eddie's case: he gave a name and an email. No question, a note on both deals, and the chat goes on with
    the enquiry whose link was opened last."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, email = await _saved(gw, chat)
    visit, web = await _visit(gw)  # no product saved yet, like 091
    eddies = _email()
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Eddie", email=eddies), AI)

    linked = await gw.link_telegram(web, chat, AI)

    assert (linked.outcome, linked.deal_id, linked.ask_known) == ("linked", web, False)
    eddie, sophina = await _buyer(databases, web), await _buyer(databases, theirs)
    assert (eddie.full_name, eddie.email, eddie.telegram_chat_id) == ("Eddie", eddies, chat)
    assert (sophina.full_name, sophina.email, sophina.telegram_chat_id) == ("Sophina", email, None)
    assert eddie.same_as_id is None
    found = await gw.buyer_enquiries(web)
    assert (found.latest, found.earlier) == (None, ())  # 2: never "your foil enquiry" to him
    assert "separate buyers" in await _notes(databases, web)
    assert "continues there" in await _notes(databases, theirs)


async def test_no_stays_a_separate_buyer(databases: Databases, deps: CrmDeps) -> None:
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, _ = await _saved(gw, chat)
    _, web = await _visit(gw, product="Paper cups")
    assert (await gw.link_telegram(web, chat, AI)).ask_known
    assert not await gw.answer_known(web, "no", AI)
    assert (await _buyer(databases, web)).id != (await _buyer(databases, theirs)).id
    assert (await _buyer(databases, web)).same_as_id is None
    assert "have not ordered with us before" in await _notes(databases, web)
    assert not await gw.answer_known(web, "yes", AI)  # answered already: a later yes joins nothing by itself
    assert (await gw.buyer_enquiries(web)).earlier == ()


async def test_a_hi_to_the_bot_before_the_link_is_the_same_visitor(
    databases: Databases, deps: CrmDeps
) -> None:
    """Somebody who only said "hi" to the bot is no saved buyer: nothing to ask, one record."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    hello = await gw.resolve_deal("telegram", chat, None)
    _, web = await _visit(gw, product="Paper cups")
    linked = await gw.link_telegram(web, chat, AI)
    assert (linked.outcome, linked.ask_known) == ("linked", False)
    assert (await _buyer(databases, web)).id == (await _buyer(databases, hello)).id
    assert (await _buyer(databases, web)).telegram_chat_id == chat


async def test_the_same_detail_from_their_own_account_is_proof(databases: Databases, deps: CrmDeps) -> None:
    """They typed the saved email on the website and open the link from the saved account: one buyer, no
    question."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, email = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Sofina", email=email), AI)
    assert (await _buyer(databases, web)).same_as_why == "typed"
    assert not (await gw.link_telegram(web, chat, AI)).ask_known
    assert (await _buyer(databases, web)).id == (await _buyer(databases, theirs)).id
    assert [e.products for e in (await gw.buyer_enquiries(web)).earlier] == [("Foil roll 60 kg",)]


# ---------------------------------------------------------------- the stranger's website chat (3)
async def test_the_website_chat_never_reads_the_saved_buyer(databases: Databases, deps: CrmDeps) -> None:
    """A stranger starts a chat and sends the link to a real buyer, who opens it and says yes. The website chat
    goes on with its own enquiry; the other enquiry, the name and the contact details stay unknown to it."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, _ = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, chat, AI)
    assert await gw.answer_known(web, "yes", AI)

    site = gw.for_visit(visit)
    seen = await site.deal_context(web)
    assert (seen.contact.guest, seen.contact.name, seen.contact.email_ref) == (True, None, None)
    assert seen.other_open_deals == ()
    assert (await gw.deal_context(web)).other_open_deals != ()  # their own Telegram chat does see it
    number = (await gw.deal_context(theirs)).number
    with pytest.raises(Exception, match="no other open deal"):
        await site.other_deal(web, number)
    # a new product in this chat is a new enquiry of the buyer that this chat may see
    second = await site.open_deal(web, RequirementPatch(product_text="Baking paper"), AI)
    assert await gw.resolve_deal("web_chat", None, visit, current=second) == second
    # and naming the buyer's product never leads to their enquiry
    third = await site.open_deal(web, RequirementPatch(product_text="Foil roll 60 kg"), AI)
    assert third not in (theirs, web, second)


async def test_a_link_whose_enquiry_joined_a_buyer_brings_nobody_else(
    databases: Databases, deps: CrmDeps
) -> None:
    """The website chat still has its link. Once the enquiry is a saved buyer's, another account that opens it
    is a buyer of its own and sees nothing."""
    gw, chat, number = CrmGatewayImpl(databases, deps), _chat(), new_phone()
    await _saved(gw, chat)
    _, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, chat, AI)
    await gw.answer_known(web, "yes", AI)
    stranger = _chat()
    assert (await gw.link_telegram(web, stranger, AI)).outcome == "link_used"
    assert (await gw.link_whatsapp(web, number, AI)).outcome == "link_used"
    assert (await _buyer(databases, web)).telegram_chat_id == chat
    assert await gw.resolve_deal("telegram", stranger, None) != web
    assert "Another Telegram account opened" in await _notes(databases, web)


async def test_our_own_continue_link_greets_the_buyer_by_name(databases: Databases, deps: CrmDeps) -> None:
    gw, visit = CrmGatewayImpl(databases, deps), uuid.uuid4()
    deal, _ = await _saved(gw, _chat())
    await gw.continue_visit(visit, deal)
    assert await gw.resolve_deal("web_chat", None, visit) == deal
    seen = (await gw.for_visit(visit).deal_context(deal)).contact
    assert (seen.guest, seen.name, seen.email_ref) == (True, "Sophina", None)


# ---------------------------------------------------------------- the visit's own enquiries (47)
async def test_going_back_to_an_earlier_website_chat_continues_it(
    databases: Databases, deps: CrmDeps
) -> None:
    """Deal 100: the chat had joined a saved buyer, and going back to it opened a new, empty deal."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, _ = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, chat, AI)
    await gw.answer_known(web, "yes", AI)
    assert await gw.resolve_deal("web_chat", None, visit) == web != theirs


async def test_nothing_is_saved_without_a_product(databases: Databases, deps: CrmDeps) -> None:
    """ "WhatsApp" on an empty enquiry saved a quantity of 0.02: a quantity or a date needs its product; where
    the goods go may come first."""
    gw = CrmGatewayImpl(databases, deps)
    _, web = await _visit(gw)
    with pytest.raises(RuleViolation) as refused:
        await gw.update_requirement(web, RequirementPatch(quantity="20", unit="g"), AI)  # type: ignore[arg-type]
    assert refused.value.extra["reason"] == "no_product"
    assert (await gw.deal_context(web)).requirements == ()
    await gw.update_requirement(web, RequirementPatch(delivery_country="QA", delivery_city="Doha"), AI)
    (line,) = (await gw.deal_context(web)).requirements
    assert (line.delivery_city, line.quantity) == ("Doha", None)


# ---------------------------------------------------------------- the buyer writes from what they typed
async def test_a_message_from_the_typed_number_is_the_proof(databases: Databases, deps: CrmDeps) -> None:
    gw, phone = CrmGatewayImpl(databases, deps), new_phone()
    known = await gw.resolve_deal("whatsapp", phone, None)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(phone=phone), AI)
    assert (await _buyer(databases, web)).id != (await _buyer(databases, known)).id
    await gw.resolve_deal("whatsapp", phone, None)
    assert (await _buyer(databases, web)).id == (await _buyer(databases, known)).id


# ---------------------------------------------------------------- what the team sees and does
async def _json(answer: httpx.Response) -> Any:
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_the_team_reads_a_typed_visitor_under_the_saved_buyer(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    gw = CrmGatewayImpl(databases, deps)
    theirs, email = await _saved(gw, _chat())
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Mallory", email=email), AI)
    sophina, visitor = await _buyer(databases, theirs), await _buyer(databases, web)

    cards = (await _json(await client.get("/v1/deals/buyers", params={"q": email, "limit": "100"})))["items"]
    (card,) = [c for c in cards if c["contact_id"] == str(sophina.id)]
    assert {d["id"] for d in card["deals"]} == {str(theirs), str(web)}
    assert str(visitor.id) not in [c["contact_id"] for c in cards]
    (typed,) = [d for d in card["deals"] if d["id"] == str(web)]
    assert typed["same_as"] == {"id": str(sophina.id), "name": "Sophina", "why": "typed"}
    of_buyer = (await _json(await client.get("/v1/deals", params={"contact_id": str(sophina.id)})))["items"]
    assert {d["id"] for d in of_buyer} == {str(theirs), str(web)}

    listed = (await _json(await client.get("/v1/contacts", params={"q": "Mallory", "limit": "100"})))["items"]
    found = {c["id"] for c in listed}  # found by what the visitor typed (other tests have a Mallory too)
    assert str(sophina.id) in found and str(visitor.id) not in found
    page = await _json(await client.get(f"/v1/contacts/{sophina.id}"))
    assert [(v["full_name"], v["why"]) for v in page["visitors"]] == [("Mallory", "typed")]
    deal = await _json(await client.get(f"/v1/deals/{web}"))
    assert deal["same_as"]["name"] == "Sophina" and deal["contact"]["full_name"] == "Mallory"


async def test_a_colleague_joins_or_separates_them(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    gw = CrmGatewayImpl(databases, deps)
    theirs, email = await _saved(gw, _chat())
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Eddie", email=email), AI)
    sophina, eddie = (await _buyer(databases, theirs)).id, (await _buyer(databases, web)).id

    joined = await _json(await client.post(f"/v1/contacts/{eddie}/same-buyer", json={}))
    assert (joined["id"], joined["email"]) == (str(sophina), email)
    assert (await _buyer(databases, web)).id == sophina
    again = await client.post(f"/v1/contacts/{eddie}/same-buyer", json={})
    assert again.status_code == 200  # pressed twice

    apart = await _json(await client.post(f"/v1/contacts/{eddie}/not-same-buyer"))
    assert (apart["id"], apart["full_name"], apart["email"], apart["same_as"]) == (
        str(eddie),
        "Eddie",
        None,  # it is Sophina's
        None,
    )
    assert (await _buyer(databases, web)).id == eddie and (await _buyer(databases, theirs)).id == sophina
    assert await gw.resolve_deal("web_chat", None, visit) == web
    assert (await gw.for_visit(visit).deal_context(web)).contact.guest is False
    assert "Not the same buyer as Sophina" in await _notes(databases, web)

    named = await _json(
        await client.post(f"/v1/contacts/{eddie}/same-buyer", json={"buyer_id": str(sophina)})
    )
    assert named["id"] == str(sophina)  # two buyers nothing pointed at
    nobody = await client.post(f"/v1/contacts/{sophina}/same-buyer", json={})
    assert nobody.status_code == 422


async def test_a_salesperson_joins_only_buyers_of_their_own_deals(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    await ensure_seed(databases)
    gw = CrmGatewayImpl(databases, deps)
    theirs, email = await _saved(gw, _chat())
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Eddie", email=email), AI)
    other, _ = await _saved(gw, _chat(), name="Omar")
    for deal in (web, theirs):
        await assign(databases, deal, SALES_ID)
    await assign(databases, other, MGR_ID)
    eddie, omar = (await _buyer(databases, web)).id, (await _buyer(databases, other)).id
    auth.as_(Role.SALES, SALES_ID)
    wrong = await client.post(f"/v1/contacts/{eddie}/same-buyer", json={"buyer_id": str(omar)})
    assert wrong.status_code == 404
    assert (await client.post(f"/v1/contacts/{eddie}/same-buyer", json={})).status_code == 200
    assert (await client.get(f"/v1/contacts/{eddie}")).status_code == 200  # still theirs to undo
    assert (await client.post(f"/v1/contacts/{eddie}/not-same-buyer")).status_code == 200
    auth.as_(Role.ADMIN, MGR_ID)
    assert (await client.post(f"/v1/contacts/{eddie}/same-buyer", json={})).status_code == 403


async def test_a_deletion_request_covers_the_visits_shown_under_the_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """#132: the buyer asks us to delete their data: what they typed on the website goes too."""
    gw = CrmGatewayImpl(databases, deps)
    theirs, email = await _saved(gw, _chat())
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Sophina", email=email), AI)
    await gw.record_opt_out(
        theirs,
        scope="all",
        exact_words="please delete my data",
        reason=None,
        decided_by="ai",
        actor=AI,
        deletion_request=True,
        channel="telegram",
    )
    async with databases.transaction(CRM) as s:
        for deal_id in (theirs, web):
            deal = await deals.get_deal(s, deal_id)
            assert deal.deleted_at is not None, "every enquiry of the buyer waits for the erasure"
        visitor = await visitors.record_of(s, visit)
        assert visitor is None  # deleted with the buyer


async def _delete_my_data(gw: CrmGatewayImpl, deal_id: uuid.UUID, *, channel: str) -> bool:
    return await gw.record_opt_out(
        deal_id,
        scope="all",
        exact_words="please delete my data",
        reason=None,
        decided_by="ai",
        actor=AI,
        deletion_request=True,
        channel=channel,
    )


async def test_a_website_chat_never_stops_or_deletes_the_saved_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """The enquiry of the website chat is Sophina's (she said yes on Telegram), but whoever sits at the website
    need not be her: our team checks it with her first. The link in our own message to her is hers."""
    await ensure_seed(databases)
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, _ = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, chat, AI)
    assert await gw.answer_known(web, "yes", AI)
    await assign(databases, web, SALES_ID)

    assert not await _delete_my_data(gw.for_visit(visit), web, channel="web_chat")
    sophina = await _buyer(databases, theirs)
    assert sophina.deleted_at is None and sophina.erase_after is None
    assert not await outbox(databases, ev.CONSENT_OPTED_OUT, web)
    (told,) = [n for n in await outbox(databases, ev.STAFF_NOTICE, web) if "opt-out-to-check" in n["key"]]
    assert {n["name"] for n in told["notify"]} == {"Sara", "The Manager"}
    assert "Nothing is stopped or deleted yet" in told["text"]
    assert "please delete my data" in await _notes(databases, web)

    own = uuid.uuid4()
    await gw.continue_visit(own, web)
    assert await _delete_my_data(gw.for_visit(own), web, channel="web_chat")
    assert (await _buyer(databases, theirs)).deleted_at is not None


async def test_a_visitor_who_typed_their_address_deletes_only_what_is_their_own(
    databases: Databases, deps: CrmDeps
) -> None:
    await ensure_seed(databases)
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, email = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    own_phone = new_phone()
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Mallory", email=email, phone=own_phone), AI)
    assert await _delete_my_data(gw.for_visit(visit), web, channel="web_chat")
    sophina = await _buyer(databases, theirs)
    assert sophina.deleted_at is None and sophina.erase_after is None  # nothing of hers is touched
    (stop,) = await outbox(databases, ev.CONSENT_OPTED_OUT, web)
    assert stop["address_hashes"] and not set(stop["address_hashes"]) & set(sophina.recipient_hashes or ())
    told = [
        n["text"] for n in await outbox(databases, ev.STAFF_NOTICE, web) if "deletion-request" in n["key"]
    ]
    assert "phone or email of Sophina, which proves nothing" in told[0]


async def test_what_was_said_as_a_visitor_was_said_by_the_buyer(databases: Databases, deps: CrmDeps) -> None:
    """fix.md 30: the AI's memory of the chat stays theirs once the visitor turned out to be a saved buyer; the
    website chat itself is told nothing about other records than its own."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    theirs, _ = await _saved(gw, chat)
    visit, web = await _visit(gw, product="Paper cups")
    before = (await gw.deal_context(web)).contact.contact_id
    await gw.link_telegram(web, chat, AI)
    assert await gw.answer_known(web, "yes", AI)
    buyer = (await gw.deal_context(web)).contact
    assert buyer.contact_id == (await _buyer(databases, theirs)).id and before in buyer.records
    # it keeps its own memory, and only that
    assert (await gw.for_visit(visit).deal_context(web)).contact.records == (before,)
