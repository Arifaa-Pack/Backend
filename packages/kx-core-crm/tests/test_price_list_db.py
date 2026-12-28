"""WP2 on real Postgres: v1 price-list quotes and negotiation (the SRS §10-12, §23).

Done when (V1_CHANGE_PLAN WP2): quotes are built from tiers with FX and VAT, the staleness block is skipped,
and the negotiation state is no longer built from cost in price-list mode.

#362 (26 Dec, Hamthan: "a standard: all places use units instead of pieces"): the §23 product comes in units of
500 pcs, so its price list, the deal, the quote and the ladder all count units and price per unit. The SRS's
§23 figures per piece read here per unit of 500: AED 0.25 a piece = 125.00 a unit, 50,000 pcs = 100 units.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from conftest import LIST_PRODUCT_ID, LIST_SKU, MGR_ID, PRICE_LIST_FROM, new_phone, set_setting
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_flow_db import MGR, approve_and_send, open_approval, outbox

from kx.core import events as ev
from kx.core.contracts import (
    AiRole,
    ContactPatch,
    CounterVerdictKind,
    DealStage,
    OrderChange,
    RequirementPatch,
)
from kx.core.db import Databases
from kx.core.money import display
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.pricing.service import PricingNeeded, QuantityOutsideTiers, current_tiers, current_tiers_many
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.QUOTATION
K = CounterVerdictKind


# #362: the §23 tiers (conftest TIERS_23, per piece) as the units migration (crm_0047) leaves them for an item
# of 500 pcs a unit: (from, to) in whole units, (list, minimum) per unit, in fils
UNITS_23: dict[D, tuple[D, D | None, D, D]] = {
    D(5_000): (D(10), D(19), D("160.00"), D("145.00")),
    D(10_000): (D(20), D(99), D("140.00"), D("127.50")),
    D(50_000): (D(100), None, D("125.00"), D("115.00")),
}


async def _list_tiers(s: AsyncSession) -> list[m.ProductPriceTier]:
    rows = await s.execute(
        select(m.ProductPriceTier)
        .where(
            m.ProductPriceTier.product_id == LIST_PRODUCT_ID,
            m.ProductPriceTier.valid_from == PRICE_LIST_FROM,
        )
        .order_by(m.ProductPriceTier.min_qty)
    )
    return list(rows.scalars())


@pytest.fixture(autouse=True)
async def units_of_500(databases: Databases, price_list: str) -> AsyncIterator[None]:
    """#151 (17 Dec live test) and #362 (26 Dec): the §23 product is sold in units of 500 pcs, so its price
    list is per unit (10-19 units AED 160.00, 20-99 AED 140.00, 100 and more AED 125.00; minimums 145.00,
    127.50, 115.00), its MOQ is 10 units, and the ladder steps are the SRS's own (125.00 -> 121.67 -> 118.33 ->
    115.00). Set for each test here and put back after: the shared fixture keeps the per-piece list other
    files use (an item sold loose). One tier at a time, so the tiers never overlap on the way."""
    async with databases.transaction(CRM) as s:
        product = await s.get(m.Product, LIST_PRODUCT_ID)
        assert product is not None
        before = (product.carton_qty, product.moq)
        product.carton_qty, product.moq = 500, 10
        saved = []
        for t in await _list_tiers(s):
            saved.append((t.id, t.min_qty, t.max_qty, t.list_price, t.min_price, t.pieces_per_unit))
            if t.pieces_per_unit == 1:
                t.min_qty, t.max_qty, t.list_price, t.min_price = UNITS_23[t.min_qty]
                t.pieces_per_unit = 500
                await s.flush()
    yield
    async with databases.transaction(CRM) as s:
        for tier_id, lo, hi, lp, mp, per in reversed(saved):
            await s.execute(
                update(m.ProductPriceTier)
                .where(m.ProductPriceTier.id == tier_id)
                .values(min_qty=lo, max_qty=hi, list_price=lp, min_price=mp, pieces_per_unit=per)
            )
        await s.execute(
            update(m.Product)
            .where(m.Product.id == LIST_PRODUCT_ID)
            .values(carton_qty=before[0], moq=before[1])
        )


async def list_deal(
    gw: CrmGatewayImpl, *, country: str = "AE", qty: int = 50_000, spec: dict[str, object] | None = None
) -> uuid.UUID:
    """A qualified deal for `qty` pieces, as the buyer says them. #362: the CRM counts them in the item's units,
    so here (500 pcs a unit) 50,000 pcs is a line of 100 units; other files, where the shared item is sold by
    the piece, keep 50,000 pcs."""
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(
            needed_by=date(2099, 1, 31),  # #319: the delivery date, for the automatic quotation
            product_sku=LIST_SKU,
            quantity=D(qty),
            unit="pcs",
            delivery_country=country,
            spec=spec or {"lid": "yes"},
        ),
        AI,
    )
    await gw.set_contact(deal_id, ContactPatch(name="Ahmed", company="Gulf Catering"), AiRole.CONTACT_CAPTURE)
    assert (await gw.try_qualify(deal_id, AiRole.LEAD_QUALIFICATION)).qualified
    return deal_id


async def _version(dbs: Databases, deal_id: uuid.UUID) -> m.QuoteVersion:
    async with dbs.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None
        return v


# ---------------------------------------------------------------- §11.1 the quote
async def test_dubai_quote_from_the_price_list(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    async with databases.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None and v.status == "pending_approval" and v.kind == "initial"
        ((line, snap),) = await quotes.tiers_of(s, v.id)
        # #362: 100 units (50,000 pcs) x AED 125.00 per unit of 500 pcs
        assert (line.quantity, line.pieces_per_unit, line.unit_price, line.line_total) == (
            D(100),
            500,
            D("125.00"),
            D("12500.0000"),
        )
        assert (display(v.subtotal, "AED"), display(v.vat_amount, "AED"), display(v.total, "AED")) == (
            D("12500.00"),
            D("625.00"),
            D("13125.00"),
        )
        assert (v.incoterm, v.delivery_time_text, v.fx_rate, v.delivery_estimate_id) == (
            "EXW",
            "By 31 January 2099",  # #368: the date the buyer gave, for the salesperson to verify
            None,
            None,
        )
        assert v.payment_terms_text is None  # #7: no payment terms on quotes in v1
        assert snap is not None and (snap.list_price, snap.min_price, snap.max_steps) == (
            D("125.00"),
            D("115.00"),
            6,
        )
        assert await quotes.costs_of(s, v.id) == []  # no cost snapshot in price-list mode
        assert v.approver_summary and "minimum AED 115.00" in v.approver_summary
        assert "100 units (50,000 pcs)" in v.approver_summary
    submitted = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert submitted["total_display"] == "AED 13,125.00"


async def test_riyadh_export_in_usd_at_the_printed_rate(databases: Databases, deps: CrmDeps) -> None:
    await set_setting(databases, "quote.currency_by_country", {"SA": "USD"})
    try:
        gw = CrmGatewayImpl(databases, deps)
        deal_id = await list_deal(gw, country="SA")
        await gw.request_quote(deal_id, AI)
        v = await _version(databases, deal_id)
        # #8: the line is the printed unit price x quantity: 34.04 x 100 units (#362: per unit of 500 pcs; 27
        # Dec: a price of 1 dollar or more in whole cents; per piece it stays 0.068074 x 50,000 = 3,403.70)
        assert (v.currency, v.vat_rate, display(v.total, "USD")) == ("USD", D(0), D("3404.00"))
        assert (v.fx_rate, v.fx_rate_to_aed, v.fx_rate_date) == (
            D("3.6725"),
            D("3.6725"),
            datetime(2026, 1, 1).date(),
        )
        async with databases.transaction(CRM) as s:
            ((line, snap),) = await quotes.tiers_of(s, v.id)
            assert line.unit_price == D("34.04") and snap is not None and snap.min_price == D("31.32")
            assert (await deals.get_deal(s, deal_id)).currency == "USD"
    finally:
        await set_setting(databases, "quote.currency_by_country", {})


async def test_no_staleness_block_in_price_list_mode(databases: Databases, deps: CrmDeps) -> None:
    """D14: the product has no cost recipe and no material rate at all; v1 still quotes it."""
    async with databases.transaction(CRM) as s:
        assert await s.scalar(select(func.count()).where(m.ProductCosting.product_id == LIST_PRODUCT_ID)) == 0
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    assert (await _version(databases, deal_id)).status == "pending_approval"


@pytest.mark.parametrize(
    ("qty", "spec", "error"),
    [
        (3_000, None, QuantityOutsideTiers),  # 6 units: below the MOQ / lowest tier of 10 units (D12, #362)
        (50_000, {"printing": "2-colour logo on the lid"}, PricingNeeded),  # §23 scenario 5 (D8)
    ],
)
async def test_quotes_the_ai_may_not_price(
    databases: Databases, deps: CrmDeps, qty: int, spec: dict[str, object] | None, error: type[Exception]
) -> None:
    """The pricing service refuses; the gateway turns it into work for the salesperson (§10, D8, D12)."""
    from kx.crm._shared.journal import Actor

    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=qty, spec=spec)
    with pytest.raises(error):
        async with databases.transaction(CRM) as s:
            await quotes.request_quote(s, deps, deal_id, Actor.ai(AI))
    await gw.request_quote(deal_id, AI)  # the AI is not told a price and gets no error
    await gw.request_quote(deal_id, AI)  # asked again (the step after "qualified" too): still one card
    async with databases.transaction(CRM) as s:
        assert await quotes.latest_version(s, deal_id) is None  # nothing priced by the system
        if error is PricingNeeded:
            (task,) = (
                await s.execute(
                    select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == "pricing_needed")
                )
            ).scalars()
            assert task.status == "open" and "printed" in task.payload["reason"]
        else:
            (cr,) = (
                await s.execute(select(m.ChangeRequest).where(m.ChangeRequest.deal_id == deal_id))
            ).scalars()
            assert (cr.type, cr.fields[0]["requested"]) == ("quantity", "6 units (3,000 pcs)")
    if error is QuantityOutsideTiers:  # our reason, never "the buyer wrote"; and what to do with it
        (told,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)
        assert told["headline"].startswith("No price for this quantity: 6 units (3,000 pcs) (D-")
        assert "Why: " in told["detail"] and "The buyer wrote" not in told["detail"]
        assert "Make the quotation by hand" in told["detail"]


# ---------------------------------------------------------------- §12 negotiation on the ladder
async def test_scenario_2_negotiation_with_a_quantity_increase(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    ctx = await gw.deal_context(deal_id)
    # 27 Dec: up to six price moves in whole fils per unit of 500 pcs, between AED 125.00 and the minimum
    # 115.00; the asks are per unit too (the AI turns a piece price into one)
    assert ctx.concessions_left == 6
    assert {p.amount for p in ctx.allowed_prices} >= {D("125.00"), D("12500.0000")}
    for secret in (D("115.00"), D("121.67"), D("118.34")):  # minimum and steps: not before they are offered
        assert secret not in {p.amount for p in ctx.allowed_prices}

    v1 = await gw.evaluate_counter(deal_id, D("105.00"), None, "whatsapp")  # below the minimum, 1st time
    assert (v1.kind, v1.offer_unit_price, v1.reason) == (K.COUNTER, D("121.67"), "ask_for_quantity")
    assert (await gw.deal_context(deal_id)).stage is DealStage.NEGOTIATION
    v2 = await gw.evaluate_counter(deal_id, D("115.00"), D(140), "whatsapp")  # 140 units at 115.00
    assert (v2.kind, v2.offer_unit_price) == (K.COUNTER, D("118.34"))
    v3 = await gw.evaluate_counter(deal_id, D("118.34"), D(140), "whatsapp")  # the buyer accepts it
    assert (v3.kind, v3.offer_unit_price) == (K.ACCEPT, D("118.34"))
    ctx = await gw.deal_context(deal_id)
    assert ctx.ai_enabled and ctx.concessions_left == 4

    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    async with databases.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None and v.kind == "final"
        ((line, snap),) = await quotes.tiers_of(s, v.id)
        assert (line.quantity, line.pieces_per_unit, line.unit_price, display(line.line_total, "AED")) == (
            D(140),
            500,
            D("118.34"),
            D("16567.60"),  # 140 units x AED 118.34 (the SRS's 16,569.00 rounded the piece price to 0.2367)
        )
        assert snap is not None and snap.min_price == D("115.00")
        assert v.delivery_time_text == "By 31 January 2099"
        deal = await deals.get_deal(s, deal_id)
        # #104: agreed in chat is not READY_TO_CLOSE; Approval 2 of the final quote moves it
        assert (deal.stage, deal.concessions_used, deal.low_ask_count) == ("NEGOTIATION", 2, 1)
    assert (await open_approval(databases, deal_id)).kind == "final"


async def test_scenario_3_insisting_below_the_minimum_pauses_the_ai(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    assert (await gw.evaluate_counter(deal_id, D("105.00"), None, "whatsapp")).kind is K.COUNTER
    v = await gw.evaluate_counter(deal_id, D("100.00"), None, "whatsapp")  # insists below the minimum
    assert (v.kind, v.offer_unit_price, v.reason) == (K.NEEDS_MANAGER, None, "below_range")
    paused = (await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id))[-1]
    assert paused["reason"] == "below_range"
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        # #101 / #113: an open request; the AI keeps talking (holding line), the manager decides
        assert (deal.ai_enabled, deal.ai_paused_reason, deal.low_ask_count) == (True, None, 2)
        assert (await gw.deal_context(deal_id)).open_request == "special_price"


async def test_a_firm_buyer_inside_the_range_is_agreed_without_a_person(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec (live test, D-2026-00084): one offer of ours, then their price; nobody is called in. A revised
    quotation never starts the bargaining again: the moves count over the whole deal."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    first = await gw.evaluate_counter(deal_id, D("116.00"), None, "telegram")
    assert (first.kind, first.offer_unit_price) == (K.COUNTER, D("122.00"))
    firm = await gw.evaluate_counter(deal_id, D("116.00"), None, "telegram")
    assert (firm.kind, firm.offer_unit_price) == (K.ACCEPT, D("116.00"))
    ctx = await gw.deal_context(deal_id)
    assert (ctx.open_request, ctx.concessions_left, ctx.latest_offer) == (None, 4, D("116.00"))
    assert not await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id)


async def test_a_better_price_without_a_figure(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    first = await gw.evaluate_counter(deal_id, None, None, "telegram")
    assert (first.kind, first.offer_unit_price, first.reason) == (K.COUNTER, D("123.00"), "ask_for_target")
    again = await gw.evaluate_counter(deal_id, None, None, "telegram")
    assert (again.offer_unit_price, again.traded_for, again.concessions_left) == (D("123.00"), None, 5)


async def test_a_larger_quantity_with_a_price_is_judged_by_its_own_tier(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: 40 units at AED 140.00, the buyer offers 120.00 for 100 units: the 100-unit tier (125.00 down
    to 115.00) answers at once; the final quotation is made with that quantity and its tier."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=20_000)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    v = await gw.evaluate_counter(deal_id, D("120.00"), D(100), "whatsapp")
    assert (v.kind, v.offer_unit_price, v.quantity) == (K.COUNTER, D("122.50"), D(100))
    yes = await gw.evaluate_counter(deal_id, D("120.00"), D(100), "whatsapp")
    assert (yes.kind, yes.offer_unit_price, yes.quantity) == (K.ACCEPT, D("120.00"), D(100))
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    async with databases.transaction(CRM) as s:
        final = await quotes.latest_version(s, deal_id)
        assert final is not None and final.kind == "final"
        ((line, snap),) = await quotes.tiers_of(s, final.id)
        assert (line.quantity, line.unit_price) == (D(100), D("120.00"))
        assert snap is not None and (snap.list_price, snap.min_price) == (D("125.00"), D("115.00"))


async def test_a_quantity_alone_in_a_higher_tier_is_in_the_summary_and_the_final_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    """§12.2 rule 5 with fix.md 28 (28 Dec): the new tier's price is in the summary at once; the buyer's yes
    makes the final quotation with it. No revised quotation in between."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=20_000)  # 40 units: the 20-99 units tier, AED 140.00 a unit
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    asked = await gw.change_order(deal_id, OrderChange(quantity=D(100)), "100 units?", AiRole.DEAL_CLOSER)
    assert asked.kind == "summary" and asked.order is not None
    (line,) = asked.order.lines
    assert (line.unit_price, line.line_total) == (D("125.00"), D("12500.00"))
    assert (await _version(databases, deal_id)).version_no == 1
    ctx = await gw.deal_context(deal_id)  # they have the first quotation, and the new price is ours to say
    assert ctx.latest_quote is not None and D("125.00") in {p.amount for p in ctx.allowed_prices}
    assert ctx.stage == "QUOTATION"  # no price was discussed
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    async with databases.transaction(CRM) as s:
        final = await quotes.latest_version(s, deal_id)
        assert final is not None and (final.kind, final.status, final.version_no) == (
            "final",
            "pending_approval",
            2,
        )
        ((quoted, _),) = await quotes.tiers_of(s, final.id)
        assert (quoted.quantity, quoted.unit_price) == (D(100), D("125.00"))


