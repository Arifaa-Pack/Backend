"""19 Dec (Hamthan, after his live Telegram test): the preferred channel comes only from the buyer's words ("not
like tapping but user says Telegram; if he isn't saying anything then we have to ask"), and an approved quotation
sent on a chat is also copied by email when the email is surely the buyer's ("this rule only for the email
channel, not for Telegram or WhatsApp")."""

from __future__ import annotations

import uuid

import pytest
from conftest import LIST_SKU
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox

from kx.core import events as ev
from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import identity
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import service as quotes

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


async def _typed_email(databases: Databases, deps: CrmDeps) -> tuple[uuid.UUID, str]:
    """A deal whose buyer typed an email in the chat and has not confirmed it."""
    deal_id = await sara_deal(databases, deps)
    email = f"t-{uuid.uuid4().hex[:8]}@example.com"
    await CrmGatewayImpl(databases, deps).set_contact(
        deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE
    )
    return deal_id, email


async def test_the_email_gets_the_quotation_only_once_the_buyer_confirmed_it(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec (#406, Hamthan): "email always gets the double confirmation, after that we send"."""
    gw = CrmGatewayImpl(databases, deps)
    before, email = await _typed_email(databases, deps)  # the usual order: confirmed, then the quotation
    assert ("email", email) in (await gw.contact_check(before, AiRole.CONTACT_CAPTURE)).details
    await gw.confirm_contact(before, (), AiRole.CONTACT_CAPTURE)
    approved = await approve_and_send(databases, deps, before, SARA)
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, before)
    assert approved["channel"] == "whatsapp" and (copy["channel"], copy["to_address"]) == ("email", email)

    late, email = await _typed_email(databases, deps)  # the quotation first: it stays in the chat
    approved = await approve_and_send(databases, deps, late, SARA)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, late) == []
    await gw.contact_check(late, AiRole.CONTACT_CAPTURE)
    await gw.confirm_contact(late, (), AiRole.CONTACT_CAPTURE)  # and their yes sends it
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, late)
    assert (copy["to_address"], copy["pdf_s3_key"]) == (email, approved["pdf_s3_key"])
    await gw.confirm_contact(late, (), AiRole.CONTACT_CAPTURE)  # a second yes sends nothing more
    assert len(await outbox(databases, ev.QUOTE_RESEND_REQUESTED, late)) == 1


async def test_an_email_the_buyer_calls_wrong_never_gets_the_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id, _ = await _typed_email(databases, deps)
    await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)
    await gw.confirm_contact(deal_id, ("email",), AiRole.CONTACT_CAPTURE)
    await approve_and_send(databases, deps, deal_id, SARA)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id) == []


async def test_a_website_chat_never_redirects_a_saved_buyers_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    """28 Dec (Hamthan, fix.md 3): somebody starts a website chat and sends the link to a real buyer, who opens
    it and has ordered before. An email typed in that chat, and "send it by email", change nothing about where
    this buyer's quotations go; what we hold of theirs is not shown there either."""
    gw, visit, chat = CrmGatewayImpl(databases, deps), uuid.uuid4(), _chat()
    known = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(known, ContactPatch(name="Sophina"), AiRole.CONTACT_CAPTURE)
    await gw.update_requirement(known, RequirementPatch(product_text="foil", delivery_country="AE"), ROLE)
    web = await gw.resolve_deal("web_chat", None, visit)
    await gw.link_telegram(web, chat, ROLE)
    assert await gw.answer_known(web, "yes", ROLE)

    site = gw.for_visit(visit)
    typed = f"{uuid.uuid4().hex[:8]}@example.com"
    await site.set_contact(web, ContactPatch(email=typed, preferred_channel="email"), AiRole.CONTACT_CAPTURE)
    assert await site.quote_by_email_too(web, ROLE) == "team_checks"
    seen = (await site.deal_context(web)).contact
    assert (seen.guest, seen.name, seen.quote_channel) == (True, None, "telegram")
    async with databases.transaction(CRM) as s:
        buyer = await deals.contact_of(s, await deals.get_deal(s, web))
        assert (buyer.full_name, buyer.preferred_channel) == ("Sophina", None)
        assert not await identity.email_trusted(s, buyer)


