"""WP4 (agents): anything that is not price becomes a change request (the SRS §13, D12).

Done when: "Can you deliver in 5 days?" creates a change request, with no promise in the reply.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent, final_reply
from kx.agents.graphs.deal import BuyerAsk, build_deal_graph
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, ChangeField, CounterVerdict, CounterVerdictKind, DealContext, DealStage
from kx.core.price_guard import check_prices

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()
# promises the AI must never make on a change it cannot decide (§13.1 "acknowledges without promising")
PROMISE = re.compile(
    r"\b(yes,? we can|we can deliver|no problem|guarantee|confirmed|will deliver|free)\b", re.I
)


def ctx_for(deal: DealContext, gw: FakeCrmGateway, role: AiRole = AiRole.DEAL_CLOSER) -> AgentContext:
    return AgentContext(
        deal=deal, spec=REG.get(role), channel="whatsapp", language="en", gateway=gw, prompts=PROMPTS
    )


def sara_deal() -> DealContext:
    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "unit")], unit_price="0.25")
    return deal.model_copy(update={"salesperson_name": "Sara"})


async def test_scenario_4_faster_delivery_becomes_a_change_request_with_no_promise() -> None:
    deal = sara_deal()
    gw = FakeCrmGateway(deal)
    question = "Which city should the delivery go to?"
    model = ScriptedChatModel(
        script=[
            BuyerAsk(
                intent="change", change_type="delivery", change_field="delivery_time", requested="5 days"
            ),
            question,
        ]
    )
    text = "Can you deliver in 5 days?"
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    ((name, (kind, words, fields)),) = gw.calls
    assert (name, kind, words) == ("raise_change_request", "delivery", text)
    assert fields == (ChangeField(field="delivery_time", requested="5 days"),)
    assert out["reply"] == (
        "Good question — I've passed this to Sara from our sales team. "
        "You'll get an updated quotation within 4 working hours. " + question  # #150: the AI's question
    )
    assert PROMISE.search(out["reply"]) is None
    assert check_prices(out["reply"], ()).ok  # no amount at all
    # the reading, then the question after the fixed phrase (the phrase itself is not LLM-written)
    assert len(model.calls) == 2 and "Never offer a sample, a lid" in str(model.calls[1][0].content)


@pytest.mark.parametrize(
    "text",
    [
        "What payment terms do you offer?",
        "Can we pay 30% advance and the rest by bank transfer?",
        "هل يمكن الدفع لاحقاً؟",
    ],
)
async def test_payment_always_goes_to_the_salesperson(text: str) -> None:
    """#249 / #301 (16 Dec): the model reads the payment part (no word list); the salesperson gets it."""
    deal = sara_deal()
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="other", payment=text), "Is there anything else about the order I can note?"]
    )
    out = await build_deal_graph(ModelSet(model)).ainvoke({"text": text}, context=ctx_for(deal, gw))
    assert gw.calls[0][0] == "raise_change_request" and gw.calls[0][1][0] == "payment"
    assert "evaluate_counter" not in [c[0] for c in gw.calls]
    # #7 (1 Dec): the salesperson talks payment; the buyer is told so, never promised an updated quotation
    assert "payment details" in out["reply"] or "الدفع" in out["reply"]
    assert "quotation" not in out["reply"] and "advance" not in out["reply"].lower()


async def test_quantity_outside_the_tiers_raises_a_quantity_change_request() -> None:
    deal = sara_deal()
    verdict = CounterVerdict(
        kind=CounterVerdictKind.CHANGE_REQUEST,
        offer_unit_price=None,
        currency="AED",
        concessions_left=3,
        reason="quantity_outside_tiers",
    )
    gw = FakeCrmGateway(deal, [verdict])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.25"), ask_quantity=Decimal(3000))]
    )
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "Only 3,000 pieces at AED 0.25"}, context=ctx_for(deal, gw)
    )
    assert [c[0] for c in gw.calls] == ["evaluate_counter", "raise_change_request"]
    assert gw.calls[1][1][0] == "quantity" and gw.calls[1][1][2][0].requested == "3,000 pcs"
    assert "updated quotation within 4 working hours" in out["reply"]


