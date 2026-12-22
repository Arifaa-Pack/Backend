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


async def test_full_level_needs_no_name_country_or_city_on_a_verified_channel(world: World) -> None:
    """#103: a catalogue item with its quantity and a verified channel (the buyer wrote on WhatsApp)."""
    w = world
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    full = RequirementPatch(product_sku=C.LIST_SKU, quantity=D(50_000), needed_by=date(2027, 1, 31))  # #319
    await w.gw.update_requirement(deal, full, AI)
    result = await w.gw.try_qualify(deal, AI)
    assert (result.qualified, result.level, result.missing_fields) == (True, "full", ())
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal)
        assert (d.stage, d.qualification) == ("QUALIFIED", "full")


async def test_basic_level_only_when_accepted_and_it_goes_to_the_salesperson(world: World) -> None:
    w = world
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    await w.gw.update_requirement(deal, RequirementPatch(product_text="some kind of food tray"), AI)
    first = await w.gw.try_qualify(deal, AI)
    assert not first.qualified and first.missing_fields == (
        "product_details",
        "quantity",
        "needed_by",  # #319: the delivery date, for the automatic quotation
    )  # the AI keeps asking
    basic = await w.gw.try_qualify(deal, AI, accept_basic=True)  # the buyer will not give more
    assert (basic.qualified, basic.level) == (True, "basic")
    await w.gw.request_quote(deal, AiRole.QUOTATION)  # a manual quotation: "Pricing needed"
    rows = await w.sql("SELECT kind FROM crm.tasks WHERE deal_id = :d AND kind = 'pricing_needed'", d=deal)
    assert rows == [("pricing_needed",)]


async def test_an_unverified_channel_still_needs_the_name(world: World) -> None:
    w = world
    deal = await w.gw.resolve_deal("web_chat", None, uuid.uuid4())
    full = RequirementPatch(product_sku=C.LIST_SKU, quantity=D(50_000), needed_by=date(2027, 1, 31))  # #319
    await w.gw.update_requirement(deal, full, AI)
    await w.gw.set_contact(deal, ContactPatch(phone=C.new_phone()), AiRole.CONTACT_CAPTURE)
    assert (await w.gw.try_qualify(deal, AI)).missing_fields == ("contact_name",)
    await w.gw.set_contact(deal, ContactPatch(name="Ahmed"), AiRole.CONTACT_CAPTURE)
    assert (await w.gw.try_qualify(deal, AI)).level == "full"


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