async def test_asked_for_by_email_shows_the_unconfirmed_address_once_more(
    databases: Databases, deps: CrmDeps
) -> None:
    """The buyer passed over the check and later says "send it to my email too": the address is shown again
    (the check never repeats itself otherwise), and nothing goes to it before their yes."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id, email = await _typed_email(databases, deps)
    await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)
    assert (await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)).details == ()  # never twice
    assert await gw.quote_by_email_too(deal_id, ROLE) == "unconfirmed"
    assert (await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)).details == (("email", email),)


async def test_a_confirmed_email_waits_for_the_version_being_approved(
    databases: Databases, deps: CrmDeps
) -> None:
    """A new version is with the approver when the buyer confirms: the old one is not emailed any more."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id, _ = await _typed_email(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    async with databases.transaction(CRM) as s:
        edits = quotes.QuoteEdits(delivery_time_text="By 9 January 2027")
        await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))
    await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)
    await gw.confirm_contact(deal_id, (), AiRole.CONTACT_CAPTURE)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id) == []


async def test_no_email_copy_after_an_email_stop(databases: Databases, deps: CrmDeps) -> None:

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


async def test_opening_the_telegram_link_late_brings_the_approved_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec (live check): "on Telegram once you open the link, until then by email" was said, the link was
    opened after the approval, and nothing came to Telegram."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id, _ = await _typed_email(databases, deps)
    await gw.set_contact(deal_id, ContactPatch(preferred_channel="telegram"), AiRole.CONTACT_CAPTURE)
    await approve_and_send(databases, deps, deal_id, SARA)
    chat = _chat()
    await gw.link_telegram(deal_id, chat, ROLE)
    (sent,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)
    assert (sent["channel"], sent["to_address"], sent["why"]) == ("telegram", chat, "telegram_linked")
    assert sent["pdf_s3_key"] and sent["kind"] == "quote"
    await gw.link_telegram(deal_id, chat, ROLE)  # the link opened again: never twice
    assert len(await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)) == 1


async def test_a_link_of_another_order_never_brings_this_orders_prices(
    databases: Databases, deps: CrmDeps
) -> None:
    """Whoever typed a saved buyer's email and opens their own link never gets the quotation of that buyer's
    order: they stay a visitor of their own (28 Dec)."""
    gw = CrmGatewayImpl(databases, deps)
    quoted, email = await _typed_email(databases, deps)
    await gw.set_contact(quoted, ContactPatch(preferred_channel="telegram"), AiRole.CONTACT_CAPTURE)
    await approve_and_send(databases, deps, quoted, SARA)
    visit = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(visit, ContactPatch(name="Lena", email=email), AiRole.CONTACT_CAPTURE)
    assert await _contact_id(databases, visit) != await _contact_id(databases, quoted)
    await gw.link_telegram(visit, _chat(), ROLE)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, quoted) == []


async def test_a_late_link_sends_nothing_to_a_buyer_who_chose_another_channel(
    databases: Databases, deps: CrmDeps
) -> None:
    """19 Dec: tapping the link chooses no channel; only their words do."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id, _ = await _typed_email(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.link_telegram(deal_id, _chat(), ROLE)
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id) == []


async def test_a_line_saved_by_its_item_alone_has_a_name(databases: Databases, deps: CrmDeps) -> None:
    """27 Dec (live check): the lid, saved by its item code, read "a product x 12 units" in the buyer's own
    list; and the AI sees the item's own name, so a container is never said to include its lid."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(deal_id, RequirementPatch(product_sku=LIST_SKU), ROLE)
    (line,) = (await gw.deal_context(deal_id)).requirements
    assert line.item_name and line.product_text == line.item_name
