"""#156 (decided 4 Dec, Hamthan): the manager's special price goes to the buyer straight away, with no
salesperson approval. The CRM announces `negotiation.special_price_set`; the AI tells the buyer once on their chat
channel, in the deal-closer role (the price is an approved one, so the price guard lets it through). No database:
the service call is replaced, as in test_telegram_channel.py."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from test_telegram_channel import CHAT_ID, wired

from kx.agents.handlers import HANDLERS, ReplyAddress
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core import events as ev
from kx.core.contracts import AiRole, DealStage
from kx.core.event_payloads import SpecialPriceSet, make_event


def _event(
    deal_id: uuid.UUID, price: str = "0.221000", quantity: str | None = "50000.00", **line: Any
) -> Any:
    payload = SpecialPriceSet(
        deal_ref=deal_id,
        unit_price=Decimal(price),
        currency="AED",
        quantity=Decimal(quantity) if quantity else None,
        **line,
    )
    return make_event(ev.SPECIAL_PRICE_SET, "deal", deal_id, payload)


def test_the_event_has_its_handler() -> None:
    assert HANDLERS[ev.SPECIAL_PRICE_SET] == "agents.tell_special_price"


async def test_the_manager_price_is_told_at_once_on_the_buyers_channel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    told: list[tuple[str, dict[str, Any]]] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append((instruction, kw))
        await kw["deliver"]("Good news: our manager approved AED 0.221 per piece. Shall we go ahead?", "en")

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    event = _event(deal.deal_id)
    await handlers._special_price(event)
    ((instruction, kw),) = told
    # the price as a person writes it, the quantity with its thousands, and only that price
    assert "AED 0.221 per piece for 50,000 pcs" in instruction and "State only this price" in instruction
    assert (kw["channel"], kw["role"], kw["trigger_event_id"]) == (
        "telegram",
        AiRole.DEAL_CLOSER,
        event.event_id,
    )
    (out,) = sender.sent
    assert (out.channel, out.to_address, out.idempotency_key) == (
        "telegram",
        CHAT_ID,
        f"agent-special-price:{event.event_id}",
    )


@pytest.mark.parametrize(
    ("price", "quantity", "line", "words"),
    [
        # #362: the price and the quantity of an item sold in packs count units; it said "per piece"
        (
            "320.00",
            "12.00",
            {"pieces_per_unit": 1000},
            "AED 320.00 per unit of 1,000 pcs for 12 units (12,000",
        ),
        # #363: foil is priced by weight
        ("12.50", "75.00", {"unit": "kg"}, "AED 12.50 per kg for 75 kg"),
    ],
)
async def test_the_price_is_told_for_what_the_line_counts(
    monkeypatch: pytest.MonkeyPatch, price: str, quantity: str, line: dict[str, Any], words: str
) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, _ = wired(FakeCrmGateway(deal))
    told: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append(instruction)

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    await handlers._special_price(_event(deal.deal_id, price=price, quantity=quantity, **line))
    assert words in told[0] and "per piece" not in told[0]


async def test_without_a_quantity_the_price_alone_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.QUOTATION)
    svc, handlers, _ = wired(FakeCrmGateway(deal))
    told: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append(instruction)

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    await handlers._special_price(_event(deal.deal_id, price="1.5", quantity=None))
    assert "AED 1.50 per piece for their request" in told[0]


async def test_a_taken_over_channel_hears_nothing_from_the_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    """D65: a person took the chat over, so they tell the buyer there themselves."""
    deal = make_deal(DealStage.NEGOTIATION).model_copy(update={"quiet_channels": ("telegram",)})
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    told: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append(instruction)

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    await handlers._special_price(_event(deal.deal_id))
    assert told == [] and sender.sent == []


async def test_a_website_only_visitor_gets_it_at_their_next_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """No WhatsApp, email or Telegram chat to write to: nothing is sent now; the price is approved for the AI,
    which offers it when the visitor writes again."""
    deal = make_deal(DealStage.NEGOTIATION)
    svc, handlers, sender = wired(FakeCrmGateway(deal))

    class NoChat:
        async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
            return None

        async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
            return None

    told: list[str] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        told.append(instruction)

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    web = type(handlers)(databases=handlers.databases, service=svc, sender=sender, addresses=NoChat())
    await web._special_price(_event(deal.deal_id))
    assert told == [] and sender.sent == []
