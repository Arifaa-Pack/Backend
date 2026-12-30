"""What the buyer reads when they open a website link. 26 Dec (Hamthan, #365): every phone that opens the
Telegram link first gets the buyer's enquiries (up to five earlier ones, one line each, then the one of the link
in full), then the AI's answer. 28 Dec (fix.md 1-2): a saved buyer's account is asked "have you ordered with us
before?" first. 19 Dec: a link opened from an account that is not the buyer's: they read why the chat is a new one.
No database here; the CRM side is in test_channel_links_db.py and test_who_a_visitor_is_db.py."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from test_telegram_channel import CHAT_ID, LinkedGateway, telegram_message, wired

from kx.agents.handlers import ReplyAddress
from kx.agents.runtime.enquiry_list import (
    LINK_GONE,
    SAID_NO,
    SAID_YES_OTHER,
    enquiry_list,
    sent_prices,
    without_prices,
)
from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.service import InboundTurn
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core.contact_text import country_name
from kx.core.contracts import (
    BuyerChannel,
    BuyerEnquiries,
    ChannelLink,
    DealStage,
    EnquiryView,
    OutboundKind,
    QuoteLineView,
    QuoteView,
)
from kx.core.price_guard import check_prices
from kx.core.signed import link_token

SECRET = "link-secret-for-tests"


QUOTE = QuoteView(
    quote_number="Q-2026-0101",
    version_no=1,
    status="sent",
    currency="AED",
    total=Decimal("1920.0000"),
    valid_until=None,
    lines=(
        QuoteLineView(
            description="8325 container",
            quantity=Decimal(6),
            unit="units",
            unit_price=Decimal("320.000000"),
            line_total=Decimal("1920.0000"),
            pieces_per_unit=1000,
        ),
    ),
)
LATEST = EnquiryView(
    number="D-2026-000215",
    stage=DealStage.NEGOTIATION,
    opened_on=date(2026, 12, 24),
    products=("8325 container x 6 units (6,000 pcs)",),
    delivery="Dubai, AE",
    needed_by=date(2027, 1, 5),
    quote=QUOTE,
)
EARLIER = EnquiryView(
    number="D-2026-000201",
    stage=DealStage.LOST,
    opened_on=date(2026, 12, 3),
    products=("cling film x 50 rolls",),
)
FOUND = BuyerEnquiries(latest=LATEST, earlier=(EARLIER,), more=2)


def test_the_list_shows_earlier_enquiries_in_one_line_and_the_latest_in_full() -> None:
    assert enquiry_list(FOUND, "en") == (
        "Your earlier enquiries:\n"
        "1. D-2026-000201 (3 December 2026): cling film x 50 rolls - closed\n"
        "and 2 older\n"
        "\n"
        "Your latest enquiry\n"
        "Enquiry reference ID: D-2026-000215 (24 December 2026)\n"
        "Products:\n"
        "- 8325 container x 6 units (6,000 pcs)\n"
        "Delivery to: Dubai, United Arab Emirates\n"
        "Needed by: Tuesday 5 January 2027\n"
        "Quotation Q-2026-0101:\n"
        "- 8325 container: 6 units x AED 320.00 = AED 1,920.00\n"
        "Total: AED 1,920.00\n"
        "Status: quotation sent"
    )


def test_the_list_without_earlier_enquiries_is_the_latest_only_and_empty_is_no_list() -> None:
    only = enquiry_list(BuyerEnquiries(latest=LATEST), "en")
    assert only is not None and only.startswith("Your latest enquiry")
    assert enquiry_list(BuyerEnquiries(), "en") is None
    arabic = enquiry_list(FOUND, "ar")
    assert arabic is not None and "رقم مرجع الاستفسار: D-2026-000215" in arabic
    # 30 Dec (live check): "x 10 units (10,000 pcs)" and "دبي, AE" in an Arabic message
    assert "- 8325 container x 6 وحدات (6,000 قطعة)\n" in arabic
    assert f"Dubai, {country_name('AE', 'ar')}\n" in arabic and "Dubai, AE" not in arabic
    city_only = LATEST.model_copy(update={"delivery": "Salem"})
    assert "Delivery to: Salem\n" in str(enquiry_list(BuyerEnquiries(latest=city_only), "en"))


def test_the_lists_only_amounts_are_the_quotation_the_buyer_was_sent() -> None:
    body = enquiry_list(FOUND, "en")
    assert body is not None
    assert check_prices(body, sent_prices(FOUND)).ok
    assert not check_prices(body, ()).ok  # the guard does read them
    bare = enquiry_list(without_prices(FOUND), "en")
    assert bare is not None and "AED" not in bare and "D-2026-000215" in bare


def _start(gw: FakeCrmGateway) -> tuple[Any, Any, Any, list[InboundTurn], Any]:
    """The handlers with a link secret, and a turn that answers with one plain line."""
    svc, handlers, sender = wired(gw)
    svc.channel_links = ChannelLinks(secret=SECRET, telegram_bot="ArifaPackBot")
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)
        await deliver("Hello! What can I help you with today?", "en")

    async def keep_sent(*_: Any, **__: Any) -> None:
        """The list in the AI's history (needs a database: tests/integration)."""

    svc.keep_sent = keep_sent
    return svc, handlers, sender, turns, handle_turn


