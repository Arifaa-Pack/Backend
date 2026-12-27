"""#382 (27 Dec): a message the buyer never got is told to the salesperson, once, in words they can act on.

Before: a reply our gate refused, an email that came back and an approved quotation stopped by WhatsApp's 24-hour
window were log lines. The buyer waited, and the salesperson believed they had been answered."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import SALES_ID
from sqlalchemy import select, update
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, decide, outbox
from test_phone_summary_db import _contact, _noop
from test_quote_fallback_db import not_delivered, resend

from kx.core import events as ev
from kx.core.contracts import AiRole, ContactPatch
from kx.core.db import Databases
from kx.core.event_payloads import MessageStatus, QuoteNotDelivered, make_event
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.contacts.phone import apply_signal
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.jobs import HANDLERS, CrmRuntime, dispatch

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
WINDOW = "WhatsApp takes a free message only within 24 hours of the buyer's last one"


async def report(
    dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID, channel: str, kind: str, error: str, **kw: Any
) -> uuid.UUID:
    """What automation reports about one message to the buyer; the event id is new each time."""
    message = kw.pop("message_ref", None) or uuid.uuid4()
    status = MessageStatus(
        message_ref=message,
        status=kw.pop("status", "failed"),
        provider_message_id=None,
        error=error,
        at=datetime.now(UTC),
        contact_ref=(await _contact(dbs, deal_id)).id,
        deal_ref=deal_id,
        channel=channel,
        kind=kind,
    )
    event = make_event(ev.MESSAGE_STATUS, "outbound_message", message, status)
    await dispatch(CrmRuntime(dbs, deps, publish=_noop), event, HANDLERS[ev.MESSAGE_STATUS])
    return message


async def unreached(dbs: Databases, deal_id: uuid.UUID) -> list[m.Task]:
    async with dbs.transaction(CRM) as s:
        found = await s.execute(
            select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == "phone_unreached")
        )
        return list(found.scalars())


async def lines(dbs: Databases, deal_id: uuid.UUID, kind: str) -> list[str]:
    async with dbs.transaction(CRM) as s:
        found = await s.execute(
            select(m.TimelineEvent.summary)
            .where(m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == kind)
            .order_by(m.TimelineEvent.id)
        )
        return list(found.scalars())


async def stop(
    dbs: Databases, deal_id: uuid.UUID, channel: str, status: str = "revoked", ago: int = 0
) -> None:
    contact = await _contact(dbs, deal_id)
    async with dbs.transaction(CRM) as s:
        s.add(
            m.Consent(
                contact_id=contact.id,
                channel=channel,
                status=status,
                wording="STOP",
                evidence={"source": "test"},
                captured_via=channel,
                at=datetime.now(UTC) - timedelta(hours=ago),
            )
        )


async def email_of(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID) -> str:
    email = f"buyer-{uuid.uuid4().hex[:8]}@example.com"
    await CrmGatewayImpl(dbs, deps).set_contact(deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE)
    return email


# ---------------------------------------------------------------- which messages, in which words
@pytest.mark.parametrize(
    ("channel", "kind", "status", "error", "told"),
    [
        (
            "whatsapp",
            "reply",
            "failed",
            "blocked:window_closed",
            f"our reply on WhatsApp did not arrive: {WINDOW}",
        ),
        (
            "telegram",
            "reply",
            "failed",
            "blocked:no_channel_account",
            "our reply on Telegram did not arrive: our account for this channel is not set up",
        ),
        (
            "email",
            "staff_reply",
            "failed",
            "not_sent:550 5.1.1 no such user",
            "our reply by email did not arrive: the mail server refused it, the address may be wrong",
        ),
        (
            "email",
            "final_quote",
            "bounced",
            "5.1.1 mailbox unavailable",
            "the final quotation by email did not arrive: the mail server refused it, the address may be wrong",
        ),
        (
            "whatsapp",
            "order_update",
            "failed",
            "cancelled:kill_switch",
            "the order update on WhatsApp did not arrive: sending was switched off",
        ),
        (
            "telegram",
            "notification",
            "failed",
            "not_sent:Forbidden: bot was blocked by the user",
            "our message on Telegram did not arrive: Telegram refused it, the buyer may have blocked our bot",
        ),
        (
            "email",
            "summary_pdf",
            "failed",
            "blocked:email_domain",
            "the Requirement Summary by email did not arrive: the part of the email address after the @ takes no "
            "mail, it may be mistyped",
        ),
        (
            "whatsapp",
            "quote",
            "failed",
            "blocked:grant_refused",
            "the quotation on WhatsApp did not arrive: its approval could not be confirmed",
        ),
        (
            "email",
            "reply",
            "failed",
            "blocked:a_new_reason",
            "our reply by email did not arrive: our system refused it",
        ),
    ],
)
async def test_the_salesperson_hears_once_what_did_not_arrive_and_why(
    databases: Databases, deps: CrmDeps, channel: str, kind: str, status: str, error: str, told: str
) -> None:
    deal_id = await sara_deal(databases, deps)
    before = (await _contact(databases, deal_id)).phone_status
    message = await report(databases, deps, deal_id, channel, kind, error, status=status)
    await report(
        databases, deps, deal_id, channel, kind, error, status=status, message_ref=message
    )  # a retry
    (task,) = await unreached(databases, deal_id)
    assert (task.status, task.assigned_user_id) == ("open", SALES_ID)
    assert (task.payload["why"], task.payload["severity"]) == (told, "not_sent")
    assert await lines(databases, deal_id, "delivery") == [f"Buyer not reached: {told}"]
    (notice,) = await outbox(databases, ev.STAFF_NOTICE, deal_id)
    assert told in notice["text"] and notice["key"] == f"not-sent:{message}"
    assert (await _contact(databases, deal_id)).phone_status == before  # nothing here is about the number


async def test_a_second_message_is_a_line_of_its_own_on_the_same_task(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id = await sara_deal(databases, deps)
    for _ in range(2):
        await report(databases, deps, deal_id, "whatsapp", "reply", "blocked:window_closed")
    assert len(await unreached(databases, deal_id)) == 1
    assert len(await lines(databases, deal_id, "delivery")) == 2
    assert len(await outbox(databases, ev.STAFF_NOTICE, deal_id)) == 2


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        ("followup", "not_sent:131026"),
        ("reorder", "blocked:window_closed"),
        ("opt_out_confirmation", "not_sent:131026"),
        ("approval_alert", "not_sent:131026"),
        ("md_notice", "not_sent:131026"),
        ("reply", "blocked:opt_out"),  # §8.1: the stop is on the deal already
        ("quote", "131026: undeliverable"),  # it left: the 10-minute check (D32) sends it by email or tells
    ],
)
async def test_what_nobody_waits_for_is_not_told(
    databases: Databases, deps: CrmDeps, kind: str, error: str
) -> None:
    deal_id = await sara_deal(databases, deps)
    await report(databases, deps, deal_id, "whatsapp", kind, error)
    assert await unreached(databases, deal_id) == [] and await lines(databases, deal_id, "delivery") == []
    assert await outbox(databases, ev.STAFF_NOTICE, deal_id) == []


async def test_a_quotation_held_back_by_the_buyers_stop_is_told(databases: Databases, deps: CrmDeps) -> None:
    """Whoever approved it believes it went out."""
    deal_id = await sara_deal(databases, deps)
    await report(databases, deps, deal_id, "email", "quote", "blocked:opt_out")
    (task,) = await unreached(databases, deal_id)
    assert task.payload["why"] == (
        "the quotation by email did not arrive: the buyer stopped messages on this channel"
    )


async def test_a_whatsapp_message_that_left_and_failed_says_something_about_the_number(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id = await sara_deal(databases, deps)
    contact = await _contact(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Contact).where(m.Contact.id == contact.id).values(phone_status="unknown"))
    await report(databases, deps, deal_id, "whatsapp", "reply", "not_sent:131026")  # refused: it never left
    assert (await _contact(databases, deal_id)).phone_status == "unknown"
    await report(databases, deps, deal_id, "whatsapp", "reply", "131026: undeliverable")  # WhatsApp's webhook
    assert (await _contact(databases, deal_id)).phone_status == "not_reached"
    assert len(await lines(databases, deal_id, "delivery")) == 2  # both were told


async def test_a_number_that_works_does_not_close_a_message_that_did_not_arrive(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id = await sara_deal(databases, deps)
    contact = await _contact(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Contact).where(m.Contact.id == contact.id).values(phone_status="unknown"))
    await report(databases, deps, deal_id, "email", "reply", "not_sent:550 no such user")
    async with databases.transaction(CRM) as s:
        found = await s.get(m.Contact, contact.id)
        assert found is not None
        await apply_signal(s, found, "reply", datetime.now(UTC))
    assert (await _contact(databases, deal_id)).phone_status == "verified"
    assert [task.status for task in await unreached(databases, deal_id)] == ["open"]


@pytest.mark.parametrize("stopped", [False, True])
async def test_a_whatsapp_summary_stopped_in_the_queue_goes_by_email(
    databases: Databases, deps: CrmDeps, stopped: bool
) -> None:
    """§8.2 step 4, also when our own switch stopped it: by email, unless the buyer stopped our emails."""
    deal_id = await sara_deal(databases, deps)
    email = await email_of(databases, deps, deal_id)
    if stopped:
        await stop(databases, deal_id, "email")
    await report(databases, deps, deal_id, "whatsapp", "summary_pdf", "cancelled:kill_switch")
    by_email = [p["email"] for p in await outbox(databases, ev.DEAL_REQUIREMENT_SUMMARY, deal_id)]
    assert by_email == ([] if stopped else [email])
    assert len(await unreached(databases, deal_id)) == (1 if stopped else 0)


# ---------------------------------------------------------------- an approved chat quotation that never left
def held(approved: dict[str, Any], why: str = "window_closed") -> QuoteNotDelivered:
    return not_delivered(approved).model_copy(update={"status": "blocked", "why": why})


async def test_an_approved_quotation_the_window_stopped_goes_by_email_once(
    databases: Databases, deps: CrmDeps
) -> None:
    deal_id = await sara_deal(databases, deps)
    await decide(databases, deps, deal_id, SARA)
    email = await email_of(databases, deps, deal_id)  # typed after the approval: no copy of its own (27 Dec)
    (approved,) = await outbox(databases, ev.QUOTE_APPROVED, deal_id)
    assert await resend(databases, deps, held(approved))
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)
    assert (copy["channel"], copy["to_address"], copy["pdf_s3_key"]) == (
        "email",
        email,
        approved["pdf_s3_key"],
    )
    assert await lines(databases, deal_id, "quote_resent") == [
        f"The WhatsApp quote did not go out ({WINDOW}); the same quote was sent by email"
    ]
    assert await resend(databases, deps, held(approved))  # reported again: never the same email twice
    assert len(await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)) == 1
    assert await lines(databases, deal_id, "delivery") == [
        f"The WhatsApp quote did not go out ({WINDOW}); the buyer has the same quote by email"
    ]
    assert await unreached(databases, deal_id) == []


async def test_a_quotation_already_copied_by_email_is_not_sent_there_again(
    databases: Databases, deps: CrmDeps
) -> None:
    """19 Dec: a buyer whose email is confirmed gets every chat quotation by email as well. The fallback used
    to send the same quotation a second time."""
    deal_id = await sara_deal(databases, deps)
    await email_of(databases, deps, deal_id)
    gw = CrmGatewayImpl(databases, deps)
    await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)
    await gw.confirm_contact(deal_id, (), AiRole.CONTACT_CAPTURE)
    approved = await approve_and_send(databases, deps, deal_id, SARA)
    assert len(await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)) == 1  # its own copy
    assert await resend(databases, deps, not_delivered(approved))  # D32: ten minutes, not delivered
    assert len(await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)) == 1
    assert await lines(databases, deal_id, "delivery") == [
        "The WhatsApp quote was not delivered in time; the buyer has the same quote by email"
    ]


@pytest.mark.parametrize("stopped", [False, True])
async def test_with_no_email_to_use_the_salesperson_is_told_the_quotation_went_nowhere(
    databases: Databases, deps: CrmDeps, stopped: bool
) -> None:
    deal_id = await sara_deal(databases, deps)
    if stopped:
        await email_of(databases, deps, deal_id)
        await stop(databases, deal_id, "email")
    await decide(databases, deps, deal_id, SARA)
    (approved,) = await outbox(databases, ev.QUOTE_APPROVED, deal_id)
    assert not await resend(databases, deps, held(approved))
    assert await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id) == []
    (task,) = await unreached(databases, deal_id)
    no_email = "the buyer stopped our emails" if stopped else "there is no email"
    assert task.payload["why"] == f"the WhatsApp quote did not go out ({WINDOW}) and {no_email}"
    assert task.payload["severity"] == "not_sent"


async def test_a_telegram_quotation_is_called_by_its_name(databases: Databases, deps: CrmDeps) -> None:
    deal_id = await sara_deal(databases, deps)
    contact = await _contact(databases, deal_id)
    chat = str(uuid.uuid4().int)[:10]
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Contact)
            .where(m.Contact.id == contact.id)
            .values(telegram_chat_id=chat, preferred_channel="telegram")
        )
    await decide(databases, deps, deal_id, SARA)
    (approved,) = await outbox(databases, ev.QUOTE_APPROVED, deal_id)
    assert approved["channel"] == "telegram"
    assert not await resend(databases, deps, held(approved, "no_channel_account"))
    (task,) = await unreached(databases, deal_id)
    assert task.payload["why"] == (
        "the Telegram quote did not go out (our account for this channel is not set up) and there is no email"
    )


# ---------------------------------------------------------------- where the buyer of a deal can be written to
async def test_the_address_book_gets_the_buyers_own_addresses_in_order_with_their_stops(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    contact = await _contact(databases, deal_id)
    chat, email = str(uuid.uuid4().int)[:10], await email_of(databases, deps, deal_id)
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Contact)
            .where(m.Contact.id == contact.id)
            .values(telegram_chat_id=chat, preferred_channel=None)
        )
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        number = deal.number
    phone = contact.whatsapp_e164 or contact.phone_e164
    found = await gw.buyer_reach(deal_id)
    assert (found.contact_ref, found.deal_number, found.language) == (contact.id, number, contact.language)
    assert found.addresses == (("telegram", chat), ("whatsapp", phone), ("email", email))
    assert dict(found.stopped) == {}

    await gw.set_contact(deal_id, ContactPatch(preferred_channel="email"), AiRole.CONTACT_CAPTURE)
    await stop(databases, deal_id, "whatsapp", ago=2)
    await stop(databases, deal_id, "telegram", ago=2)
    await stop(databases, deal_id, "telegram", status="granted", ago=1)  # they came back
    found = await gw.buyer_reach(deal_id)
    assert [channel for channel, _ in found.addresses] == ["email", "telegram", "whatsapp"]
    assert set(found.stopped) == {"whatsapp"}
