"""4 Dec (the owner): quantities are talked in the item's ERP unit (column D of the stock list: `1*1000 PCS` =
one unit of 1,000 pieces). #362 (26 Dec, "a standard: all places use units instead of pieces"): the line keeps
those units (whole units, rounded up) with the pieces in one unit beside them, and pricing counts the same units;
the deal view still shows the pieces (`quantity`) beside the units. Cartons are only the shipping packing:
suggested, then confirmed or chosen by the buyer, and counted by the backend (whole cartons, rounded up)."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import Seed, new_phone
from sqlalchemy import select
from test_flow_db import SARA

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.catalogue.items import pieces_per_pack
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import DealRequirement, Product

pytestmark = pytest.mark.db
AI = AiRole.LEAD_QUALIFICATION


async def _packed(
    databases: Databases,
    sku: str,
    packing: str,
    carton_hint: int | None = None,
    units_per_carton: int | None = None,
) -> None:
    async with databases.transaction(LogicalDb.CRM) as s:
        p = (await s.execute(select(Product).where(Product.sku == sku))).scalar_one()
        p.erp_packing, p.unit, p.units_per_carton = packing, "pcs", units_per_carton
        p.carton_qty = pieces_per_pack(packing)  # "Pieces per unit", as the ERP import sets it (#362)
        spec = {k: v for k, v in (p.spec or {}).items() if k != "shipping_carton_pcs"}
        p.spec = {**spec, **({"shipping_carton_pcs": carton_hint} if carton_hint else {})}


async def _line(gw: CrmGatewayImpl, deal_id: uuid.UUID):  # type: ignore[no-untyped-def]
    return (await gw.deal_context(deal_id)).requirements[0]


async def _stored(databases: Databases, requirement_id: uuid.UUID) -> tuple[D, int]:
    """The line as the database keeps it: (quantity, pieces per unit)."""
    async with databases.transaction(LogicalDb.CRM) as s:
        r = await s.get(DealRequirement, requirement_id)
        assert r is not None and r.quantity is not None
        return r.quantity, r.pieces_per_unit


async def test_units_stay_units_with_the_pieces_beside(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_sku=seed.product_sku, quantity=D(8), unit="units"), AI
    )
    line = await _line(gw, deal)
    assert (line.quantity, line.unit, line.units, line.unit_label) == (D(8000), "pcs", D(8), "1*1000 PCS")
    assert line.pieces_per_unit == 1000
    assert await _stored(databases, line.requirement_id) == (D(8), 1000)  # #362: the line keeps units
    # pieces go to the whole units that hold them, rounded up: 2,500 pcs = 3 units
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line.requirement_id, quantity=D(2500), unit="pcs"), AI
    )
    line = await _line(gw, deal)
    assert (line.quantity, line.units) == (D(3000), D(3))
    assert await _stored(databases, line.requirement_id) == (D(3), 1000)


async def test_units_given_before_the_item_is_matched_count_once_it_is(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_text="750 ml container", quantity=D(3), unit="units"), AI
    )
    line = await _line(gw, deal)
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line.requirement_id, product_sku=seed.product_sku), AI
    )
    assert (await _line(gw, deal)).quantity == D(3000)
    assert await _stored(databases, line.requirement_id) == (D(3), 1000)


async def test_cartons_are_suggested_confirmed_and_counted_by_the_backend(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    line_id = None
    with pytest.raises(RuleViolation):  # no quantity yet: no cartons
        await gw.update_requirement(deal, RequirementPatch(product_sku=seed.product_sku), AI)
        line_id = (await _line(gw, deal)).requirement_id
        await gw.plan_cartons(deal, line_id, 100, confirmed=False, source="ai_suggestion", actor=AI)
    line_id = (await _line(gw, deal)).requirement_id
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line_id, quantity=D(500), unit="units"), AI
    )
    assert (
        await gw.plan_cartons(deal, line_id, None, confirmed=False, source="ai_suggestion", actor=AI) is None
    )
    # #284 (16 Dec, Hamthan's example): 20 units a carton, 500 units = 25 cartons
    plan = await gw.plan_cartons(deal, line_id, D(20), confirmed=False, source="ai_suggestion", actor=AI)
    assert plan is not None and (plan.cartons, plan.status, plan.units) == (25, "suggested", D(500))
    plan = await gw.plan_cartons(deal, line_id, D(30), confirmed=True, source="buyer", actor=AI)
    assert plan is not None and (plan.cartons, plan.status, plan.source) == (
        17,
        "confirmed",
        "buyer",
    )  # rounded up
    line = await _line(gw, deal)
    assert (line.carton_units, line.carton_pcs, line.cartons, line.carton_plan) == (
        D(30),
        30_000,
        17,
        "confirmed",
    )


async def test_the_products_own_carton_size_is_the_first_suggestion(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS", units_per_carton=20)
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_sku=seed.product_sku, quantity=D(50), unit="units"), AI
    )
    plan = await gw.plan_cartons(
        deal, (await _line(gw, deal)).requirement_id, None, confirmed=False, source="ai_suggestion", actor=AI
    )
    # #284: the product's own units per carton (set in the workbook or on the product screen)
    assert plan is not None and (plan.units_per_carton, plan.cartons, plan.source) == (D(20), 3, "product")
    await _packed(databases, seed.product_sku, "1*1000 PCS", carton_hint=5000)  # older pieces figure
    plan = await gw.plan_cartons(
        deal, (await _line(gw, deal)).requirement_id, None, confirmed=False, source="ai_suggestion", actor=AI
    )
    assert plan is not None and (plan.units_per_carton, plan.cartons) == (D(5), 10)  # 5,000 pcs = 5 units


async def test_the_units_field_a_pack_unit_and_a_repeated_number(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """Live test 5 Dec: the AI wrote the unit as "1 x 1000 pcs" on an unmatched line (kept as 3), then re-saved
    "6" with pcs after 6 units = 6,000 pcs (the line became 6 pieces). #362: real pieces count as the whole
    units that hold them."""
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_text="8342 container", quantity=D(3), unit="1 x 1000 pcs"), AI
    )
    assert (await _line(gw, deal)).quantity == D(3000)
    deal2 = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(deal2, RequirementPatch(product_sku=seed.product_sku, units=D(6)), AI)
    line = await _line(gw, deal2)
    assert (line.quantity, line.units) == (D(6000), D(6))
    await gw.update_requirement(
        deal2, RequirementPatch(requirement_id=line.requirement_id, quantity=D(6), unit="pcs"), AI
    )
    assert (await _line(gw, deal2)).quantity == D(6000)  # the same number again: unchanged
    await gw.update_requirement(
        deal2, RequirementPatch(requirement_id=line.requirement_id, quantity=D(2500), unit="pcs"), AI
    )
    assert (await _line(gw, deal2)).quantity == D(3000)  # real pieces: the 3 units that hold them


async def test_cartons_are_counted_again_when_the_quantity_changes(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """27 Dec (review): 500 units in 25 cartons became 600 units, still "in 25 cartons"."""
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(deal, RequirementPatch(product_sku=seed.product_sku, units=D(500)), AI)
    line_id = (await _line(gw, deal)).requirement_id
    await gw.plan_cartons(deal, line_id, D(20), confirmed=True, source="buyer", actor=AI)
    await gw.update_requirement(deal, RequirementPatch(requirement_id=line_id, units=D(610)), AI)
    line = await _line(gw, deal)
    # the carton they agreed stays, the number of cartons follows (rounded up)
    assert (line.carton_units, line.cartons, line.carton_plan) == (D(20), 31, "confirmed")


async def test_a_deal_entered_by_hand_says_what_its_quantity_counts(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """27 Dec (review): the New deal form asked for pieces and sent the bare number, read as units: 5,000
    pieces became 5,000 units (2,500,000 pieces) as soon as the salesperson picked the item."""
    await _packed(databases, seed.product_sku, "1*500 PCS")
    gw = CrmGatewayImpl(databases, deps)
    by_hand = {"name": "Walk-in", "company": None, "email": None, "product_sku": None}
    place = {"delivery_country": "AE", "delivery_city": "Dubai"}
    for unit, units in (("pcs", D(10)), ("units", D(5000)), (None, D(5000))):
        async with databases.transaction(LogicalDb.CRM) as s:
            deal, _ = await deals.create_manual_deal(
                s,
                product_text="750 ml container",
                phone=new_phone(),
                quantity=D(5000),
                unit=unit,
                actor=Actor.user(SARA),
                now=deps.now(),
                **by_hand,
                **place,
            )
            deal_id = deal.id
        line_id = (await _line(gw, deal_id)).requirement_id
        patch = RequirementPatch(requirement_id=line_id, product_sku=seed.product_sku)
        await gw.update_requirement(deal_id, patch, AI)
        assert await _stored(databases, line_id) == (units, 500), unit


async def test_a_newer_quantity_replaces_one_that_still_waits_for_its_unit(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """27 Dec (review): "10 cartons" waited for the carton size; the buyer then said "4,000 pieces", and the
    10 came back over it when the item was matched."""
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_text="750 ml container", quantity=D(10), unit="units"), AI
    )
    line_id = (await _line(gw, deal)).requirement_id
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line_id, quantity=D(4000), unit="pcs"), AI
    )
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line_id, product_sku=seed.product_sku), AI
    )
    line = await _line(gw, deal)
    assert (line.units, line.quantity) == (D(4), D(4000))
