"""#175 / #181 / #188 / #241 / #297 / #300 (15-16 Dec): what became of the phone and email a buyer typed.

The AI never says whose a detail is; the CRM tells it which one belongs to another saved buyer, makes the other
one the main channel, gives the salesperson's work contact when both are other buyers', and notes a different
name typed by a saved buyer.
"""

from __future__ import annotations

import uuid

import pytest
from conftest import SALES_ID, assign, ensure_seed, new_phone
from sqlalchemy import func, select

from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.identity import recipient_hash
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
    await ensure_seed(databases)  # the salesperson: this file may run first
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


# ---------------------------------------------------------------- 26 Dec, #380
async def _contact_of(databases: Databases, deal: uuid.UUID) -> m.Contact:
    async with databases.transaction(LogicalDb.CRM) as s:
        return (
            await s.execute(
                select(m.Contact)
                .join(m.Deal, m.Deal.primary_contact_id == m.Contact.id)
                .where(m.Deal.id == deal)
            )
        ).scalar_one()


async def _name_notes(databases: Databases, deal: uuid.UUID) -> list[str]:
    async with databases.transaction(LogicalDb.CRM) as s:
        rows = await s.execute(select(m.TimelineEvent.summary).where(m.TimelineEvent.deal_id == deal))
        return [t for t in rows.scalars() if t and ("another name" in t or "the name is now" in t)]


async def test_the_first_name_stays_and_the_salesperson_has_one_note(
    databases: Databases, deps: CrmDeps
) -> None:
    """Live test C-07 / C-13 (23 Dec): Robert, then "I'm Ali from ABC Trading", renamed the buyer silently."""
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(deal, ContactPatch(name="Robert", phone=new_phone()), ROLE)
    for _ in range(2):  # the AI saves every detail together each time
        assert (await gw.set_contact(deal, ContactPatch(name="Ali", company="ABC Trading"), ROLE)).name_kept
    assert (await gw.deal_context(deal)).contact.name == "Robert"
    (note,) = await _name_notes(databases, deal)
    assert "another name in this chat: Ali" in note and "Robert stays on record" in note


@pytest.mark.parametrize(
    ("first", "then", "corrected", "kept"),
    [
        ("Robert", "Robert Smith", None, "Robert Smith"),  # the same name, more fully
        ("Robert Smith", "robert", None, "Robert Smith"),  # and shorter
        ("Mohamed", "Mohammed", None, "Mohammed"),  # one letter better
        ("Ali", "Ala", None, "Ali"),
        ("Robert", "Rupert", True, "Rupert"),  # "no, it is Rupert"
    ],
)
async def test_the_same_name_or_a_correction_is_saved(
    databases: Databases, deps: CrmDeps, first: str, then: str, corrected: bool | None, kept: str
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(deal, ContactPatch(name=first), ROLE)
    out = await gw.set_contact(deal, ContactPatch(name=then, name_corrected=corrected), ROLE)
    assert (await gw.deal_context(deal)).contact.name == kept
    assert out.name_kept is (kept == first and then == "Ala")
    if corrected:
        assert await _name_notes(databases, deal) == [
            "Contact details captured: the name is now Rupert (before: Robert)"
        ]


async def test_a_name_read_from_the_address_gives_way_to_the_one_they_say(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("email", f"ahmed.khan@{uuid.uuid4().hex[:8]}.ae", None)
    assert (await gw.deal_context(deal)).contact.name == "Ahmed Khan"  # #185
    await gw.set_contact(deal, ContactPatch(name="Fatima Noor"), ROLE)
    assert (await gw.deal_context(deal)).contact.name == "Fatima Noor"


async def test_a_whatsapp_number_beside_the_phone_is_saved_with_no_consent(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    phone, whatsapp = new_phone(), new_phone()
    out = await gw.set_contact(deal, ContactPatch(name="Sana", phone=phone, whatsapp=whatsapp), ROLE)
    contact = await _contact_of(databases, deal)
    assert (contact.phone_e164, contact.whatsapp_e164, out.phone) == (phone, whatsapp, "saved")
    assert contact.preferred_channel is None
    view = (await gw.deal_context(deal)).contact
    assert view.phone_ref == recipient_hash("phone", phone)
    assert view.whatsapp_ref == recipient_hash("phone", whatsapp)
    async with databases.transaction(LogicalDb.CRM) as s:
        assert not await s.scalar(select(func.count()).where(m.Consent.contact_id == contact.id))


async def test_another_buyers_whatsapp_number_is_never_copied(databases: Databases, deps: CrmDeps) -> None:
    """One match is enough (#366): the visitor is recognised by it, like by a phone; with a phone of a third
    buyer beside it, nothing is linked and the salesperson has the note."""
    gw = CrmGatewayImpl(databases, deps)
    whatsapp, phone = new_phone(), new_phone()
    for name, value in (("Huda", whatsapp), ("Omar", phone)):
        other = await gw.resolve_deal("web_chat", None, uuid.uuid4())
        await gw.set_contact(other, ContactPatch(name=name, phone=value), ROLE)
    visit = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(visit, ContactPatch(phone=phone, whatsapp=whatsapp), ROLE)
    contact = await _contact_of(databases, visit)
    assert (contact.phone_e164, contact.whatsapp_e164, contact.full_name) == (None, None, None)
