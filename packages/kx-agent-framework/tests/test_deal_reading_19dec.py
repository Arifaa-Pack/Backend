"""19 Dec (Hamthan's live Telegram test, Q-2026-00003): what the negotiation got wrong besides the double confirm.

* The buyer's target "18" was a total for the whole order: it never reached the CRM's rules, which read only a
  price per piece. The graph now divides a written total by the quantity (never the model).
* The AI offered "3 units (228 pcs)" on its own: when the CRM asks for more quantity, the AI names none.
* The read-back said "EXW terms" to a buyer who wants delivery to Chennai: an ex-works price is said as the
  price at the Ajman factory, with the delivery arranged and quoted by the salesperson.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from test_change_requests import ctx_for

from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.llm.service import ModelSet
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealContext, DealStage, RequirementView

STEP = Decimal("0.2367")


def quoted() -> DealContext:
    """One line: 50,000 pcs of PET bottle 500 ml at AED 0.25 each."""
    return make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "unit")], unit_price="0.25")


def counter(reason: str = "") -> CounterVerdict:
    return CounterVerdict(
        kind=CounterVerdictKind.COUNTER,
        offer_unit_price=STEP,
        currency="AED",
        concessions_left=1,
        reason=reason,
    )


async def test_a_total_for_the_whole_order_reaches_the_crm_as_a_price_per_piece() -> None:
    deal = quoted()
    gw = FakeCrmGateway(deal, [counter()])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="counter", ask_total=Decimal(11_000)), "We can do AED 0.2367 per piece."]
    )
    text = "I can pay AED 11,000 for all of it"
    await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    assert gw.calls[0] == ("evaluate_counter", Decimal("0.220000"))  # 11,000 / 50,000 pcs


async def test_a_total_the_buyer_never_wrote_is_dropped() -> None:
    deal = quoted()
    gw = FakeCrmGateway(deal, [counter()])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="counter", ask_total=Decimal(9_000)), "Could you name a price?"]
    )
    await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "That is too expensive for me"}, context=ctx_for(deal, gw)
    )
    # 27 Dec: nothing invented reaches the CRM; the wish for a better price does, without a figure
    assert gw.asks == [(None, None)]


async def test_when_the_crm_asks_for_more_quantity_the_ai_names_no_quantity() -> None:
    deal = quoted()
    gw = FakeCrmGateway(deal, [counter("ask_for_quantity")])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.20")), "AED 0.2367 is our best now."]
    )
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "AED 0.20 please"}, context=ctx_for(deal, gw))
    instruction = str(model.calls[-1][0].content)
    assert "larger quantity" in instruction and "Name no quantity yourself" in instruction


def wants_delivery(deal: DealContext, terms: str | None, city: str | None) -> DealContext:
    assert deal.latest_quote is not None
    line = RequirementView(
        requirement_id=uuid.uuid4(),
        product_sku=None,
        product_text="PET bottle 500 ml",
        spec={},
        quantity=Decimal(50_000),
        unit="pcs",
        application=None,
        delivery_country="IN" if city else None,
        delivery_city=city,
        needed_by=None,
        delivery_terms=terms,  # type: ignore[arg-type]
    )
    quote = deal.latest_quote.model_copy(update={"incoterm": "EXW"})
    return deal.model_copy(update={"requirements": (line,), "latest_quote": quote})


async def _read_back(deal: DealContext) -> str:
    accept = CounterVerdict(
        kind=CounterVerdictKind.ACCEPT, offer_unit_price=Decimal("0.25"), currency="AED", concessions_left=2
    )
    gw = FakeCrmGateway(deal, [accept])
    model = ScriptedChatModel(script=[BuyerAsk(intent="accept"), "Please confirm with a yes."])
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "ok"}, context=ctx_for(deal, gw))
    return str(model.calls[-1][0].content)


async def test_an_ex_works_price_for_a_buyer_who_wants_delivery_is_said_plainly() -> None:
    told = await _read_back(wants_delivery(quoted(), "deliver", "Chennai"))
    assert "ex-works our Ajman factory (EXW); the delivery to Chennai is arranged and quoted by our" in told
    collected = await _read_back(wants_delivery(quoted(), "collect", None))
    assert "ex-works our Ajman factory (EXW), collected by the buyer" in collected


def test_the_waiting_line_is_complete_and_names_the_channel_only_once_chosen() -> None:
    """Hamthan's log: "Our team will review the quotation and send it once." was cut short."""
    from kx.agents.graphs.quotation import _waiting

    deal = quoted()
    deal = deal.model_copy(update={"contact": deal.contact.model_copy(update={"preferred_channel": None})})
    open_ = _waiting(ctx_for(deal, FakeCrmGateway(deal)))
    assert "complete sentences" in open_ and "Finish every sentence" in open_ and "sent to them" not in open_
    chosen = deal.model_copy(
        update={"contact": deal.contact.model_copy(update={"preferred_channel": "telegram"})}
    )
    assert "sent to them on Telegram as soon as it is approved" in _waiting(
        ctx_for(chosen, FakeCrmGateway(chosen))
    )
