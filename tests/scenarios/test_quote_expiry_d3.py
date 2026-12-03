"""D64 (WP-D3; OPEN_QUESTIONS #100, 1-2 Dec): quote expiry with the catalogue price check, the expiry reminder,
the one re-quote per deal, "keep refreshing", and the manager's one-click re-price after a price change.

Each test runs on its own future year so the new price-list versions it writes (`valid_from` in that year) are
never seen by tests running on today's clock or on another test's year.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from kx.core.db import Databases
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.quotes import expiry

from .test_scenarios_v1 import MGR, SARA, decide, request_quote
from .world import CRM, World, crm_conftest, dubai

pytestmark = pytest.mark.db
C = crm_conftest()


@pytest.fixture
async def world(databases: Databases) -> AsyncIterator[World]:
    await C.ensure_price_list(databases)
    yield World(databases, dubai(2026, 11, 9, 10, 0))


async def new_prices(w: World, valid_from: datetime, factor: D) -> None:
    """A new version of the price list from `valid_from`: every tier's list price times `factor`."""
    async with w.dbs.transaction(CRM) as s:
        rows = list(
            (
                await s.execute(
                    select(m.ProductPriceTier).where(
                        m.ProductPriceTier.product_id == C.LIST_PRODUCT_ID,
                        m.ProductPriceTier.valid_from == C.PRICE_LIST_FROM,
                    )
                )
            ).scalars()
        )
        for t in rows:
            s.add(
                m.ProductPriceTier(
                    product_id=t.product_id,
                    min_qty=t.min_qty,
                    max_qty=t.max_qty,
                    list_price=(t.list_price * factor).quantize(D("0.000001")),
                    min_price=None if t.min_price is None else (t.min_price * factor).quantize(D("0.000001")),
                    valid_from=valid_from,
                    created_by=C.MGR_ID,
                )
            )


async def sent_deal(w: World) -> uuid.UUID:
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    return deal


async def versions(w: World, deal: uuid.UUID) -> list[tuple[int, str, str | None]]:
    return [
        (r[0], r[1], r[2])
        for r in await w.sql(
            "SELECT v.version_no, v.status, v.change_summary FROM crm.quote_versions v JOIN crm.quotes q ON "
            "q.id = v.quote_id WHERE q.deal_id = :d ORDER BY v.version_no",
            d=deal,
        )
    ]


async def run_expiry(w: World) -> int:
    async with w.dbs.transaction(CRM) as s:
        n = await expiry.expire_quotes(s, w.deps)
    await w.pump()
    return n


def pending(w: World, deal: uuid.UUID) -> dict[str, tuple[datetime, str | None]]:
    return {a.reason: (at, a.theme) for a, at in w.scheduler.followups if a.deal_ref == deal}


async def test_expiry_reminder_rides_on_the_follow_up_two_days_before(world: World) -> None:
    w = world
    w.now = dubai(2031, 1, 6, 10, 0)  # a Monday
    deal = await sent_deal(w)
    [(valid_until,)] = await w.sql(
        "SELECT max(v.valid_until) FROM crm.quote_versions v JOIN crm.quotes q ON q.id = v.quote_id "
        "WHERE q.deal_id = :d",
        d=deal,
    )
    themed = [r for r, (_, theme) in pending(w, deal).items() if theme == "quote_expiry"]
    assert len(themed) == 1  # exactly one follow-up carries the reminder text
    due, _ = pending(w, deal)[themed[0]]
    assert due.date() <= valid_until - timedelta(days=2)


async def test_unchanged_prices_keep_the_same_quote_and_its_follow_ups(world: World) -> None:
    w = world
    w.now = dubai(2032, 1, 5, 10, 0)
    deal = await sent_deal(w)
    before = pending(w, deal)
    w.now += timedelta(days=12)  # past valid_until, catalogue unchanged
    await run_expiry(w)  # the job is global: other tests' quotes may expire too
    assert await versions(w, deal) == [(1, "sent", None)]  # still in force, no new quotation
    assert pending(w, deal) == before  # its follow-ups go on
    [(kind,)] = await w.sql(
        "SELECT kind FROM crm.timeline_events WHERE deal_id = :d AND kind = 'quote_validity_extended'", d=deal
    )
    assert kind == "quote_validity_extended"


