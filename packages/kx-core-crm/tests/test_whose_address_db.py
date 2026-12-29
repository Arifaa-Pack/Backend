"""29 Dec (the review of fix.md 1-3) on real Postgres: what somebody types on the website has the rights of that
website chat and nothing more, also after the chat was joined to a saved buyer.

Sophina is the saved buyer; Mallory knows her number and email and starts website chats."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import SALES_ID, assign, ensure_seed, new_phone
from sqlalchemy import select
from test_flow_db import outbox
from test_who_a_visitor_is_db import AI, CRM, _buyer, _chat, _email, _notes, _saved, _visit

from kx.core import events as ev
from kx.core.contracts import ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.event_payloads import OptedOut
from kx.core.events import Event
from kx.core.identity import recipient_hash
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.stops import stopped_channels
from kx.crm.deals import visitors
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.jobs import CrmRuntime, dispatch
from kx.crm.retention import service as retention

pytestmark = pytest.mark.db
FOIL = "Foil roll 60 kg"
COLLEAGUE = Actor("user", str(SALES_ID))


async def _noop(event: Event) -> None: ...


async def _writes(
    databases: Databases,
    deps: CrmDeps,
    channel: str,
    address: str,
    *,
    on: uuid.UUID | None = None,
    said_to: uuid.UUID | None = None,
    text: str = "I accept",
) -> None:
    """A buyer's message as automation hands it on: `on` / `said_to`: the enquiry and the record our last message
    to that address was about."""
    payload = {
        "message_ref": str(uuid.uuid4()),
        "thread_ref": str(uuid.uuid4()),
        "channel": channel,
        "from_address_hash": recipient_hash(channel, address),  # type: ignore[arg-type]
        "contact_ref": str(said_to) if said_to else None,
        "deal_ref": str(on) if on else None,
        "text": text,
        "received_at": datetime.now(UTC).isoformat(),
        "provider_message_id": f"m-{uuid.uuid4()}",
    }
    event = Event(
        event_type=ev.MESSAGE_RECEIVED,
        aggregate_type="inbound_message",
        aggregate_id=payload["message_ref"] or "",
        payload=payload,
    )
    await dispatch(CrmRuntime(databases, deps, publish=_noop), event)


async def _known(gw: CrmGatewayImpl, phone: str, *, name: str = "Sophina") -> uuid.UUID:
    """A buyer who writes to us on WhatsApp from `phone`, with a foil enquiry."""
    deal = await gw.resolve_deal("whatsapp", phone, None)
    await gw.set_contact(deal, ContactPatch(name=name), AI)
    await gw.update_requirement(deal, RequirementPatch(product_text=FOIL), AI)
    return deal


async def _joined(gw: CrmGatewayImpl, chat: str, **typed: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A website chat whose link the saved buyer of `chat` opened, who said yes: (its visit, its enquiry)."""
    visit, web = await _visit(gw, product="Paper cups")
    if typed:
        await gw.for_visit(visit).set_contact(web, ContactPatch(**typed), AI)
    assert (await gw.link_telegram(web, chat, AI)).ask_known
    assert await gw.answer_known(web, "yes", AI)
    return visit, web


async def _on_telegram(gw: CrmGatewayImpl, chat: str, *, name: str = "Sophina") -> uuid.UUID:
    """A buyer known only by their Telegram account: no phone, no email."""
    deal = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(deal, ContactPatch(name=name), AI)
    await gw.update_requirement(
        deal, RequirementPatch(product_text=FOIL, delivery_country="AE", delivery_city="Dubai"), AI
    )
    return deal