async def test_the_phone_that_opens_the_link_gets_the_list_and_then_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.QUALIFIED)
    gw = LinkedGateway(deal)
    gw.enquiries = FOUND
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    event = telegram_message(None, "Hello", start_payload=payload)
    await handlers._message(event)

    assert ("link_telegram", (deal.deal_id, CHAT_ID)) in gw.calls
    listed, reply = sender.sent
    assert listed.body == enquiry_list(FOUND, "en")
    assert (listed.channel, listed.to_address, listed.kind) == ("telegram", CHAT_ID, OutboundKind.REPLY)
    assert listed.idempotency_key == f"enquiry-list:{event.event_id}"
    assert reply.idempotency_key == f"agent-reply:{event.event_id}"
    (turn,) = turns
    assert turn.deal_id == deal.deal_id  # the conversation continues on the website buyer's deal
    (note,) = turn.contact_notes  # the AI knows why they are here, and does not repeat the list
    assert "goes on with the conversation they had there" in note and "never repeat it" in note
    assert "their earlier enquiries and this one in full" in note and not turn.ask_known


async def test_an_amount_that_was_never_sent_leaves_the_list_without_amounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail closed: if the price guard ever says no, the buyer still gets the list, with no amount in it."""
    deal = make_deal(DealStage.QUALIFIED)
    gw = LinkedGateway(deal)
    gw.enquiries = FOUND
    svc, handlers, sender, _turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    monkeypatch.setattr("kx.agents.handlers.sent_prices", lambda _found: ())
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=payload))
    assert "AED" not in sender.sent[0].body and "D-2026-000215" in sender.sent[0].body


async def test_a_first_visit_with_no_product_yet_gets_only_the_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.NEW)
    svc, handlers, sender, turns, handle_turn = _start(LinkedGateway(deal))
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=payload))
    assert len(sender.sent) == 1
    (note,) = turns[
        0
    ].contact_notes  # 28 Dec (fix.md 2, 47): never an old enquiry in its place, never from zero
    assert "no product on file yet" in note and "save it now with update_requirement" in note
    assert "never with one of an earlier enquiry" in note and "never repeat it" not in note


async def test_a_product_not_saved_yet_still_shows_the_earlier_enquiries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw = LinkedGateway(deal := make_deal(DealStage.NEW))
    gw.enquiries = BuyerEnquiries(earlier=(EARLIER,))
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=payload))
    assert sender.sent[0].body == (
        "Your earlier enquiries:\n1. D-2026-000201 (3 December 2026): cling film x 50 rolls - closed"
    )
    (note,) = turns[0].contact_notes
    assert "A message with their earlier enquiries went out" in note and "no product on file yet" in note


# ------------------------------------------------------------------- "have you ordered with us before?" (fix.md 1)
async def test_a_saved_buyers_account_is_asked_and_shown_only_this_enquiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gw = LinkedGateway(deal := make_deal(DealStage.QUALIFIED))
    gw.ask_known, gw.enquiries = True, BuyerEnquiries(latest=LATEST)
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=payload))
    assert sender.sent[0].body == enquiry_list(BuyerEnquiries(latest=LATEST), "en")
    assert turns[0].ask_known and not [c for c in gw.calls if c[0] == "answer_known"]


@pytest.mark.parametrize("answer", ["yes", "no", None])
async def test_the_answer_joins_the_saved_buyer_or_keeps_them_apart(
    monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    gw = LinkedGateway(deal := make_deal(DealStage.QUALIFIED))
    gw.enquiries = FOUND
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)

    async def known_answer(thread_key: str, text: str, deal_ref: uuid.UUID) -> str | None:
        return answer

    monkeypatch.setattr(svc, "known_answer", known_answer)
    await handlers._message(telegram_message(deal.deal_id, "their words"))
    told = [c[1] for c in gw.calls if c[0] == "answer_known"]
    notes = turns[0].contact_notes
    if answer == "yes":  # only the earlier ones: they have read this one already
        assert told == ["yes"] and sender.sent[0].body == enquiry_list(
            BuyerEnquiries(earlier=(EARLIER,), more=2), "en"
        )
        assert (
            "ordered with us before" in notes[0]
            and "A message with their earlier enquiries went out" in notes[0]
        )
    elif answer == "no":
        assert told == ["no"] and notes == (SAID_NO,) and len(sender.sent) == 1
    else:  # something else: nobody is joined, and nothing is said about it
        assert told == [] and notes == () and len(sender.sent) == 1


@pytest.mark.parametrize(
    ("channel", "address", "name"),
    [("whatsapp", "+971500000001", "WhatsApp"), ("telegram", CHAT_ID, "Telegram")],
)
async def test_an_account_that_is_not_the_buyers_reads_why_its_chat_is_new(
    channel: BuyerChannel, address: str, name: str
) -> None:
    """The wa.me link belongs to one number (19 Dec), and a Telegram link to the saved buyer it turned out to be
    (28 Dec): the note goes out before the AI's answer."""
    gw = LinkedGateway(make_deal(DealStage.NEW))
    _svc, handlers, sender, _turns, _handle = _start(gw)
    event = telegram_message(None, "Hello")
    addr = ReplyAddress(channel=channel, address=address)
    await handlers._link_notice(ChannelLink(outcome="link_used"), addr, gw.deal.deal_id, event, "Hello")
    (notice,) = sender.sent
    assert f"already connected to another {name} account" in notice.body
    assert notice.idempotency_key == f"link-notice:{event.event_id}"


