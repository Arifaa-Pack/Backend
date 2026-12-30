"""#382 (27 Dec): what the AI does when its message cannot reach the buyer. Refused for good (an address without
mail, a closed WhatsApp window) it is final: the turn is not run again and nobody reads "sent"; a refusal that
clears by itself (a limit, a switch) is still raised, so the job tries again. And #363: an offer for an item
sold by weight is said per kg. No database: the service call is replaced, as in test_telegram_channel.py."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from structlog.testing import capture_logs
from test_telegram_channel import CHAT_ID, wired

from kx.agents.handlers import AgentHandlers, ReplyAddress
from kx.agents.roles.registry import DefaultPromptStore
from kx.agents.runtime.context import OfferMade
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core import events as ev
from kx.core.contracts import DealStage, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.event_payloads import QuoteRejected, make_event


class RefusingSender:
    def __init__(self, reason: str) -> None:
        self.reason, self.asked = reason, 0

    async def send(self, request: OutboundRequest) -> uuid.UUID:
        self.asked += 1
        raise RuleViolation(f"message refused: {self.reason}", reason=self.reason)


def _handlers(sender: Any, addresses: Any = None) -> tuple[Any, AgentHandlers]:
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, _ = wired(FakeCrmGateway(deal))
    return svc, type(handlers)(
        databases=handlers.databases,
        service=svc,
        sender=sender,
        addresses=addresses or handlers.addresses,
    )


@pytest.mark.parametrize("reason", ["window_closed", "email_domain", "no_channel_account", "opt_out"])
async def test_a_reply_refused_for_good_is_not_raised(reason: str) -> None:
    """It was raised: the job ran the whole AI turn again, up to five times, for a buyer no retry can reach."""
    sender = RefusingSender(reason)
    _, handlers = _handlers(sender)
    deliver = handlers._deliver(ReplyAddress("telegram", CHAT_ID), uuid.uuid4(), "agent-reply:1")
    with capture_logs() as logs:
        assert await deliver("Yes, we make them.", "en") is False
    (line,) = [entry for entry in logs if entry["event"] == "agents.reply_refused"]
    assert (line["reason"], sender.asked) == (reason, 1) and line["cause"] and line["fix"]


@pytest.mark.parametrize("reason", ["kill_switch", "rate_limited", "spend_cap"])
async def test_a_refusal_that_clears_by_itself_is_raised_for_the_next_try(reason: str) -> None:
    _, handlers = _handlers(RefusingSender(reason))
    deliver = handlers._deliver(ReplyAddress("telegram", CHAT_ID), uuid.uuid4(), "agent-reply:1")
    with pytest.raises(RuleViolation):
        await deliver("Yes, we make them.", "en")


async def test_a_reply_that_is_accepted_says_so() -> None:
    _, handlers, sender = wired(FakeCrmGateway(make_deal(DealStage.NEW)))
    deliver = handlers._deliver(
        ReplyAddress("email", "omar@example.com", subject="Your enquiry D-1"), uuid.uuid4(), "agent-reply:1"
    )
    assert await deliver("Yes, we make them.", "en") is True
    (out,) = sender.sent
    assert out.subject == "Your enquiry D-1"  # an email the AI starts itself says what it is about


async def test_a_reply_kept_back_says_when_it_leaves() -> None:
    """30 Dec: six quick replies use up the buyer's limit, and the next one waits in the outbox."""
    leaves = datetime(2026, 12, 30, 9, 0, 25, tzinfo=UTC)

    class Holding:
        async def send(self, request: OutboundRequest) -> uuid.UUID:
            return uuid.uuid4()

        async def leaves_at(self, message_id: uuid.UUID) -> datetime | None:
            return leaves

    _, handlers = _handlers(Holding())
    deliver = handlers._deliver(ReplyAddress("telegram", CHAT_ID), uuid.uuid4(), "agent-reply:1")
    assert await deliver("We can do ...", "en") == leaves


async def test_a_quotation_outcome_with_nowhere_to_write_is_not_called_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A website visitor who left no address: the timeline said "out on WhatsApp", and nothing had left."""

    class NoChat:
        async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
            return None

        async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
            return None

    sender = RefusingSender("never asked")
    svc, handlers = _handlers(sender, NoChat())
    left: list[Any] = []

    async def resume_quotation(deal_id: uuid.UUID, outcome: Any, **kw: Any) -> None:
        left.append(await kw["deliver"]("We are correcting your quotation.", "en"))

    monkeypatch.setattr(svc, "resume_quotation", resume_quotation)
    rejected = QuoteRejected(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        deal_ref=svc.gateway.deal.deal_id,
        reason="wrong size",
    )
    await handlers._quote(make_event(ev.QUOTE_REJECTED, "quote", uuid.uuid4(), rejected))
    assert left == [False] and sender.asked == 0


@pytest.mark.parametrize(
    ("offer", "language", "words"),
    [
        (OfferMade(Decimal("56.350000"), "AED", 500), "en", "Our offer is AED 56.35 per unit of 500 pcs."),
        (OfferMade(Decimal("0.406700"), "AED"), "en", "Our offer is AED 0.4067 per piece."),
        (OfferMade(Decimal("12.500000"), "AED", 1, "kg"), "en", "Our offer is AED 12.50 per kg."),
        (OfferMade(Decimal("12.500000"), "AED", 1, "kg"), "ar", "عرضنا هو 12.50 AED لكل كيلوغرام."),
    ],
)
def test_the_offer_in_fixed_words_says_what_it_is_for(offer: OfferMade, language: str, words: str) -> None:
    assert offer.line(DefaultPromptStore(), language) == words
