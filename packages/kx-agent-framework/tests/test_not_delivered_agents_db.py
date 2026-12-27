"""#382 (27 Dec), with the database: a message the buyer never gets is neither retried for ever nor called sent.

A message the AI starts itself (our team's answer, a special price) that the sender refuses for now (a limit, a
switch) is sent by the job's next try: its run stayed "running", and the next try said nothing. Refused for good,
the run ends: not in the AI's memory, not on the timeline as sent, and the model is not paid again."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select

from kx.agents.handlers import AgentHandlers, ReplyAddress
from kx.agents.llm.service import ModelRouter
from kx.agents.orm import AgentRun, Turn
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core import events as ev
from kx.core.contracts import AiRole, DealStage, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.event_payloads import ChangeRequestClosed, MessageReceived, QuoteRejected, make_event
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AGENTS = LogicalDb.AGENTS
ANSWER = "Our team checked: the lids come in the same box."


class Sender:
    """The outbound gate: refuses with each reason in turn, then accepts."""

    def __init__(self, *reasons: str) -> None:
        self.reasons = list(reasons)
        self.sent: list[OutboundRequest] = []

    async def send(self, request: OutboundRequest) -> uuid.UUID:
        if self.reasons:
            reason = self.reasons.pop(0)
            raise RuleViolation(f"message refused: {reason}", reason=reason)
        self.sent.append(request)
        return uuid.uuid4()


class Chat:
    def __init__(self, found: ReplyAddress | None) -> None:
        self.found = found

    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
        return self.found

    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
        return self.found


EMAIL = ReplyAddress("email", "omar@example.com", subject="Your enquiry D-1")


def build(
    databases: Any, sender: Sender, script: list[Any], chat: ReplyAddress | None = EMAIL
) -> tuple[AgentHandlers, FakeCrmGateway, ScriptedChatModel]:
    gw = FakeCrmGateway(make_deal(DealStage.QUALIFIED))  # no quotation yet: a buyer's words need no reading
    model = ScriptedChatModel(script=script)
    svc = AgentService(
        databases=databases, gateway=gw, models=ModelRouter.static(model), checkpointer=InMemorySaver()
    )
    return (
        AgentHandlers(databases=databases, service=svc, sender=sender, addresses=Chat(chat)),
        gw,
        model,
    )


def answered(deal_id: uuid.UUID) -> Any:
    return make_event(
        ev.CHANGE_REQUEST_CLOSED,
        "deal",
        deal_id,
        ChangeRequestClosed(
            deal_ref=deal_id,
            change_request_ref=uuid.uuid4(),
            status="resolved",
            question="Do the lids come in the same box?",
            answer="Yes, they do.",
        ),
    )


async def runs(databases: Any, event: Any) -> list[str]:
    async with databases.transaction(AGENTS) as s:
        found = await s.execute(select(AgentRun.status).where(AgentRun.trigger_event_id == event.event_id))
        return list(found.scalars())


def written(gw: FakeCrmGateway) -> list[Any]:
    return [call for call in gw.calls if call == ("record_message", "out")]


async def test_the_teams_answer_refused_for_now_is_sent_by_the_next_try(databases: Any) -> None:
    sender = Sender("rate_limited")
    handlers, gw, _ = build(databases, sender, [ANSWER, ANSWER])
    event = answered(gw.deal.deal_id)
    with pytest.raises(RuleViolation):  # the job runs it again
        await handlers.dispatch(event)
    assert await runs(databases, event) == ["failed"] and written(gw) == []
    await handlers.dispatch(event)
    (out,) = sender.sent
    assert (out.channel, out.to_address, out.subject) == ("email", "omar@example.com", "Your enquiry D-1")
    assert out.body is not None and out.body.startswith("Our team checked")
    assert await runs(databases, event) == ["ok"] and len(written(gw)) == 1
    await handlers.dispatch(event)  # a redelivered event says nothing twice
    assert len(sender.sent) == 1 and len(written(gw)) == 1


async def test_the_teams_answer_refused_for_good_ends_there(databases: Any) -> None:
    sender = Sender("email_domain")
    handlers, gw, model = build(databases, sender, [ANSWER])
    event = answered(gw.deal.deal_id)
    await handlers.dispatch(event)
    await handlers.dispatch(event)
    assert sender.sent == [] and written(gw) == []  # never on the timeline as sent
    assert await runs(databases, event) == ["ok"] and len(model.calls) == 1  # written once, paid once


async def test_a_reply_refused_for_good_is_not_in_the_ais_memory(databases: Any) -> None:
    sender = Sender("window_closed")
    handlers, gw, _ = build(
        databases,
        sender,
        ["We make them in three sizes. Which one do you need?"],
        ReplyAddress("whatsapp", "+971501234567"),
    )
    event = make_event(
        ev.MESSAGE_RECEIVED,
        "inbound_message",
        uuid.uuid4(),
        MessageReceived(
            message_ref=uuid.uuid4(),
            thread_ref=uuid.uuid4(),
            channel="whatsapp",
            from_address_hash="h" * 64,
            contact_ref=None,
            deal_ref=gw.deal.deal_id,
            text="Which sizes do you make?",
            received_at=datetime.now(UTC),
            provider_message_id=f"wamid.{uuid.uuid4().hex}",
        ),
    )
    await handlers.dispatch(event)
    assert sender.sent == [] and written(gw) == []
    async with databases.transaction(AGENTS) as s:
        run = (
            await s.execute(select(AgentRun).where(AgentRun.trigger_event_id == event.event_id))
        ).scalar_one()
        speakers = (
            (await s.execute(select(Turn.speaker).where(Turn.conversation_id == run.conversation_id)))
            .scalars()
            .all()
        )
    assert run.status == "ok" and speakers == ["buyer"]


@pytest.mark.parametrize("chat", [None, EMAIL])
async def test_a_quotation_outcome_is_called_sent_only_when_it_was(
    databases: Any, chat: ReplyAddress | None
) -> None:
    """A rejected quotation of a buyer we have no address for: the timeline said "out on WhatsApp"."""
    sender = Sender()
    script = ["We can look at bigger orders.", "Your quotation is being prepared.", "Our team will call you."]
    handlers, gw, _ = build(databases, sender, script, chat)
    svc = handlers.service
    ctx = AgentContext(
        deal=gw.deal,
        spec=AgentRegistry().get(AiRole.QUOTATION),
        channel="email",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )
    waiting: Any = {"configurable": {"thread_id": str(gw.deal.deal_id)}}
    await svc.runner.quotation.ainvoke({"text": "price please"}, waiting, context=ctx, version="v2")
    event = make_event(
        ev.QUOTE_REJECTED,
        "quote",
        uuid.uuid4(),
        QuoteRejected(
            approval_ref=uuid.uuid4(), quote_ref=uuid.uuid4(), deal_ref=gw.deal.deal_id, reason="wrong size"
        ),
    )
    await handlers.dispatch(event)
    said = [out.body for out in sender.sent]
    assert len(said) == len(written(gw)) == (0 if chat is None else 1)
    assert all(body is not None and "Our team will call you." in body for body in said)
