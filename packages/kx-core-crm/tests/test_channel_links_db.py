"""What opening a website link does. 26 Dec (Hamthan, #365): every phone that opens the Telegram link joins the
website buyer and gets their enquiries (it replaces the 19 Dec rule of one Telegram account per link). The
WhatsApp link still belongs to one number (19 Dec): a second number goes on as its own buyer. An account that
already belongs to a saved buyer joins nothing by itself (28 Dec): `test_who_a_visitor_is_db.py`."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from conftest import new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb
from kx.crm._shared import telegram_chats
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import Contact, Deal, TimelineEvent

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
ROLE = AiRole.ORCHESTRATOR


def _chat() -> str:
    return str(uuid.uuid4().int)[:10]


async def _contact_of(databases: Databases, deal_id: uuid.UUID) -> Contact:
    async with databases.transaction(CRM) as s:
        deal = await s.get(Deal, deal_id)
        assert deal is not None
        contact = await s.get(Contact, deal.primary_contact_id)
        assert contact is not None
        return contact


async def _notes(databases: Databases, deal_id: uuid.UUID) -> list[str]:
    async with databases.transaction(CRM) as s:
        rows = await s.scalars(
            select(TimelineEvent.summary).where(
                TimelineEvent.deal_id == deal_id, TimelineEvent.kind == "channel"
            )
        )
        return list(rows)


async def test_every_phone_that_opens_the_link_joins_the_same_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """26 Dec (Hamthan, #365): "whoever opens that link gets the chat and order detail, as many phones as open
    it". Three phones open one link: one buyer, one deal; quotes go to the phone that wrote last, and each
    phone's address finds the buyer."""
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    a, b, c = _chat(), _chat(), _chat()
    for phone in (a, b, c, a):  # A opens it again
        out = await gw.link_telegram(web, phone, ROLE)
        assert (out.outcome, out.deal_id) == ("linked", web)
    buyer = await _contact_of(databases, web)
    assert buyer.telegram_chat_id == a
    async with databases.transaction(CRM) as s:
        found = await s.get(Contact, buyer.id)
        assert found is not None
        assert {r.chat_id for r in await telegram_chats.other_telegram_chats(s, found)} == {b, c}
        for phone in (a, b, c):
            holder = await deals.contact_by_recipient_hash(s, recipient_hash("telegram", phone))
            assert holder is not None and holder.id == buyer.id
        assert len(set(await telegram_chats.buyer_hashes(s, found))) == 3  # a full stop reaches every phone
        await telegram_chats.telegram_wrote(s, recipient_hash("telegram", b))
    assert (await _contact_of(databases, web)).telegram_chat_id == b  # B wrote last
    assert await gw.resolve_deal("telegram", c, None) == web


async def test_a_chat_of_another_buyer_follows_the_link(databases: Databases, deps: CrmDeps) -> None:
    """The chat was a real buyer's (they gave an email on Telegram) and opens the link of another known buyer:
    it goes on there; the earlier buyer keeps their own deal, and both deals say so."""
    gw = CrmGatewayImpl(databases, deps)
    chat = _chat()
    theirs = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(theirs, ContactPatch(name="Rania", email=f"{uuid.uuid4().hex[:8]}@buyer.ae"), ROLE)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(web, ContactPatch(name="Omar", phone=new_phone()), ROLE)

    out = await gw.link_telegram(web, chat, ROLE)

    assert (out.outcome, out.deal_id) == ("linked", web)
    assert (await _contact_of(databases, web)).telegram_chat_id == chat
    rania = await _contact_of(databases, theirs)
    assert (rania.full_name, rania.telegram_chat_id) == ("Rania", None)
    assert any("continues here" in n for n in await _notes(databases, web))
    assert any("continues there" in n for n in await _notes(databases, theirs))


async def test_a_saved_buyers_account_on_an_unknown_visitors_link_is_asked_first(
    databases: Databases, deps: CrmDeps
) -> None:
    """28 Dec (Hamthan, fix.md 1): it may be that buyer, or somebody else's link. Nothing of theirs is shown
    before they say they have ordered with us; then their earlier enquiry is in the list."""
    gw = CrmGatewayImpl(databases, deps)
    chat = _chat()
    earlier = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(earlier, ContactPatch(name="Rania", email=f"{uuid.uuid4().hex[:8]}@buyer.ae"), ROLE)
    await gw.update_requirement(earlier, RequirementPatch(product_text="cling film"), ROLE)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(web, RequirementPatch(product_text="foil roll"), ROLE)

    for _ in range(2):  # a second tap asks again, until they answer
        linked = await gw.link_telegram(web, chat, ROLE)
        assert (linked.deal_id, linked.ask_known) == (web, True)
    found = await gw.buyer_enquiries(web)
    assert found.latest is not None and found.latest.products == ("foil roll",) and found.earlier == ()
    assert (await gw.deal_context(web)).contact.name is None

    assert await gw.answer_known(web, "yes", ROLE)
    found = await gw.buyer_enquiries(web)
    assert found.latest is not None and found.latest.products == ("foil roll",)
    assert [e.products for e in found.earlier] == [("cling film",)]
    assert (await _contact_of(databases, web)).full_name == "Rania"
    assert not (await gw.link_telegram(web, chat, ROLE)).ask_known  # known by now


async def test_the_list_holds_five_earlier_enquiries_and_never_an_empty_or_deleted_one(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    assert (await gw.buyer_enquiries(web)).latest is None  # nothing asked for yet: no list
    await gw.update_requirement(web, RequirementPatch(product_text="item 0"), ROLE)
    more = [await gw.open_deal(web, RequirementPatch(product_text=f"item {i}"), ROLE) for i in range(1, 9)]
    ids = [web, *more]
    async with databases.transaction(CRM) as s:
        gone = await s.get(Deal, ids[8])
        lost = await s.get(Deal, ids[7])
        assert gone is not None and lost is not None
        gone.deleted_at = datetime.now(UTC)
        lost.stage, lost.lost_reason = "LOST", "other"
    found = await gw.buyer_enquiries(web)
    assert found.latest is not None and found.latest.products == ("item 0",)
    assert [e.products[0] for e in found.earlier] == ["item 7", "item 6", "item 5", "item 4", "item 3"]
    assert (found.more, found.earlier[0].stage) == (2, "LOST")


async def test_a_second_whatsapp_number_on_the_link_is_its_own_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    first, second = new_phone(), new_phone()

    assert (await gw.link_whatsapp(web, first, ROLE)).outcome == "linked"
    refused = await gw.link_whatsapp(web, second, ROLE)

    assert (refused.outcome, refused.deal_id) == ("link_used", None)
    assert (await _contact_of(databases, web)).whatsapp_e164 == first
    assert await gw.resolve_deal("whatsapp", second, None) != web


async def _on_telegram(gw: CrmGatewayImpl, chat: str, **who: str) -> uuid.UUID:
    """A website visitor with an enquiry who opens the link from this Telegram account."""
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    if who:
        await gw.set_contact(web, ContactPatch(**who), AiRole.CONTACT_CAPTURE)
    await gw.update_requirement(web, RequirementPatch(product_text="8325 container"), AiRole.CONCIERGE)
    await gw.link_telegram(web, chat, ROLE)
    return web


@pytest.mark.parametrize(
    ("name", "joined"), [("Sophina", "first"), ("Eddie", "second"), (None, "second"), ("Marcus", None)]
)
async def test_a_yes_joins_the_buyer_whose_name_they_gave(
    databases: Databases, deps: CrmDeps, name: str | None, joined: str | None
) -> None:
    """30 Dec (live check): Sophina and Eddie used one Telegram account in turn. A visitor named Sophina said "yes, I
    ordered before", and her enquiry went to Eddie."""
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    first = await _on_telegram(gw, chat, name="Sophina", email=f"s-{chat}@buyers.ae")
    second = await _on_telegram(gw, chat, name="Eddie", email=f"e-{chat}@buyers.ae")
    buyers = {"first": await _contact_of(databases, first), "second": await _contact_of(databases, second)}
    assert buyers["first"].id != buyers["second"].id  # another name and another email: two buyers

    new = await _on_telegram(gw, chat, **({} if name is None else {"name": name}))
    assert (await gw.answer_known(new, "yes", ROLE)) is (joined is not None)
    now = await _contact_of(databases, new)
    if joined is not None:
        assert now.id == buyers[joined].id and now.telegram_chat_id == chat
        return
    assert now.id not in {b.id for b in buyers.values()} and now.same_as_id is None
    assert any("so nothing was joined" in note for note in await _notes(databases, new))


async def test_a_yes_about_a_buyer_who_is_deleted_by_now_is_left_to_the_team(
    databases: Databases, deps: CrmDeps
) -> None:
    gw, chat = CrmGatewayImpl(databases, deps), _chat()
    first = await _on_telegram(gw, chat, name="Rania")
    new = await _on_telegram(gw, chat)
    async with databases.transaction(CRM) as s:
        gone = await s.get(Contact, (await _contact_of(databases, first)).id)
        assert gone is not None
        gone.deleted_at = datetime.now(UTC)
    assert not await gw.answer_known(new, "yes", ROLE)
    assert any("they have ordered with us before" in note for note in await _notes(databases, new))
