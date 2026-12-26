"""#175 / #181 / #188 / #241 / #297 / #300 (15-16 Dec): what became of the phone and email a buyer typed.

The AI never says whose a detail is; the CRM tells it which one belongs to another saved buyer, makes the other
one the main channel, gives the salesperson's work contact when both are other buyers', and notes a different
name typed by a saved buyer.
"""

from __future__ import annotations

import uuid

import pytest
from conftest import SALES_ID, assign, new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
ROLE = AiRole.CONTACT_CAPTURE


async def saved_buyer(gw: CrmGatewayImpl, name: str) -> tuple[str, str]:
    """A buyer known by WhatsApp, with an email too."""
    phone, email = new_phone(), f"{uuid.uuid4().hex[:8]}@buyer.ae"
    deal = await gw.resolve_deal("whatsapp", phone, None)
    await gw.set_contact(deal, ContactPatch(name=name, email=email), ROLE)
    return phone, email


async def visitor(gw: CrmGatewayImpl) -> uuid.UUID:
    return await gw.resolve_deal("web_chat", None, uuid.uuid4())


async def test_one_matching_detail_is_enough_and_the_quote_goes_where_it_matched(
    databases: Databases, deps: CrmDeps
) -> None:
    """26 Dec (Hamthan, #366): the phone alone recognises the returning buyer. Another email typed with it is
    not put on their record (whoever knows a phone could redirect the quotation): the salesperson reads a
    note, and the quotation goes to the phone that matched."""
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Ahmed")
    deal = await visitor(gw)
    new_email = f"{uuid.uuid4().hex[:8]}@other.ae"
    out = await gw.set_contact(deal, ContactPatch(phone=phone, email=new_email), ROLE)
    assert (out.phone, out.email, out.known_buyer) == ("saved", "registered", True)
    async with databases.transaction(CRM) as s:
        d = await s.get(m.Deal, deal)
        assert d is not None
        ahmed = await s.get(m.Contact, d.primary_contact_id)
        assert ahmed is not None
        assert (ahmed.full_name, ahmed.email, ahmed.preferred_channel) == ("Ahmed", email, "whatsapp")
        notes = await s.scalars(select(m.TimelineEvent.summary).where(m.TimelineEvent.deal_id == deal))
        assert any("typed another email in this chat" in n for n in notes if n)


async def test_a_recognised_visitor_never_reads_a_saved_detail_they_did_not_type(
    databases: Databases, deps: CrmDeps
) -> None:
    """#366: whoever knows a buyer's phone is recognised, but the contact check never shows that buyer's
    email or name to them; typed by the visitor themselves, it may be shown."""
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Ahmed")
    deal = await visitor(gw)
    await gw.update_requirement(deal, RequirementPatch(product_text="foil", delivery_country="AE"), ROLE)
    await gw.set_contact(deal, ContactPatch(phone=phone), ROLE)
    assert dict((await gw.contact_check(deal, ROLE)).details).keys() == {"phone", "country"}
    await gw.set_contact(deal, ContactPatch(email=email), ROLE)
    assert dict((await gw.contact_check(deal, ROLE)).details) == {"email": email}


async def test_both_details_of_two_other_buyers_give_the_salespersons_work_contact(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    phone, _ = await saved_buyer(gw, "Ahmed")
    _, email = await saved_buyer(gw, "Omar")
    deal = await visitor(gw)
    await assign(databases, deal, SALES_ID)
    out = await gw.set_contact(deal, ContactPatch(phone=phone, email=email), ROLE)
    assert (out.phone, out.email, out.known_buyer) == ("registered", "registered", False)
    async with databases.transaction(CRM) as s:
        sara = await s.get(m.User, SALES_ID)
        assert sara is not None
    assert (out.salesperson_phone, out.salesperson_email) == (sara.phone_e164, sara.email)  # #300


async def test_a_saved_buyer_keeps_their_record_and_a_new_name_is_a_note(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Ismail")
    deal = await visitor(gw)
    out = await gw.set_contact(deal, ContactPatch(name="Mufaiz", phone=phone, email=email), ROLE)
    assert out.known_buyer
    ctx = await gw.deal_context(deal)
    assert ctx.contact.name == "Ismail"  # #241: the saved buyer stays
    async with databases.transaction(CRM) as s:
        notes = list(
            await s.scalars(
                select(m.TimelineEvent.summary).where(
                    m.TimelineEvent.contact_id == ctx.contact.contact_id, m.TimelineEvent.kind == "note"
                )
            )
        )
    assert any("Mufaiz" in n for n in notes)


async def test_the_wa_me_message_joins_the_number_to_the_website_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """#165: the website buyer wrote from this number with the link's signed reference: it is theirs."""
    gw = CrmGatewayImpl(databases, deps)
    deal = await visitor(gw)
    number = new_phone()
    assert (await gw.link_whatsapp(deal, number, AiRole.ORCHESTRATOR)).deal_id == deal
    contact = (await gw.deal_context(deal)).contact
    assert contact.has_phone and contact.preferred_channel is None  # 19 Dec: only the buyer's words set it


async def test_a_wa_me_message_from_a_saved_buyers_number_moves_the_visit_to_them(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    phone, _ = await saved_buyer(gw, "Ahmed")
    deal = await visitor(gw)
    await gw.link_whatsapp(deal, phone, AiRole.ORCHESTRATOR)
    assert (await gw.deal_context(deal)).contact.name == "Ahmed"  # the website buyer IS that saved buyer
