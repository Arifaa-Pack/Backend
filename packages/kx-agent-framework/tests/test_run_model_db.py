"""17 Dec live test: Gemini ran out of quota mid-run and the Claude standby answered, but every run record still
named Gemini (the model the run started under). The run now names the models that answered (the cost was
already priced from the answering model)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select

from kx.agents.llm.service import ModelRouter
from kx.agents.orm import AgentRun
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import DealStage
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db


async def test_the_run_names_the_model_that_answered(databases: Any) -> None:
    deal = make_deal(DealStage.QUALIFIED)
    answer = AIMessage(
        content="Hello! What do you need?", response_metadata={"model_name": "claude-sonnet-5-5"}
    )
    svc = AgentService(
        databases=databases,
        gateway=FakeCrmGateway(deal),
        models=ModelRouter.static(ScriptedChatModel(script=[answer])),
        deal_summaries=False,
    )
    out = await svc.handle_turn(
        InboundTurn(
            channel="whatsapp",
            text="hello",
            deal_id=deal.deal_id,
            thread_key=f"whatsapp:{uuid.uuid7()}",
            trigger_event="message.received.v1",
            trigger_event_id=uuid.uuid7(),
        )
    )
    assert out.reply
    async with databases.transaction(LogicalDb.AGENTS) as s:
        (model, cost) = (
            await s.execute(
                select(AgentRun.model, AgentRun.cost_usd).where(AgentRun.deal_ref == deal.deal_id)
            )
        ).one()
    assert model == "claude-sonnet-5-5" and cost > 0