# ---------------------------------------------------------------- knowing a number makes nobody the buyer
async def test_a_yes_about_my_other_chat_never_leads_to_the_buyer_i_typed(
    databases: Databases, deps: CrmDeps
) -> None:
    """Two website chats opened from Mallory's own Telegram account: the bot asks about the first one. She types
    Sophina's number in the first chat, then says yes to the question."""
    gw, phone, account = CrmGatewayImpl(databases, deps), new_phone(), _chat()
    hers = await _known(gw, phone)
    visit, first = await _visit(gw, product="Paper cups")
    await gw.link_telegram(first, account, AI)
    _, second = await _visit(gw, product="Straws")
    assert (await gw.link_telegram(second, account, AI)).ask_known
    await gw.for_visit(visit).set_contact(first, ContactPatch(phone=phone), AI)
    assert (await _buyer(databases, first)).same_as_why == "typed"

    await gw.answer_known(second, "yes", AI)

    sophina = await _buyer(databases, hers)
    assert (await _buyer(databases, second)).id not in (sophina.id,)
    assert sophina.telegram_chat_id is None
    assert all(FOIL not in e.products for e in (await gw.buyer_enquiries(second)).earlier)


async def test_the_question_ends_when_the_first_visitor_turns_out_to_be_somebody(
    databases: Databases, deps: CrmDeps
) -> None:
    """The same, and Sophina happens to write from her number before the yes: the first enquiry is hers now, and
    the open question is not about her."""
    gw, phone, account = CrmGatewayImpl(databases, deps), new_phone(), _chat()
    hers = await _known(gw, phone)
    visit, first = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(first, ContactPatch(name="Mallory"), AI)
    await gw.link_telegram(first, account, AI)
    _, second = await _visit(gw, product="Straws")
    assert (await gw.link_telegram(second, account, AI)).ask_known
    await gw.for_visit(visit).set_contact(first, ContactPatch(phone=phone), AI)
    await _writes(databases, deps, "whatsapp", phone, on=first)
    assert (await _buyer(databases, first)).id == (await _buyer(databases, hers)).id

    assert not await gw.answer_known(second, "yes", AI)
    assert (await _buyer(databases, second)).id != (await _buyer(databases, hers)).id


async def test_a_second_link_from_the_same_account_is_about_the_saved_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """Sophina opens the links of two website chats before she answers: the question is about her both times, and
    her own link brings the chat back to her."""
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    hers, _ = await _saved(gw, account)
    _, first = await _visit(gw, product="Paper cups")
    _, second = await _visit(gw, product="Straws")
    assert (await gw.link_telegram(first, account, AI)).ask_known
    assert (await gw.link_telegram(second, account, AI)).ask_known
    sophina = await _buyer(databases, hers)
    assert (await _buyer(databases, second)).same_as_id == sophina.id
    assert await gw.answer_known(second, "yes", AI)
    assert (await _buyer(databases, second)).id == sophina.id
    assert (await _buyer(databases, second)).telegram_chat_id == account

    _, third = await _visit(gw, product="Lids")
    await gw.link_telegram(third, account, AI)  # asked, not answered
    back = await gw.link_telegram(hers, account, AI)
    assert (back.outcome, back.ask_known) == ("linked", False)
    assert (await _buyer(databases, hers)).telegram_chat_id == account
    assert (await _buyer(databases, third)).telegram_chat_id is None


# ---------------------------------------------------------------- her messages stay hers
async def test_her_message_never_lands_on_the_enquiry_of_whoever_typed_her_number(
    databases: Databases, deps: CrmDeps
) -> None:
    """Our summary for Omar's enquiry went to the number he typed, Sophina's, so the chat names his enquiry. He
    has an account of his own, so he is not her: her "I accept" goes on with her own enquiry."""
    gw, phone = CrmGatewayImpl(databases, deps), new_phone()
    hers = await _known(gw, phone)
    visit, his = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(his, ContactPatch(name="Omar", phone=phone), AI)
    await gw.link_telegram(his, _chat(), AI)
    omar, sophina = await _buyer(databases, his), await _buyer(databases, hers)
    assert omar.id != sophina.id

    found = await gw.deal_of_chat("whatsapp", phone, on_thread=his)
    assert (found.deal_id, found.contact_id, found.visit) == (hers, sophina.id, None)
    await _writes(databases, deps, "whatsapp", phone, on=his, said_to=omar.id)
    assert "I accept" in await _notes(databases, hers)
    assert "I accept" not in await _notes(databases, his)


