"""D68 (WP-D6; OPEN_QUESTIONS #103, #104, #115): qualification levels, READY_TO_CLOSE only after Approval 2,
one line per product (a second product never overwrites the first), and the deal a salesperson enters by hand.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from kx.core.contracts import AiRole, ContactPatch, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc

from .test_scenarios_v1 import SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()
AI = AiRole.LEAD_QUALIFICATION


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))


async def lines(w: World, deal: uuid.UUID) -> list[m.DealRequirement]:
    async with w.dbs.transaction(CRM) as s:
        return await deal_svc.requirements_of(s, deal)


async def level(w: World, deal: uuid.UUID) -> tuple[str, str | None]:
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        return d.stage, d.qualification


async def test_the_deal_moves_by_itself_once_every_detail_is_on_file(world: World) -> None:
    """28 Dec (Hamthan, fix.md 45): everything deal 097 needed was saved at 18:46 and it stayed in New. No tool
    of the AI decides the move any more; the save that brings the last detail does it."""
    w = world
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    order = RequirementPatch(product_sku=C.LIST_SKU, quantity=D(50_000), needed_by=date(2099, 1, 31))  # #319
    await w.gw.update_requirement(deal, order, AI)
    ctx = await w.gw.deal_context(deal)
    assert ctx.missing_fields == ("contact_name", "preferred_channel", "delivery_place")
    buyer = ContactPatch(name="Ahmed", preferred_channel="whatsapp")
    await w.gw.set_contact(deal, buyer, AiRole.CONTACT_CAPTURE)
    assert await level(w, deal) == ("NEW", None)
    await w.gw.update_requirement(deal, RequirementPatch(delivery_city="Dubai"), AI)
    assert await level(w, deal) == ("QUALIFIED", "full")


async def test_an_order_that_cannot_be_completed_goes_to_the_salesperson(world: World) -> None:
    """Only the AI can read that the rest will not come; the salesperson sees why, and what is missing."""
    w = world
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    await w.gw.update_requirement(deal, RequirementPatch(product_text="some kind of food tray"), AI)
    assert await level(w, deal) == ("NEW", None)  # the AI keeps asking
    told = await w.gw.price_by_hand(deal, "a 40 cm tray, not in our catalogue", AI)
    assert (told.qualified, told.level) == (True, "basic") and "quantity" in told.missing_fields
    assert await level(w, deal) == ("QUALIFIED", "basic")
    query = "SELECT payload->>'reason' FROM crm.tasks WHERE deal_id = :d AND kind = 'pricing_needed'"
    ((why,),) = await w.sql(query, d=deal)
    assert why.startswith("a 40 cm tray, not in our catalogue. Still missing:") and "the quantity" in why


async def test_a_website_visitor_who_said_everything_but_the_name(world: World) -> None:
    w = world
    deal = await w.gw.resolve_deal("web_chat", None, uuid.uuid4())
    order = RequirementPatch(
        product_sku=C.LIST_SKU, quantity=D(50_000), needed_by=date(2099, 1, 31), delivery_terms="collect"
    )
    await w.gw.update_requirement(deal, order, AI)
    reach = ContactPatch(phone=C.new_phone(), preferred_channel="whatsapp")
    await w.gw.set_contact(deal, reach, AiRole.CONTACT_CAPTURE)
    assert (await w.gw.deal_context(deal)).missing_fields == ("contact_name",)
    await w.gw.set_contact(deal, ContactPatch(name="Ahmed"), AiRole.CONTACT_CAPTURE)
    assert await level(w, deal) == ("QUALIFIED", "full")


async def test_a_second_product_never_overwrites_the_first(world: World) -> None:
    """#115 A (1 Dec bug): cling film after the 750 ml container used to replace the container's details. D6b
    (2 Dec): the AI keeps a second product on the deal only when the buyer asked for it (`same_deal`);
    otherwise it is refused, so the AI opens a new deal for it."""
    w = world
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    await w.gw.update_requirement(deal, RequirementPatch(product_sku=C.LIST_SKU, quantity=D(50_000)), AI)
    with pytest.raises(RuleViolation, match="its own deal"):  # D6b: one deal per product by default
        await w.gw.update_requirement(deal, RequirementPatch(product_text="cling film 30 cm"), AI)
    await w.gw.update_requirement(deal, RequirementPatch(product_text="cling film 30 cm", same_deal=True), AI)
    first, second = await lines(w, deal)
    assert (first.product_id, first.quantity) == (C.LIST_PRODUCT_ID, D(50_000))
    assert (second.product_text, second.quantity) == ("cling film 30 cm", None)
    with pytest.raises(RuleViolation, match="which product"):  # ambiguous: the AI asks the buyer
        await w.gw.update_requirement(deal, RequirementPatch(quantity=D(200)), AI)
    await w.gw.update_requirement(deal, RequirementPatch(requirement_id=second.id, quantity=D(200)), AI)
    await w.gw.update_requirement(deal, RequirementPatch(delivery_country="SA"), AI)  # every line
    first, second = await lines(w, deal)
    assert (first.quantity, second.quantity) == (D(50_000), D(200))
    assert first.delivery_country == second.delivery_country == "SA"
    # the same product again merges into its own line
    await w.gw.update_requirement(deal, RequirementPatch(product_sku=C.LIST_SKU, quantity=D(60_000)), AI)
    assert [r.quantity for r in await lines(w, deal)] == [D(60_000), D(200)]


async def test_ready_to_close_only_when_approval_2_approves_the_final_quote(world: World) -> None:
    """#104: the buyer agrees -> a final version waits for Approval 2; only its approval moves the stage."""
    w = world
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    async with w.dbs.transaction(CRM) as s:  # nobody may skip Approval 2 by moving the stage by hand
        d = await deal_svc.get_deal(s, deal, lock=True)
        with pytest.raises(RuleViolation, match="Approval 2"):
            await deal_svc.move_stage(s, d, DealStage.READY_TO_CLOSE, Actor.user(SARA), now=w.now)
    await w.gw.read_back_terms(deal, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await w.gw.mark_agreed(deal, AiRole.DEAL_CLOSER)
    await w.pump()
    assert (await w.stages(deal))[-1] == "QUOTATION"  # agreed in chat is not the final quote
    await decide(w, deal, SARA)  # Approval 2
    assert (await w.stages(deal))[-1] == "READY_TO_CLOSE"


async def test_a_salesperson_enters_a_deal_by_hand_with_a_product_and_a_phone(world: World) -> None:
    w = world
    async with w.dbs.transaction(CRM) as s:
        _deal, result = await deal_svc.create_manual_deal(
            s,
            product_text="trays for a new restaurant",
            phone=C.new_phone(),
            email=None,
            name=None,
            company=None,
            product_sku=None,
            quantity=None,
            delivery_country=None,
            delivery_city=None,
            actor=Actor.user(SARA),
            now=w.now,
        )
        assert (result.qualified, result.level) == (False, None)  # a typed phone is unverified: the name
        deal2, result2 = await deal_svc.create_manual_deal(
            s,
            product_text="trays for a new restaurant",
            phone=C.new_phone(),
            email=None,
            name="Walk-in buyer",
            company=None,
            product_sku=None,
            quantity=None,
            delivery_country=None,
            delivery_city=None,
            actor=Actor.user(SARA),
            now=w.now,
        )
        assert (result2.qualified, result2.level, deal2.source) == (True, "basic", "manual")
        contact = (
            await s.execute(select(m.Contact).where(m.Contact.id == deal2.primary_contact_id))
        ).scalar_one()
        assert contact.source == "manual" and contact.full_name == "Walk-in buyer"