async def test_tier_change_promises_a_revised_quote_without_a_price() -> None:
    deal = sara_deal()
    verdict = CounterVerdict(
        kind=CounterVerdictKind.REQUOTE,
        offer_unit_price=None,
        currency="AED",
        concessions_left=3,
        reason="tier_change",
        requires_approval=True,
    )
    gw = FakeCrmGateway(deal, [verdict])
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="counter", ask_unit_price=Decimal("0.24"), ask_quantity=Decimal(50000))]
    )
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "What about 50,000 at AED 0.24?"}, context=ctx_for(deal, gw)
    )
    assert "revised quotation" in out["reply"] and "Sara from our sales team" in out["reply"]
    assert check_prices(out["reply"], ()).ok


async def test_no_salesperson_yet_names_the_team() -> None:
    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "unit")], unit_price="0.25")
    gw = FakeCrmGateway(deal)
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="change", change_type="samples", requested="2 samples")]
    )
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "Can I get samples?"}, context=ctx_for(deal, gw)
    )
    assert out["reply"].startswith("Good question — I've passed this to our sales team.")


async def test_conversation_agents_have_the_raise_change_request_tool() -> None:
    deal = sara_deal().model_copy(update={"stage": DealStage.QUOTATION})
    gw = FakeCrmGateway(deal)
    ctx = ctx_for(deal, gw, AiRole.COMMUNICATION)
    model = ScriptedChatModel(
        script=[
            tool_call(
                "raise_change_request",
                {
                    "type": "printing",
                    "buyer_words": "Can you print our logo on the lid?",
                    "field": "printing",
                    "requested": "logo on the lid",
                },
            ),
            "Good question — I've passed this to Sara from our sales team.",
        ]
    )
    agent = build_conversation_agent(ModelSet(model))
    out = await agent.ainvoke({"messages": [HumanMessage("Can you print our logo on the lid?")]}, context=ctx)
    assert gw.calls[0][0] == "raise_change_request" and gw.calls[0][1][0] == "printing"
    assert [t.status for t in ctx.log.tool_calls] == ["ok"]
    assert final_reply(out["messages"]) is not None


async def _call_before_a_quote(stage: DealStage, type_: str, words: str) -> tuple[FakeCrmGateway, str]:
    """One raise_change_request tool call on a deal with no quotation yet; returns the gateway and the result."""
    deal = make_deal(stage).model_copy(update={"salesperson_name": "Sara"})
    gw = FakeCrmGateway(deal)
    ctx = ctx_for(deal, gw, AiRole.LEAD_QUALIFICATION)
    call = {"type": type_, "buyer_words": words, "field": type_, "requested": words}
    model = ScriptedChatModel(script=[tool_call("raise_change_request", call), "Noted, thank you."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(words)]}, context=ctx
    )
    result = next(m.content for m in out["messages"] if isinstance(m, ToolMessage))
    return gw, str(result)


@pytest.mark.parametrize("stage", [DealStage.NEW, DealStage.QUALIFIED])
async def test_a_delivery_wish_before_any_quotation_is_the_requirement_not_a_change_request(
    stage: DealStage,
) -> None:
    """Live test 2 Dec (Claude): "delivery within the next two weeks" during qualification became a change
    request, whose holding line then blocked the quotation. §13: a change request changes an issued quote."""
    gw, result = await _call_before_a_quote(stage, "delivery", "Delivery within the next two weeks.")
    assert "raise_change_request" not in [c[0] for c in gw.calls]
    assert result.startswith("not raised") and "update_requirement" in result and "needed_by" in result


@pytest.mark.parametrize("stage", [DealStage.NEW, DealStage.QUALIFIED])
async def test_printing_before_any_quotation_is_saved_on_the_requirement(stage: DealStage) -> None:
    """§23 scenario 5 (17 Dec live test, Gemini Pro): a logo on the lid was raised as a change request three
    times ("an updated quotation within 4 working hours", before any quotation existed) and the CRM then
    quoted the plain container at list price. Saved on the requirement, the CRM makes it a Pricing needed task."""
    gw, result = await _call_before_a_quote(stage, "printing", "2-colour logo on the lid, red and black")
    assert "raise_change_request" not in [c[0] for c in gw.calls]
    (patch,) = [c[1] for c in gw.calls if c[0] == "update_requirement"]
    assert patch.spec == {"printing": "2-colour logo on the lid, red and black"}
    assert result.startswith("saved on the requirement") and "4 working hours" not in result


async def test_samples_before_any_quotation_still_go_to_the_salesperson() -> None:
    gw, result = await _call_before_a_quote(DealStage.NEW, "samples", "Can I get 2 samples first?")
    assert gw.calls[0][0] == "raise_change_request" and gw.calls[0][1][0] == "samples"
    assert result.startswith("raised")
