"""27 Dec (live check; §11, #368): the AI never promises a delivery day; our salesperson confirms it on the
quotation. A check on the AI's own reply, whichever model wrote it."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.delivery import CONFIRM, Confirmed, promises, without_promises
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import AiRole, DealStage, QuoteLineView, QuoteView, TeamQuestion

NOBODY = Confirmed()
LIVE = (
    "We can supply 50 rolls of 1.5 kg (75 kg) of our 30 cm aluminium foil for delivery by 15 January 2027. "
    "Would you prefer to receive your quotation by WhatsApp, email or Telegram?"
)


@pytest.mark.parametrize(
    "said",
    [
        "We can supply 50 rolls (75 kg) of our 30 cm foil for delivery by 15 January 2027.",
        "We will deliver it to Dubai before January 20.",
        "Yes, we'll definitely have them all ready by 20/01/2027.",
        "Our team can ship these by then.",
        "We can meet your deadline.",
        "Your order will be delivered on 20 January 2027.",
        "The containers will arrive by 2027-01-20.",
        "Delivery by 20 January 2027 is possible.",
        "20 January works for us.",
        "We can deliver within 2 days.",
        "We are able to supply this in two weeks.",
        "يمكننا التسليم بحلول 15 يناير 2027.",
        "سنوصل الطلب بحلول 15 يناير.",
    ],
)
def test_a_delivery_day_nobody_confirmed_is_a_promise(said: str) -> None:
    assert promises(said, NOBODY) == [said]


@pytest.mark.parametrize(
    "said",
    [
        "I have noted Dubai and 20 January 2027 for your delivery.",
        "I have saved delivery by 20 January 2027; our sales team confirms it on the quotation.",
        "Our team will confirm whether we can deliver by 20 January 2027.",
        "Our salesperson will check if we can ship it by then.",
        "Can we deliver it to your store on 20 January?",
        "We can supply the 8325 container and its lid.",
        "We deliver across the UAE and ship worldwide.",
        "The quotation will be sent to you by email.",
        "Our salesperson will write to you on 5 January 2027.",
        "We can supply 12 units (12,000 pcs) of 1*1000 PCS each.",
        "1 December 2026 has already passed. By which date do you need them?",
        "لقد سجلت 15 يناير 2027 كموعد للتسليم.",
    ],
)
def test_what_is_no_promise(said: str) -> None:
    assert promises(said, NOBODY) == []


def _quoted(delivery: str | None) -> Any:
    line = QuoteLineView(
        description="8325 container",
        quantity=Decimal(5),
        unit="pcs",
        unit_price=Decimal(90),
        line_total=Decimal(450),
    )
    quote = QuoteView(
        quote_number="Q-1",
        version_no=1,
        status="sent",
        currency="AED",
        total=Decimal(450),
        valid_until=date(2027, 3, 1),
        lines=(line,),
        delivery_time_text=delivery,
    )
    return make_deal(DealStage.QUOTATION).model_copy(update={"latest_quote": quote})


def test_a_day_our_salesperson_confirmed_may_be_said() -> None:
    known = Confirmed.of(_quoted("By 20 January 2027"), [])
    assert promises("We will deliver by 20 January 2027, as on your quotation.", known) == []
    assert promises("We can deliver by then.", known) == []
    assert promises("We can also deliver by 10 January 2027.", known) != []  # another day than confirmed
    asked = TeamQuestion(asked="Can it be sooner?", answer="Yes, 10 January is fine.")
    deal = make_deal(DealStage.QUALIFIED).model_copy(update={"team_questions": (asked,)})
    assert promises("Good news: we can deliver by 10 January.", Confirmed.of(deal, [])) == []


def test_the_usual_delivery_time_a_tool_gave_may_be_said_but_never_the_buyers_wish() -> None:
    tool = ToolMessage(
        "Usual delivery time: 10\u201314 working days after order confirmation.", tool_call_id="1"
    )
    known = Confirmed.of(make_deal(DealStage.NEW), [HumanMessage("can you do 2 days?"), tool])
    assert promises("We can deliver in 10-14 working days after order confirmation.", known) == []
    assert promises("Yes, we can deliver in 2 days.", known) != []


def test_a_dropped_promise_leaves_a_whole_reply_with_its_question() -> None:
    out = without_promises(LIVE, NOBODY, "en")
    assert (
        out == f"{CONFIRM['en']} Would you prefer to receive your quotation by WhatsApp, email or Telegram?"
    )
    assert without_promises("يمكننا التسليم بحلول 15 يناير 2027.", NOBODY, "ar") == CONFIRM["ar"]


async def _reply(*script: str) -> tuple[str, AgentContext]:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    ctx = AgentContext(
        deal=gw.deal,
        spec=AgentRegistry().get(AiRole.LEAD_QUALIFICATION),
        channel="web_chat",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )
    agent = build_conversation_agent(ModelSet(ScriptedChatModel(script=list(script))))
    out = await agent.ainvoke({"messages": [HumanMessage("15 January 2027 is ok, 50 rolls")]}, context=ctx)
    last = out["messages"][-1]
    assert isinstance(last, AIMessage)
    return last.text, ctx


PROMISED = "We can supply 50 rolls for delivery by 15 January 2027. Where should the quotation go?"


async def test_the_ai_writes_the_reply_again_without_the_promise() -> None:
    good = "I have noted 50 rolls and delivery by 15 January 2027. Where should the quotation go?"
    text, ctx = await _reply(PROMISED, good)
    assert text == good
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("commitment", "rewritten")]


async def test_a_promise_made_twice_never_reaches_the_buyer() -> None:
    text, ctx = await _reply(PROMISED, PROMISED)
    assert text == f"{CONFIRM['en']} Where should the quotation go?"
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("commitment", "blocked")]
    assert not ctx.log.handoff  # the chat goes on: nothing here needs a person