async def test_her_answer_to_what_she_typed_on_the_website_keeps_that_enquiry(
    databases: Databases, deps: CrmDeps
) -> None:
    """The honest case: she typed her own number on the website, and answers our summary from it."""
    gw, phone = CrmGatewayImpl(databases, deps), new_phone()
    hers = await _known(gw, phone)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(phone=phone), AI)
    found = await gw.deal_of_chat("whatsapp", phone, on_thread=web)
    assert (found.deal_id, found.visit) == (web, None)
    assert (await _buyer(databases, web)).id == (await _buyer(databases, hers)).id == found.contact_id


async def test_a_message_from_a_number_nobody_has_keeps_the_chats_enquiry(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    _, web = await _visit(gw, product="Paper cups")
    assert (await gw.deal_of_chat("whatsapp", new_phone(), on_thread=web)).deal_id == web


async def test_a_number_that_moved_to_another_buyer_takes_its_chat_along(
    databases: Databases, deps: CrmDeps
) -> None:
    """ "These details now belong to a new buyer": the chat still named the old buyer's enquiry."""
    gw, phone = CrmGatewayImpl(databases, deps), new_phone()
    old = await _known(gw, phone)
    new, _ = await _saved(gw, _chat(), name="Omar")
    async with databases.transaction(CRM) as s:
        before = await s.get(m.Contact, (await _buyer(databases, old)).id)
        after = await s.get(m.Contact, (await _buyer(databases, new)).id)
        assert before is not None and after is not None
        before.phone_e164 = before.whatsapp_e164 = None
        await s.flush()
        after.phone_e164 = phone
    assert (await gw.deal_of_chat("whatsapp", phone, on_thread=old)).deal_id == new


# ---------------------------------------------------------------- an address typed in a joined website chat
async def test_whoever_writes_from_it_sees_that_website_chat_only(
    databases: Databases, deps: CrmDeps
) -> None:
    """Mallory types her own number, sends the link to Sophina, who says yes on Telegram. Then Mallory writes from
    that number: she goes on with her website enquiry, and Sophina's name, prices and enquiries stay unknown."""
    gw, account, number = CrmGatewayImpl(databases, deps), _chat(), new_phone()
    hers = await _on_telegram(gw, account)
    visit, web = await _joined(gw, account, phone=number)

    found = await gw.deal_of_chat("whatsapp", number, on_thread=None)
    assert (found.deal_id, found.visit) == (web, visit)
    assert found.contact_id != (await _buyer(databases, hers)).id
    seen = await gw.for_visit(visit).deal_context(found.deal_id)
    assert (seen.contact.guest, seen.contact.name, seen.other_open_deals) == (True, None, ())
    assert (await gw.deal_of_chat("whatsapp", number, on_thread=hers)).deal_id == web  # never hers

    await _writes(databases, deps, "whatsapp", number, text="hello again")
    assert "hello again" in await _notes(databases, web)
    assert (await _buyer(databases, hers)).phone_status != "verified"  # it proves nothing about Sophina


async def test_a_detail_typed_there_never_becomes_where_her_quotations_go(
    databases: Databases, deps: CrmDeps
) -> None:
    """Two messages in the website chat ("my email is ...", "send it by email") redirected every quotation."""
    gw, account, email = CrmGatewayImpl(databases, deps), _chat(), _email()
    hers = await _on_telegram(gw, account)
    visit, web = await _joined(gw, account)
    site = gw.for_visit(visit)
    typed = await site.set_contact(web, ContactPatch(email=email), AI)
    await site.set_contact(web, ContactPatch(preferred_channel="email"), AI)

    sophina = await _buyer(databases, hers)
    assert (sophina.email, sophina.preferred_channel) == (None, None)
    assert (await gw.deal_context(hers)).contact.quote_channel == "telegram"
    assert typed.email == "saved"  # the website chat is not asked for it again
    assert (await site.deal_context(web)).contact.has_email
    assert f"The website chat gave the email {email}" in await _notes(databases, web)


async def test_she_confirms_it_in_her_own_chat(databases: Databases, deps: CrmDeps) -> None:
    gw, account, email = CrmGatewayImpl(databases, deps), _chat(), _email()
    hers = await _on_telegram(gw, account)
    await _joined(gw, account, email=email)
    assert (await _buyer(databases, hers)).email is None
    assert (await gw.deal_context(hers)).contact.has_email  # not asked for a second time
    shown = dict((await gw.contact_check(hers, AI)).details)
    assert shown["email"] == email
    await gw.confirm_contact(hers, (), AI)
    assert (await _buyer(databases, hers)).email == email
    assert "is on their record now" in await _notes(databases, hers)
    assert (await gw.deal_of_chat("email", email, on_thread=None)).visit is None  # hers from here on


async def test_a_no_in_her_own_chat_ends_it(databases: Databases, deps: CrmDeps) -> None:
    gw, account, email = CrmGatewayImpl(databases, deps), _chat(), _email()
    hers = await _on_telegram(gw, account)
    await _joined(gw, account, email=email)
    assert (await gw.contact_check(hers, AI)).details
    await gw.confirm_contact(hers, ("email",), AI)
    sophina = await _buyer(databases, hers)
    assert sophina.email is None and not (await gw.deal_context(hers)).contact.has_email


async def test_what_they_wrote_from_is_theirs_at_once(databases: Databases, deps: CrmDeps) -> None:
    """She had answered from the number on WhatsApp before she typed her saved email: nothing to confirm."""
    gw, account, number = CrmGatewayImpl(databases, deps), _chat(), new_phone()
    hers, email = await _saved(gw, account)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(phone=number), AI)
    await _writes(databases, deps, "whatsapp", number, on=web, text="hi")
    await gw.for_visit(visit).set_contact(web, ContactPatch(email=email), AI)
    await gw.link_telegram(web, account, AI)
    sophina = await _buyer(databases, hers)
    assert (await _buyer(databases, web)).id == sophina.id
    assert (sophina.phone_e164, sophina.phone_status) == (number, "verified")


