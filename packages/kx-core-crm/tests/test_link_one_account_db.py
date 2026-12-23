"""19 Dec (Hamthan, after his live Telegram test: "each phone number must get a separate session"): a website
link joins ONE Telegram account (or WhatsApp number) to the website buyer. Before, a second phone opening the
same link replaced the buyer's chat, a chat of another buyer was taken from them, and the quotation went to
whichever phone opened the link last."""

from __future__ import annotations

import uuid

import pytest
from conftest import new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole, ContactPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import Contact, Deal, TimelineEvent

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
ROLE = AiRole.ORCHESTRATOR


def _chat() -> str:
    return str(uuid.uuid4().int)[:10]


async def _contact_of(databases: Databases, deal_id: uuid.UUID) -> Contact:
    async with databases.transaction(CRM) as s:
        deal = await s.get(Deal, deal_id)
        assert deal is not None
        contact = await s.get(Contact, deal.primary_contact_id)
        assert contact is not None
        return contact


async def _notes(databases: Databases, deal_id: uuid.UUID) -> list[str]:
    async with databases.transaction(CRM) as s:
        rows = await s.scalars(
            select(TimelineEvent.summary).where(
                TimelineEvent.deal_id == deal_id, TimelineEvent.kind == "channel"
            )
        )
        return list(rows)


async def test_a_second_telegram_account_on_the_same_link_is_its_own_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """Phone A opens the link and joins; phone B opens the same link: nothing changes for the buyer, and B's
    chat goes on as a separate buyer with its own deal. A may open the link again."""
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    phone_a, phone_b = _chat(), _chat()

    first = await gw.link_telegram(web, phone_a, ROLE)
    second = await gw.link_telegram(web, phone_b, ROLE)
    again = await gw.link_telegram(web, phone_a, ROLE)

    assert (first.outcome, first.deal_id) == ("linked", web)
    assert (second.outcome, second.deal_id) == ("link_used", None)
    assert (again.outcome, again.deal_id) == ("linked", web)
    assert (await _contact_of(databases, web)).telegram_chat_id == phone_a  # never swapped to B
    b_deal = await gw.resolve_deal("telegram", phone_b, None)
    assert b_deal != web
    assert (await _contact_of(databases, b_deal)).id != (await _contact_of(databases, web)).id
    assert any("each link works for one account only" in n for n in await _notes(databases, web))


async def test_another_buyers_telegram_chat_is_never_taken(databases: Databases, deps: CrmDeps) -> None:
    """The chat belongs to a real buyer (they gave an email on Telegram): it stays with them, the website
    buyer gets no Telegram, and both deals say it may be one person."""
    gw = CrmGatewayImpl(databases, deps)
    chat = _chat()
    theirs = await gw.resolve_deal("telegram", chat, None)
    await gw.set_contact(theirs, ContactPatch(name="Rania", email=f"{uuid.uuid4().hex[:8]}@buyer.ae"), ROLE)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())

    out = await gw.link_telegram(web, chat, ROLE)

    assert (out.outcome, out.deal_id) == ("chat_taken", theirs)
    assert (await _contact_of(databases, theirs)).telegram_chat_id == chat
    assert (await _contact_of(databases, web)).telegram_chat_id is None
    assert await gw.resolve_deal("telegram", chat, None) == theirs
    assert any("stays with that buyer" in n for n in await _notes(databases, web))
    assert any("the chat stays here" in n for n in await _notes(databases, theirs))


async def test_a_second_whatsapp_number_on_the_link_is_its_own_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    first, second = new_phone(), new_phone()

    assert (await gw.link_whatsapp(web, first, ROLE)).outcome == "linked"
    refused = await gw.link_whatsapp(web, second, ROLE)

    assert (refused.outcome, refused.deal_id) == ("link_used", None)
    assert (await _contact_of(databases, web)).whatsapp_e164 == first
    assert await gw.resolve_deal("whatsapp", second, None) != web
