"""30 Dec (live check, third round): the order of things in one whole turn, with its database."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from test_order_shown import asked

from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import DealStage

pytestmark = pytest.mark.db


def _turn(gw: FakeCrmGateway, text: str) -> InboundTurn:
    return InboundTurn(
        channel="telegram",
        text=text,
        deal_id=gw.deal.deal_id,
        thread_key=f"telegram:{uuid.uuid7()}",
        trigger_event="message.received.v1",
        trigger_event_id=uuid.uuid7(),
    )


async def test_the_channel_is_saved_after_the_rest_of_the_message(
    databases: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ "Telegram please, but make it 20 units, not 10": the channel completed the order first, and the Requirement
    Summary went out with the old 10."""

    async def telegram(*_: Any) -> str:
        return "telegram"

    monkeypatch.setattr("kx.agents.runtime.service.first_choice", telegram)
    gw = asked(DealStage.NEW)
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None})
    gw.deal = gw.deal.model_copy(update={"contact": contact, "missing_fields": ("preferred_channel",)})
    line = gw.deal.requirements[0].requirement_id
    model = ScriptedChatModel(
        script=[
            tool_call("update_requirement", {"requirement": {"requirement_id": str(line), "units": 20}}),
            "Done, 20 units it is, on Telegram!",
        ]
    )
    svc = AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(model), deal_summaries=False
    )
    said = "Telegram please, my number is +971501234567, but make it 20 units, not 10"
    out = await svc.handle_turn(_turn(gw, said))
    assert out.reply
    saves = [
        name
        for name, patch in gw.calls
        if getattr(patch, "preferred_channel", None) or getattr(patch, "units", None)
    ]
    assert saves == ["update_requirement", "set_contact"], gw.calls


@pytest.mark.parametrize("held", [True, False])
async def test_a_held_reply_is_on_the_deal_from_the_time_it_leaves(databases: Any, held: bool) -> None:
    """The CRM reads there when the buyer can have read our offer."""
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    model = ScriptedChatModel(script=["Yes, we make them. How many units do you need?"])
    svc = AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(model), deal_summaries=False
    )
    leaves = datetime.now(UTC) + timedelta(seconds=25)

    async def deliver(body: str, language: str) -> bool | datetime:
        return leaves if held else True

    out = await svc.handle_turn(_turn(gw, "do you make containers?"), deliver)
    assert out.reply and gw.left_at[-1] == (leaves if held else None)