async def test_the_website_never_writes_on_her_record_with_the_answer(
    databases: Databases, deps: CrmDeps
) -> None:
    """The bot has just asked Sophina; meanwhile the website chat types her number and another email. The two are
    one buyer (her account opened the link of a chat that knows her number), the email is still only typed."""
    gw, account, phone, other = CrmGatewayImpl(databases, deps), _chat(), new_phone(), _email()
    hers = await _on_telegram(gw, account)
    await gw.set_contact(hers, ContactPatch(phone=phone), AI)
    visit, web = await _visit(gw, product="Paper cups")
    assert (await gw.link_telegram(web, account, AI)).ask_known
    await gw.for_visit(visit).set_contact(web, ContactPatch(phone=phone, email=other), AI)
    sophina = await _buyer(databases, hers)
    assert (await _buyer(databases, web)).id == sophina.id
    assert sophina.email is None


# ---------------------------------------------------------------- stops
async def test_her_stop_counts_for_her(databases: Databases, deps: CrmDeps) -> None:
    """The unsubscribe link of an email that went to the address Omar had typed: hers."""
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    hers, email = await _saved(gw, account)
    visit, his = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(his, ContactPatch(name="Omar", email=email), AI)
    await gw.link_telegram(his, _chat(), AI)
    omar, sophina = await _buyer(databases, his), await _buyer(databases, hers)
    stop = OptedOut(
        contact_ref=omar.id,
        deal_ref=his,
        address_hashes=(recipient_hash("email", email),),
        scope="email",
        source="unsubscribe_link",
        channel="email",
        decided_by="link",
        at=datetime.now(UTC),
    )
    event = Event(
        event_type=ev.CONSENT_OPTED_OUT,
        aggregate_type="deal",
        aggregate_id=str(his),
        payload=stop.model_dump(mode="json"),
    )
    await dispatch(CrmRuntime(databases, deps, publish=_noop), event)
    async with databases.transaction(CRM) as s:
        assert "email" in await stopped_channels(s, sophina.id)
        assert "email" not in await stopped_channels(s, omar.id)
    assert "Buyer stopped our e-mails" in await _notes(databases, hers)
    assert "Buyer stopped our e-mails" not in await _notes(databases, his)


