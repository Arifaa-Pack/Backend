"""WP-H9 (16 Dec, Hamthan): the router and the deal graph read the buyer's message, never a word list.

* #301: no predefined keywords decide; #246: a qualified deal's turn needs no price word;
* #247 / #244: every message after a quote goes to the deal graph, whose one reading sees the history;
* #248 / #245: agreement in any wording, a quotation of several lines too; #249: agreement with payment;
* #250: a change read by its meaning; #251 / #150: the open request's hold with the AI's own question;
* #326: one SMART reading on a money turn, the FAST tier writes the reply.
All with a scripted model (the fake model's script is the reading, then each reply).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.graphs.hold import holding_line
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, GraphName, ModelTier, Phrase
from kx.agents.router.service import route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import RECURSION_LIMIT, GraphRunner
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import (
    AiRole,
    CounterVerdict,
    CounterVerdictKind,
    DealContext,
    DealStage,
    QuoteLineView,
    QuoteView,
)
from kx.core.price_guard import check_prices
from kx.core.texts import TEXTS

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()
SARA = "Sara from our sales team"
QUESTION = "Which city should the containers go to?"
ACCEPTED = CounterVerdict(
    kind=CounterVerdictKind.ACCEPT, offer_unit_price=Decimal("0.25"), currency="AED", concessions_left=3
)


def ctx_for(deal: DealContext, gw: FakeCrmGateway) -> AgentContext:
    return AgentContext(
        deal=deal,
        spec=REG.get(AiRole.DEAL_CLOSER),
        channel="whatsapp",
        language="en",
        gateway=gw,
        prompts=PROMPTS,
    )


def quoted(stage: DealStage = DealStage.NEGOTIATION) -> DealContext:
    deal = make_deal(stage, allowed=[("0.25", "line 1 unit price")], unit_price="0.25")
    return deal.model_copy(update={"salesperson_name": "Sara"})


def two_lines() -> DealContext:
    """A quotation of two lines (a container and its lid), as it was sent."""

    def line(description: str, price: str) -> QuoteLineView:
        p = Decimal(price)
        return QuoteLineView(
            description=description, quantity=Decimal(20_000), unit="pcs", unit_price=p, line_total=p * 20_000
        )

    quote = QuoteView(
        quote_number="Q-1002",
        version_no=1,
        status="sent",
        currency="AED",
        total=Decimal("12600.00"),
        valid_until=None,
        lines=(line("8325 container", "0.42"), line("8325 lid", "0.18")),
    )
    allowed = [("0.42", "line 1 unit price"), ("0.18", "line 2 unit price"), ("12000", "subtotal")]
    deal = make_deal(DealStage.NEGOTIATION, allowed=allowed).model_copy(update={"latest_quote": quote})
    return deal.model_copy(update={"salesperson_name": "Sara"})


async def deal_turn(model: ScriptedChatModel, deal: DealContext, gw: FakeCrmGateway, text: str) -> str:
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    return str(out["reply"])


# ---------------------------------------------------------------- #247 / #301: the reading, not words
async def test_every_wording_of_agreement_is_read_with_the_history() -> None:
    """K-3 (#248): "Okay let's close the deal" matched no agreement word; the model reads it, with the turns
    before it, and the agreement is recorded."""
    deal = quoted()
    gw = FakeCrmGateway(deal, [ACCEPTED])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="accept"), "Wonderful, confirmed at AED 0.25 per piece."]
    )
    history = [
        HumanMessage("Is 0.25 really your best?"),
        AIMessage("AED 0.25 per piece is our quoted price."),
    ]
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "Okay let's close the deal", "history": history}, context=ctx_for(deal, gw)
    )
    reading = str(model.calls[0][0].content)
    assert "Buyer: Is 0.25 really your best?" in reading and "Us: AED 0.25 per piece" in reading
    # 19 Dec: the first agreement reads the terms back; the buyer's yes drafts the final quote
    assert [c[0] for c in gw.calls] == ["evaluate_counter", "read_back_terms"] and out["status"] == "ok"


async def test_a_quotation_of_several_lines_agreed_in_words_is_read_back_line_by_line() -> None:
    """#248: before, only a one-line quote could be accepted without a price; the buyer's "go ahead with
    both" got an answer and no final quotation. 19 Dec: every line is read back and the buyer asked to
    confirm (the CRM drafts the final version of every line on their yes); no new amount (the final
    quotation carries the total)."""
    deal = two_lines()
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[
            BuyerAsk(intent="accept"),
            "Thank you! Both lines are confirmed; the final quotation follows.",
        ]
    )
    reply = await deal_turn(model, deal, gw, "Fine, go ahead with both")
    assert [c[0] for c in gw.calls] == ["read_back_terms"]  # no single price to evaluate
    instruction = str(model.calls[1][0].content)
    assert "Read back the agreed items: 20,000 pcs of 8325 container; 20,000 pcs of 8325 lid" in instruction
    assert "confirm them with a clear yes" in instruction
    assert "State no new amount" in instruction and check_prices(reply, deal.allowed_prices).ok


async def test_an_agreement_that_mentions_payment_is_recorded_and_the_payment_goes_to_the_salesperson() -> (
    None
):
    """K-4 (#249): "We accept, I'll pay the advance by bank transfer, please proceed" used to be a payment
    question only. The agreement is recorded (the final quote) and the payment part goes to the salesperson."""
    deal = quoted()
    gw = FakeCrmGateway(deal, [ACCEPTED])
    reading = BuyerAsk(intent="accept", payment="I'll pay the advance by bank transfer")
    model = ScriptedChatModel(script=[reading, "Thank you! Confirmed: AED 0.25 per piece."])
    reply = await deal_turn(
        model, deal, gw, "We accept, I'll pay the advance by bank transfer, please proceed"
    )
    assert {"evaluate_counter", "read_back_terms", "raise_change_request"} == {c[0] for c in gw.calls}
    ((kind, _, fields),) = [c[1] for c in gw.calls if c[0] == "raise_change_request"]
    assert kind == "payment" and fields[0].requested == "I'll pay the advance by bank transfer"
    assert (
        reply
        == f"Thank you! Confirmed: AED 0.25 per piece. {SARA} will go through the payment details with you."
    )


async def test_a_change_is_read_by_its_meaning_and_left_to_the_salesperson() -> None:
    """K-5 (#250): no change words; the salesperson decides, the buyer gets the fixed sentence and the AI's
    next question (never a sample or a lid on its own, #150)."""
    deal = quoted()
    gw = FakeCrmGateway(deal)
    reading = BuyerAsk(
        intent="change", change_type="delivery", change_field="delivery_time", requested="before Eid"
    )
    model = ScriptedChatModel(script=[reading, QUESTION])
    reply = await deal_turn(model, deal, gw, "We would need the goods before Eid")
    assert gw.calls[0][0] == "raise_change_request" and gw.calls[0][1][0] == "delivery"
    fixed = PROMPTS.phrase(Phrase.CHANGE_REQUEST, "en").format(name=SARA, hours=4)
    assert reply == f"{fixed} {QUESTION}"
    assert "Never offer a sample, a lid" in str(model.calls[1][0].content)


async def test_the_question_comes_from_the_deal_when_the_model_cannot_write_it() -> None:
    deal = quoted()
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="change", change_type="samples", requested="2 samples")]
    )
    reply = await deal_turn(model, deal, gw, "Can I get 2 samples?")  # nothing scripted for the question
    assert reply.startswith("Good question") and reply.rstrip().endswith("?")


# ---------------------------------------------------------------- #251 / #150: the open request
async def test_price_talk_about_the_open_change_request_is_held_with_the_ais_question() -> None:
    """#251: whether a message is about the open request is the model's reading (no price words). The
    holding line names the request (the new price comes with the revised quotation), the AI asks one
    question, the salesperson is reminded; no CRM verdict, no price."""
    deal = quoted().model_copy(update={"open_request": "change_request"})
    gw = FakeCrmGateway(deal)
    reading = BuyerAsk(intent="counter", ask_unit_price=Decimal("0.22"), about_open_request=True)
    model = ScriptedChatModel(script=[reading, QUESTION])
    reply = await deal_turn(model, deal, gw, "So can you do 0.22 now?")
    assert gw.calls == [("realert", "open_request")]
    fixed = PROMPTS.phrase(Phrase.HOLD_CHANGE_REQUEST, "en")
    assert reply == f"{fixed} {QUESTION}" and "revised quotation" in fixed
    assert "OPEN REQUEST" in str(model.calls[0][0].content) and check_prices(reply, ()).ok


async def test_a_message_not_about_the_open_request_is_answered_as_usual() -> None:
    deal = quoted().model_copy(update={"open_request": "special_price"})
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(script=[BuyerAsk(intent="other", about_open_request=False)])
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "Do you also make lids for it?"}, context=ctx_for(deal, gw)
    )
    assert out["status"] == "conversation" and gw.calls == []  # the conversation agent answers it


