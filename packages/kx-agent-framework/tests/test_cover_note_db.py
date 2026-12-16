"""D9 / §11.4 and #246 (16 Dec): the AI's line for the message that carries the buyer's quotation.

The CRM drafts the first quote itself at full qualification (#246), so the line no longer comes from the
quotation graph's turn: the agents package writes it when Approval 1 opens (`quote.submitted.v1`, kind
"commercial"), once per event, with no amount in it; the final quote and a special price carry no such line.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from kx.agents.handlers import AgentHandlers, ReplyAddress
from kx.agents.llm.service import ModelRouter
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core import events as ev
from kx.core.contracts import DealStage, OutboundRequest
from kx.core.event_payloads import QuoteSubmitted, StaffContact, make_event

pytestmark = pytest.mark.db
LINE = "If regular orders are part of your plans, just tell us and we will look at it together."


class Sender:
    def __init__(self) -> None:
        self.sent: list[OutboundRequest] = []

    async def send(self, request: OutboundRequest) -> uuid.UUID | None:
        self.sent.append(request)
        return uuid.uuid4()


class Addresses:
    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("whatsapp", "+971501234567")

    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
        return ReplyAddress("whatsapp", "+971501234567")


def submitted(deal_id: uuid.UUID, kind: str = "commercial") -> Any:
    sara = StaffContact(user_ref=uuid.uuid4(), name="Sara", phone="+971501110003", email=None)
    payload = QuoteSubmitted(
        approval_ref=uuid.uuid4(),
        quote_ref=uuid.uuid4(),
        quote_version_ref=uuid.uuid4(),
        deal_ref=deal_id,
        kind=kind,  # type: ignore[arg-type]
        required_role="sales",
        approver=sara,
        escalate_to=None,
        due_at=datetime.now(UTC),
        quote_number="Q-2026-0001",
        total_display="AED 13,125.00",
    )
    return make_event(ev.QUOTE_SUBMITTED, "quote", payload.quote_ref, payload)


def setup(databases: Any, *script: Any) -> tuple[AgentHandlers, FakeCrmGateway, Sender]:
    deal = make_deal(DealStage.QUOTATION)
    gw = FakeCrmGateway(deal)
    svc = AgentService(
        databases=databases,
        gateway=gw,
        models=ModelRouter.static(ScriptedChatModel(script=list(script))),
        deal_summaries=False,
    )
    sender = Sender()
    return AgentHandlers(databases=databases, service=svc, sender=sender, addresses=Addresses()), gw, sender


def notes(gw: FakeCrmGateway) -> list[Any]:
    return [c for c in gw.calls if c[0] == "set_cover_note"]


async def test_approval_1_gets_the_ais_line_once_and_the_buyer_hears_nothing(databases: Any) -> None:
    handlers, gw, sender = setup(databases, LINE)  # one scripted line: a second model call would fail
    event = submitted(gw.deal.deal_id)
    assert await handlers.dispatch(event)
    assert await handlers.dispatch(event) is not None  # a redelivered event: no second line, no model call
    assert notes(gw) == [("set_cover_note", LINE)]
    assert sender.sent == []  # the line waits on the quote; it goes out with it after Approval 1


async def test_a_line_with_an_amount_is_never_stored(databases: Any) -> None:
    handlers, gw, _ = setup(databases, "Order 100,000 pieces and we can do AED 0.21 per piece.")
    await handlers.dispatch(submitted(gw.deal.deal_id))
    assert notes(gw) == []  # the guard blocked it: the CRM's approved variant goes out instead


@pytest.mark.parametrize("kind", ["final", "special_price"])
async def test_the_final_quote_and_a_special_price_carry_no_line(databases: Any, kind: str) -> None:
    handlers, gw, _ = setup(databases)  # no script: any model call would fail the test
    await handlers.dispatch(submitted(gw.deal.deal_id, kind))
    assert notes(gw) == []


async def test_no_line_after_an_opt_out(databases: Any) -> None:
    handlers, gw, _ = setup(databases)
    gw.deal = gw.deal.model_copy(update={"ai_enabled": False})
    await handlers.dispatch(submitted(gw.deal.deal_id))
    assert notes(gw) == []