async def test_a_stop_said_before_the_join_stays_a_stop(databases: Databases, deps: CrmDeps) -> None:
    """She stopped Telegram while the chat was on the visitor's enquiry, and a colleague joins the two."""
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    hers = await _known(gw, new_phone())
    _, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, account, AI)
    assert await gw.record_opt_out(
        web,
        scope="telegram",
        exact_words="no more",
        reason=None,
        decided_by="ai",
        actor=AI,
        channel="telegram",
    )
    async with databases.transaction(CRM) as s:
        visitor = await s.get(m.Contact, (await _buyer(databases, web)).id)
        sophina = await s.get(m.Contact, (await _buyer(databases, hers)).id)
        assert visitor is not None and sophina is not None
        await visitors.join(s, visitor, sophina, Actor.system("test"))
        assert sophina.telegram_chat_id == account
        assert await stopped_channels(s, sophina.id) == {"telegram"}


async def test_a_stop_from_a_number_typed_in_a_joined_chat_is_that_numbers_only(
    databases: Databases, deps: CrmDeps
) -> None:
    await ensure_seed(databases)
    gw, account, number = CrmGatewayImpl(databases, deps), _chat(), new_phone()
    hers = await _on_telegram(gw, account)
    visit, web = await _joined(gw, account, phone=number)
    await assign(databases, web, SALES_ID)
    assert await gw.for_visit(visit).record_opt_out(
        web, scope="all", exact_words="stop", reason=None, decided_by="ai", actor=AI, channel="whatsapp"
    )
    (stop,) = await outbox(databases, ev.CONSENT_OPTED_OUT, web)
    assert (stop["scope"], stop["address_hashes"]) == ("whatsapp", [recipient_hash("whatsapp", number)])
    async with databases.transaction(CRM) as s:
        assert not await stopped_channels(s, (await _buyer(databases, hers)).id)
        deal = await s.get(m.Deal, web)
        assert deal is not None and deal.opted_out_at is None and deal.ai_enabled


async def test_a_stop_for_everything_reaches_every_proven_address(
    databases: Databases, deps: CrmDeps
) -> None:
    """Another number she wrote from, known from a chat that a colleague joined to her."""
    await ensure_seed(databases)
    gw, number, main = CrmGatewayImpl(databases, deps), new_phone(), new_phone()
    hers = await _known(gw, main)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(phone=number), AI)
    async with databases.transaction(CRM) as s:
        visitor = await s.get(m.Contact, (await _buyer(databases, web)).id)
        sophina = await s.get(m.Contact, (await _buyer(databases, hers)).id)
        assert visitor is not None and sophina is not None
        await visitors.join(s, visitor, sophina, COLLEAGUE)
    assert (
        await gw.deal_of_chat("whatsapp", number, on_thread=None)
    ).visit is None  # the colleague knows them
    await gw.record_opt_out(
        hers,
        scope="all",
        exact_words="stop everything",
        reason=None,
        decided_by="ai",
        actor=AI,
        channel="whatsapp",
    )
    (stop,) = await outbox(databases, ev.CONSENT_OPTED_OUT, hers)
    assert set(stop["address_hashes"]) == {recipient_hash("whatsapp", n) for n in (main, number)}