def test_a_repeated_hold_varies_its_fixed_sentence() -> None:
    """#113 rule 3: never the same holding line twice in a row, now that the AI's question follows it."""
    first = PROMPTS.phrase(Phrase.HOLD_SPECIAL_PRICE, "en")
    history = [AIMessage(f"{first} {QUESTION}")]
    again = holding_line(PROMPTS, "special_price", history, "en", SARA)
    assert again == PROMPTS.phrase(Phrase.HOLD_AGAIN, "en").format(name=SARA)


@pytest.mark.parametrize(
    "key",
    [
        "ai.manager_60",
        "ai.hold_special_price",
        "ai.hold_change_request",
        "ai.hold_review",
        "ai.hold_again",
        "ai.hold_again_2",
        "ai.change_request",
        "ai.payment_to_salesperson",
    ],
)
@pytest.mark.parametrize("language", ["en", "ar"])
def test_the_fixed_lines_keep_only_their_fixed_sentence(key: str, language: str) -> None:
    """#150: no fixed "would you like a sample or the lid option?": the question is the AI's."""
    text = TEXTS.raw(key, language)
    assert "?" not in text and "؟" not in text
    assert "sample" not in text and "عينة" not in text  # عينة, a sample


# ---------------------------------------------------------------- #326: one SMART reading, FAST replies
def runner_with(smart: ScriptedChatModel, fast: ScriptedChatModel) -> GraphRunner:
    models = ModelRouter.static(fast)
    models._cache[ModelTier.SMART] = ModelSet(smart)
    return GraphRunner(models, REG)


