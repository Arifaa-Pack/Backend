"""D64 (WP-D3; OPEN_QUESTIONS #100, 1-2 Dec) as decided again on 3 Dec (#129, #130, #131, "rule A", WP-E18):

* a quote at list prices has **no end date**; it expires only when a catalogue price of one of its products
  changes (a rise like a drop), then the re-quote at today's prices is drafted for approval and, once approved,
  goes to the buyer;
* a quote with a negotiated step or an approved special price lasts 7 days; at its end it expires (re-quoted
  when the price changed, otherwise the salesperson is told; never a silent extension);
* the manager's one click re-prices every outdated list-price quotation (rises too) and approves the re-quotes
  a price change drafted; never a negotiated one, never another brand.

Each test runs on its own future year so the new price-list versions it writes (`valid_from` in that year) are
never seen by tests running on today's clock or on another test's year.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from kx.core.db import Databases
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deal_svc
from kx.crm.quotes import expiry
from kx.crm.quotes import service as quotes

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


async def sent_deal(w: World, *, negotiated: bool = False) -> uuid.UUID:
    """A deal whose quotation went to the buyer. `negotiated`: the salesperson then revised it to a price
    between the tier minimum and the list price (a negotiated step, §11.3) and that version went out, so the
    buyer's quote has the 7-day validity (#130)."""
    deal = await w.new_lead(qty=50_000)
    await request_quote(w, deal)
    await decide(w, deal, SARA)
    if negotiated:
        async with w.dbs.transaction(CRM) as s:
            line, tier = (
                await s.execute(
                    select(m.QuoteLine, m.QuoteLineTier)
                    .join(m.QuoteLineTier, m.QuoteLineTier.quote_line_id == m.QuoteLine.id)
                    .join(m.QuoteVersion, m.QuoteVersion.id == m.QuoteLine.quote_version_id)
                    .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                    .where(m.Quote.deal_id == deal)
                )
            ).one()
            step = ((tier.list_price + tier.min_price) / 2).quantize(D("0.0001"))
            assert tier.min_price <= step < tier.list_price
            await quotes.revise_quote(
                s,
                w.deps,
                deal,
                quotes.QuoteEdits(lines=(quotes.LineEdit(1, unit_price=step, quantity=line.quantity),)),
                Actor.user(SARA),
            )
        await w.pump()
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


async def valid_until(w: World, deal: uuid.UUID) -> object:
    """The end date of the version the buyer has (the latest sent one)."""
    [(until,)] = await w.sql(
        "SELECT v.valid_until FROM crm.quote_versions v JOIN crm.quotes q ON q.id = v.quote_id "
        "WHERE q.deal_id = :d AND v.status = 'sent' ORDER BY v.version_no DESC LIMIT 1",
        d=deal,
    )
    return until


async def run_expiry(w: World) -> int:
    async with w.dbs.transaction(CRM) as s:
        n = await expiry.expire_quotes(s, w.deps)
    await w.pump()
    return n


def pending(w: World, deal: uuid.UUID) -> dict[str, tuple[datetime, str | None]]:
    return {a.reason: (at, a.theme) for a, at in w.scheduler.followups if a.deal_ref == deal}


async def test_a_list_price_quote_has_no_end_date_and_stays_while_prices_stay(world: World) -> None:
    """#129 (rule A): no end date, so no "expires in 2 days" reminder; months later, prices unchanged, the
    same quotation stands and its follow-ups go on."""
    w = world
    w.now = dubai(2031, 1, 6, 10, 0)  # a Monday
    deal = await sent_deal(w)
    assert await valid_until(w, deal) is None
    before = pending(w, deal)
    assert len(before) == 5 and not [r for r, (_, theme) in before.items() if theme == "quote_expiry"]
    w.now += timedelta(days=60)
    await run_expiry(w)  # the job is global: other tests' quotes may expire too
    assert await versions(w, deal) == [(1, "sent", None)]
    assert pending(w, deal) == before


async def test_a_price_rise_expires_the_quote_and_drafts_the_re_quote(world: World) -> None:
    """#131 (3 Dec): a catalogue price change expires the sent list-price quote (a rise like a drop), cancels
    its remaining follow-ups and drafts the re-quote for the salesperson; approved, it goes to the buyer.
    Every change re-quotes again (no once-per-deal limit for a price change)."""
    w = world
    w.now = dubai(2033, 1, 3, 10, 0)
    deal = await sent_deal(w)
    await new_prices(w, dubai(2033, 1, 8, 0, 0), D("1.10"))  # +10 % from day 5 (scheduled ahead)
    w.now += timedelta(days=6)
    await run_expiry(w)  # the daily backstop catches a price that started on its own
    vs = await versions(w, deal)
    assert [st for _, st, _ in vs] == ["expired", "pending_approval"] and vs[1][2] == expiry.PRICE_CHANGED
    assert pending(w, deal) == {}  # the expired quote's remaining follow-ups are cancelled
    assert any(t.deal_ref == deal for _, t, _ in w.scheduler.ladder)  # approval reminders 30/60/120 run
    await decide(w, deal, SARA)  # approved -> the buyer gets the updated quotation with its own follow-ups
    assert (await versions(w, deal))[1][1] == "sent" and len(pending(w, deal)) == 5
    await new_prices(w, w.now + timedelta(days=1), D("1.21"))
    w.now += timedelta(days=2)
    await run_expiry(w)
    assert [st for _, st, _ in await versions(w, deal)] == ["expired", "expired", "pending_approval"]