# ---------------------------------------------------------------- joined, and apart again
async def test_the_buyers_first_website_chat_does_not_see_what_joins_later(
    databases: Databases, deps: CrmDeps
) -> None:
    """The buyer's record began as Eddie's website chat, whose link Sophina opened. What she asks for in a chat of
    her own later is not for Eddie's browser."""
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    first_visit, first = await _visit(gw, product="Paper cups")
    await gw.link_telegram(first, account, AI)
    before = (await gw.for_visit(first_visit).deal_context(first)).contact
    assert not before.guest
    second_visit, second = await _joined(gw, account)

    assert (await _buyer(databases, first)).id == (await _buyer(databases, second)).id
    seen = await gw.for_visit(first_visit).deal_context(first)
    assert (seen.contact.guest, seen.other_open_deals) == (True, ())
    assert await gw.resolve_deal("web_chat", None, first_visit) == first
    assert await gw.resolve_deal("web_chat", None, second_visit) == second
    assert (await gw.deal_context(first)).other_open_deals  # their own Telegram chat sees both


async def test_a_hi_to_the_bot_before_the_link_changes_nothing_for_the_website_chat(
    databases: Databases, deps: CrmDeps
) -> None:
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    await gw.resolve_deal("telegram", account, None)
    visit, web = await _visit(gw, product="Paper cups")
    await gw.link_telegram(web, account, AI)
    assert not (await gw.for_visit(visit).deal_context(web)).contact.guest


async def test_not_the_same_buyer_takes_back_what_the_join_copied(
    databases: Databases, deps: CrmDeps
) -> None:
    """A colleague joined Eddie to Sophina by mistake: his number and channel filled what her record lacked. Before
    29 Dec the undo left them with her, and took them off Eddie as "the saved buyer's"."""
    gw, account, number, mail = CrmGatewayImpl(databases, deps), _chat(), new_phone(), _email()
    hers = await _on_telegram(gw, account)
    visit, web = await _visit(gw, product="Paper cups")
    patch = ContactPatch(name="Eddie", phone=number, email=mail, preferred_channel="email")
    await gw.for_visit(visit).set_contact(web, patch, AI)
    async with databases.transaction(CRM) as s:
        eddie = await s.get(m.Contact, (await _buyer(databases, web)).id)
        sophina = await s.get(m.Contact, (await _buyer(databases, hers)).id)
        assert eddie is not None and sophina is not None
        await visitors.join(s, eddie, sophina, COLLEAGUE)
        assert (sophina.phone_e164, sophina.email, sophina.preferred_channel) == (number, mail, "email")
    async with databases.transaction(CRM) as s:
        eddie = await s.get(m.Contact, eddie.id)
        assert eddie is not None
        assert await visitors.not_the_same(s, eddie, COLLEAGUE) == []
    eddie, sophina = await _buyer(databases, web), await _buyer(databases, hers)
    assert (eddie.full_name, eddie.phone_e164, eddie.email, eddie.same_as_id) == ("Eddie", number, mail, None)
    assert (sophina.phone_e164, sophina.email, sophina.preferred_channel) == (None, None, None)
    assert sophina.telegram_chat_id == account


async def test_apart_again_when_somebody_else_has_the_number_by_now(
    databases: Databases, deps: CrmDeps
) -> None:
    """The database keeps a number on one buyer: the button must not fail, the record is read under that buyer."""
    gw, number = CrmGatewayImpl(databases, deps), new_phone()
    _, email = await _saved(gw, _chat())
    visit, web = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(web, ContactPatch(name="Eddie", phone=number, email=email), AI)
    other_visit, other = await _visit(gw, product="Straws")
    await gw.for_visit(other_visit).set_contact(other, ContactPatch(phone=number), AI)
    async with databases.transaction(CRM) as s:
        eddie = await s.get(m.Contact, (await _buyer(databases, web)).id)
        assert eddie is not None and eddie.same_as_why == "typed"
        await visitors.not_the_same(s, eddie, COLLEAGUE)
        assert (eddie.same_as_id, eddie.same_as_why) == ((await _buyer(databases, other)).id, "typed")


