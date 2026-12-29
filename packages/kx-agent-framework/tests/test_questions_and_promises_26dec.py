"""26 Dec (Hamthan's picks): the end of a reply. 28 Dec (fix.md 7, 14, 29): a question only when the order still
needs it or it helps the buyer with something they raised; a card for our team only for a real question.

#375 a question our last replies asked is not asked again while the order does not need it; #376 a reply that
promises an answer from our team always has a card behind it, and the answer comes back to the buyer; #377 a
buyer who asks for a person has our salesperson alerted first; #378 a reminder is promised only when it is set.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.promises import own_answer, promised_answer
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, Phrase
from kx.agents.router.service import GraphName, Route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.questions import QuestionRead, TeamRead
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, DealStage, RequirementView, TeamQuestion

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()
ROUTE = Route("reply", GraphName.CONVERSATION, AiRole.LEAD_QUALIFICATION, "pre_quote")
WHICH = "Which container size would you like?"
WHERE = PROMPTS.phrase(Phrase.NEXT_DELIVERY, "en")
WHEN = PROMPTS.phrase(Phrase.NEXT_NEEDED_BY, "en")
HELLO = "Hello! I'm Arifa Pack's AI assistant."


def _gateway(stage: DealStage = DealStage.NEW, *, chosen: bool = True, **deal: Any) -> FakeCrmGateway:
    base = make_deal(stage)
    contact = base.contact.model_copy(update={"preferred_channel": "whatsapp" if chosen else None})
    return FakeCrmGateway(base.model_copy(update={"contact": contact, **deal}))


def _line(**given: Any) -> RequirementView:
    """A container with everything the order needs; `given` changes or takes away."""
    line = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text="8325 container",
        spec={},
        quantity=Decimal(2000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city="Dubai",
        needed_by=date(2027, 1, 20),
    )
    return line.model_copy(update=given)


def _with_line(**given: Any) -> FakeCrmGateway:
    return _gateway(requirements=(_line(**given),))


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
    history = [HumanMessage("hi"), AIMessage(HELLO)]
    return (await svc._finished(ctx, ROUTE, buyer, reply, history))[0]


async def _ends(
    gw: FakeCrmGateway, reply: str, *script: Any, buyer: str = "ok", **ctx: Any
) -> tuple[str, int]:
    """What the buyer reads, and how many readings it took."""
    model = ScriptedChatModel(script=list(script))
    svc, context = _service(gw, **ctx)
    svc.runner.models = ModelRouter.static(model)
    return await _said(svc, context, buyer, reply), len(model.calls)


# ---------------------------------------------------------------- #375, 28 Dec fix.md 14 and 29
async def test_a_question_for_something_still_open_stays_and_costs_no_reading() -> None:
    """Hamthan, 28 Dec: only "something still missing that the order needs, even if it was asked before"."""
    reply = "Good choice. How many units of the container would you like?"
    assert await _ends(_with_line(quantity=None), reply) == (reply, 0)
    before = ("How many units do you need?",)
    assert await _ends(_with_line(quantity=None), reply, asked_lately=before) == (reply, 0)


async def test_when_nothing_is_missing_nothing_is_asked() -> None:
    """fix.md 29: the rule of 15 Dec, a question under every reply, is gone."""
    assert await _ends(_with_line(), "Noted, 2,000 pcs to Dubai.") == ("Noted, 2,000 pcs to Dubai.", 0)
    batches = "Do you need them all on that day, or in batches?"
    out = await _ends(_with_line(), f"Noted for 20 January. {batches}", QuestionRead(verdict="not_raised"))
    assert out == ("Noted for 20 January.", 1)


async def test_what_the_order_needs_is_asked_instead_of_what_nobody_raised() -> None:
    gw = _with_line(needed_by=None)
    out, _ = await _ends(
        gw, "Noted, Dubai. How do you serve the food?", QuestionRead(verdict="not_raised"), buyer="to Dubai"
    )
    assert out == f"Noted, Dubai. {WHEN}"


async def test_a_question_whose_answer_we_have_goes() -> None:
    """fix.md 14: "Which city?" to a buyer who had given it."""
    gw = _with_line(delivery_city="Salem", delivery_country="IN", needed_by=None)
    out, _ = await _ends(gw, "Sure. Which city should we send it to?", QuestionRead(verdict="known"))
    assert out == f"Sure. {WHEN}"


async def test_a_question_that_helps_the_buyer_stays() -> None:
    lid = "Would you like the matching lid with it?"
    out = await _ends(_with_line(), f"Good choice. {lid}", QuestionRead(verdict="helps"))
    assert out == (f"Good choice. {lid}", 1)


async def test_a_reply_that_forgot_to_ask_gets_the_question_the_order_needs() -> None:
    gw = _with_line(delivery_city=None, delivery_country=None)
    out = await _ends(gw, "Yes, we make it in Ajman.", QuestionRead(verdict="needed"))
    assert out == (f"Yes, we make it in Ajman. {WHERE}", 1)
    # a buyer who is saying goodbye is asked nothing (#309, the AI reads that)
    thanks = "You're welcome, talk soon!"
    assert await _ends(gw, thanks, QuestionRead(verdict="closing"), buyer="thanks, bye") == (thanks, 1)
    # nor asked for what they just wrote
    assert (await _ends(gw, "Got it.", QuestionRead(verdict="known"), buyer="to Dubai"))[0] == "Got it."


async def test_a_goodbye_ends_the_chat() -> None:
    out, _ = await _ends(
        _with_line(needed_by=None), f"You're welcome! {WHICH}", QuestionRead(verdict="closing"), buyer="bye"
    )
    assert out == "You're welcome!"


async def test_the_same_question_is_never_in_three_replies_in_a_row() -> None:
    gw = _with_line(needed_by=None, delivery_city=None, delivery_country=None)
    pressed = {"asked_lately": (WHEN, "By when?"), "asked_twice": (WHEN,)}
    out, _ = await _ends(gw, f"Noted. {WHEN}", QuestionRead(verdict="needed"), **pressed)
    assert out == f"Noted. {WHERE}"  # something else the order needs
    only_that = _with_line(needed_by=None)
    out, _ = await _ends(only_that, f"Noted. {WHEN}", QuestionRead(verdict="needed"), **pressed)
    assert out == "Noted."


async def test_a_product_question_asked_again_word_for_word_becomes_our_next_one() -> None:
    """Live test 23 Dec: "Which container would you like?" six times in one chat."""
    deep = "Biryani keeps well in our deep containers."
    out, _ = await _ends(
        _gateway(),
        f"{deep} {WHICH}",
        QuestionRead(verdict="repeated"),
        buyer="biryani",
        asked_lately=(WHICH,),
    )
    assert out == f"{deep} {PROMPTS.phrase(Phrase.NEXT_PRODUCT, 'en')}"
    # while no product is chosen, another question that helps to find it costs no reading
    hot = "Will the food go in hot or cold?"
    assert await _ends(_gateway(), f"{deep} {hot}", asked_lately=(WHICH,)) == (f"{deep} {hot}", 0)


async def test_no_which_product_while_our_team_owes_them_an_answer() -> None:
    """29 Dec (live check): "do you have a bottle for vodka?" went to our team, and the same reply went on with
    "Which of our products are you looking for?"."""
    line = "It is a lovely range."
    waits = (TeamQuestion(asked="a bottle for vodka"),)
    assert await _ends(_gateway(team_questions=waits), line) == (line, 0)
    answered = (TeamQuestion(asked="a bottle for vodka", answer="Our PET range fits."),)
    out, _ = await _ends(_gateway(team_questions=answered), line, QuestionRead(verdict="needed"))
    assert out == f"{line} {PROMPTS.phrase(Phrase.NEXT_PRODUCT, 'en')}"
    # the AI may still help them choose
    hot = "Will the food go in hot or cold?"
    assert await _ends(_gateway(team_questions=waits), f"{line} {hot}") == (f"{line} {hot}", 0)


async def test_foil_is_asked_in_kg_without_a_reading() -> None:
    """27 Dec (Hamthan): foil is counted in kg only; "How many units of foil?" is our mistake."""
    gw = _with_line(product_text="Aluminium Foil 30 cm", unit="kg", quantity=None)
    out = await _ends(gw, "Good choice. How many rolls do you need?")
    assert out == ("Good choice. How many kg of the Aluminium Foil 30 cm do you need?", 0)


async def test_a_failed_reading_keeps_a_question_unless_it_is_word_for_word_the_same() -> None:
    lid = "Would you like the matching lid with it?"
    out, _ = await _ends(_with_line(), f"Good choice. {lid}", RuntimeError("down"))
    assert out == f"Good choice. {lid}"
    out, _ = await _ends(_with_line(), f"Good choice. {lid}", RuntimeError("down"), asked_lately=(lid,))
    assert out == "Good choice."


async def test_a_reply_that_is_only_a_question_never_becomes_silence() -> None:
    only = "Do you need it in batches?"
    assert await _ends(_with_line(), only, QuestionRead(verdict="not_raised")) == (only, 1)


async def test_a_question_a_tool_needs_answered_stands() -> None:
    """Live check 27 Dec: "5 cartons" could not be counted, the AI asked for the units, and this check replaced
    its question with "WhatsApp, email or Telegram?": the buyer's quantity was lost without a word."""
    units = "How many units or pieces do you need?"
    svc, ctx = _service(_gateway(), asked_lately=("How many units do you need?",))
    ctx.log.ask_again = True
    out = await _said(svc, ctx, "5 cartons", f"Noted for Dubai. {units}")
    assert out == f"Noted for Dubai. {units}"