async def test_the_price_change_event_expires_the_quote_at_once(world: World) -> None:
    """#131: the manager's price change (event `price_list.changed`) expires the outdated quote at once,
    without waiting for the daily check; a quote of another product is not touched."""
    w = world
    w.now = dubai(2038, 1, 4, 10, 0)
    deal = await sent_deal(w)
    await new_prices(w, w.now - timedelta(minutes=1), D("0.90"))  # in force now
    async with w.dbs.transaction(CRM) as s:
        assert await expiry.expire_outdated(s, w.deps, frozenset({uuid.uuid4()})) == 0  # another product
        assert await expiry.expire_outdated(s, w.deps, frozenset({C.LIST_PRODUCT_ID})) >= 1
    await w.pump()
    assert [st for _, st, _ in await versions(w, deal)] == ["expired", "pending_approval"]


async def test_a_negotiated_quote_lasts_seven_days_then_expires_and_the_salesperson_is_told(
    world: World,
) -> None:
    """#130 / #129: a negotiated quote keeps its 7 days; at the end, prices unchanged, it simply expires
    (no silent extension) and the salesperson decides; its follow-ups go on."""
    w = world
    w.now = dubai(2032, 1, 5, 10, 0)
    deal = await sent_deal(w, negotiated=True)
    assert await valid_until(w, deal) is not None
    before = pending(w, deal)
    w.now += timedelta(days=9)
    await run_expiry(w)
    assert [st for _, st, _ in await versions(w, deal)] == ["superseded", "expired"]  # no re-quote
    assert pending(w, deal) == before
    [(kind,)] = await w.sql(
        "SELECT kind FROM crm.timeline_events WHERE deal_id = :d AND kind = 'quote_expired'", d=deal
    )
    assert kind == "quote_expired"


async def test_a_negotiated_quote_with_changed_prices_is_re_quoted_once_unless_kept_refreshing(
    world: World,
) -> None:
    w = world
    w.now = dubai(2034, 1, 2, 10, 0)
    deal = await sent_deal(w, negotiated=True)
    await new_prices(w, w.now + timedelta(days=3), D("1.05"))
    w.now += timedelta(days=4)
    await run_expiry(w)  # the price changed, but a negotiated quote keeps its own 7 days (#130)
    assert [st for _, st, _ in await versions(w, deal)] == ["superseded", "sent"]
    w.now += timedelta(days=5)
    await run_expiry(w)
    vs = await versions(w, deal)
    assert [st for _, st, _ in vs] == ["superseded", "expired", "pending_approval"]
    assert vs[-1][2] == expiry.PRICES_UPDATED
    async with w.dbs.transaction(CRM) as s:
        d = await deal_svc.get_deal(s, deal, lock=True)
        assert d.expiry_requoted_at is not None  # the one re-quote on expiry was used
        await expiry.set_auto_refresh(s, d, True, Actor.user(MGR))  # "keep refreshing" lifts the limit


async def test_one_click_re_prices_a_rise_and_leaves_negotiated_quotes_alone(world: World) -> None:
    """#131 (3 Dec): a rise is re-priced like a drop; #130: a negotiated quote keeps its own 7 days."""
    w = world
    w.now = dubai(2036, 1, 1, 10, 0)
    rise = await sent_deal(w)
    kept = await sent_deal(w, negotiated=True)
    await new_prices(w, w.now + timedelta(days=2), D("1.30"))
    w.now += timedelta(days=3)  # no daily check yet: both are still sent, at outdated prices
    async with w.dbs.transaction(CRM) as s:
        items = {o.deal_id: o for o in await expiry.outdated_quotes(s, w.now) if o.deal_id in {rise, kept}}
        assert (items[rise].direction, items[rise].negotiated) == ("up", False)
        assert items[kept].negotiated
        result = await expiry.reprice_outdated(s, w.deps, MGR, frozenset({rise, kept}))
    await w.pump()
    assert result.repriced == (rise,) and "#130" in result.skipped[kept]
    vs = await versions(w, rise)
    assert [st for _, st, _ in vs][-1] == "sent" and vs[-1][2] == expiry.REPRICED
    assert [st for _, st, _ in await versions(w, kept)] == ["superseded", "sent"]  # untouched


async def test_one_click_approves_the_re_quotes_a_price_change_drafted(world: World) -> None:
    w = world
    w.now = dubai(2035, 1, 1, 10, 0)
    deal = await sent_deal(w)
    await new_prices(w, w.now + timedelta(days=4), D("0.95"))  # the manager lowers prices on day 4
    w.now += timedelta(days=5)
    await run_expiry(w)  # expired, re-quote drafted for Sara
    assert [st for _, st, _ in await versions(w, deal)] == ["expired", "pending_approval"]
    async with w.dbs.transaction(CRM) as s:
        result = await expiry.reprice_outdated(s, w.deps, MGR, frozenset({deal}))
    await w.pump()
    assert result.repriced == (deal,) and not result.skipped
    assert [st for _, st, _ in await versions(w, deal)] == ["expired", "sent"]


async def test_one_click_never_switches_the_brand(world: World) -> None:
    """#109 (review 2 Dec): NJM's roll was quoted because Arifa's own had too little stock; the manager then
    lowers NJM's price, and Arifa's own comes back in stock. Re-quoting would now take Arifa's own roll: the one
    click skips the deal for a person instead of sending another brand."""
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
            needed_by=date(2027, 1, 31),  # #319: the delivery date, for the automatic quotation
            product_sku=f"T{tag}-ARF",
            quantity=D(100),
            delivery_country="AE",
            delivery_city="Dubai",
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