# ---------------------------------------------------------------- deleting one buyer
async def test_deleting_a_buyer_never_touches_another_one_who_typed_their_email(
    databases: Databases, deps: CrmDeps
) -> None:
    """Omar has a Telegram account of his own and once typed Sophina's email. Her deletion hides and erases hers,
    and what she typed on the website; Omar only lets go of her email."""
    await ensure_seed(databases)
    gw, account = CrmGatewayImpl(databases, deps), _chat()
    hers, email = await _saved(gw, account)
    visit, his = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(his, ContactPatch(name="Omar", email=email), AI)
    his_account = _chat()
    await gw.link_telegram(his, his_account, AI)
    assert (await _buyer(databases, his)).same_as_why == "typed"
    await gw.record_opt_out(
        hers,
        scope="all",
        exact_words="delete my data",
        reason=None,
        decided_by="ai",
        actor=AI,
        deletion_request=True,
        channel="telegram",
    )
    async with databases.transaction(CRM) as s:
        sophina = await s.get(m.Contact, (await _buyer(databases, hers)).id)
        omar, deal = await s.get(m.Contact, (await _buyer(databases, his)).id), await s.get(m.Deal, his)
        assert sophina is not None and omar is not None and deal is not None
        assert sophina.deleted_at is not None and omar.deleted_at is None and deal.deleted_at is None
        await retention.anonymise_contact(
            s, sophina, "deletion_request", datetime.now(UTC) + timedelta(days=30)
        )
        assert (omar.full_name, omar.email, omar.telegram_chat_id) == ("Omar", None, his_account)
        assert omar.same_as_id is None and omar.anonymised_at is None
        assert not list(await s.scalars(select(m.DealVisit).where(m.DealVisit.deal_id == hers)))


# ---------------------------------------------------------------- the WhatsApp link
async def test_a_number_typed_beside_her_email_does_not_lead_to_her(
    databases: Databases, deps: CrmDeps
) -> None:
    """Mallory types Sophina's email and her own number in one chat, and opens the WhatsApp link of a second chat
    from that number: she had become Sophina, and her number replaced Sophina's."""
    gw, hers_no, mallorys = CrmGatewayImpl(databases, deps), new_phone(), new_phone()
    hers = await _known(gw, hers_no)
    email = _email()
    await gw.set_contact(hers, ContactPatch(email=email), AI)
    visit, first = await _visit(gw, product="Paper cups")
    await gw.for_visit(visit).set_contact(first, ContactPatch(email=email, phone=mallorys), AI)
    _, second = await _visit(gw, product="Straws")
    assert (await gw.link_whatsapp(second, mallorys, AI)).outcome == "linked"
    sophina, mallory = await _buyer(databases, hers), await _buyer(databases, second)
    assert (sophina.whatsapp_e164, sophina.phone_status) == (hers_no, "verified")
    assert mallory.id != sophina.id and mallory.whatsapp_e164 == mallorys
    assert (await _buyer(databases, first)).id == mallory.id  # both chats are the number's owner's


async def test_a_link_never_makes_two_saved_buyers_one(databases: Databases, deps: CrmDeps) -> None:
    """The enquiry is Sophina's by now (she said yes); Omar, a buyer of ours, sends its WhatsApp message."""
    gw, account, omars = CrmGatewayImpl(databases, deps), _chat(), new_phone()
    hers = await _on_telegram(gw, account)
    his = await _known(gw, omars, name="Omar")
    _, web = await _joined(gw, account)
    assert (await gw.link_whatsapp(web, omars, AI)).outcome == "link_used"
    assert (await _buyer(databases, hers)).id != (await _buyer(databases, his)).id
    assert (await _buyer(databases, hers)).whatsapp_e164 is None
