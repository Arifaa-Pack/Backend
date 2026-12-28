"""28 Dec (Hamthan, fix.md 4, 6, 15; decisions 5 and 6): what our team decided, told to the buyer at once.

A quantity request was declined and the buyer read "Our team will confirm pricing shortly": the AI had been told
only that "a request" was. Here: exactly what was asked, what was decided and why, our own words for it when the
AI's are refused, and no question unless the message is about our price.
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D
from typing import Any

import pytest
from test_telegram_channel import wired

from kx.agents.roles.registry import DefaultPromptStore
from kx.agents.runtime.team_news import News, closed, special_price
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core import events as ev
from kx.core.contracts import AiRole, DealContext, DealStage
from kx.core.event_payloads import ChangeRequestClosed, SpecialPriceSet, make_event

PROMPTS = DefaultPromptStore()
FSC = "Do your containers have an FSC certificate?"


def quoted(**update: Any) -> DealContext:
    deal = make_deal(DealStage.NEGOTIATION, unit_price="125.00", pieces_per_unit=500)
    return deal.model_copy(update={"salesperson_name": "Sara", **update})


def request(status: Any = "declined", **given: Any) -> ChangeRequestClosed:
    known = {"deal_ref": uuid.uuid7(), "change_request_ref": uuid.uuid7(), "status": status}
    return ChangeRequestClosed(**{**known, **given})


def told(p: ChangeRequestClosed, deal: DealContext | None = None) -> News:
    news = closed(p, deal or quoted(), PROMPTS, "telegram")
    assert news is not None
    return news


# ---------------------------------------------------------------- declined
def test_a_declined_change_names_exactly_what_was_asked() -> None:
    """The AI wrote that a price of 300 was refused; the request had been 300 units."""
    news = told(
        request(type="quantity", what="300 units instead of 100", decline_reason="we have no  capacity")
    )
    assert 'They asked for: "300 units instead of 100". The reason: "we have no capacity."' in news.say
    assert "never say that a price was refused" in news.say and "Ask nothing" in news.say and not news.asks
    assert "they can still order on the quotation they have" in news.say
    assert news.safe == (
        "Our sales team has looked at your request (300 units instead of 100). It is not possible this time: we "
        "have no capacity. Everything else stays as it was."
    )


def test_before_a_quotation_there_is_none_to_order_on() -> None:
    news = told(request(type="spec", what="a gold lid"), quoted(latest_quote=None, order=None))
    assert "they can still order" not in news.say
    assert "It is not possible this time: it is not possible this time." in news.safe  # no reason was given


def test_a_declined_price_repeats_our_offer_and_asks_about_it() -> None:
    """Decision 5: the AI tells the buyer at once, politely, with our last valid offer."""
    news = told(request(type="price", what="AED 90.00 per unit", decline_reason="Below our cost level."))
    offer = "AED 125.00 per unit of 500 pcs for 100 units (50,000 pcs)"
    assert (
        f"our offer stands, exactly: {offer}" in news.say and "90.00" not in news.say
    )  # their figure stays out
    assert news.asks and news.safe == (
        "Our manager has looked at the price you asked for, and we cannot give it this time: Below our cost level. "
        f"Our offer stays at {offer}. Shall we go ahead at this price?"
    )


def test_a_declined_price_without_a_price_of_ours_names_none() -> None:
    """The price list does not cover the quantity they want: the salesperson prices it."""
    deal = quoted()
    assert deal.order is not None
    line = deal.order.lines[0].model_copy(update={"unit_price": None, "line_total": None, "quantity": D(7)})
    deal = deal.model_copy(
        update={"order": deal.order.model_copy(update={"lines": (line,), "complete": False})}
    )
    news = told(request(type="price", decline_reason="Too low."), deal)
    assert "Sara from our sales team will send them our price for 7 units (3,500 pcs)" in news.say
    assert "State no price. Ask nothing." in news.say and not news.asks
    assert news.safe == (
        "Our manager has looked at the price you asked for, and we cannot give it this time: Too low. Sara from "
        "our sales team will check the price for this and send you an updated quotation within 4 working hours."
    )


# ---------------------------------------------------------------- answered
def test_the_right_answer_is_passed_on() -> None:
    news = told(request("resolved", type="question", question=FSC, answer="Yes, all of them"))
    assert (
        f'The buyer asked us: "{FSC}". The answer of Sara from our sales team: "Yes, all of them"' in news.say
    )
    assert news.safe == "Sara from our sales team has the answer to your question: Yes, all of them."
    assert not news.asks


def test_a_confirmed_suggestion_is_confirmed_shortly() -> None:
    """Decision 6: "they double verify the answer the AI gave"; the buyer is not told the same thing twice."""
    news = told(request("resolved", type="question", question=FSC, answer="Yes, all of them", confirmed=True))
    assert "it is right" in news.say and "Do not repeat the whole answer" in news.say
    assert (
        news.safe == "Sara from our sales team has checked your question and confirms the answer I gave you."
    )


def test_a_request_the_buyer_hears_of_another_way_is_not_told() -> None:
    """A new quotation went out, or the salesperson told them."""
    assert closed(request("resolved", type="quantity"), quoted(), PROMPTS, "telegram") is None


# ---------------------------------------------------------------- the manager's price
def test_a_special_price_is_told_with_its_quantity_and_asks_for_a_yes() -> None:
    p = SpecialPriceSet(
        deal_ref=uuid.uuid7(),
        unit_price=D("118.5"),
        currency="AED",
        quantity=D(100),
        pieces_per_unit=500,
        unit="units",
    )
    news = special_price(p, quoted(), PROMPTS, "telegram")
    offer = "AED 118.50 per unit of 500 pcs for 100 units (50,000 pcs)"
    assert f"special price of {offer} for their request" in news.say and news.asks
    assert (
        news.safe == f"Good news! Our manager has approved {offer} for you. Shall we go ahead at this price?"
    )


# ---------------------------------------------------------------- how it reaches the buyer
@pytest.mark.parametrize(
    ("p", "role", "asks"),
    [
        ({"type": "price", "decline_reason": "Too low."}, AiRole.DEAL_CLOSER, True),
        ({"type": "quantity", "what": "300 units"}, AiRole.COMMUNICATION, False),
    ],
)
async def test_the_buyer_hears_it_at_once_on_their_chat(
    monkeypatch: pytest.MonkeyPatch, p: dict[str, Any], role: AiRole, asks: bool
) -> None:
    deal = quoted()
    svc, handlers, sender = wired(FakeCrmGateway(deal))
    seen: list[dict[str, Any]] = []

    async def tell_buyer(deal_id: uuid.UUID, instruction: str, **kw: Any) -> None:
        seen.append(kw)
        await kw["deliver"](kw["safe"], "en")

    monkeypatch.setattr(svc, "tell_buyer", tell_buyer)
    payload = request(**p).model_copy(update={"deal_ref": deal.deal_id})
    event = make_event(ev.CHANGE_REQUEST_CLOSED, "deal", deal.deal_id, payload)
    await handlers._change_closed(event)
    ((kw,), (out,)) = seen, sender.sent
    assert (kw["channel"], kw["role"], kw["asks"]) == ("telegram", role, asks)
    assert out.idempotency_key == f"agent-decline:{event.event_id}"  # a redelivered event says nothing twice