async def test_a_spoken_reply_never_waits_for_a_reading() -> None:
    where_to = {"channel": "web_voice", "asked_lately": (WHICH,)}
    out = await _ends(_with_line(needed_by=None), f"Good choice. {WHICH}", **where_to)
    assert out == (f"Good choice. {WHEN}", 0)


def test_the_ai_reads_what_it_asked_and_our_teams_answers() -> None:
    questions = (
        TeamQuestion(asked="monthly capacity?", answer="Two million pieces a month."),
        TeamQuestion(asked="Do you have BRC?"),
    )
    _, ctx = _service(_gateway(team_questions=questions), asked_lately=(WHICH,))
    facts = deal_facts(ctx)
    assert (
        f"Your last messages asked these: {WHICH} Ask one of them again only when it is STILL OPEN" in facts
    )
    assert "never the same one in three replies in a row" in facts
    assert 'Our sales team answered the buyer about "monthly capacity?": Two million pieces a month.' in facts
    assert 'not answered yet: "Do you have BRC?"' in facts


async def test_a_turn_that_is_cut_off_still_says_the_quotation_is_coming() -> None:
    """Live check 27 Dec: the buyer gave their last details, the quotation was requested, the answer passed the
    website's 25 seconds, and they read only the safe line."""
    gw = _gateway(missing_fields=("contact_name",))
    svc, ctx = _service(gw, tool_call("set_contact", {"contact": {"name": "Rohi"}}), "On its way.")
    assert svc._too_slow(ctx).startswith(PROMPTS.phrase(Phrase.SAFE_REPLY, "en"))
    agent = build_conversation_agent(svc.runner.models.for_tier(ctx.spec.tier))
    await agent.ainvoke({"messages": [HumanMessage("I am Rohi")]}, context=ctx)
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
    svc, ctx = _service(gw, TeamRead(asked=True))
    out = await _said(svc, ctx, "What is your monthly capacity?", f"Our team will confirm that. {WHICH}")
    ((name, (kind, words, fields)),) = gw.calls
    assert (name, kind, words) == ("raise_change_request", "question", "What is your monthly capacity?")
    assert fields[0].field == "question" and out == f"Our team will confirm that. {WHICH}"
    assert gw.answers == [(None, HELLO)]  # the AI had no answer; our message before theirs (fix.md 8)


