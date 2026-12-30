"""4 Dec (the owner): "the product is in the catalogue, but approving the AI's quotation says there is no such
product". The line named only the website product (several ERP items), nothing could be priced, and staff had no
way to pick the item. Now the refusal names the line and its candidates, and staff add / correct lines."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import SALES_ID, Seed, new_phone
from sqlalchemy import select

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import DealRequirement, Product
from kx.crm.quotes import api as quotes

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
STAFF = Actor("user", str(SALES_ID))


async def test_an_unmatched_line_names_itself_and_staff_pick_the_item(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(product_text="container & lid (98342)", quantity=D(6000), unit="pcs"),
        AiRole.CONCIERGE,
    )
    line = (await gw.deal_context(deal_id)).requirements[0].requirement_id
    async with databases.transaction(CRM) as s:
        assert (
            await deals.try_qualify(
                s, await deals.get_deal(s, deal_id, lock=True), STAFF, deps.now(), accept_basic=True
            )
        ).qualified
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as info:
            await quotes.request_quote(s, deps, deal_id, STAFF)
    assert info.value.extra["reason"] == "line_not_matched" and info.value.extra["requirement_id"] == str(
        line
    )
    async with databases.transaction(CRM) as s:  # the salesperson picks the catalogue item on the deal
        deal = await deals.get_deal(s, deal_id, lock=True)
        await deals.patch_requirement(
            s, deal, RequirementPatch(requirement_id=line, product_sku=seed.product_sku), STAFF
        )
    req = (await gw.deal_context(deal_id)).requirements[0]
    assert req.product_sku == seed.product_sku and req.quantity == D(6000)


async def test_an_item_we_do_not_sell_and_an_unknown_code_are_refused_with_the_reason(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """27 Dec: `30CMINNER-01-ALFAS-PIECES`, a packing part of the ERP list, was offered to a buyer; a code
    nothing answers to became a line nobody could quote."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    async with databases.transaction(CRM) as s:
        category = await s.scalar(select(Product.category_code).limit(1))
        s.add(
            Product(
                sku="INNERBOX-01", name="Inner box", category_code=category, sellable=False, is_active=False
            )
        )
        await s.flush()
        deal = await deals.get_deal(s, deal_id, lock=True)
        for actor, sku, reason in (
            (STAFF, "INNERBOX-01", "not_for_sale"),
            (Actor.ai(AiRole.CONCIERGE), "innerbox-01", "not_for_sale"),
            (STAFF, "NOPE-99", "unknown_item"),
        ):
            async with s.begin_nested():
                with pytest.raises(RuleViolation) as info:
                    await deals.patch_requirement(s, deal, RequirementPatch(product_sku=sku), actor)
            assert info.value.extra["reason"] == reason and "Catalogue" in info.value.detail.title()
        kept = await deals.patch_requirement(  # a buyer's own word for a product is kept
            s, deal, RequirementPatch(product_sku="big blue box"), Actor.ai(AiRole.CONCIERGE)
        )
        assert kept.product_text == "big blue box"
        await s.rollback()


async def test_staff_add_a_line_that_never_merges(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="cling film 31 cm", quantity=D(50)), AiRole.CONCIERGE
    )
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        await deals.add_line(
            s, deal, RequirementPatch(product_text="cling film 31 cm", quantity=D(80)), STAFF
        )
        rows = (
            await s.execute(select(DealRequirement.quantity).where(DealRequirement.deal_id == deal_id))
        ).scalars()
        assert sorted(rows) == [D(50), D(80)]


async def test_a_telegram_link_joins_the_chat_to_the_website_buyer(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """4 Dec: the website buyer taps the t.me link: their chat joins the same contact and deal; a chat an empty
    contact had (the buyer only greeted the bot before, 19 Dec) moves here; the next Telegram message resolves
    to the same deal."""
    gw = CrmGatewayImpl(databases, deps)
    web = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    old_chat = await gw.resolve_deal("telegram", "777001", None)  # the buyer wrote to the bot before
    linked = await gw.link_telegram(web, "777001", AiRole.ORCHESTRATOR)
    assert (linked.outcome, linked.deal_id) == ("linked", web)
    assert await gw.resolve_deal("telegram", "777001", None, current=web) == web  # the thread's own deal
    ctx = await gw.deal_context(web)
    assert ctx.contact.quote_channel == "telegram"
    assert old_chat != web