async def test_changed_prices_expire_cancel_follow_ups_and_draft_one_re_quote(world: World) -> None:
    w = world
    w.now = dubai(2033, 1, 3, 10, 0)
    deal = await sent_deal(w)
    await new_prices(w, dubai(2033, 1, 8, 0, 0), D("1.10"))  # +10 % from day 5
    w.now += timedelta(days=12)
    await run_expiry(w)
    vs = await versions(w, deal)
    assert vs[0][1] == "expired" and vs[1][1] == "pending_approval"  # re-quote waits for Sara
    assert vs[1][2] == expiry.PRICES_UPDATED
    assert pending(w, deal) == {}  # the expired quote's remaining follow-ups are cancelled
    assert any(t.deal_ref == deal for _, t, _ in w.scheduler.ladder)  # approval reminders 30/60/120 run
    await decide(w, deal, SARA)  # approved -> the buyer gets the updated quotation with its own follow-ups
    assert (await versions(w, deal))[1][1] == "sent" and len(pending(w, deal)) == 5
    # the second expiry with changed prices: one re-quote per deal, so it only expires
    await new_prices(w, w.now + timedelta(days=1), D("1.21"))
    w.now += timedelta(days=12)
    await run_expiry(w)
    assert [s for _, s, _ in await versions(w, deal)] == ["expired", "expired"]


async def test_keep_refreshing_re_quotes_on_every_expiry(world: World) -> None:
    w = world
    w.now = dubai(2034, 1, 2, 10, 0)
    deal = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        await expiry.set_auto_refresh(s, d, True, Actor.user(MGR))
        d.expiry_requoted_at = w.now  # as if the one re-quote was already used
    await new_prices(w, w.now + timedelta(days=3), D("1.05"))
    w.now += timedelta(days=12)
    await run_expiry(w)
    assert [s for _, s, _ in await versions(w, deal)] == ["expired", "pending_approval"]


async def test_one_click_leaves_rises_and_negotiated_quotes_alone(world: World) -> None:
    """Interim #130 / #131: a rise waits for expiry; a negotiated quote is the manager's, one by one."""
    w = world
    w.now = dubai(2036, 1, 1, 10, 0)
    rise = await sent_deal(w)
    await new_prices(w, w.now + timedelta(days=2), D("1.30"))
    w.now += timedelta(days=3)
    async with w.dbs.transaction(CRM) as s:
        (item,) = [o for o in await expiry.outdated_quotes(s, w.now) if o.deal_id == rise]
        assert (item.direction, item.negotiated) == ("up", False)
        result = await expiry.reprice_outdated(s, w.deps, MGR, frozenset({rise}))
    assert result.repriced == () and "#131" in result.skipped[rise]
    assert [st for _, st, _ in await versions(w, rise)] == ["sent"]  # nothing sent to the buyer


async def test_price_change_mid_validity_one_click_re_prices_open_quotes(world: World) -> None:
    w = world
    w.now = dubai(2035, 1, 1, 10, 0)
    deal = await sent_deal(w)
    async with w.dbs.transaction(CRM) as s:
        assert deal not in {o.deal_id for o in await expiry.outdated_quotes(s, w.now)}
    await new_prices(w, w.now + timedelta(days=4), D("0.95"))  # the manager lowers prices on day 4
    w.now += timedelta(days=5)
    async with w.dbs.transaction(CRM) as s:
        (item,) = [o for o in await expiry.outdated_quotes(s, w.now) if o.deal_id == deal]
        assert item.changed_lines and (item.direction, item.negotiated) == ("down", False)
        result = await expiry.reprice_outdated(s, w.deps, MGR, frozenset({deal}))
    await w.pump()
    assert result.repriced == (deal,) and not result.skipped
    vs = await versions(w, deal)
    assert [s for _, s, _ in vs][-1] == "sent" and vs[-1][2] == expiry.REPRICED
    async with w.dbs.transaction(CRM) as s:
        assert deal not in {o.deal_id for o in await expiry.outdated_quotes(s, w.now)}


