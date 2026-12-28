"""#175 / #181 / #188 / #241 / #297 / #300 (15-16 Dec): what became of the phone and email a buyer typed.

The AI never says whose a detail is; the CRM tells it which one belongs to another saved buyer, makes the other
one the main channel, gives the salesperson's work contact when both are other buyers', and notes a different
name typed by a saved buyer.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from conftest import SALES_ID, assign, ensure_seed, new_phone
from sqlalchemy import func, select

from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deals import identity
from kx.crm.deals import service as deals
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


async def test_the_visitor_who_types_a_saved_phone_hears_nothing_of_that_buyer(
    databases: Databases, deps: CrmDeps
) -> None:
    """28 Dec (Hamthan; replaces #366): the details are saved on the visitor's own record as for anybody else, so
    the AI has nothing to say about them; the saved buyer's record and the chat's own view stay apart."""
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Ahmed")
    deal = await visitor(gw)
    new_email = f"{uuid.uuid4().hex[:8]}@other.ae"
    out = await gw.set_contact(deal, ContactPatch(phone=phone, email=new_email), ROLE)
    assert (out.phone, out.email, out.known_buyer) == ("saved", "saved", False)
    contact = await _contact_of(databases, deal)
    assert (contact.full_name, contact.phone_e164, contact.email) == (None, phone, new_email)
    async with databases.transaction(CRM) as s:
        ahmed = await s.get(m.Contact, contact.same_as_id)
        assert ahmed is not None and (ahmed.full_name, ahmed.email) == ("Ahmed", email)
    assert (await gw.deal_context(deal)).contact.name is None


async def test_the_contact_check_shows_only_what_the_visitor_typed(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Ahmed")
    deal = await visitor(gw)
    await gw.update_requirement(deal, RequirementPatch(product_text="foil", delivery_country="AE"), ROLE)
    await gw.set_contact(deal, ContactPatch(phone=phone), ROLE)
    assert (await gw.contact_check(deal, ROLE)).details == ()  # no name yet, and none of theirs is used
    await gw.set_contact(deal, ContactPatch(name="Ravi", email=email), ROLE)
    shown = dict((await gw.contact_check(deal, ROLE)).details)
    assert shown == {"name": "Ravi", "email": email, "phone": phone, "country": "AE"}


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


async def test_a_saved_detail_is_never_replaced_from_a_chat(databases: Databases, deps: CrmDeps) -> None:
    """28 Dec (fix.md 26): Eddie's email replaced Sophina's saved one. A saved phone or email stays; the other
    one is a note, once, and the AI hears that our team has it to check (#241: the saved name stays too)."""
    gw = CrmGatewayImpl(databases, deps)
    phone, email = await saved_buyer(gw, "Sophina")
    deal = await gw.resolve_deal("whatsapp", phone, None)
    async with databases.transaction(CRM) as s:  # she gave it last month
        sophina = await deals.contact_of(s, await deals.get_deal(s, deal))
        sophina.contact_check = None
    for _ in range(2):  # the AI saves every detail together each time
        out = await gw.set_contact(deal, ContactPatch(name="Eddie", email="eddie@example.com"), ROLE)
        assert (out.email, out.name_kept, out.known_buyer) == ("kept", True, False)
    contact = await _contact_of(databases, deal)
    assert (contact.full_name, contact.email) == ("Sophina", email)
    async with databases.transaction(CRM) as s:
        rows = await s.scalars(select(m.TimelineEvent.summary).where(m.TimelineEvent.deal_id == deal))
        notes = [n for n in rows if n and ("Eddie" in n or "eddie@example.com" in n)]
    assert len(notes) == 2 and any("The saved one stays on record" in n for n in notes)


async def test_a_detail_typed_in_the_same_chat_may_be_corrected(databases: Databases, deps: CrmDeps) -> None:
    """ "Sorry, it ends in .ae": the buyer corrects what they typed a moment ago; the day after it is a saved
    detail like any other."""
    gw = CrmGatewayImpl(databases, deps)
    deal = await visitor(gw)
    typo, right = f"{uuid.uuid4().hex[:8]}@buyer.com", f"{uuid.uuid4().hex[:8]}@buyer.ae"
    await gw.set_contact(deal, ContactPatch(email=typo), ROLE)
    assert (await gw.set_contact(deal, ContactPatch(email=right), ROLE)).email == "saved"
    async with databases.transaction(CRM) as s:
        contact = await deals.contact_of(s, await deals.get_deal(s, deal))
        long_ago = (datetime.now(UTC) - identity.CORRECT_WITHIN - timedelta(minutes=1)).isoformat()
        contact.contact_check = {**(contact.contact_check or {}), "typed": {"email": long_ago}}
    assert (await gw.set_contact(deal, ContactPatch(email=typo), ROLE)).email == "kept"
    assert (await _contact_of(databases, deal)).email == right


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
    """The WhatsApp number of one buyer and the phone of another: neither is saved on the visitor and nobody is
    marked; the salesperson has the note."""
    gw = CrmGatewayImpl(databases, deps)
    whatsapp, phone = new_phone(), new_phone()
    for name, value in (("Huda", whatsapp), ("Omar", phone)):
        other = await gw.resolve_deal("web_chat", None, uuid.uuid4())
        await gw.set_contact(other, ContactPatch(name=name, phone=value), ROLE)
    visit = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(visit, ContactPatch(phone=phone, whatsapp=whatsapp), ROLE)
    contact = await _contact_of(databases, visit)
    assert (contact.phone_e164, contact.whatsapp_e164, contact.full_name) == (None, None, None)
    assert contact.same_as_id is None
