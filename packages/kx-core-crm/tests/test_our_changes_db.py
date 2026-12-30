"""30 Dec (live check, third round): the buyer's yes was to 13 units, the salesperson had made it 14, and the new
summary said nothing about it. Every summary names what our team changed since the buyer last read the order, by
the history of each line: never the buyer's own change, never the wrong product."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from conftest import LIST_PRODUCT_ID, MGR_ID, SALES_ID
from sqlalchemy import update
from test_buyer_changes_db import _sent, _with_lid
from test_flow_db import MGR, decide
from test_price_list_db import list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core.contracts import AiRole, Changed, DealStage, LineQuantity, OrderChange, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.negotiation import service as negotiation
from kx.crm.trash import service as trash

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
SARA, MANAGER = Actor("user", str(SALES_ID)), Actor("user", str(MGR_ID))
CLOSER, READER = AiRole.DEAL_CLOSER, AiRole.LEAD_QUALIFICATION
Said = list[tuple[str, str | None, str]]


class Order:
    """The deal page beside the chat: what a colleague does to the lines, and what the next summary names."""

    def __init__(self, dbs: Databases, gw: CrmGatewayImpl, deal_id: uuid.UUID) -> None:
        self.dbs, self.gw, self.deal_id = dbs, gw, deal_id

    async def _on_deal(self, do: Callable[..., Awaitable[object]]) -> None:
        async with self.dbs.transaction(CRM) as s:
            deal = await deals.get_deal(s, self.deal_id, lock=True)
            await do(s, deal, await deals.requirements_of(s, self.deal_id))

    async def edit(self, n: int = 0, *, by: Actor = SARA, **patch: object) -> None:
        async def do(s, deal, lines) -> None:  # type: ignore[no-untyped-def]
            changed = RequirementPatch.model_validate({"requirement_id": lines[n].id, **patch})
            await deals.patch_requirement(s, deal, changed, by, after_quote=True)

        await self._on_deal(do)

    async def add(self, name: str, units: int) -> None:
        async def do(s, deal, _) -> None:  # type: ignore[no-untyped-def]
            patch = RequirementPatch(product_text=name, quantity=D(units), unit="units")
            await deals.add_line(s, deal, patch, SARA)

        await self._on_deal(do)

    async def delete(self, n: int) -> None:
        async def do(s, _, lines) -> None:  # type: ignore[no-untyped-def]
            await trash.delete(
                s, "requirement", lines[n].id, actor=SARA, reason="not wanted", now=datetime.now(UTC)
            )

        await self._on_deal(do)

    async def read(self) -> Said:
        """The summary with its question, as the buyer reads it now."""
        return said((await self.gw.read_back_terms(self.deal_id, CLOSER)).by_our_team)

    async def news(self) -> Said:
        order = (await self.gw.deal_context(self.deal_id)).order
        assert order is not None
        return said(order.by_our_team)


def said(changed: tuple[Changed, ...]) -> Said:
    return [(c.field, c.was, c.now) for c in changed]


async def _quoted(dbs: Databases, deps: CrmDeps) -> Order:
    """100 units at AED 125.00, collected from the factory by 31 January 2099; the summary is read."""
    gw = CrmGatewayImpl(dbs, deps)
    order = Order(dbs, gw, await _sent(gw, dbs, deps))
    assert await order.read() == []
    return order


# ---------------------------------------------------------------- after the quotation
async def test_a_product_we_added_or_took_off(databases: Databases, deps: CrmDeps) -> None:
    order = await _quoted(databases, deps)
    await order.add("Foil roll 45 cm", 14)
    assert await order.news() == [("added", None, "14 units of Foil roll 45 cm")]
    await order.delete(1)
    assert await order.news() == []  # as they read it


async def test_the_price_that_moved_with_our_change(databases: Databases, deps: CrmDeps) -> None:
    """The manager gave AED 104.00 for 100 units and the buyer read that in the chat; a colleague corrects the line
    to 90 units, so the list price of 140.00 counts again."""
    order = await _quoted(databases, deps)
    for price in ("105.00", "100.00"):
        await order.gw.evaluate_counter(order.deal_id, D(price), None, "telegram")
    async with databases.transaction(CRM) as s:
        await negotiation.manager_offer(s, deps, order.deal_id, D("104.00"), actor=MANAGER)
    assert await order.news() == []  # the chat told them the manager's price
    await order.edit(units=D(90))
    assert await order.news() == [
        ("quantity", "100 units (50,000 pcs)", "90 units (45,000 pcs)"),
        ("unit_price", "AED 104.00 per unit", "AED 140.00 per unit"),
    ]
    assert len(await order.read()) == 2  # said with the question; that is what they answer now
    assert await order.news() == []


async def test_a_price_of_our_list_that_changed(databases: Databases, deps: CrmDeps) -> None:
    """Nobody touched the order: 120 units are cheaper today, and the buyer's yes was to the price before."""
    order = await _quoted(databases, deps)
    await order.gw.change_order(order.deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    assert await order.read() == []
    async with databases.transaction(CRM) as s:
        tiers = update(m.ProductPriceTier).where(m.ProductPriceTier.product_id == LIST_PRODUCT_ID)
        await s.execute(tiers.where(m.ProductPriceTier.min_qty == 100).values(list_price=D("120.00")))
    assert await order.news() == [("unit_price", "AED 125.00 per unit", "AED 120.00 per unit")]


async def test_delivery_instead_of_collecting(databases: Databases, deps: CrmDeps) -> None:
    order = await _quoted(databases, deps)
    await order.edit(delivery_terms="deliver")
    assert await order.news() == [("collection", None, "delivery")]


async def test_our_change_is_said_beside_the_buyers_own(databases: Databases, deps: CrmDeps) -> None:
    """The salesperson made it 110 units; the buyer: "yes, and please by 20 January"."""
    order = await _quoted(databases, deps)
    await order.edit(units=D(110))
    ours = [("quantity", "100 units (50,000 pcs)", "110 units (55,000 pcs)")]
    by_20 = OrderChange(needed_by=date(2099, 1, 20))
    result = await order.gw.change_order(order.deal_id, by_20, "by 20 January", CLOSER)
    assert [c.field for c in result.changed] == ["delivery_date"]
    assert result.order is not None and said(result.order.by_our_team) == ours
    assert await order.read() == ours  # the summary under "I changed the delivery date to 20 January"
    assert await order.news() == []

    # what the buyer changes is no news to them, and ours is said against their last word
    await order.gw.change_order(order.deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    assert await order.news() == []
    await order.edit(units=D(130))
    assert await order.news() == [("quantity", "120 units (60,000 pcs)", "130 units (65,000 pcs)")]
    await order.edit(units=D(120))
    assert await order.news() == []  # corrected back to what they said


async def test_our_change_after_the_quotation_without_a_summary_yet(
    databases: Databases, deps: CrmDeps
) -> None:
    """The buyer reads the quotation, the salesperson makes it 110 units to Sharjah, "ok, go ahead"."""
    gw = CrmGatewayImpl(databases, deps)
    order = Order(databases, gw, await _sent(gw, databases, deps))
    assert await order.news() == []
    await order.edit(units=D(110), delivery_city="Sharjah")
    quantity, place = await order.news()
    assert quantity == ("quantity", "100 units (50,000 pcs)", "110 units (55,000 pcs)")
    assert place[0] == "delivery_place" and place[2].startswith("Sharjah")
    assert await order.read() == [quantity, place]


async def test_a_line_of_two_products_is_named(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    order = Order(databases, gw, await _with_lid(gw, databases, deps))
    assert await order.read() == []
    await order.edit(1, units=D(14))
    view = (await gw.deal_context(order.deal_id)).order
    assert view is not None
    assert [(c.field, c.line_no) for c in view.by_our_team] == [("quantity", 2)]
    lids = OrderChange(lines=(LineQuantity(line_no=2, quantity=D(20)),))
    await gw.change_order(order.deal_id, lids, "20 lids", CLOSER)
    assert await order.news() == []


# ---------------------------------------------------------------- before the first quotation
async def _enquiry(dbs: Databases, deps: CrmDeps) -> Order:
    """A container the salesperson picked in the catalogue and foil the AI saved; the summary is read."""
    gw = CrmGatewayImpl(dbs, deps)
    order = Order(dbs, gw, await list_deal(gw))
    there = {"needed_by": date(2099, 1, 31), "delivery_country": "AE", "same_deal": True}
    foil = RequirementPatch.model_validate({"product_text": "Foil roll 45 cm", "units": 13, **there})
    await gw.update_requirement(order.deal_id, foil, READER)
    await order.edit(0, units=D(100), application="catering")  # our salesperson saved the container last
    assert await order.read() == []
    return order


async def test_the_buyers_own_date_is_never_our_news(databases: Databases, deps: CrmDeps) -> None:
    order = await _enquiry(databases, deps)
    await order.edit(1, by=Actor.ai(READER), units=D(20), needed_by=date(2099, 1, 15))
    assert await order.news() == []
    await order.edit(1, units=D(14))
    assert await order.news() == [("quantity", "20 units", "14 units")]


async def test_a_product_taken_off_is_not_the_one_that_stays(databases: Databases, deps: CrmDeps) -> None:
    """A colleague deletes the container and adds a tray: "tray instead of foil" was said."""
    order = await _enquiry(databases, deps)
    async with databases.transaction(CRM) as s:
        container = await s.get(m.Product, LIST_PRODUCT_ID)
        assert container is not None
        name = container.name
    await order.delete(0)
    await order.add("Oval tray", 5)
    assert sorted(await order.news()) == [
        ("added", None, "5 units of Oval tray"),
        ("removed", None, name),
    ]
    assert len(await order.read()) == 2 and await order.news() == []


async def test_the_first_summary_is_over_once_the_quotation_is_approved(
    databases: Databases, deps: CrmDeps
) -> None:
    """Khalid (fourth round): he said yes in the seconds between our salesperson's approval and the sending, and got the
    summary once more, now with a price."""
    gw = CrmGatewayImpl(databases, deps)
    order = Order(databases, gw, await list_deal(gw))
    await gw.request_quote(order.deal_id, AiRole.QUOTATION)
    waits = (await gw.deal_context(order.deal_id)).order
    assert waits is not None and (waits.kind, waits.complete) == ("first", True)
    await decide(databases, deps, order.deal_id, MGR)  # approved; it leaves a moment later
    view = await gw.deal_context(order.deal_id)
    assert view.order is not None and view.stage is DealStage.QUALIFIED
    assert (view.order.kind, view.order.complete) == ("first", False)


async def test_nothing_is_news_before_they_read_the_order(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    order = Order(databases, gw, await list_deal(gw))
    await order.edit(units=D(110))
    assert await order.news() == []
    assert await order.read() == []
