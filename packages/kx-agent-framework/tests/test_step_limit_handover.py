"""ARIFA-007 (2 Dec Postman run): "GraphRecursionError: Recursion limit of 30 reached" answered 500 on the website.
WP-E2 raised the limit and caught it for the conversation agent; now any graph that loops (deal, quotation)
hands over with the safe reply, never a 500."""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langgraph.errors import GraphRecursionError

from kx.agents.llm.service import ModelRouter
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, GraphName, Phrase
from kx.agents.router.service import Route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import AgentService, ClosingRead
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import AiRole, DealStage


async def test_a_looping_graph_hands_over_instead_of_failing(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = make_deal(DealStage.NEGOTIATION)
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=FakeCrmGateway(deal),
        models=ModelRouter.static(ScriptedChatModel(script=[])),
    )

    async def loop(*a: Any, **k: Any) -> Any:
        raise GraphRecursionError("Recursion limit of 100 reached without hitting a stop condition")

    handed: list[str] = []

    async def hand_over(ctx: AgentContext, why: str) -> None:
        handed.append(why)

    monkeypatch.setattr(svc.runner, "run", loop)
    monkeypatch.setattr(svc, "_hand_over", hand_over)
    ctx = AgentContext(
        deal=deal,
        spec=AgentRegistry().get(AiRole.DEAL_CLOSER),
        channel="web_chat",
        language="en",
        gateway=svc.gateway,
        prompts=DefaultPromptStore(),
    )
    rt = Route("reply", GraphName.DEAL, AiRole.DEAL_CLOSER, "price_talk_on_issued_quote")
    reply, status = await svc._answer(ctx, rt, text="450 ml?", history=[], config={}, outcome=None)
    assert status == "handoff" and handed == ["GraphRecursionError"]
    # WP-H3 (15 Dec): the safe line never stands alone: the next question follows it
    assert reply.startswith(DefaultPromptStore().phrase(Phrase.SAFE_REPLY, "en")) and reply.endswith("?")


@pytest.mark.parametrize(
    ("buyer", "reply", "reading", "asks"),
    [
        ("i want the quatation in telegram", "Tap this link to carry on in Telegram.", False, True),
        ("8325 please", "We can supply the 8325. How many units do you need?", None, False),  # has one
        ("thxs", "You're welcome!", True, False),  # #309: the AI read a closing: nothing to ask
        ("thank you so much", "You're welcome!", True, False),
        ("thank you, and the 8345?", "You're welcome!", False, True),  # thanks, but it goes on
        ("ok", "Noted.", "fails", True),  # the reading failed: the next question, as for any reply
        ("ok", "Noted.", "not_a_reading", True),  # 23 Dec: an answer that is no ClosingRead is a failed read
    ],
)
async def test_every_reply_ends_with_a_follow_up_question(
    buyer: str, reply: str, reading: bool | str | None, asks: bool
) -> None:
    """WP-H3 (live website test, 15 Dec, the owner: "there must always be a follow-up question"), unless the
    buyer is closing the conversation; #309 (16 Dec): the AI reads that, not a word list."""
    deal = make_deal(DealStage.NEW)
    script: list[Any] = [] if reading in (None, "fails") else [ClosingRead(closing=bool(reading))]
    if reading == "not_a_reading":  # until 23 Dec this raised AttributeError, a 500 for the buyer
        script = [AIMessage(content="It sounds like a goodbye.")]
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=FakeCrmGateway(deal),
        models=ModelRouter.static(ScriptedChatModel(script=script)),
    )
    ctx = AgentContext(
        deal=deal,
        spec=AgentRegistry().get(AiRole.LEAD_QUALIFICATION),
        channel="web_chat",
        language="en",
        gateway=svc.gateway,
        prompts=DefaultPromptStore(),
    )
    out = await svc._with_follow_up(ctx, buyer, reply)
    assert (out != reply) is asks
    if asks:
        assert out.startswith(reply) and out.endswith("?")
