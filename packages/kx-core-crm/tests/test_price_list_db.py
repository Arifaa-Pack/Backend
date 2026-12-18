"""WP2 on real Postgres: v1 price-list quotes and negotiation (the SRS §10-12, §23).

Done when (V1_CHANGE_PLAN WP2): quotes are built from tiers with FX and VAT, the staleness block is skipped,
and the negotiation state is no longer built from cost in price-list mode.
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
from test_flow_db import MGR, approve_and_send, open_approval, outbox

from kx.core import events as ev
from kx.core.contracts import AiRole, ContactPatch, CounterVerdictKind, DealStage, RequirementPatch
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


@pytest.fixture(autouse=True)
async def cartons_of_500(databases: Databases, price_list: str) -> AsyncIterator[None]:
    """#151 (17 Dec live test): the §23 product comes in cartons of 500 pcs, so its ladder is worked out per
    unit of 500 (the SRS's own steps). Set for each test here, and put back after: before, these tests saw
    whatever another file had left on the shared product (`test_e2e_fixes_3dec_db` sets 500)."""
    async with databases.transaction(CRM) as s:
        product = await s.get(m.Product, LIST_PRODUCT_ID)
        assert product is not None
        before = product.carton_qty
        product.carton_qty = 500
    yield
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Product).where(m.Product.id == LIST_PRODUCT_ID).values(carton_qty=before))


async def list_deal(
    gw: CrmGatewayImpl, *, country: str = "AE", qty: int = 50_000, spec: dict[str, object] | None = None
) -> uuid.UUID:
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(
            needed_by=date(2027, 1, 31),  # #319: the delivery date, for the automatic quotation
            product_sku=LIST_SKU,
            quantity=D(qty),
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
        assert (line.unit_price, line.line_total) == (D("0.25"), D("12500.0000"))
        assert (display(v.subtotal, "AED"), display(v.vat_amount, "AED"), display(v.total, "AED")) == (
            D("12500.00"),
            D("625.00"),
            D("13125.00"),
        )
        assert (v.incoterm, v.delivery_time_text, v.fx_rate, v.delivery_estimate_id) == (
            "EXW",
            "10–14 working days after order confirmation",
            None,
            None,
        )
        assert v.payment_terms_text is None  # #7: no payment terms on quotes in v1
        assert snap is not None and (snap.list_price, snap.min_price, snap.max_steps) == (
            D("0.25"),
            D("0.23"),
            3,
        )
        assert await quotes.costs_of(s, v.id) == []  # no cost snapshot in price-list mode
        assert v.approver_summary and "minimum AED 0.23" in v.approver_summary
    submitted = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert submitted["total_display"] == "AED 13,125.00"


async def test_riyadh_export_in_usd_at_the_printed_rate(databases: Databases, deps: CrmDeps) -> None:
    await set_setting(databases, "quote.currency_by_country", {"SA": "USD"})
    try:
        gw = CrmGatewayImpl(databases, deps)
        deal_id = await list_deal(gw, country="SA")
        await gw.request_quote(deal_id, AI)
        v = await _version(databases, deal_id)
        # #8: the line is the printed unit price x quantity (0.068074 x 50,000)
        assert (v.currency, v.vat_rate, display(v.total, "USD")) == ("USD", D(0), D("3403.70"))
        assert (v.fx_rate, v.fx_rate_to_aed, v.fx_rate_date) == (
            D("3.6725"),
            D("3.6725"),
            datetime(2026, 1, 1).date(),
        )
        async with databases.transaction(CRM) as s:
            ((line, snap),) = await quotes.tiers_of(s, v.id)
            assert line.unit_price == D("0.068074") and snap is not None and snap.min_price == D("0.062628")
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
        (3_000, None, QuantityOutsideTiers),  # below the MOQ / lowest tier (D12)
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
            assert (cr.type, cr.fields[0]["requested"]) == ("quantity", "3,000 pcs")


# ---------------------------------------------------------------- §12 negotiation on the ladder
async def test_scenario_2_negotiation_with_a_quantity_increase(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    ctx = await gw.deal_context(deal_id)
    # #151 (17 Dec live test): the steps in whole fils per unit of 500 pcs, AED 125.00 -> 121.67 -> 118.33 ->
    # 115.00 (0.25 -> 0.24334 -> 0.23666 -> 0.23 per piece): the SRS's own §23 scenario 2 ladder, 3 steps
    assert ctx.concessions_left == 3
    assert {p.amount for p in ctx.allowed_prices} >= {D("0.25"), D("12500.0000")}
    for secret in (D("0.23"), D("0.24334"), D("0.23666")):  # minimum and steps: not before they are offered
        assert secret not in {p.amount for p in ctx.allowed_prices}

    v1 = await gw.evaluate_counter(deal_id, D("0.21"), None, "whatsapp")  # below the minimum, 1st time
    assert (v1.kind, v1.offer_unit_price, v1.reason) == (K.COUNTER, D("0.24334"), "ask_for_quantity")
    assert (await gw.deal_context(deal_id)).stage is DealStage.NEGOTIATION
    v2 = await gw.evaluate_counter(deal_id, D("0.23"), D(70_000), "whatsapp")  # 70,000 at 0.23: step 2
    assert (v2.kind, v2.offer_unit_price) == (K.COUNTER, D("0.23666"))
    v3 = await gw.evaluate_counter(deal_id, D("0.23666"), D(70_000), "whatsapp")  # the buyer accepts it
    assert (v3.kind, v3.offer_unit_price) == (K.ACCEPT, D("0.23666"))
    ctx = await gw.deal_context(deal_id)
    assert ctx.ai_enabled and ctx.concessions_left == 1

    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    async with databases.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None and v.kind == "final"
        ((line, snap),) = await quotes.tiers_of(s, v.id)
        assert (line.quantity, line.unit_price, display(line.line_total, "AED")) == (
            D(70_000),
            D("0.23666"),
            D("16566.20"),  # 140 units x AED 118.33 (the SRS's 16,569.00 rounded the piece price to 0.2367)
        )
        assert snap is not None and snap.min_price == D("0.23")
        assert v.delivery_time_text == "10–14 working days after order confirmation"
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
    assert (await gw.evaluate_counter(deal_id, D("0.21"), None, "whatsapp")).kind is K.COUNTER
    v = await gw.evaluate_counter(deal_id, D("0.20"), None, "whatsapp")  # insists below the minimum
    assert (v.kind, v.offer_unit_price, v.reason) == (K.NEEDS_MANAGER, None, "below_range")
    paused = (await outbox(databases, ev.NEGOTIATION_PAUSED, deal_id))[-1]
    assert paused["reason"] == "below_range"
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        # #101 / #113: an open request; the AI keeps talking (holding line), the manager decides
        assert (deal.ai_enabled, deal.ai_paused_reason, deal.low_ask_count) == (True, None, 2)
        assert (await gw.deal_context(deal_id)).open_request == "special_price"


async def test_all_steps_used_then_lower_pauses_with_concessions_exhausted(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=50_000)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    for ask, qty, offer in (  # #151 (17 Dec): the three steps per unit of 500 pcs (§23 scenario 3: "all 3")
        (D("0.235"), 50_000, "0.24334"),
        (D("0.232"), 55_000, "0.23666"),
        (D("0.225"), 60_000, "0.23"),
    ):
        v = await gw.evaluate_counter(deal_id, ask, D(qty), "whatsapp")
        assert v.offer_unit_price == D(offer)
    v = await gw.evaluate_counter(deal_id, D("0.20"), D(70_000), "whatsapp")  # §23 scenario 3, step 1
    assert (v.kind, v.reason, v.concessions_left) == (K.NEEDS_MANAGER, "concessions_exhausted", 0)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id)
        assert (deal.ai_enabled, deal.concessions_used) == (True, 3)
        (task,) = (
            await s.execute(
                select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == "below_range_review")
            )
        ).scalars()
        assert task.payload["reason"] == "concessions_exhausted"


async def test_quantity_into_a_higher_tier_drafts_a_revised_quote_for_approval(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=20_000)  # 10,000-49,999 tier: AED 0.28
    await gw.request_quote(deal_id, AI)
    await approve_and_send(databases, deps, deal_id, MGR)
    v = await gw.evaluate_counter(deal_id, D("0.24"), D(50_000), "whatsapp")
    # the AI gets no price: the 0.25 revision waits for the salesperson (§12.2 rule 5)
    assert (v.kind, v.offer_unit_price, v.requires_approval) == (K.REQUOTE, None, True)
    async with databases.transaction(CRM) as s:
        rev = await quotes.latest_version(s, deal_id)
        assert rev is not None and (rev.kind, rev.status, rev.version_no) == (
            "revision",
            "pending_approval",
            2,
        )
        ((line, _),) = await quotes.tiers_of(s, rev.id)
        assert (line.quantity, line.unit_price) == (D(50_000), D("0.25"))
        assert (await deals.get_deal(s, deal_id)).stage == "NEGOTIATION"  # #327: a revised quote keeps it
    ctx = await gw.deal_context(deal_id)
    assert ctx.latest_quote is None and ctx.allowed_prices == ()  # nothing issued until approved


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
                min_qty=D(50_000),
                list_price=D("0.26"),
                min_price=D("0.20"),
                valid_from=datetime.now(UTC),
                created_by=MGR_ID,
            )
        )
    try:
        v = await gw.evaluate_counter(deal_id, D("0.235"), None, "whatsapp")
        # still the 0.25 / 0.23 ladder of the open quote (step 0.24334); the new 0.26 / 0.20 list would accept
        assert (v.kind, v.offer_unit_price) == (K.COUNTER, D("0.24334"))
        new_deal = await list_deal(gw)
        await gw.request_quote(new_deal, AI)
        async with databases.transaction(CRM) as s:
            nv = await quotes.latest_version(s, new_deal)
            assert nv is not None
            ((line, _),) = await quotes.tiers_of(s, nv.id)
            assert line.unit_price == D("0.26")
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
    await gw.evaluate_counter(deal_id, D("0.24"), None, "whatsapp")
    dumped = (await gw.deal_context(deal_id)).model_dump_json().lower()
    for word in ("minimum", "min_price", "floor", "ladder", "tier", "cost", "markup"):
        assert word not in dumped, word
    for secret in ('"0.23"', '"0.2300"', '"0.230000"'):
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
