"""#115 (D6b, decided 1 Dec) against Postgres: one deal per product.

The AI adds a second product to a deal only when the buyer asked to keep it there or it is the matching lid
(`same_deal`); otherwise it opens a new deal for the same buyer, with the same salesperson. The AI sees the buyer's
other open deals (number, stage, products; no prices) and can move to one by its number, never to another
buyer's deal. Staff keep adding lines freely.
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import SALES_ID, Seed, new_phone

from kx.core.contracts import AiRole, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import NotFound, RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
AI = AiRole.LEAD_QUALIFICATION
CONTAINER = RequirementPatch(product_text="8325 aluminium container", quantity=D(20000), unit="pcs")
FILM = RequirementPatch(product_text="cling film 30 cm", quantity=D(50), unit="rolls")


async def _buyer_deal(databases: Databases, deps: CrmDeps) -> tuple[CrmGatewayImpl, uuid.UUID]:
    """A WhatsApp buyer whose deal already has the 8325 container on it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(deal_id, CONTAINER, AI)
    return gw, deal_id


async def _products(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> list[str | None]:
    return [r.product_text for r in (await gw.deal_context(deal_id)).requirements]


async def test_the_ai_cannot_add_a_different_product_to_a_deal(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(deal_id, FILM, AI)
    assert info.value.extra["reason"] == "new_product"
    assert await _products(gw, deal_id) == ["8325 aluminium container"]


async def test_the_matching_lid_or_a_buyer_who_asks_stays_on_the_same_deal(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    lid = RequirementPatch(product_text="8325 lid", quantity=D(20000), unit="pcs", same_deal=True)
    await gw.update_requirement(deal_id, lid, AI)
    await gw.update_requirement(deal_id, CONTAINER.model_copy(update={"quantity": D(25000)}), AI)  # same line
    assert await _products(gw, deal_id) == ["8325 aluminium container", "8325 lid"]


async def test_staff_add_lines_freely(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        await deals.patch_requirement(s, deal, FILM, Actor("user", str(SALES_ID)))
    assert await _products(gw, deal_id) == ["8325 aluminium container", "cling film 30 cm"]


async def test_a_new_product_opens_its_own_deal_for_the_same_buyer(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    async with databases.transaction(CRM) as s:  # the salesperson already owns the first deal
        (await deals.get_deal(s, first, lock=True)).owner_user_id = SALES_ID
    second = await gw.open_deal(first, FILM, AI)
    assert second != first
    async with databases.transaction(CRM) as s:
        a, b = await deals.get_deal(s, first), await deals.get_deal(s, second)
        assert (b.primary_contact_id, b.owner_user_id, b.stage, b.source, b.currency) == (
            a.primary_contact_id,
            SALES_ID,
            DealStage.NEW.value,
            a.source,
            a.currency,
        )
    assert await _products(gw, second) == ["cling film 30 cm"]
    assert await _products(gw, first) == ["8325 aluminium container"]  # nothing moved off the first deal
    ctx_a, ctx_b = await gw.deal_context(first), await gw.deal_context(second)
    assert [(o.number, o.stage, o.products) for o in ctx_a.other_open_deals] == [
        (ctx_b.number, DealStage.NEW, "cling film 30 cm x 50 rolls")
    ]
    assert [o.products for o in ctx_b.other_open_deals] == ["8325 aluminium container x 20,000 pcs"]


async def test_the_ai_moves_only_between_the_same_buyers_open_deals(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    second = await gw.open_deal(first, FILM, AI)
    assert await gw.other_deal(first, (await gw.deal_context(second)).number) == second
    assert await gw.other_deal(second, f"  {(await gw.deal_context(first)).number} ") == first
    _, stranger = await _buyer_deal(databases, deps)  # another buyer's deal: never reachable by its number
    with pytest.raises(NotFound):
        await gw.other_deal(first, (await gw.deal_context(stranger)).number)
    with pytest.raises(NotFound):  # the deal itself is not "another" deal
        await gw.other_deal(first, (await gw.deal_context(first)).number)