async def test_open_quote_keeps_its_prices_when_the_price_list_changes(
    databases: Databases, deps: CrmDeps
) -> None:
    """§24: a new price-list version (newer valid_from) affects new quotes only."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    async with databases.transaction(CRM) as s:
        s.add(
            m.ProductPriceTier(
                product_id=LIST_PRODUCT_ID,
                min_qty=D(100),
                list_price=D("130.00"),
                min_price=D("100.00"),
                pieces_per_unit=500,
                valid_from=datetime.now(UTC),
                created_by=MGR_ID,
            )
        )
    try:
        v = await gw.evaluate_counter(deal_id, D("117.50"), None, "whatsapp")
        # still the 125.00 / 115.00 ladder of the open quote (a third of the way: 122.50); the
        # new 130.00 / 100.00 list would accept
        assert (v.kind, v.offer_unit_price) == (K.COUNTER, D("122.50"))
        new_deal = await list_deal(gw)
        await gw.request_quote(new_deal, AI)
        async with databases.transaction(CRM) as s:
            nv = await quotes.latest_version(s, new_deal)
            assert nv is not None
            ((line, _),) = await quotes.tiers_of(s, nv.id)
            assert line.unit_price == D("130.00")
    finally:  # quotes reference the tier now, so park that price-list version in the far future
        async with databases.transaction(CRM) as s:
            await s.execute(
                update(m.ProductPriceTier)
                .where(
                    m.ProductPriceTier.product_id == LIST_PRODUCT_ID,
                    m.ProductPriceTier.valid_from > PRICE_LIST_FROM,
                )
                .values(valid_from=datetime(2999, 1, 1, tzinfo=UTC))
            )


async def test_deal_context_never_carries_the_minimum(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    await gw.evaluate_counter(deal_id, D("120.00"), None, "whatsapp")
    dumped = (await gw.deal_context(deal_id)).model_dump_json().lower()
    for word in ("minimum", "min_price", "floor", "ladder", "tier", "cost", "markup"):
        assert word not in dumped, word
    for secret in ('"115"', '"115.00"', '"115.000000"', '"0.23"', '"0.230000"'):  # per unit, and per piece
        assert secret not in dumped, secret


# ---------------------------------------------------------------- WP9: v2 switched off (D14)
async def test_delivery_answer_is_the_product_default_without_calculation(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    view = await gw.delivery_estimate(deal_id)
    assert view is not None and view.lead_time_text == "10–14 working days after order confirmation"
    assert view.estimated_delivery is None  # no calculated date in v1
    async with databases.transaction(CRM) as s:
        assert await s.scalar(select(func.count()).where(m.DeliveryEstimateRow.deal_id == deal_id)) == 0


async def test_staleness_job_is_off_in_price_list_mode(databases: Databases, deps: CrmDeps) -> None:
    from kx.crm.jobs import CrmRuntime, run_price_staleness

    async def _noop(_: object) -> None:
        return None

    assert await run_price_staleness(CrmRuntime(databases, deps, publish=_noop)) == 0


async def test_current_tiers_many_matches_one_product_at_a_time(databases: Databases) -> None:
    """Review N1 (19 Nov): the batched lookup used by the workbook and the price-list export returns exactly
    what current_tiers returns per product (same tiers, same order; a product without tiers gets ())."""
    now = datetime.now(UTC)
    async with databases.transaction(CRM) as s:
        ids = list((await s.execute(select(m.Product.id))).scalars())
        many = await current_tiers_many(s, ids, now)
        assert set(many) == set(ids)
        for pid in ids:
            assert many[pid] == await current_tiers(s, pid, now)
        assert many[LIST_PRODUCT_ID]  # the seeded price list has tiers
        assert await current_tiers_many(s, [], now) == {}


# ---------------------------------------------------------------- §23 scenario 9: the buyer's own hours
async def test_the_buyers_country_gives_their_contact_hours(databases: Databases, deps: CrmDeps) -> None:
    """17 Dec live test: a Jeddah buyer who gave only an email kept the default Dubai zone, so the follow-ups
    were set for 09:00 Dubai, an hour before Riyadh's 09:00. A +966 phone, else the delivery country, now gives
    the zone; a UAE phone keeps Dubai (the person's own country first); a zone set on purpose stays."""
    gw = CrmGatewayImpl(databases, deps)

    async def zone(deal_id: uuid.UUID) -> str:
        async with databases.transaction(CRM) as s:
            return (await deals.contact_of(s, await deals.get_deal(s, deal_id))).timezone

    by_email = await gw.resolve_deal("email", f"buyer.{uuid.uuid4().hex[:10]}@example.com", None)
    assert await zone(by_email) == "Asia/Dubai"
    await gw.update_requirement(by_email, RequirementPatch(delivery_country="SA"), AI)
    assert await zone(by_email) == "Asia/Riyadh"

    # a Saudi mobile (+966 55 ...): "+966 52" is not a mobile range and was refused now and then
    saudi = await gw.resolve_deal("whatsapp", f"+96655{random.randrange(1_000_000, 9_999_999)}", None)
    assert await zone(saudi) == "Asia/Riyadh"  # a +966 number from the first message

    uae = await list_deal(gw, country="SA")  # a UAE number delivering to Saudi Arabia: the UAE number wins
    assert await zone(uae) == "Asia/Dubai"

    own = await gw.resolve_deal("email", f"buyer.{uuid.uuid4().hex[:10]}@example.com", None)
    await gw.set_contact(own, ContactPatch(timezone="Europe/London"), AiRole.CONTACT_CAPTURE)
    await gw.update_requirement(own, RequirementPatch(delivery_country="SA"), AI)
    assert await zone(own) == "Europe/London"
