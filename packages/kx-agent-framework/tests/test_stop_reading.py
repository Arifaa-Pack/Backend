"""WP14 (§8.1 step 6, D18): the AI reads a stop word inside a sentence. It may add a stop, never remove one."""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

import pytest

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService, InboundTurn, StopReading
from kx.agents.testing import INTRO, FakeCrmGateway, ScriptedChatModel, make_deal
from kx.agents.voice.service import voice_stop
from kx.core.contracts import DealStage

pytestmark = pytest.mark.db


def turn(deal_id: uuid.UUID, text: str, thread: str | None = None) -> InboundTurn:
    return InboundTurn(
        channel="whatsapp",
        text=text,
        deal_id=deal_id,
        thread_key=thread or f"whatsapp:{uuid.uuid7()}",
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
        stop_word=True,
    )


def service(databases: Any, gateway: FakeCrmGateway, *script: Any) -> AgentService:
    return AgentService(
        databases=databases,
        gateway=gateway,
        models=ModelRouter.static(ScriptedChatModel(script=list(script))),
    )


async def test_a_meant_opt_out_is_recorded_and_nothing_is_replied(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw, StopReading(decision="opt_out", reason="found cheaper"))
    sent: list[str] = []

    async def deliver(body: str, language: str) -> None:
        sent.append(body)

    result = await svc.handle_turn(
        turn(deal.deal_id, "please stop sending me offers, found cheaper"), deliver
    )
    assert result.status == "silent" and sent == []  # automation sends the one confirmation
    assert (  # 3 Dec: the stop is for the channel it was said on (WhatsApp here), never every channel
        "record_opt_out",
        {
            "scope": "whatsapp",
            "words": "please stop sending me offers, found cheaper",
            "reason": "found cheaper",
            "channel": "whatsapp",  # where the buyer said it: automation confirms there (§8.1 step 3)
        },
    ) in gw.calls


async def test_not_an_opt_out_continues_as_a_normal_turn(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    # #247 (16 Dec): after a quote the deal graph reads the message first (here: the buyer will get back)
    svc = service(
        databases,
        gw,
        StopReading(decision="not_opt_out"),
        BuyerAsk(intent="closing"),
        "Sure, take your time. Shall I wait?",
    )
    result = await svc.handle_turn(turn(deal.deal_id, "stop, let me check with my boss"))
    assert result.reply == f"{INTRO} Sure, take your time. Shall I wait?" and not [
        c for c in gw.calls if "opt" in c[0]
    ]


async def test_unclear_asks_once_when_live_and_hands_over_when_not(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    thread = f"whatsapp:{uuid.uuid7()}"
    svc = service(
        databases,
        gw,
        BuyerAsk(intent="other"),  # #247: not about the quotation: the conversation agent answers
        "Here is our catalogue. Which range interests you?",
        StopReading(decision="unclear"),
        StopReading(decision="unclear"),
    )
    plain = turn(deal.deal_id, "send me the catalogue", thread)
    first = await svc.handle_turn(dataclasses.replace(plain, stop_word=False))  # the buyer is chatting
    assert first.reply == f"{INTRO} Here is our catalogue. Which range interests you?"  # #229
    live = await svc.handle_turn(turn(deal.deal_id, "ok stop it there", thread))
    assert live.reply == "Just to check, should we stop messaging you?"  # the SRS's own words
    assert gw.calls[-1] == ("flag_unclear_stop", {"words": "ok stop it there", "live": True})
    cold = await svc.handle_turn(turn(deal.deal_id, "stop it there"))  # a fresh thread: nobody is chatting
    assert cold.status == "silent" and gw.calls[-1][1]["live"] is False


async def test_a_failed_reading_is_treated_as_unclear_never_as_carry_on(databases: Any) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    gw = FakeCrmGateway(deal)
    svc = service(databases, gw)  # no scripted answer: the model call fails
    result = await svc.handle_turn(turn(deal.deal_id, "stop it"))
    assert result.status == "silent" and gw.calls[-1][0] == "flag_unclear_stop"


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
