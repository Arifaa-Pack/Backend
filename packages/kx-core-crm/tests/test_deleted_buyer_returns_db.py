"""30 Dec (found while testing): a buyer whose record was deleted in the CRM writes again. The deleted record still
held their phone, email and Telegram account, and the database allows an address on one buyer only: every message
of theirs was refused ("contact changed concurrently; retry"), so nobody saw it and the AI never answered. The
deleted record lets go of the address now and keeps it in its history."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import MGR_ID, new_phone
from sqlalchemy import select

from kx.core import events as ev
from kx.core.contracts import AiRole, Channel, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.events import Event
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import identity
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.jobs import CrmRuntime, dispatch
from kx.crm.models import Contact, ContactExpiredDetail, Deal, TimelineEvent
from kx.crm.trash import service as trash

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("seed")]
CRM = LogicalDb.CRM
MANAGER = Actor("user", str(MGR_ID))
ROLE = AiRole.CONTACT_CAPTURE


def _address(channel: Channel) -> str:
    if channel == "email":
        return f"{uuid.uuid4().hex[:10]}@buyer.ae"
    return str(7_100_000_000 + uuid.uuid4().int % 800_000_000) if channel == "telegram" else new_phone()


async def _contact(databases: Databases, deal_id: uuid.UUID) -> Contact:
    async with databases.transaction(CRM) as s:
        deal = await s.get(Deal, deal_id)
        assert deal is not None
        found = await s.get(Contact, deal.primary_contact_id)
        assert found is not None
        return found


async def _deleted(databases: Databases, deps: CrmDeps, channel: Channel, address: str) -> uuid.UUID:
    """A buyer known by this address, whose deal and record the manager deleted."""
    deal_id = await CrmGatewayImpl(databases, deps).resolve_deal(channel, address, None)
    contact = await _contact(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await trash.delete(s, "deal", deal_id, actor=MANAGER, reason="test", now=deps.now())
        await trash.delete(s, "contact", contact.id, actor=MANAGER, reason="test", now=deps.now())
    return contact.id


async def _let_go(databases: Databases, old: uuid.UUID) -> list[tuple[str | None, uuid.UUID | None]]:
    async with databases.transaction(CRM) as s:
        kept = select(ContactExpiredDetail).where(ContactExpiredDetail.contact_id == old)
        return [(d.value, d.new_contact_id) for d in (await s.execute(kept)).scalars()]


@pytest.mark.parametrize("channel", ["telegram", "whatsapp", "email"])
async def test_a_deleted_buyer_who_writes_again_is_a_new_buyer(
    databases: Databases, deps: CrmDeps, channel: Channel
) -> None:
    gw, address = CrmGatewayImpl(databases, deps), _address(channel)
    old = await _deleted(databases, deps, channel, address)

    again = await gw.resolve_deal(channel, address, None)
    now = await _contact(databases, again)
    assert now.id != old and now.deleted_at is None
    assert await gw.resolve_deal(channel, address, None) == again  # and goes on there
    assert await _let_go(databases, old) == [(address, now.id)]
    async with databases.transaction(CRM) as s:
        await trash.restore(s, "contact", old, actor=MANAGER)  # still possible, without the address
    assert await gw.resolve_deal(channel, address, None) == again


async def _message(
    databases: Databases, deps: CrmDeps, channel: Channel, address: str, on: uuid.UUID, by: uuid.UUID
) -> None:
    """The buyer's message as automation hands it on: the chat still names the enquiry we wrote about last."""
    payload = {
        "message_ref": str(uuid.uuid4()),
        "thread_ref": str(uuid.uuid4()),
        "provider_message_id": uuid.uuid4().hex,
        "channel": channel,
        "from_address_hash": recipient_hash(channel, address),
        "contact_ref": str(by),
        "deal_ref": str(on),
        "text": "hi again, 15 lids please",
        "received_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
    }
    event = Event(
        event_type=ev.MESSAGE_RECEIVED, aggregate_type="inbound_message", aggregate_id="1", payload=payload
    )
    await dispatch(CrmRuntime(databases, deps, _noop), event)


async def _noop(event: Event) -> None: ...


