"""29 Dec, the last review of the AI's turn: a reply whose sending failed goes out in the same words and nothing
is decided twice; a turn a stopped worker left behind is taken up again; a number or "ok" goes on in the
language of the chat."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import pytest
from sqlalchemy import select, update
from test_last_resort_and_privacy_db import Addresses, Burst, Sender, _event
from test_quotation_changes import quoted

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.handlers import AgentHandlers
from kx.agents.llm.service import ModelRouter
from kx.agents.memory.service import TurnStore
from kx.agents.orm import AgentRun, Turn
from kx.agents.runtime.runs import RunStore, Unsent
from kx.agents.runtime.service import AgentService, InboundTurn
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage, OutboundRequest
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
AGENTS = LogicalDb.AGENTS


def _turn(deal_id: uuid.UUID, text: str, key: str, event: uuid.UUID | None = None) -> InboundTurn:
    return InboundTurn(
        channel="telegram",
        text=text,
        deal_id=deal_id,
        thread_key=key,
        trigger_event="message.received",
        trigger_event_id=event or uuid.uuid4(),
    )


class Line:
    """The way to the buyer: down for the first try."""

    def __init__(self, *, down: int = 0) -> None:
        self.down, self.sent = down, []

    async def __call__(self, body: str, language: str) -> bool:
        if self.down:
            self.down -= 1
            raise ConnectionError("telegram is not reachable")
        self.sent.append((body, language))
        return True


async def test_a_failed_send_repeats_the_words_and_decides_nothing_again(databases: Any) -> None:
    gw = FakeCrmGateway(quoted())
    offer = CounterVerdict(
        kind=CounterVerdictKind.COUNTER, offer_unit_price=D("120.00"), currency="AED", concessions_left=2,
        pieces_per_unit=500,
    )  # fmt: skip
    gw.verdicts.append(offer)
    ask = BuyerAsk(intent="counter", ask_unit_price=D(110), price_per="unit")
    model = ScriptedChatModel(script=[ask, "I can do AED 120.00 per unit of 500 pcs. Shall we go ahead?"])
    spent: list[D] = []

    async def on_spend(cost: D) -> None:
        spent.append(cost)

    svc = AgentService(databases=databases, gateway=gw, models=ModelRouter.static(model), on_spend=on_spend)
    key, event, line = f"telegram:{uuid.uuid4()}", uuid.uuid4(), Line(down=1)
    with pytest.raises(ConnectionError):
        await svc.handle_turn(_turn(gw.deal.deal_id, "can you do 110?", key, event), line)
    calls = len(model.calls)
    result = await svc.handle_turn(_turn(gw.deal.deal_id, "can you do 110?", key, event), line)
    assert result.reply is not None and "120.00" in result.reply
    assert [body for body, _ in line.sent] == [result.reply]
    assert len(model.calls) == calls and gw.asks == [(D(110), None)]  # asked once, judged once
    async with databases.transaction(AGENTS) as s:
        rows = (await s.execute(select(Turn.speaker, Turn.text).order_by(Turn.id.desc()).limit(2))).all()
        run = (await s.execute(select(AgentRun).where(AgentRun.trigger_event_id == event))).scalar_one()
    assert [r.speaker for r in rows] == ["ai", "buyer"] and rows[0].text == result.reply
    assert (run.status, run.unsent) == ("ok", None)
    assert await svc.handle_turn(_turn(gw.deal.deal_id, "x", key, event), line)  # a third delivery: nothing
    assert len(line.sent) == 1


async def test_a_failed_send_and_a_new_message_are_two_turns(databases: Any) -> None:
    """Telegram was down for the answer to "can you do 110?", and "we order every month" came before the next try:
    the first message counts as read, and its answer still goes out as it was written."""
    gw = FakeCrmGateway(quoted())
    offer = CounterVerdict(
        kind=CounterVerdictKind.COUNTER, offer_unit_price=D("120.00"), currency="AED", concessions_left=2,
        pieces_per_unit=500,
    )  # fmt: skip
    gw.verdicts.append(offer)
    ask = BuyerAsk(intent="counter", ask_unit_price=D(110), price_per="unit")
    model = ScriptedChatModel(script=[ask, "I can do AED 120.00 per unit of 500 pcs. Shall we go ahead?"])
    svc = AgentService(databases=databases, gateway=gw, models=ModelRouter.static(model))

    class Down(Sender):
        tries = 0

        async def send(self, request: OutboundRequest) -> uuid.UUID | None:
            self.tries += 1
            if self.tries == 1:
                raise ConnectionError("telegram is not reachable")
            return await super().send(request)

    burst, sender = Burst(("can you do 110?",)), Down()
    handlers = AgentHandlers(
        databases=databases,
        service=svc,
        sender=sender,
        addresses=Addresses(),
        burst=burst,
        merge_seconds=0.01,
    )
    event = _event(gw.deal.deal_id)
    with pytest.raises(ConnectionError):
        await handlers.dispatch(event)
    message = uuid.UUID(event.payload["message_ref"])
    assert burst.read == [message] and sender.sent == {}
    burst.answer = None  # a newer message waits meanwhile
    await handlers.dispatch(event)
    (sent,) = sender.sent.values()
    assert "120.00" in str(sent.body) and burst.asked == 1 and gw.asks == [(D(110), None)]


async def test_a_run_of_a_stopped_worker_is_taken_up_again(databases: Any) -> None:
    async def claim(event: uuid.UUID, graph: str = "deal") -> Any:
        async with databases.transaction(AGENTS) as s:
            return await RunStore.claim(
                s,
                trigger_event="t",
                trigger_event_id=event,
                graph=graph,
                role="deal_closer",
                deal_ref=None,
                conversation_id=None,
                model="m",
                prompt_version="v",
            )

    event = uuid.uuid4()
    first = await claim(event)
    assert first is not None and first.fresh and await claim(event) is None  # it is still at work
    async with databases.transaction(AGENTS) as s:
        old = datetime.now(UTC) - timedelta(minutes=11)
        await s.execute(update(AgentRun).where(AgentRun.id == first.run_id).values(started_at=old))
    again = await claim(event)
    assert again is not None and (again.run_id, again.fresh) == (first.run_id, False)

    async with databases.transaction(AGENTS) as s:  # the same when the deal moved on to another graph
        await s.execute(update(AgentRun).where(AgentRun.id == first.run_id).values(started_at=old))
    other = await claim(event, "conversation")
    assert other is not None and other.run_id != first.run_id


async def test_an_unsent_reply_keeps_everything_it_needs(databases: Any) -> None:
    kept = Unsent("Hello", "Hello (kept)", "deal_closer", "ok", "ar", uuid.uuid4())
    assert Unsent.of(kept.as_json()) == kept and Unsent.of(None) is None


async def test_a_number_goes_on_in_the_language_of_the_chat(databases: Any) -> None:
    """A buyer who writes Arabic answers "10": the reply came in English, and so did our own messages."""
    deal = make_deal(DealStage.NEW)
    model = ModelRouter.static(ScriptedChatModel(script=[]))
    svc = AgentService(databases=databases, gateway=FakeCrmGateway(deal), models=model)
    key = f"telegram:{uuid.uuid4()}"
    assert deal.contact.language == "en"
    for text, language in (
        ("أحتاج حاويات 8325", "ar"),
        ("10", "ar"),
        ("ahmed.ali@example.com", "ar"),
        ("please write to me in english now", "en"),
        ("ok", "en"),
    ):
        assert await svc._language(_turn(deal.deal_id, text, key), deal) == language, text
        async with databases.transaction(AGENTS) as s:
            await TurnStore.open_conversation(
                s,
                thread_key=key,
                channel="telegram",
                deal_ref=deal.deal_id,
                contact_ref=deal.contact.contact_id,
                language=language,
            )
    assert await svc._language_on(deal, "telegram") == "en"
    assert await svc._language_on(deal, "whatsapp") == deal.contact.language
