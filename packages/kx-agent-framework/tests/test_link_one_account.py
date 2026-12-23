"""19 Dec (Hamthan: "each phone number gets its own session"): a website t.me link joins ONE Telegram account to
the website buyer. When the CRM refuses the join (the link was opened from a second account, or the chat is
another buyer's), the chat goes on as its own buyer and the buyer first reads a short note saying why the chat
is a new one. These tests need no database; the CRM side is in test_telegram_link_one_account_db.py."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from test_telegram_channel import CHAT_ID, LinkedGateway, telegram_message, wired

from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.service import InboundTurn
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core.contracts import DealStage, OutboundKind
from kx.core.signed import link_token

SECRET = "link-secret-for-tests"


def _start(gw: FakeCrmGateway) -> tuple[Any, Any, Any, list[InboundTurn], Any]:
    """The handlers with a link secret, and a turn that answers with one plain line."""
    svc, handlers, sender = wired(gw)
    svc.channel_links = ChannelLinks(secret=SECRET, telegram_bot="ArifaPackBot")
    turns: list[InboundTurn] = []

    async def handle_turn(turn: InboundTurn, deliver: Any) -> None:
        turns.append(turn)
        await deliver("Hello! What can I help you with today?", "en")

    return svc, handlers, sender, turns, handle_turn


async def test_a_link_that_joins_says_nothing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.QUALIFIED)
    gw = LinkedGateway(deal)
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, deal.deal_id, now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=payload))

    assert ("link_telegram", (deal.deal_id, CHAT_ID)) in gw.calls
    (turn,) = turns
    assert turn.deal_id == deal.deal_id  # the conversation continues on the website buyer's deal
    (reply,) = sender.sent
    assert "separate" not in reply.body


@pytest.mark.parametrize(
    ("outcome", "words"),
    [
        ("link_used", "already connected to another Telegram account"),
        ("chat_taken", "this Telegram account is already connected to an earlier conversation"),
    ],
)
async def test_a_refused_link_tells_the_buyer_why_the_chat_is_new(
    monkeypatch: pytest.MonkeyPatch, outcome: str, words: str
) -> None:
    """The second phone's chat is its own buyer: the turn runs on the chat's own deal, never the website
    buyer's, and the note goes out first, on Telegram, with its own idempotency key."""
    website = make_deal(DealStage.NEGOTIATION)
    own = make_deal(DealStage.NEW)
    gw = LinkedGateway(own)  # what the chat resolves to by itself
    gw.link_outcome = outcome  # type: ignore[assignment]  # one of the two refusals
    svc, handlers, sender, turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    payload = link_token(SECRET, website.deal_id, now=datetime.now(UTC))
    event = telegram_message(None, "Hello", start_payload=payload)
    await handlers._message(event)

    (turn,) = turns
    assert turn.deal_id == own.deal_id != website.deal_id
    notice, reply = sender.sent
    assert words.lower() in notice.body.lower()
    assert notice.channel == "telegram" and notice.to_address == CHAT_ID
    assert notice.kind is OutboundKind.REPLY and notice.idempotency_key == f"link-notice:{event.event_id}"
    assert reply.idempotency_key == f"agent-reply:{event.event_id}"


async def test_a_forged_link_joins_nothing_and_needs_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.NEW)
    gw = LinkedGateway(deal)
    svc, handlers, sender, _turns, handle_turn = _start(gw)
    monkeypatch.setattr(svc, "handle_turn", handle_turn)
    forged = link_token("another-secret", uuid.uuid4(), now=datetime.now(UTC))
    await handlers._message(telegram_message(None, "Hello", start_payload=forged))

    assert not [c for c in gw.calls if c[0] == "link_telegram"]
    assert len(sender.sent) == 1  # the AI's answer only
