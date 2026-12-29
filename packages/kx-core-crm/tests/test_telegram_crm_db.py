"""#116 (1 Dec, WP-D16 piece 4) against real Postgres: a Telegram buyer is a CRM contact exactly like a WhatsApp
buyer. The first message creates (or finds) the contact by chat id and lands on its deal; the hash automation
shares is the one crm_0028 generates; the quote goes to the chat; a stop said on Telegram stops Telegram; and
anonymising clears the chat id and the WhatsApp profile name."""

from __future__ import annotations

import random
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal as D
from typing import Any

import pytest
from conftest import SALES_ID, SKU, Seed, assign, complete, new_phone
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_flow_db import AI, approve_and_send, outbox

from kx.core import events as ev
from kx.core.contracts import AiRole, ContactPatch, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.events import Event
from kx.core.identity import new_id, recipient_hash
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deals import visitors
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.jobs import CrmRuntime, dispatch
from kx.crm.retention import service as retention

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM


def new_chat() -> str:
    """A private Telegram chat id that is also a valid UAE mobile when written with '+': the same digits on
    WhatsApp must still be another person."""
    return new_phone().removeprefix("+")


async def _noop(_: Event) -> None:
    return None


def _telegram_message(chat: str, text: str) -> Event:
    return Event(
        event_type=ev.MESSAGE_RECEIVED,
        aggregate_type="inbound_message",
        aggregate_id=f"tg-{random.randrange(10**9)}",
        payload={
            "message_ref": str(uuid.uuid4()),
            "thread_ref": str(uuid.uuid4()),
            "channel": "telegram",
            "from_address_hash": recipient_hash("telegram", chat),
            "contact_ref": None,
            "deal_ref": None,
            "text": text,
            "received_at": datetime.now(UTC).isoformat(),
            "provider_message_id": f"{chat}:1",  # Telegram message ids are unique per chat only
        },
    )


async def _contact_of(databases: Databases, deal_id: uuid.UUID) -> m.Contact:
    async with databases.transaction(CRM) as s:
        return await deals.contact_of(s, await deals.get_deal(s, deal_id))