@pytest.mark.parametrize("buyer_too", [True, False])
@pytest.mark.parametrize("channel", ["telegram", "email"])
async def test_a_deleted_enquiry_is_never_gone_on_with(
    databases: Databases, deps: CrmDeps, channel: Channel, buyer_too: bool
) -> None:
    """The second live round: the chat still named the deleted enquiry, where the AI is off, and the buyer got no
    answer. `buyer_too`: the manager deleted the buyer as well, or only the enquiry."""
    gw, address = CrmGatewayImpl(databases, deps), _address(channel)
    gone = await gw.resolve_deal(channel, address, None)
    old = (await _contact(databases, gone)).id
    async with databases.transaction(CRM) as s:
        await trash.delete(s, "deal", gone, actor=MANAGER, reason="test", now=deps.now())
        if buyer_too:
            await trash.delete(s, "contact", old, actor=MANAGER, reason="test", now=deps.now())

    chat = await gw.deal_of_chat(channel, address, on_thread=gone, current=gone)
    now = await _contact(databases, chat.deal_id)
    assert chat.deal_id != gone and chat.contact_id == now.id and now.deleted_at is None
    assert (now.id == old) is not buyer_too
    assert (await gw.deal_context(chat.deal_id)).ai_enabled

    await _message(databases, deps, channel, address, gone, old)
    async with databases.transaction(CRM) as s:
        heard = select(TimelineEvent.deal_id).where(TimelineEvent.summary == "hi again, 15 lids please")
        where = list((await s.execute(heard)).scalars())
    assert chat.deal_id in where and gone not in where  # our team reads it on the live enquiry


@pytest.mark.parametrize("channel", ["whatsapp", "email"])
async def test_a_website_visitor_gives_the_address_of_a_deleted_buyer(
    databases: Databases, deps: CrmDeps, channel: Channel
) -> None:
    gw, address = CrmGatewayImpl(databases, deps), _address(channel)
    old = await _deleted(databases, deps, channel, address)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(web, RequirementPatch(product_text="8325 container"), AiRole.CONCIERGE)

    patch = ContactPatch(email=address) if channel == "email" else ContactPatch(phone=address)
    await gw.set_contact(web, patch, ROLE)
    now = await _contact(databases, web)
    assert (now.email if channel == "email" else now.phone_e164) == address and now.same_as_id is None
    assert await _let_go(databases, old) == [(address, now.id)]


async def test_the_whatsapp_link_opened_from_a_deleted_buyers_number(
    databases: Databases, deps: CrmDeps
) -> None:
    gw, number = CrmGatewayImpl(databases, deps), new_phone()
    old = await _deleted(databases, deps, "whatsapp", number)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())

    assert (await gw.link_whatsapp(web, number, AiRole.ORCHESTRATOR)).deal_id == web
    now = await _contact(databases, web)
    assert now.whatsapp_e164 == number and await _let_go(databases, old) == [(number, now.id)]


async def test_our_team_gives_a_buyer_the_phone_of_a_deleted_one(databases: Databases, deps: CrmDeps) -> None:
    """Before: "this phone already belongs to another buyer", one nobody could find any more."""
    gw, number, mail = CrmGatewayImpl(databases, deps), new_phone(), _address("email")
    old = await _deleted(databases, deps, "whatsapp", number)
    other = await _deleted(databases, deps, "email", mail)
    deal_id = await gw.resolve_deal("telegram", _address("telegram"), None)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        contact = await deals.contact_of(s, deal)
        assert await identity.edit_identity(s, contact, {"phone": number}, None, MANAGER) == {
            "phone": "added"
        }
        moved = await identity.claim_details(s, contact, {"email": mail}, "it is theirs", MANAGER)
        assert moved == {"email": "added"}
    assert await _let_go(databases, old) == [(number, contact.id)]
    assert await _let_go(databases, other) == [(mail, contact.id)]


async def test_a_deal_entered_by_hand_for_a_deleted_buyers_phone(databases: Databases, deps: CrmDeps) -> None:
    number = new_phone()
    old = await _deleted(databases, deps, "whatsapp", number)
    async with databases.transaction(CRM) as s:
        deal, _ = await deals.create_manual_deal(
            s,
            product_text="8325 container",
            name="Walk In",
            company=None,
            phone=number,
            email=None,
            product_sku=None,
            quantity=None,
            delivery_country=None,
            delivery_city=None,
            actor=MANAGER,
            now=deps.now(),
        )
        assert deal.primary_contact_id != old