async def test_an_answer_to_our_own_question_is_no_request_for_our_team() -> None:
    """fix.md 7: "per day 5kg ig", the answer to our question, became a request; the promise goes too."""
    gw = _gateway()
    svc, ctx = _service(gw, TeamRead(asked=False))
    out = await _said(svc, ctx, "per day 5kg ig", f"That's a good amount. Our team will check it. {WHICH}")
    assert gw.calls == [] and out == f"That's a good amount. {WHICH}"


async def test_when_a_reply_was_only_the_promise_the_buyer_gets_a_plain_answer() -> None:
    svc, ctx = _service(_gateway(), TeamRead(asked=False), "Five kg a day is about 150 kg a month.")
    out = await _said(svc, ctx, "per day 5kg ig", "Our team will check it. They will let you know.")
    assert out.startswith("Five kg a day is about 150 kg a month.") and "will" not in out


async def test_a_failed_reading_loses_nobodys_question() -> None:
    gw = _gateway()
    svc, ctx = _service(gw, RuntimeError("down"))
    await _said(svc, ctx, "What is your monthly capacity?", f"Our team will confirm that. {WHICH}")
    assert [c[0] for c in gw.calls] == ["raise_change_request"]


async def test_the_ais_answer_goes_with_the_question_and_the_buyer_hears_who_confirms_it() -> None:
    """Decision 6 (28 Dec): "AI suggest and the request also goes to the salesperson and the manager, so they
    can double verify the answer the AI has given"."""
    gw = _gateway(salesperson_name="Sara")
    svc, ctx = _service(gw)
    ctx.log.questions.append("Can it go in the oven?")  # the AI passed it on with its tool
    own = "Our aluminium containers are fine in the oven up to 220 degrees."
    out = await _said(svc, ctx, "Can it go in the oven?", f"{own} {WHICH}")
    passed = (
        "I've passed your question to Sara from our sales team, who will answer you within 4 working hours."
    )
    assert out == f"{own} {passed} {WHICH}"
    ((_, (kind, _, fields)),) = gw.calls
    assert (kind, fields[0].requested) == ("question", "Can it go in the oven?")
    assert gw.answers == [(own, HELLO)]
    # already named in the AI's own words: said once
    svc, ctx = _service(_gateway(salesperson_name="Sara"))
    ctx.log.questions.append("Can it go in the oven?")
    said = f"{own} Sara will confirm this for you."
    assert await _said(svc, ctx, "Can it go in the oven?", f"{said} {WHICH}") == f"{said} {WHICH}"