async def test_a_telegram_message_creates_the_contact_and_lands_on_its_deal(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, rt, chat = CrmGatewayImpl(databases, deps), CrmRuntime(databases, deps, publish=_noop), new_chat()
    deal_id = await gw.resolve_deal("telegram", chat, None)
    assert await gw.resolve_deal("telegram", f" {chat} ", None) == deal_id  # one person = one open deal
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        contact = await deals.contact_of(s, deal)
        assert (contact.telegram_chat_id, contact.source, contact.preferred_channel, deal.source) == (
            chat,
            "telegram",
            None,  # 19 Dec (Hamthan): writing on Telegram is no choice of channel; the AI asks
            "telegram",
        )
        assert (contact.phone_e164, contact.whatsapp_e164, contact.email) == (None, None, None)
        assert contact.phone_status == "unknown"  # a chat id says nothing about a phone number
        # the hash Postgres generates (crm_0028) is kx.core.identity's: automation's hash finds the buyer
        assert contact.recipient_hashes == [recipient_hash("telegram", chat)]
        assert await deals.contact_by_recipient_hash(s, recipient_hash("telegram", chat)) is contact
        contact_id = contact.id

    await dispatch(rt, _telegram_message(chat, "Hello"))  # "/start" arrives as "Hello"
    async with databases.transaction(CRM) as s:
        rows = (
            await s.execute(
                select(m.TimelineEvent).where(
                    m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == "message_in"
                )
            )
        ).scalars()
        assert [(r.summary, r.channel, r.contact_id, r.direction) for r in rows] == [
            ("Hello", "telegram", contact_id, "in")
        ]

    # the same digits written as a WhatsApp number are another person (their own hash namespace)
    other = await gw.resolve_deal("whatsapp", f"+{chat}", None)
    assert other != deal_id and (await _contact_of(databases, other)).id != contact_id


async def test_only_a_private_chat_id_fits_and_one_chat_is_one_contact(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    chat = new_chat()
    await CrmGatewayImpl(databases, deps).resolve_deal("telegram", chat, None)
    for bad in ("-1001234567890", chat):  # a group chat id; a second contact for the same chat
        with pytest.raises(IntegrityError):
            async with databases.transaction(CRM) as s:
                s.add(m.Contact(id=new_id(), source="telegram", telegram_chat_id=bad))
                await s.flush()


@pytest.mark.usefixtures("cost_mode")  # the 4 Nov flow helpers of test_flow_db
async def test_a_telegram_buyer_gives_an_email_and_is_quoted_on_telegram(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, chat = CrmGatewayImpl(databases, deps), new_chat()
    deal_id = await gw.resolve_deal("telegram", chat, None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(
            product_sku=SKU,
            quantity=D(50_000),
            needed_by=date(2099, 1, 31),
            delivery_country="ae",
            spec={"lid": "yes"},
        ),
        AI,
    )
    # #116 (2 Dec): to be quoted, a Telegram buyer gives a phone number or an email as well
    telegram = ContactPatch(name="Omar", preferred_channel="telegram")
    await gw.set_contact(deal_id, telegram, AiRole.CONTACT_CAPTURE)
    ctx = await gw.deal_context(deal_id)
    assert ctx.missing_fields == ("contact_phone_or_email", "delivery_place") and ctx.stage is DealStage.NEW
    email = f"{uuid.uuid4().hex[:8]}@buyer.ae"
    await gw.set_contact(deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE)
    await complete(gw, deal_id, "telegram")
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AI)

    approved = await approve_and_send(databases, deps, deal_id)  # consumes the grant like automation
    assert (approved["channel"], approved["to_address"]) == ("telegram", chat)
    async with databases.transaction(CRM) as s:
        grant = await s.get(m.QuoteSendGrant, uuid.UUID(approved["grant_ref"]))
        assert grant is not None and grant.consumed_at is not None
        assert (grant.channel, grant.recipient_hash) == ("telegram", recipient_hash("telegram", chat))


async def test_a_stop_said_on_telegram_stops_telegram_and_the_buyer_moves_to_email(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, chat, email = CrmGatewayImpl(databases, deps), new_chat(), f"{uuid.uuid4().hex[:8]}@buyer.ae"
    deal_id = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE)
    stop: dict[str, Any] = {"reason": None, "decided_by": "test", "actor": AiRole.COMMUNICATION}
    await gw.record_opt_out(
        deal_id, scope="telegram", exact_words="Please use email instead", channel="telegram", **stop
    )
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        contact = await deals.contact_of(s, deal)
        rows = (await s.execute(select(m.Consent).where(m.Consent.contact_id == contact.id))).scalars()
        assert [(r.channel, r.status, r.captured_via) for r in rows] == [("telegram", "revoked", "telegram")]
        assert contact.preferred_channel == "email" and deal.opted_out_at is None  # one channel only
        contact_id = contact.id
    (said,) = await outbox(databases, ev.CONSENT_OPTED_OUT, deal_id)
    assert (said["scope"], said["channel"], said["origin"]) == ("telegram", "telegram", "crm")
    assert set(said["address_hashes"]) == {recipient_hash("telegram", chat), recipient_hash("email", email)}

    await gw.record_opt_out(deal_id, scope="all", exact_words="STOP", channel="telegram", **stop)
    async with databases.transaction(CRM) as s:
        everything = (
            await s.execute(
                select(m.Consent.channel).where(
                    m.Consent.contact_id == contact_id, m.Consent.evidence["scope"].astext == "all"
                )
            )
        ).scalars()
        assert set(everything) == {"whatsapp", "email", "call", "marketing", "telegram"}


async def test_anonymising_a_telegram_buyer_clears_the_chat_and_the_profile_name(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, chat = CrmGatewayImpl(databases, deps), new_chat()
    deal_id = await gw.resolve_deal("telegram", chat, None)
    async with databases.transaction(CRM) as s:
        contact = await deals.contact_of(s, await deals.get_deal(s, deal_id))
        contact.whatsapp_profile_name = "Omar on WhatsApp"
        await retention.anonymise_contact(s, contact, "buyer_request", deps.now())
        contact_id = contact.id
    async with databases.transaction(CRM) as s:
        c = await s.get(m.Contact, contact_id)
        assert c is not None and c.anonymised_at is not None
        assert c.telegram_chat_id is None and c.whatsapp_profile_name is None and not c.recipient_hashes
        assert await deals.contact_by_recipient_hash(s, recipient_hash("telegram", chat)) is None
        gone = (
            await s.execute(
                select(m.OutboxEvent.payload).where(
                    m.OutboxEvent.event_type == ev.CONTACT_ANONYMISED,
                    m.OutboxEvent.aggregate_id == str(contact_id),
                )
            )
        ).scalar_one()
    # automation and the agents purge their copies by this hash and keep it as the stop
    assert gone["recipient_hashes"] == [recipient_hash("telegram", chat)]


async def test_a_telegram_buyer_who_types_a_known_buyers_details_is_shown_under_them(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """28 Dec (Hamthan): typed details prove nothing, also on Telegram: staff read the deal under the known
    buyer, the chat stays on its own record. A colleague who knows better joins the two; then the chat moves too,
    and the buyer's next Telegram message finds them (one person = one record)."""
    gw, phone, email, chat = (
        CrmGatewayImpl(databases, deps),
        new_phone(),
        f"{uuid.uuid4().hex[:8]}@buyer.ae",
        new_chat(),
    )
    known = await gw.resolve_deal("whatsapp", phone, None)
    await gw.set_contact(known, ContactPatch(name="Real Buyer", email=email), AiRole.CONTACT_CAPTURE)
    tg = await gw.resolve_deal("telegram", chat, None)
    stub_id = (await _contact_of(databases, tg)).id
    await gw.set_contact(tg, ContactPatch(name="Omar", phone=phone, email=email), AiRole.CONTACT_CAPTURE)
    async with databases.transaction(CRM) as s:
        stub = await deals.contact_of(s, await deals.get_deal(s, tg))
        assert (stub.id, stub.telegram_chat_id, stub.same_as_why) == (stub_id, chat, "typed")
        await visitors.same_buyer(s, stub, None, Actor.system("test"))
    async with databases.transaction(CRM) as s:
        buyer = await deals.contact_of(s, await deals.get_deal(s, tg))
        assert buyer.id == (await deals.contact_of(s, await deals.get_deal(s, known))).id != stub_id
        assert (buyer.full_name, buyer.telegram_chat_id) == ("Real Buyer", chat)
        assert recipient_hash("telegram", chat) in (buyer.recipient_hashes or [])
        stub = await s.get(m.Contact, stub_id)
        assert stub is not None and stub.telegram_chat_id is None
    assert await gw.resolve_deal("telegram", chat, None) == tg  # the known buyer's newest open deal
