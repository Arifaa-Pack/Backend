"""19 Dec (Hamthan, after his live Telegram test): the preferred channel comes only from the buyer's words ("not
like tapping but user says Telegram; if he isn't saying anything then we have to ask"), and an approved quotation
sent on a chat is also copied by email when the email is surely the buyer's ("this rule only for the email
channel, not for Telegram or WhatsApp")."""

from __future__ import annotations

import uuid

import pytest
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox

from kx.core import events as ev
from kx.core.contracts import AiRole, ContactPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
ROLE = AiRole.ORCHESTRATOR


def _chat() -> str:
    return str(uuid.uuid4().int)[:10]


async def _contact_id(databases: Databases, deal_id: uuid.UUID) -> uuid.UUID:
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None and deal.primary_contact_id is not None
        return deal.primary_contact_id


async def test_writing_on_a_chat_or_tapping_a_link_chooses_no_channel(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    first = await gw.resolve_deal("telegram", _chat(), None)  # a new buyer's first Telegram message
    assert (await gw.deal_context(first)).contact.preferred_channel is None
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.link_telegram(web, _chat(), ROLE)  # the website buyer taps "continue on Telegram"
    assert (await gw.deal_context(web)).contact.preferred_channel is None
    # the buyer says it ("send everything on Telegram"): the AI saves their words
    await gw.set_contact(web, ContactPatch(preferred_channel="telegram"), AiRole.CONTACT_CAPTURE)
    assert (await gw.deal_context(web)).contact.preferred_channel == "telegram"


async def _wrote_by_email(databases: Databases, deal_id: uuid.UUID, email: str) -> None:
    """The buyer's email reached us from this address (automation records it after the sender checks)."""
    contact_id = await _contact_id(databases, deal_id)
    async with databases.transaction(CRM) as s:
        contact = await s.get(m.Contact, contact_id)
        assert contact is not None
        contact.email = email
        s.add(
            m.TimelineEvent(
                deal_id=deal_id,
                contact_id=contact_id,
                kind="message_in",
                channel="email",
                direction="in",
                summary="Please send the quotation here as well.",
                actor_type="buyer",
            )
        )


async def test_an_approved_quote_is_copied_to_the_email_the_buyer_wrote_from(
    databases: Databases, deps: CrmDeps
) -> None:
    email = f"buyer-{uuid.uuid4().hex[:8]}@example.com"
    deal_id = await sara_deal(databases, deps)
    await _wrote_by_email(databases, deal_id, email)
    approved = await approve_and_send(databases, deps, deal_id, SARA)
    assert approved["channel"] == "whatsapp"  # the chat keeps the quotation
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)
    assert (copy["channel"], copy["to_address"]) == ("email", email)
    assert copy["pdf_s3_key"] == approved["pdf_s3_key"]  # the same quotation


async def test_no_email_copy_to_a_typed_email_or_after_an_email_stop(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    typed = await sara_deal(databases, deps)  # an address only typed in the chat: not proven theirs
    await gw.set_contact(
        typed, ContactPatch(email=f"t-{uuid.uuid4().hex[:8]}@example.com"), AiRole.CONTACT_CAPTURE
    )
    await approve_and_send(databases, deps, typed, SARA)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, typed) == []

    stopped = await sara_deal(databases, deps)  # theirs, but they said stop on email (§8.1, #147)
    await _wrote_by_email(databases, stopped, f"s-{uuid.uuid4().hex[:8]}@example.com")
    async with databases.transaction(CRM) as s:
        s.add(
            m.Consent(
                contact_id=await _contact_id(databases, stopped),
                channel="email",
                status="revoked",
                wording="STOP",
                evidence={"source": "test"},
                captured_via="email",
            )
        )
    await approve_and_send(databases, deps, stopped, SARA)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, stopped) == []