def test_what_of_a_reply_is_an_answer() -> None:
    passed = "I've passed your question to our sales team, who will answer you within 4 working hours."
    assert own_answer(f"It holds 750 ml of hot food. {passed} How many do you need?", passed) == (
        "It holds 750 ml of hot food."
    )
    assert own_answer(f"Good question, Rizu! {passed}", passed) is None
    assert own_answer("Our information doesn't say that. Our team will check it.", passed) is None


async def test_no_second_card_when_the_team_already_has_it() -> None:
    gw = _gateway()
    svc, ctx = _service(gw)
    ctx.log.passed_on = True
    await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    svc, ctx = _service(gw)
    ctx.log.quote_requested = True  # the save of this turn completed the order: our team is on it
    await _said(svc, ctx, "Send it please", f"Our team will check it and get back to you. {WHICH}")
    assert gw.calls == []


async def test_a_website_buyer_we_cannot_reach_is_asked_once_where_the_answer_goes() -> None:
    where = PROMPTS.phrase(Phrase.NEXT_CHANNEL_ANSWER, "en")
    svc, ctx = _service(_gateway(chosen=False), TeamRead(asked=True))
    out = await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    assert out == f"Our team will confirm that. {where}"
    svc, ctx = _service(_gateway(chosen=False), TeamRead(asked=True), asked_channel=True)
    out = await _said(svc, ctx, "Do you have BRC?", f"Our team will confirm that. {WHICH}")
    assert out == f"Our team will confirm that. {WHICH}"  # asked before: never again


async def test_when_nobody_could_be_told_the_buyer_still_gets_the_reply() -> None:
    gw = _gateway()

    async def down(*_: Any, **__: Any) -> None:
        raise RuntimeError("crm down")

    gw.raise_change_request = down  # type: ignore[assignment,method-assign]
    svc, ctx = _service(gw, TeamRead(asked=True))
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
    """28 Dec (decision 6): the AI suggests an answer at once; the card is opened with that answer when the
    reply is written (`_ask_team`), so the tool itself calls nobody yet."""
    gw = _gateway()
    ctx, told = await _tool(gw, "raise_change_request", QUESTION)
    assert ctx.log.passed_on and ctx.log.questions == ["BRC"] and gw.calls == []
    assert "best suggestion now" in told and "to confirm or correct it" in told
    assert "answer you within 4 working hours" in told and "updated quotation" not in told
    _, told = await _tool(_gateway(chosen=False), "raise_change_request", QUESTION)
    assert "our system asks under your reply where the answer should reach them" in told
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
