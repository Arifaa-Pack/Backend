"""§8.1 with #302 / #303 (16 Dec, Hamthan): nothing stops before the buyer confirms.

* Only an exact STOP / UNSUBSCRIBE is a fixed rule; it gets the one question "Do you want us to stop messaging
  you here?". Any other wording is read by the AI (`record_stop`), which asks the same way.
* The buyer's next message is read by the AI as the answer: only a yes stops (STOP again is a yes), and only
  the channel it was said on; no, or another topic, carries the conversation on; a failed reading never stops.
* A data-deletion request gets "Do you want us to delete your data and stop contacting you?"; on yes every
  channel stops.
* On a call "stop" means "wait" (#307).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService, ConfirmAnswer, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.voice.service import voice_stop
from kx.core.contracts import DealStage

pytestmark = pytest.mark.db
STOP_Q = "Do you want us to stop messaging you here?"
DELETE_Q = "Do you want us to delete your data and stop contacting you?"


def turn(deal_id: uuid.UUID, text: str, thread: str, *, stop_word: bool = False) -> InboundTurn:
    return InboundTurn(
        channel="whatsapp",
        text=text,
        deal_id=deal_id,
        thread_key=thread,
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
        stop_word=stop_word,
    )


def service(databases: Any, gateway: FakeCrmGateway, *script: Any) -> AgentService:
    return AgentService(  # no deal-page summary: it would take the next scripted answer
        databases=databases,
        gateway=gateway,
        models=ModelRouter.static(ScriptedChatModel(script=list(script))),
        deal_summaries=False,
    )


def stops(gw: FakeCrmGateway) -> list[dict[str, Any]]:
    return [c[1] for c in gw.calls if c[0] == "record_opt_out"]


async def test_an_exact_stop_asks_once_and_a_yes_stops_this_channel_only(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw, ConfirmAnswer(answer="yes"))
    thread, sent = f"whatsapp:{uuid.uuid7()}", []

    async def deliver(body: str, language: str) -> None:
        sent.append(body)

    asked = await svc.handle_turn(turn(deal.deal_id, "STOP", thread, stop_word=True), deliver)
    assert asked.reply == STOP_Q and sent == [STOP_Q] and stops(gw) == []  # nothing stopped yet
    done = await svc.handle_turn(turn(deal.deal_id, "yes please", thread), deliver)
    assert done.status == "silent" and sent == [STOP_Q]  # automation sends the one confirmation
    (stop,) = stops(gw)
    assert (stop["scope"], stop["channel"], stop["words"]) == ("whatsapp", "whatsapp", "yes please")
    assert done.log.stopped and done.log.stop_scope == "whatsapp"


async def test_stop_again_is_the_yes_without_a_model_call(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw)  # no scripted answer: a model call would fail the reading
    thread = f"whatsapp:{uuid.uuid7()}"
    await svc.handle_turn(turn(deal.deal_id, "STOP", thread, stop_word=True))
    await svc.handle_turn(turn(deal.deal_id, "STOP", thread, stop_word=True))
    assert [s["scope"] for s in stops(gw)] == ["whatsapp"]


async def test_no_or_another_topic_stops_nothing_and_the_chat_goes_on(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw, ConfirmAnswer(answer="other"), "The 8325 holds 1 kg. How many do you need?")
    thread = f"whatsapp:{uuid.uuid7()}"
    await svc.handle_turn(turn(deal.deal_id, "stop", thread, stop_word=True))
    reply = await svc.handle_turn(turn(deal.deal_id, "sorry, wrong button. Does the 8325 hold 1 kg?", thread))
    assert reply.reply is not None and "8325" in reply.reply and stops(gw) == []  # no answer is not a stop


async def test_a_failed_reading_never_stops(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    # the reading's answer cannot be read (a reply that is no answer at all); the chat then goes on
    svc = service(databases, gw, "not a reading", "Which size do you need?")
    thread = f"whatsapp:{uuid.uuid7()}"
    await svc.handle_turn(turn(deal.deal_id, "stop", thread, stop_word=True))
    reply = await svc.handle_turn(turn(deal.deal_id, "yes", thread))
    assert stops(gw) == [] and reply.reply is not None  # only a clear yes stops


async def test_the_ai_reads_a_stop_in_other_words_and_asks_first(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    svc = service(
        databases,
        gw,
        tool_call("record_stop", {"words": "please don't message me any more"}),
        "Understood.",  # whatever the model writes, the reply is the one question
        ConfirmAnswer(answer="yes"),
    )
    thread = f"whatsapp:{uuid.uuid7()}"
    asked = await svc.handle_turn(turn(deal.deal_id, "please don't message me any more", thread))
    assert asked.reply == STOP_Q and stops(gw) == []
    await svc.handle_turn(turn(deal.deal_id, "yes", thread))
    assert [s["scope"] for s in stops(gw)] == ["whatsapp"]


async def test_a_deletion_request_asks_and_a_yes_stops_every_channel(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    svc = service(
        databases,
        gw,
        tool_call("record_stop", {"words": "delete my information", "delete_data": True}),
        "Okay.",  # replaced by the one question
        ConfirmAnswer(answer="yes"),
    )
    thread = f"whatsapp:{uuid.uuid7()}"
    asked = await svc.handle_turn(turn(deal.deal_id, "please delete my information from your system", thread))
    assert asked.reply == DELETE_Q and stops(gw) == []
    done = await svc.handle_turn(turn(deal.deal_id, "yes, delete it", thread))
    assert [s["scope"] for s in stops(gw)] == ["all"] and done.log.stop_scope == "all"


async def test_nothing_is_stopped_in_the_website_chat(databases: Any) -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    svc = service(
        databases,
        gw,
        tool_call("record_stop", {"words": "stop messaging me"}),
        "Nothing is stopped here; reply STOP on WhatsApp to stop messages there. Anything else?",
    )
    web = InboundTurn(
        channel="web_chat",
        text="stop messaging me",
        deal_id=deal.deal_id,
        thread_key=f"web:{uuid.uuid7()}",
        trigger_event="website.message",
        trigger_event_id=uuid.uuid7(),
    )
    reply = await svc.handle_turn(web)
    assert reply.reply != STOP_Q and stops(gw) == []


async def test_voice_stop_means_wait(databases: Any) -> None:
    """§8.1 step 10: "stop" -> listen; "stop calling me" -> calls stopped + goodbye; unclear -> ask."""
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw)
    assert await voice_stop(svc, deal.deal_id, "stop", "en") == ""
    assert await voice_stop(svc, deal.deal_id, "what sizes do you have?", "en") is None
    assert "end the call" in (await voice_stop(svc, deal.deal_id, "hmm stop that one", "en") or "")
    assert await voice_stop(svc, deal.deal_id, "stop calling me", "en")
    assert gw.calls[-1][1]["scope"] == "phone"
