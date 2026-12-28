"""19 Dec (Hamthan, after his live Telegram test): the AI confirms the terms twice, then the order is locked.

* The buyer's first agreement only shows the terms; their clear yes to those terms drafts the final quote.
* "ok" agrees to our latest offer, never to the first quoted price (his Q-2026-00003 v3 came back at the original
  price).
* A locked order (the final quote waits for Approval 2, or was approved) is never negotiated again: price talk on
  it goes to the salesperson and the buyer gets the locked-order line with the work phone; anything else is
  answered as usual, so the chat never stops. 28 Dec (fix.md 28, 29): the thank-you and the lock line are fixed
  and ask nothing; only a clear request to change the order opens it (test_quotation_changes).
"""

from __future__ import annotations

from decimal import Decimal

from test_change_requests import ctx_for

from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.llm.service import ModelSet
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealContext, DealStage
from kx.core.price_guard import check_prices

PHONE = "+971501234567"
OFFER = Decimal("0.2367")


def deal_in(agreement: str | None, stage: DealStage = DealStage.NEGOTIATION) -> DealContext:
    deal = make_deal(stage, allowed=[("0.25", "unit"), ("0.2367", "offer round 1")], unit_price="0.25")
    assert deal.order is not None
    state = {None: "open", "to_confirm": "shown", "locked": "confirmed"}[agreement]
    order = deal.order.model_copy(update={"state": state, "asks": 0 if agreement is None else 1})
    update = {"salesperson_name": "Sara", "salesperson_phone": PHONE, "latest_offer": OFFER, "order": order}
    return deal.model_copy(update={**update, "agreement": agreement})


async def test_the_buyers_yes_to_the_terms_shown_drafts_the_final_quote() -> None:
    deal = deal_in("to_confirm")
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="accept")])
    ctx = ctx_for(deal, gw)
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": "Yes, go ahead"}, context=ctx)
    assert gw.calls == [("mark_agreed", None)]  # no new round: the price was agreed one turn before
    assert "WAITING FOR THE BUYER'S YES" in str(model.calls[0][0].content)
    assert out["reply"] == (
        "Thank you, Omar! Your final quotation for PET bottle 500 ml is being prepared, and Sara from our sales "
        f"team will send it to you shortly. Your enquiry reference ID is {deal.number}."
    )
    assert out["status"] == "ok" and ctx.log.no_question and len(model.calls) == 1


async def test_a_yes_to_an_order_that_changed_meanwhile_shows_the_new_one() -> None:
    """Only a yes to the latest summary counts: our salesperson changed the order after we had shown it."""
    deal = deal_in("to_confirm")
    assert deal.order is not None
    deal = deal.model_copy(update={"order": deal.order.model_copy(update={"state": "open"})})
    gw = FakeCrmGateway(deal)
    ctx = ctx_for(deal, gw)
    model = ScriptedChatModel(script=[BuyerAsk(intent="accept"), "Lovely, Omar!"])
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": "Yes"}, context=ctx)
    assert [c[0] for c in gw.calls] == ["mark_agreed"] and gw.deal.agreement == "to_confirm"  # refused
    assert out["reply"] == "Lovely, Omar!" and ctx.log.show_order == "confirm"


async def test_a_new_price_while_we_wait_for_the_yes_is_a_new_round_not_an_agreement() -> None:
    deal = deal_in("to_confirm")
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="accept", ask_unit_price=Decimal("0.22")), "Let me check."]
    )
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "Yes at AED 0.22"}, context=ctx_for(deal, gw))
    names = [c[0] for c in gw.calls]
    assert names[0] == "evaluate_counter" and "mark_agreed" not in names


async def test_ok_agrees_to_our_latest_offer_and_shows_the_terms_with_it() -> None:
    deal = deal_in(None)
    accept = CounterVerdict(
        kind=CounterVerdictKind.ACCEPT, offer_unit_price=OFFER, currency="AED", concessions_left=1
    )
    gw = FakeCrmGateway(deal, [accept])
    ctx = ctx_for(deal, gw)
    model = ScriptedChatModel(script=[BuyerAsk(intent="accept"), "Great, Omar!"])
    await build_deal_graph(ModelSet(model)).ainvoke({"text": "ok"}, context=ctx)
    assert gw.calls == [("evaluate_counter", OFFER)] and ctx.log.show_order == "confirm"
    assert ctx.deal.order is not None and ctx.deal.order.lines[0].unit_price == OFFER  # never the quoted 0.25


async def test_price_talk_on_a_locked_order_goes_to_the_salesperson_with_the_work_phone() -> None:
    deal = deal_in("locked")  # the final quote waits for Approval 2 (still NEGOTIATION)
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.22"))])
    text = "Can you still do 0.22?"
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    ((name, (kind, words, fields)),) = gw.calls  # no ladder round, no second final quote
    assert (name, kind, words, fields[0].field) == ("raise_change_request", "other", text, "price")
    assert out["reply"] == (
        f"Your order (50,000 pcs of PET bottle 500 ml, enquiry reference ID {deal.number}) is confirmed and "
        "locked at the agreed terms, and Sara from our sales team is taking care of it from here. If it is "
        f"urgent, you can reach Sara from our sales team on {PHONE}."
    )
    assert "LOCKED ORDER" in str(model.calls[0][0].content)
    assert check_prices(out["reply"], deal.allowed_prices).ok  # the work phone is not read as a price


async def test_anything_else_on_a_locked_order_is_answered_as_usual() -> None:
    deal = deal_in("locked")
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="other")])
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "How do I track my order?"}, context=ctx_for(deal, gw)
    )
    assert gw.calls == [] and out["status"] == "conversation"  # the conversation agent answers it
