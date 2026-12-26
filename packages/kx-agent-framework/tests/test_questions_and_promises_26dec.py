"""26 Dec (Hamthan's picks): the end of a reply.

#375 a question our last three replies asked is never asked again, another useful one is; #376 a reply that
promises an answer from our team always has a card behind it, and the answer comes back to the buyer; #377 a
buyer who asks for a person has our salesperson alerted first; #378 a reminder is promised only when it is set.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.promises import promised_answer
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, Phrase
from kx.agents.router.service import GraphName, Route
from kx.agents.runtime.context import AgentContext, ToolCallRecord
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.next_step import channel_asked, lately_asked, likeness, open_questions
from kx.agents.runtime.questions import QuestionRead, with_fresh_question
from kx.agents.runtime.service import AgentService, ClosingRead
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, DealStage, TeamQuestion

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()
ROUTE = Route("reply", GraphName.CONVERSATION, AiRole.LEAD_QUALIFICATION, "pre_quote")
WHICH = "Which container size would you like?"


def _gateway(stage: DealStage = DealStage.NEW, *, chosen: bool = True, **deal: Any) -> FakeCrmGateway:
    base = make_deal(stage)
    contact = base.contact.model_copy(update={"preferred_channel": "whatsapp" if chosen else None})
    return FakeCrmGateway(base.model_copy(update={"contact": contact, **deal}))


def _service(
    gw: FakeCrmGateway, *script: Any, channel: str = "web_chat", **ctx: Any
) -> tuple[AgentService, AgentContext]:
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=gw,
        models=ModelRouter.static(ScriptedChatModel(script=list(script))),
        company_name="Arifa Pack",
    )
    context = AgentContext(
        deal=gw.deal,
        spec=REG.get(AiRole.LEAD_QUALIFICATION),
        channel=channel,  # type: ignore[arg-type]
        language="en",
        gateway=gw,
        prompts=PROMPTS,
        **ctx,
    )
    return svc, context


async def _said(svc: AgentService, ctx: AgentContext, buyer: str, reply: str) -> str:
    """The reply as the buyer reads it (the turn's last steps, on the AI's own words)."""
    history = [HumanMessage("hi"), AIMessage("Hello! I'm Arifa Pack's AI assistant.")]
    return (await svc._finished(ctx, ROUTE, buyer, reply, history))[0]


# ---------------------------------------------------------------- #375
def test_the_questions_of_the_last_three_replies_are_known() -> None:
    said = ["Hello! What do you need?", f"Sure. {WHICH}", "Noted.", "We do both. By when? And where to?"]
    assert lately_asked(said) == (WHICH, "By when?", "And where to?")
    assert channel_asked(["Would you like it on WhatsApp or by email?"])
    assert not channel_asked(["We are on WhatsApp and email.", "Is this your WhatsApp number?"])


def test_two_questions_are_alike_by_their_words_in_any_script() -> None:
    assert likeness(WHICH, "Which container size would you like") == 1.0
    assert likeness(WHICH, "By when do you need the delivery?") < 0.4
    assert likeness("您需要多少个？", "您需要多少个呢？") > 0.8  # no spaces: letter by letter


def test_the_next_fixed_questions_come_in_the_order_the_quotation_needs_them() -> None:
    questions = open_questions(_gateway().deal, "web_chat", PROMPTS, "en")
    assert questions[0] == PROMPTS.phrase(Phrase.NEXT_PRODUCT, "en") and len(questions) > 1
    assert len(set(questions)) == len(questions)


async def test_a_question_asked_again_word_for_word_becomes_the_models_other_one() -> None:
    """Live test 23 Dec: "Which container would you like?" six times in one chat."""
    gw = _gateway()
    other = "Will the food go in hot or cold?"
    svc, ctx = _service(gw, QuestionRead(same=True, other=other), asked_lately=(WHICH,))
    out = await _said(svc, ctx, "for biryani", f"Biryani keeps well in our deep containers. {WHICH}")
    assert out == f"Biryani keeps well in our deep containers. {other}"


async def test_the_same_question_in_other_words_is_read_once() -> None:
    svc, ctx = _service(
        _gateway(), QuestionRead(same=True, other="Do you serve it with a lid on?"), asked_lately=(WHICH,)
    )
    out = await _said(svc, ctx, "ok", "Good choice. What size of container would you like?")
    assert out == "Good choice. Do you serve it with a lid on?"
    svc, ctx = _service(_gateway(), QuestionRead(same=False), asked_lately=("How many units do you need?",))
    new = "How many units do you need for the lids?"
    assert (await _said(svc, ctx, "ok", f"Good choice. {new}")).endswith(new)  # a new question stays


async def test_a_question_with_nothing_in_common_costs_no_reading() -> None:
    svc, ctx = _service(_gateway(), asked_lately=(WHICH,))  # an empty script: a model call would fail
    out = await _said(svc, ctx, "ok", "Noted. By when do you need the delivery?")
    assert out == "Noted. By when do you need the delivery?"


@pytest.mark.parametrize(
    "bad",
    [
        "Shall I offer you AED 0.20 per piece?",  # a price
        "It is ISO 22000 certified, is that fine?",  # a certificate nobody named
        "We will call you.",  # no question
        "",
        WHICH,  # the very same again
        "كم وحدة تحتاج؟",  # another language than the chat's
    ],
)
async def test_the_models_question_passes_the_same_checks_or_the_next_fixed_one_is_asked(bad: str) -> None:
    gw = _gateway()
    svc, ctx = _service(gw, QuestionRead(same=True, other=bad), asked_lately=(WHICH,))
    out = await _said(svc, ctx, "hmm", f"We have many sizes. {WHICH}")
    fixed = open_questions(gw.deal, "web_chat", PROMPTS, "en")
    assert out in {f"We have many sizes. {q}" for q in fixed}


async def test_when_every_useful_question_was_asked_the_reply_ends_without_one() -> None:
    gw = _gateway()
    fixed = tuple(open_questions(gw.deal, "web_chat", PROMPTS, "en"))
    svc, ctx = _service(gw, QuestionRead(same=True, other=""), asked_lately=fixed)
    assert await _said(svc, ctx, "hmm", f"We have many sizes. {fixed[0]}") == "We have many sizes."
    svc, ctx = _service(gw, ClosingRead(closing=False), asked_lately=fixed)
    assert await _said(svc, ctx, "hmm", "We have many sizes.") == "We have many sizes."  # none is added


async def test_a_failed_reading_only_keeps_a_question_that_is_not_word_for_word_the_same() -> None:
    svc, ctx = _service(_gateway(), RuntimeError("down"), asked_lately=(WHICH,))
    kept = "Good choice. What size of container would you like?"
    assert await _said(svc, ctx, "ok", kept) == kept
    svc, ctx = _service(_gateway(), RuntimeError("down"), asked_lately=(WHICH,))
    assert WHICH not in await _said(svc, ctx, "ok", f"Good choice. {WHICH}")


async def test_a_question_a_tool_needs_answered_is_asked_again() -> None:
    """Live check 27 Dec: "5 cartons" could not be counted, the AI asked for the units, and this check replaced
    its question with "WhatsApp, email or Telegram?": the buyer's quantity was lost without a word."""
    units = "How many units or pieces do you need?"
    svc, ctx = _service(
        _gateway(), asked_lately=("How many units do you need?",)
    )  # no reading: it would fail
    ctx.log.ask_again = True
    out = await _said(svc, ctx, "5 cartons", f"Noted for Dubai. {units}")
    assert out == f"Noted for Dubai. {units}"


