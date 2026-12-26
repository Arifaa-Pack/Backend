"""4 Dec SRS review (§5, §7A.1, §12.3, §14.2), the deal graph:

* after the final quote (READY_TO_CLOSE) a price counter is the salesperson's: a change request, never a ladder
  step or a second final quote (before, the AI reopened the price on the buyer's other channels); an agreement
  there is already recorded, so it is thanked for, never drafted again (#248, 16 Dec);
* the AI confirms the quantity the CRM's answer is for (the final quote's), not the buyer's words or the
  quote's line alone (before: "Deal at 0.2367" after trading up to 70,000 was confirmed as 50,000 pcs).
"""

from __future__ import annotations

from decimal import Decimal

from test_change_requests import ctx_for

from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.llm.service import ModelSet
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage


async def test_after_the_final_quote_a_price_talk_goes_to_the_salesperson() -> None:
    deal = make_deal(DealStage.READY_TO_CLOSE, allowed=[("0.2367", "unit")], unit_price="0.2367").model_copy(
        update={"salesperson_name": "Sara"}
    )
    gw = FakeCrmGateway(deal)
    question = "Which delivery city should we plan for?"
    model = ScriptedChatModel(script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.22")), question])
    text = "Can you do 0.22?"
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    names = [c[0] for c in gw.calls]
    assert "evaluate_counter" not in names and "mark_agreed" not in names
    ((name, (kind, words, fields)),) = gw.calls
    assert (name, kind, words) == ("raise_change_request", "other", text)
    assert fields[0].field == "price"
    assert "Sara" in out["reply"] and "0.22" not in out["reply"] and out["reply"].endswith(question)


async def test_after_the_final_quote_an_agreement_gets_the_locked_order_line_and_is_never_drafted_again() -> (
    None
):
    """#248 (16 Dec): the agreement is already recorded (Approval 2 approved the final quotation). Before, an
    "OK, confirmed" here raised a price change request and promised an updated quotation. 19 Dec: the order is
    locked; the buyer gets the locked-order line and a question about their next order."""
    deal = make_deal(DealStage.READY_TO_CLOSE, allowed=[("0.2367", "unit")], unit_price="0.2367").model_copy(
        update={"salesperson_name": "Sara", "agreement": "locked"}
    )
    gw = FakeCrmGateway(deal)
    question = "Do you also need any other container size for a future order?"
    model = ScriptedChatModel(script=[BuyerAsk(intent="accept"), question])
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": "OK confirmed"}, context=ctx_for(deal, gw))
    assert gw.calls == [] and out["reply"].startswith("Your order (")
    assert f"enquiry reference ID {deal.number}" in out["reply"]  # #374: never "order number"
    assert "locked at the agreed terms" in out["reply"] and out["reply"].endswith(question)
    assert "updated quotation" not in out["reply"]
    assert "separate new order" in str(model.calls[-1][0].content)  # the next order, not this one


async def test_the_ai_confirms_the_quantity_the_crm_drafts_the_final_with() -> None:
    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.2367", "unit")], unit_price="0.25")
    accept = CounterVerdict(
        kind=CounterVerdictKind.ACCEPT,
        offer_unit_price=Decimal("0.2367"),
        currency="AED",
        concessions_left=1,
        quantity=Decimal(70_000),
    )
    gw = FakeCrmGateway(deal, [accept])
    model = ScriptedChatModel(
        script=[
            BuyerAsk(intent="accept", ask_unit_price=Decimal("0.2367")),
            "Agreed: 70,000 pcs at AED 0.2367, total before VAT AED 16,569.00.",
        ]
    )
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "Deal at 0.2367."}, context=ctx_for(deal, gw))
    instruction = str(model.calls[-1])
    assert "70,000" in instruction and "16,569.00" in instruction
    assert "50,000" not in instruction
