"""4 Dec (the owner): quantities are talked in the item's ERP unit (column D of the stock list: `1*1000 PCS` =
one unit of 1,000 pieces); the line keeps pieces for pricing. Cartons are only the shipping packing: suggested,
then confirmed or chosen by the buyer, and counted by the backend (whole cartons, rounded up)."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import Seed, new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import Product

pytestmark = pytest.mark.db
AI = AiRole.LEAD_QUALIFICATION


async def _packed(databases: Databases, sku: str, packing: str, carton_hint: int | None = None) -> None:
    async with databases.transaction(LogicalDb.CRM) as s:
        p = (await s.execute(select(Product).where(Product.sku == sku))).scalar_one()
        p.erp_packing, p.unit = packing, "pcs"
        p.spec = {**(p.spec or {}), **({"shipping_carton_pcs": carton_hint} if carton_hint else {})}


async def _line(gw: CrmGatewayImpl, deal_id: uuid.UUID):  # type: ignore[no-untyped-def]
    return (await gw.deal_context(deal_id)).requirements[0]


async def test_units_are_multiplied_out_to_pieces(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_sku=seed.product_sku, quantity=D(8), unit="units"), AI
    )
    line = await _line(gw, deal)
    assert (line.quantity, line.unit, line.units, line.unit_label) == (D(8000), "pcs", D(8), "1*1000 PCS")
    # pieces stay pieces, and the units note goes
    await gw.update_requirement(
        deal, RequirementPatch(requirement_id=line.requirement_id, quantity=D(2500), unit="pcs"), AI
    )
    line = await _line(gw, deal)
    assert (line.quantity, line.units) == (D(2500), None)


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
        deal, RequirementPatch(requirement_id=line_id, quantity=D(2), unit="units"), AI
    )
    assert (
        await gw.plan_cartons(deal, line_id, None, confirmed=False, source="ai_suggestion", actor=AI) is None
    )
    plan = await gw.plan_cartons(deal, line_id, 100, confirmed=False, source="ai_suggestion", actor=AI)
    assert plan is not None and (plan.cartons, plan.status) == (20, "suggested")  # the owner's example
    plan = await gw.plan_cartons(deal, line_id, 150, confirmed=True, source="buyer", actor=AI)
    assert plan is not None and (plan.cartons, plan.status, plan.source) == (
        14,
        "confirmed",
        "buyer",
    )  # rounded up
    line = await _line(gw, deal)
    assert (line.carton_pcs, line.cartons, line.carton_plan) == (150, 14, "confirmed")


async def test_the_products_own_carton_size_is_the_first_suggestion(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*1000 PCS", carton_hint=500)
    gw = CrmGatewayImpl(databases, deps)
    deal = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal, RequirementPatch(product_sku=seed.product_sku, quantity=D(3), unit="units"), AI
    )
    plan = await gw.plan_cartons(
        deal, (await _line(gw, deal)).requirement_id, None, confirmed=False, source="ai_suggestion", actor=AI
    )
    assert plan is not None and (plan.pieces_per_carton, plan.cartons, plan.source) == (500, 6, "product")


async def test_the_units_field_a_pack_unit_and_a_repeated_number(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """Live test 5 Dec: the AI wrote the unit as "1 x 1000 pcs" on an unmatched line (kept as 3), then re-saved
    "6" with pcs after 6 units = 6,000 pcs (the line became 6 pieces)."""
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
    assert (await _line(gw, deal2)).quantity == D(2500)  # real pieces still work