async def test_a_money_turn_reads_once_on_the_smart_tier_and_replies_on_the_fast_tier() -> None:
    deal = quoted()
    counter = CounterVerdict(
        kind=CounterVerdictKind.COUNTER, offer_unit_price=Decimal("0.24"), currency="AED", concessions_left=2
    )
    gw = FakeCrmGateway(deal, [counter])
    smart = ScriptedChatModel(script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.20"))])
    fast = ScriptedChatModel(script=["We can do AED 0.24 per piece."])
    rt = route(deal, channel="whatsapp")
    assert rt.graph is GraphName.DEAL
    reply, status = await runner_with(smart, fast).run(
        rt, ctx_for(deal, gw), "too high for us, 0.20?", (), {"recursion_limit": RECURSION_LIMIT}
    )
    assert (len(smart.calls), len(fast.calls), status) == (1, 1, "ok") and reply and "0.24" in reply


async def test_a_question_not_about_the_quotation_goes_to_the_conversation_agent() -> None:
    """#247: the deal graph reads every message after a quote; a product question is answered by the
    conversation agent (tools, approved content) as the role on an open quote, on the FAST tier (#326)."""
    deal = quoted()
    gw = FakeCrmGateway(deal)
    smart = ScriptedChatModel(script=[BuyerAsk(intent="other")])
    fast = ScriptedChatModel(script=["Yes, the 8325 container has a matching lid. How many would you need?"])
    ctx = ctx_for(deal, gw)
    reply, _ = await runner_with(smart, fast).run(
        route(deal), ctx, "Do you also make lids for it?", (), {"recursion_limit": RECURSION_LIMIT}
    )
    assert ctx.spec.role is AiRole.COMMUNICATION and ctx.spec.tier is ModelTier.FAST
    assert reply and "matching lid" in reply and len(smart.calls) == 1 and gw.calls == []