async def test_a_second_change_with_other_figures_is_a_new_question() -> None:
    before = (
        "Shall we revise your quotation for the 8325 container to 20 units, delivered by 20 January 2027?"
    )
    now = before.replace("20 units", "25 units")
    svc, ctx = _service(_gateway(), QuestionRead(same=False), asked_lately=(before,))
    assert await _said(svc, ctx, "make it 25", now) == now
    svc, ctx = _service(_gateway(), RuntimeError("down"), asked_lately=(before,))
    assert await _said(svc, ctx, "make it 25", now) == now  # nor when the reading fails


async def test_a_spoken_reply_never_waits_for_a_reading() -> None:
    svc, ctx = _service(_gateway(), channel="web_voice", asked_lately=(WHICH,))
    models = svc.runner.models
    fixed = open_questions(ctx.deal, "web_voice", PROMPTS, "en")
    out = await with_fresh_question(models, ctx, "ok", f"Good choice. {WHICH}", fixed)
    assert out == f"Good choice. {fixed[0]}"


def test_the_ai_reads_what_it_asked_and_our_teams_answers() -> None:
    questions = (
        TeamQuestion(asked="monthly capacity?", answer="Two million pieces a month."),
        TeamQuestion(asked="Do you have BRC?"),
    )
    _, ctx = _service(_gateway(team_questions=questions), asked_lately=(WHICH,))
    facts = deal_facts(ctx)
    assert WHICH in facts and "Never ask any of them again now" in facts
    assert 'answered the buyer\'s question "monthly capacity?": Two million pieces a month.' in facts
    assert 'not answered yet: "Do you have BRC?"' in facts


