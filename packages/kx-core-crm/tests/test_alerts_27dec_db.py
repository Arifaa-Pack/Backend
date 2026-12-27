"""27 Dec (the user's live test) on real Postgres: "in telegram i said agree and finalize it, but the
salesperson didn't get any alert", an alert email that said only "12:22", and an AI that kept answering "our team
will confirm the price" after the price was back in range or a new quotation had gone out."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from test_flow_db import MGR, SARA, approve_and_send, outbox
from test_price_list_db import AI, CRM, K, list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core import events as ev
from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.events import Event
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.change_requests import service as change_requests
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.negotiation import service as negotiation
from kx.crm.notifications.alerts import on_staff_alert
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CLOSER = AiRole.DEAL_CLOSER


async def _sent(gw: CrmGatewayImpl, dbs: Databases, deps: CrmDeps) -> uuid.UUID:
    """100 units at AED 125.00, sent (the minimum is AED 115.00)."""
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(dbs, deps, deal_id, MGR)
    return deal_id


async def _bell(dbs: Databases, deps: CrmDeps, event_type: str, deal_id: uuid.UUID) -> list[m.Notification]:
    """The CRM notifications the deal's events of this type make."""
    async with dbs.transaction(CRM) as s:
        for payload in await outbox(dbs, event_type, deal_id):
            event = Event(
                event_type=event_type, aggregate_type="deal", aggregate_id=str(deal_id), payload=payload
            )
            await on_staff_alert(s, deps, event)
        found = select(m.Notification).where(m.Notification.deal_id == deal_id)
        return list((await s.execute(found.order_by(m.Notification.created_at))).scalars())


async def test_the_salesperson_is_told_to_finalize_when_the_buyer_agrees(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    number = (await gw.deal_context(deal_id)).number
    await gw.read_back_terms(deal_id, CLOSER)
    await gw.mark_agreed(deal_id, CLOSER)
    told = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert (told["kind"], told["headline"]) == ("final", f"Buyer agreed: finalize {number}")
    for fact in (
        "Buyer: ",
        "100 units (50,000 pcs) at AED 125.00 per unit",
        "Total: AED 13,125.00",
        "approve",
    ):
        assert fact in told["detail"]
    note = (await _bell(databases, deps, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert (note.kind, note.title) == ("buyer_agreed", f"Buyer agreed: finalize {number}")
    assert note.body == told["detail"]


async def test_a_price_below_the_minimum_says_what_the_buyer_asks(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.evaluate_counter(deal_id, D("105.00"), None, "telegram")
    assert (await gw.evaluate_counter(deal_id, D("100.00"), D(120), "telegram")).kind is K.NEEDS_MANAGER
    told = (await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id))[-1]
    assert told["headline"].startswith("Price below the minimum on D-")
    asks = (
        "The buyer asks AED 100.00 per unit for 120 units (60,000 pcs) (our last offer: AED 121.67 per unit)."
    )
    assert asks in told["detail"] and "Please answer by" in told["detail"]


async def test_a_price_back_in_range_needs_no_manager(databases: Databases, deps: CrmDeps) -> None:
    """D-2026-00084: the buyer came back inside the range and only heard "our team is reviewing"."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    for low in (D("105.00"), D("100.00")):
        await gw.evaluate_counter(deal_id, low, None, "telegram")
    assert (await gw.deal_context(deal_id)).open_request == "special_price"
    held = await gw.evaluate_counter(deal_id, D("101.00"), None, "telegram")
    assert (held.kind, held.reason) == (K.NEEDS_MANAGER, "open_request")
    back = await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram")
    assert (back.kind, back.offer_unit_price) == (K.COUNTER, D("120.45"))
    assert (await gw.deal_context(deal_id)).open_request is None
    assert (await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram")).kind is K.ACCEPT


async def test_a_new_quotation_ends_what_the_ai_held_the_buyer_for(
    databases: Databases, deps: CrmDeps
) -> None:
    """The team's revised quotation is the answer: the AI must not go on with "our team will confirm"."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    async with databases.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        await negotiation.pause_ai(
            s, deps, deal, reason="exception", event_reason="exception", actor=Actor.system("test")
        )
    assert (await gw.deal_context(deal_id)).open_request == "review"
    async with databases.transaction(CRM) as s:
        edits = QuoteEdits(lines=(LineEdit(1, unit_price=D("120.00")),))
        await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))
    assert (await gw.deal_context(deal_id)).open_request == "review"  # not sent yet
    await approve_and_send(databases, deps, deal_id, MGR)
    assert (await gw.deal_context(deal_id)).open_request is None


async def test_a_question_carries_the_buyers_words(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    async with databases.transaction(CRM) as s:
        await change_requests.raise_change_request(
            s, deps, deal_id, type="question", buyer_text="Is it food safe?", actor=Actor.ai(CLOSER)
        )
    told = (await outbox(databases, ev.CHANGE_REQUESTED, deal_id))[-1]
    assert told["headline"].startswith("The buyer's question on D-")
    assert 'The buyer wrote: "Is it food safe?"' in told["detail"]
