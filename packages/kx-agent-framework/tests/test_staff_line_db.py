"""19 Dec (Hamthan: "take over should not be automatic"): a salesperson's reply from the CRM inbox joins the AI's
conversation on that channel as what "our team" said, so the AI's next answer follows it; a channel the AI
never talked on gets nothing."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from test_telegram_agents_db import telegram_message, wired

from kx.agents.memory.service import TurnStore
from kx.agents.orm import Conversation, Turn
from kx.agents.runtime import service as runtime
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.event_payloads import ChangeRequestClosed, StaffReplied, make_event
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AGENTS = LogicalDb.AGENTS
STAFF = "Thanks Omar, I will send the PO details shortly."


def staff_replied(deal_ref: uuid.UUID, channel: str, words: str) -> Any:
    payload = StaffReplied(deal_ref=deal_ref, channel=channel, text=words)  # type: ignore[arg-type]
    return make_event(ev.STAFF_REPLIED, "deal", deal_ref, payload)


async def test_a_staff_reply_joins_the_ai_conversation_on_that_channel_only(databases: Any) -> None:
    deal = make_deal(DealStage.QUOTATION)
    handlers, _, _ = wired(databases, FakeCrmGateway(deal), "Yes, we make them. Which size do you need?")
    assert await handlers.dispatch(telegram_message(deal.deal_id, "Do you make containers?"))

    event = staff_replied(deal.deal_id, "telegram", STAFF)
    assert await handlers.dispatch(event)
    assert await handlers.dispatch(event)  # redelivered: the line is added once
    assert await handlers.dispatch(staff_replied(deal.deal_id, "email", "Sent by email."))  # no email chat

    async with databases.transaction(AGENTS) as s:
        conv = (
            await s.execute(select(Conversation.id).where(Conversation.deal_ref == deal.deal_id))
        ).scalar_one()
        turns = (await s.execute(select(Turn.speaker, Turn.text).where(Turn.conversation_id == conv))).all()
        history = await TurnStore().history(s, conv)
        assert await TurnStore.conversation_on(s, deal.deal_id, "email") is None
    assert [t for t in turns if t.speaker == "human"] == [("human", STAFF)]
    last = history.messages[-1]
    assert isinstance(last, AIMessage) and (last.content, last.name) == (STAFF, "staff")


async def test_the_teams_answer_is_written_with_the_chat_and_kept_in_it(
    databases: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """27 Dec (live check): the answer asked "Shall I note the delivery to Ajman?" of a buyer who had said so,
    and the AI's next reply did not know that it had been given."""
    deal = make_deal(DealStage.QUALIFIED)
    handlers, _, _ = wired(databases, FakeCrmGateway(deal), "Noted. Which size do you need?")
    assert await handlers.dispatch(telegram_message(deal.deal_id, "Deliver to Ajman. Is it halal?"))
    seen: list[str] = []

    async def compose(_models: Any, ctx: Any, *_: Any, **__: Any) -> str:
        seen.append(ctx.chat_so_far)
        return "Yes, our factory is halal certified."

    monkeypatch.setattr(runtime, "compose", compose)
    closed = ChangeRequestClosed(
        deal_ref=deal.deal_id,
        change_request_ref=uuid.uuid4(),
        status="resolved",
        question="Is it halal?",
        answer="Yes",
    )
    event = make_event(ev.CHANGE_REQUEST_CLOSED, "change_request", closed.change_request_ref, closed)
    assert await handlers.dispatch(event)
    assert "Buyer: Deliver to Ajman. Is it halal?" in seen[0]
    async with databases.transaction(AGENTS) as s:
        conv = await TurnStore.conversation_on(s, deal.deal_id, "telegram")
        assert conv is not None
        last = (await TurnStore().history(s, conv)).messages[-1]
    assert isinstance(last, AIMessage) and last.content == "Yes, our factory is halal certified."