async def test_a_forged_link_joins_nothing_and_needs_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.NEW)
    gw = LinkedGateway(deal)
    svc, handlers, sender, _turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    forged = link_token("another-secret", uuid.uuid4(), now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=forged))

    assert not [c for c in gw.calls if c[0] == "link_telegram"]
    assert len(sender.sent) == 1  # the AI's answer only


def test_our_links_are_written_by_us() -> None:
    """30 Dec (live check): the AI copied the link with two letters missing, and it opened another enquiry."""
    links = ChannelLinks(secret=SECRET, telegram_bot="ArifaPackBot", whatsapp_number="+971 50 000 0001")
    deal = uuid.uuid4()
    for wrong in (
        "https://t.me/ArifaPackBot?start=AaLDH5aocc2C",
        "https://t.me/ArifaPackbot?start=AaLD-H5_x.",
        "t.me/ArifaPackBot",
    ):
        text = links.put_right(f"Tap this link: {wrong}\nIt works for 24 hours.", deal)
        token = text.split("?start=")[1].split("\n")[0].rstrip(".")
        assert links.read(token) == deal and text.endswith("\nIt works for 24 hours."), wrong
    whatsapp = links.put_right(
        "Write to us: https://wa.me/971500000001?text=Hello%21%20Ref%3A%20Aa. See you!", deal
    )
    assert whatsapp == f"Write to us: {links.whatsapp_url(deal)}. See you!"
    assert links.put_right("We continue on Telegram.", deal) == "We continue on Telegram."


async def test_a_link_that_does_not_work_any_more_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.QUALIFIED)
    svc, handlers, _sender, turns, handle_turn = _start(LinkedGateway(deal))
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    await handlers._message(telegram_message(deal.deal_id, "Hello", start_payload="AaLDH5aocc2C"))
    assert turns[0].contact_notes == (LINK_GONE,) and not turns[0].listed


async def test_a_yes_under_another_name_is_left_to_our_team(monkeypatch: pytest.MonkeyPatch) -> None:
    gw = LinkedGateway(deal := make_deal(DealStage.QUALIFIED))
    gw.enquiries = FOUND
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)

    async def yes(*_: Any) -> str:
        return "yes"

    async def not_joined(*_: Any) -> bool:
        return False

    monkeypatch.setattr(svc, "known_answer", yes)
    monkeypatch.setattr(gw, "answer_known", not_joined)
    await handlers._message(telegram_message(deal.deal_id, "yes i did"))
    assert turns[0].contact_notes == (SAID_YES_OTHER,) and len(sender.sent) == 1  # no list of somebody else