async def test_a_turn_that_is_cut_off_still_says_the_quotation_is_coming() -> None:
    """Live check 27 Dec: the buyer gave their last details, the quotation was requested, the answer passed the
    website's 25 seconds, and they read only the safe line."""
    svc, ctx = _service(_gateway(DealStage.QUALIFIED), tool_call("request_quote"), "On its way.")
    assert svc._too_slow(ctx).startswith(PROMPTS.phrase(Phrase.SAFE_REPLY, "en"))
    agent = build_conversation_agent(svc.runner.models.for_tier(ctx.spec.tier))
    await agent.ainvoke({"messages": [HumanMessage("by email please")]}, context=ctx)
    assert svc._too_slow(ctx).startswith(PROMPTS.phrase(Phrase.QUOTE_IN_PREPARATION, "en"))


# ---------------------------------------------------------------- #376
@pytest.mark.parametrize(
    "reply",
    [
        "I'll have the capacity confirmed and let you know.",
        "Good question. Our team will check this and get back to you.",
        "Our sales team will confirm that for you.",
        "I will find out and come back to you.",
        "سيؤكد فريقنا ذلك لك.",
    ],
)
def test_a_promise_is_seen_in_our_own_reply(reply: str) -> None:
    assert promised_answer(reply) is not None


@pytest.mark.parametrize(
    "reply",
    [
        "Our team will confirm the price on your quotation.",
        "Sara will send your quotation shortly.",
        "Shall our team check this for you?",
        "We make containers in 12 sizes.",
        "You can check the sizes on the product page.",
        "I'll note 20 units for you.",
    ],
)
def test_what_is_no_promise(reply: str) -> None:
    assert promised_answer(reply) is None


def test_before_a_quotation_the_delivery_is_confirmed_on_it() -> None:
    line = "Our team will confirm the delivery date."
    assert promised_answer(line, before_quote=True) is None and promised_answer(line) is not None


async def test_a_promise_without_a_task_opens_the_card_with_the_buyers_words() -> None:
    gw = _gateway()
    svc, ctx = _service(gw)
    out = await _said(svc, ctx, "What is your monthly capacity?", f"Our team will confirm that. {WHICH}")
    ((name, (kind, words, fields)),) = gw.calls
    assert (name, kind, words) == ("raise_change_request", "question", "What is your monthly capacity?")
    assert fields[0].field == "question" and out == f"Our team will confirm that. {WHICH}"


async def test_no_second_card_when_the_team_already_has_it() -> None:
    gw = _gateway()
    svc, ctx = _service(gw)
    ctx.log.passed_on = True
    await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    svc, ctx = _service(gw)
    ctx.log.tool_calls.append(ToolCallRecord("request_quote", {}, "ok", "", 1))
    await _said(svc, ctx, "Send it please", f"Our team will check it and get back to you. {WHICH}")
    assert gw.calls == []


async def test_a_website_buyer_we_cannot_reach_is_asked_once_where_the_answer_goes() -> None:
    where = PROMPTS.phrase(Phrase.NEXT_CHANNEL_ANSWER, "en")
    svc, ctx = _service(_gateway(chosen=False))
    out = await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    assert out == f"Our team will confirm that. {where}"
    svc, ctx = _service(_gateway(chosen=False), asked_channel=True)
    out = await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    assert out == f"Our team will confirm that. {WHICH}"  # asked before: never again


async def test_when_nobody_could_be_told_the_buyer_still_gets_the_reply() -> None:
    gw = _gateway()

    async def down(*_: Any) -> None:
        raise RuntimeError("crm down")

    gw.raise_change_request = down  # type: ignore[assignment,method-assign]
    svc, ctx = _service(gw)
    assert "confirm that" in await _said(svc, ctx, "Capacity?", f"Our team will confirm that. {WHICH}")


