"""29 Dec (the review of fix.md 5, 28): a price for one of several products, and a yes or a price after our
quotation expired. The CRM's side is in `test_requests_29dec_db`."""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from test_quotation_changes import ctx_for, names, quoted, quoted_two, say

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.graphs.reading import settled
from kx.agents.router.service import quote_issued, route
from kx.agents.runtime.middleware import deal_facts
from kx.agents.testing import FakeCrmGateway
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealContext, DealStage

EIGHTY = "80 per unit"
WHICH = "Is that for the containers or for the lids?"


def _asks(line: int | None) -> BuyerAsk:
    price_line = None if line is None else D(line)
    return BuyerAsk(intent="counter", ask_unit_price=D(80), price_per="unit", price_line=price_line)


async def test_a_price_for_the_first_product_is_the_crms_to_judge() -> None:
    gw = FakeCrmGateway(quoted_two())
    offer = D("82.00")
    gw.verdicts.append(
        CounterVerdict(
            kind=CounterVerdictKind.COUNTER,
            offer_unit_price=offer,
            currency="AED",
            concessions_left=2,
            pieces_per_unit=1000,
        )
    )
    said = await say(gw, f"{EIGHTY} for the containers", _asks(1), "I can do AED 82.00 per unit. Shall we?")
    assert gw.asks == [(D(80), None)] and "82.00" in said.reply


async def test_a_price_for_the_second_product_goes_to_the_salesperson() -> None:
    """ "80 for the lids" was judged as 80 for the containers: the buyer could get a price for the wrong item."""
    gw = FakeCrmGateway(quoted_two())
    said = await say(gw, f"{EIGHTY} for the lids", _asks(2))
    assert gw.asks == [] and "evaluate_counter" not in names(gw)
    assert "raise_change_request" in names(gw)
    assert "Sara" in said.reply and "80" not in said.reply


async def test_a_price_without_its_product_is_asked_never_guessed() -> None:
    gw = FakeCrmGateway(quoted_two())
    said = await say(gw, EIGHTY, _asks(None), WHICH)
    assert (gw.asks, said.reply) == ([], WHICH)
    assert "raise_change_request" not in names(gw)
    assert "without saying which" in said.told


async def test_one_product_needs_no_number() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="counter", ask_unit_price=D(110), price_per="unit")
    await say(gw, "110 per unit", ask, "Our manager looks at it.")
    assert gw.asks == [(D(110), None)]


def test_the_line_of_a_price_is_kept_in_the_reading() -> None:
    read = settled(_asks(2), f"{EIGHTY} for the lids", ctx_for(FakeCrmGateway(quoted_two())), ())
    assert (read.ask.price_line, read.ask.ask_unit_price, read.by_hand) == (D(2), D(80), None)


# ---------------------------------------------------------------- our quotation has expired
def _expired(stage: DealStage = DealStage.NEGOTIATION) -> DealContext:
    deal = quoted(quote_expired=True, latest_quote=None, allowed_prices=(), latest_offer=None, stage=stage)
    assert deal.order is not None
    lines = tuple(ln.model_copy(update={"unit_price": None, "line_total": None}) for ln in deal.order.lines)
    order = deal.order.model_copy(update={"lines": lines, "subtotal": None, "complete": False})
    return deal.model_copy(update={"order": order})


@pytest.mark.parametrize("stage", [DealStage.QUOTATION, DealStage.NEGOTIATION])
async def test_a_yes_to_an_expired_quotation_gets_a_new_one(stage: DealStage) -> None:
    """It showed the order without a price and the yes was lost."""
    gw = FakeCrmGateway(_expired(stage))
    assert quote_issued(gw.deal) and route(gw.deal).reason == "after_quote"
    line = "Lovely! Our quotation has just ended, so Sara sends you a new one at today's prices shortly."
    said = await say(gw, "ok go ahead", BuyerAsk(intent="accept"), line)
    assert said.reply == line and "request_quote" in names(gw)
    assert "mark_agreed" not in names(gw) and said.log.no_question


def test_the_ai_is_told_that_our_prices_count_no_more() -> None:
    facts = deal_facts(ctx_for(FakeCrmGateway(_expired())))
    assert "OUR QUOTATION HAS EXPIRED" in facts
    assert "OUR QUOTATION HAS EXPIRED" not in deal_facts(ctx_for(FakeCrmGateway(quoted())))