async def test_one_click_never_switches_the_brand_or_raises_a_price(world: World) -> None:
    """#131 / #109 (review 2 Dec): NJM's roll was quoted because Arifa's own had too little stock; the manager
    then lowers NJM's price, and Arifa's own comes back in stock. Re-quoting would now take Arifa's own roll at
    its (higher) price: the one click skips the deal for a person instead of sending another brand at more."""
    from kx.core.contracts import AiRole, ContactPatch, RequirementPatch

    w = world
    w.now = dubai(2037, 1, 1, 10, 0)
    tag = uuid.uuid4().hex[:6].upper()
    items: dict[str, uuid.UUID] = {}
    async with w.dbs.transaction(CRM) as s:
        for brand, packs, price in (("ARF", "10", "14.00"), ("NJM", "100", "12.50")):
            p = m.Product(
                sku=f"T{tag}-{brand}",
                name="45 CM ALUMINIUM FOIL",
                category_code="ALU_CONTAINER",
                unit="kg",
                erp_part_no=f"T{tag}",
                brand=brand,
                erp_packing="1*1.500 KG",
                erp_description="45 CM ALUMINIUM FOIL",
                sellable=True,
                is_quotable=True,
                spec={},
            )
            s.add(p)
            await s.flush()
            items[brand] = p.id
            s.add(m.StockItem(item_type="finished", product_id=p.id, quantity=D(packs), unit="1*1.500 KG"))
            s.add(
                m.ProductPriceTier(
                    product_id=p.id,
                    min_qty=D(1),
                    max_qty=None,
                    list_price=D(price),
                    min_price=D(price),
                    currency="AED",
                    valid_from=C.PRICE_LIST_FROM,
                    created_by=C.MGR_ID,
                )
            )
    await w.sara_next()
    deal = await w.gw.resolve_deal("whatsapp", C.new_phone(), None)
    await w.gw.update_requirement(
        deal,
        RequirementPatch(
            product_sku=f"T{tag}-ARF", quantity=D(100), delivery_country="AE", delivery_city="Dubai"
        ),
        AiRole.LEAD_QUALIFICATION,
    )
    await w.gw.set_contact(deal, ContactPatch(name="Omar"), AiRole.CONTACT_CAPTURE)
    assert (await w.gw.try_qualify(deal, AiRole.LEAD_QUALIFICATION)).qualified
    await w.pump()
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    sent = await w.sql(
        "SELECT l.product_id FROM crm.quote_lines l JOIN crm.quote_versions v ON v.id = l.quote_version_id "
        "JOIN crm.quotes q ON q.id = v.quote_id WHERE q.deal_id = :d",
        d=deal,
    )
    assert [r[0] for r in sent] == [items["NJM"]]  # Arifa's own was short: NJM's roll was quoted
    async with w.dbs.transaction(CRM) as s:  # NJM gets cheaper; Arifa's own roll is back in stock
        s.add(
            m.ProductPriceTier(
                product_id=items["NJM"],
                min_qty=D(1),
                max_qty=None,
                list_price=D("12.00"),
                min_price=D("12.00"),
                currency="AED",
                valid_from=w.now + timedelta(days=1),
                created_by=C.MGR_ID,
            )
        )
        stock = (
            await s.execute(select(m.StockItem).where(m.StockItem.product_id == items["ARF"]))
        ).scalar_one()
        stock.quantity = D(300)
    w.now += timedelta(days=2)
    async with w.dbs.transaction(CRM) as s:
        (item,) = [o for o in await expiry.outdated_quotes(s, w.now) if o.deal_id == deal]
        assert item.direction == "down"
        result = await expiry.reprice_outdated(s, w.deps, MGR, frozenset({deal}))
    assert result.repriced == () and "another brand" in result.skipped[deal]
    assert [st for _, st, _ in await versions(w, deal)] == ["sent"]  # nothing new reached the buyer