async def _tool(gw: FakeCrmGateway, name: str, args: dict[str, Any], **ctx: Any) -> tuple[AgentContext, str]:
    _, context = _service(gw, **ctx)
    model = ScriptedChatModel(script=[tool_call(name, args), "Noted."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("the buyer's words")]}, context=context
    )
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    return context, told


QUESTION = {"type": "question", "buyer_words": "Do you have BRC?", "field": "question", "requested": "BRC"}


async def test_a_question_for_our_team_promises_an_answer_never_an_updated_quotation() -> None:
    gw = _gateway()
    ctx, told = await _tool(gw, "raise_change_request", QUESTION)
    assert ctx.log.passed_on and gw.calls[0][1][0] == "question"
    assert "answer you within 4 working hours" in told and "updated quotation" not in told
    _, told = await _tool(_gateway(chosen=False), "raise_change_request", QUESTION)
    assert "ask ONE short question" in told and "WhatsApp" in told
    _, told = await _tool(_gateway(chosen=False), "raise_change_request", QUESTION, asked_channel=True)
    assert "do not ask again" in told


# ---------------------------------------------------------------- #377
async def test_a_wish_for_a_person_alerts_the_salesperson_before_any_question() -> None:
    """Live tests S-09, S-10: an angry website buyer was asked for a channel, and nobody was told."""
    gw = _gateway(chosen=False)
    ctx, told = await _tool(gw, "handoff_to_human", {"reason": "wants to talk to a person"})
    assert [c[0] for c in gw.calls] == ["pause_ai", "add_timeline"] and ctx.log.handoff
    assert "alerted now" in told and "sorry" in told and "ask ONE short question" in told
    _, told = await _tool(_gateway(chosen=False), "handoff_to_human", {"reason": "x"}, asked_channel=True)
    assert "do not ask again" in told
    _, told = await _tool(_gateway(), "handoff_to_human", {"reason": "x"}, channel="whatsapp")
    assert "question" not in told


async def test_asking_for_a_person_again_reminds_the_salesperson() -> None:
    gw = _gateway(open_request="review")
    await _tool(gw, "handoff_to_human", {"reason": "still waiting"})
    assert ("realert", "open_request") in gw.calls


# ---------------------------------------------------------------- #378
async def test_a_reminder_is_in_the_buyers_own_time_and_told_as_it_is_set() -> None:
    gw = _gateway()
    day = (datetime.now(ZoneInfo("Asia/Dubai")) + timedelta(days=7)).replace(hour=10, minute=0)
    args = {"due_at": f"{day:%Y-%m-%dT%H:%M:00}", "reason": "wants to decide next week"}
    _, told = await _tool(gw, "schedule_follow_up", args)
    ((_, due),) = [c for c in gw.calls if c[0] == "schedule_follow_up"]
    assert due.astimezone(UTC).hour == 6  # 10:00 in Dubai, not 10:00 UTC
    assert told.startswith("set: a message goes to the buyer") and "10:00" in told
    assert "never promise a call" in told


async def test_a_call_is_the_salespersons_and_an_unreachable_buyer_is_asked_once() -> None:
    later = f"{datetime.now(UTC) + timedelta(days=3):%Y-%m-%dT10:00:00}"
    _, told = await _tool(_gateway(), "schedule_follow_up", {"due_at": later, "reason": "x", "call": True})
    assert told.startswith("passed to") and "a call" in told
    for asked, says in ((False, "Ask ONE short question"), (True, "you already asked")):
        gw = _gateway(chosen=False)
        gw.follow_up = "no_address"
        _, told = await _tool(gw, "schedule_follow_up", {"due_at": later, "reason": "x"}, asked_channel=asked)
        assert told.startswith("not set") and says in told


async def test_a_time_that_has_passed_is_asked_again() -> None:
    gw = _gateway()
    _, told = await _tool(gw, "schedule_follow_up", {"due_at": "2026-01-05T10:00:00", "reason": "x"})
    assert told.startswith("not set") and "already passed" in told and gw.calls == []
    assert "schedule_follow_up" in REG.get(AiRole.LEAD_QUALIFICATION).tools  # also before a quotation
