"""D73 (WP-D11; OPEN_QUESTIONS #46, #124): a deletion request alerts the manager, who erases the buyer's data
(only the hashed stop stays); a quote is never sent to a WhatsApp number that is unclear.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import update

from kx.core import events as ev
from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.crm import models as m
from kx.crm.deals import service as deal_svc
from kx.crm.retention import service as retention

from .test_scenarios_v1 import SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))


async def test_a_deletion_request_stops_everything_and_alerts_the_manager(world: World) -> None:
    w = world
    deal = await w.new_lead(qty=50_000)
    seen = len(w.events)
    await w.gw.record_opt_out(
        deal,
        scope="whatsapp",  # a deletion request always stops every channel
        exact_words="delete my data please",
        reason=None,
        decided_by="rule:deletion_request",
        actor=AiRole.COMMUNICATION,
        deletion_request=True,
    )
    await w.pump()
    stops = [e for e in w.events[seen:] if e.event_type == ev.CONSENT_OPTED_OUT]
    assert stops and stops[0].payload["scope"] == "all"
    notices = [e for e in w.events[seen:] if e.event_type == ev.STAFF_NOTICE]
    assert any(
        "deleted" in e.payload["text"] and e.payload["notify"][0]["name"] == "The Manager" for e in notices
    )
    async with w.dbs.transaction(CRM) as s:  # the manager's "Delete this buyer's data"
        contact = await deal_svc.contact_of(s, await deal_svc.get_deal(s, deal))
        hashes = set(contact.recipient_hashes or ())
        await retention.anonymise_contact(s, contact, "buyer_request", w.now)
    seen = len(w.events)
    await w.pump()
    async with w.dbs.transaction(CRM) as s:
        contact = await deal_svc.contact_of(s, await deal_svc.get_deal(s, deal))
        assert contact.anonymised_at is not None and contact.phone_e164 is None and contact.full_name is None
        assert not contact.recipient_hashes  # generated from the (now removed) addresses
    # only the hashed stop stays: automation turns these hashes into suppressions, so never contacted again
    gone = [e for e in w.events[seen:] if e.event_type == ev.CONTACT_ANONYMISED]
    assert hashes and gone and set(gone[0].payload["recipient_hashes"]) == hashes


async def test_no_quote_to_an_unclear_whatsapp_number(world: World) -> None:
    """#46: a number not reached (or not a mobile) gets no quote; the salesperson is told."""
    w = world
    deal = await w.new_lead(qty=50_000)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        await s.execute(
            update(m.Contact)
            .where(m.Contact.id == d.primary_contact_id)
            .values(phone_status="not_reached", email=None, preferred_channel="whatsapp")
        )
    await request_quote(w, deal)
    with pytest.raises(RuleViolation, match="not reachable"):
        await decide(w, deal, SARA)
