"""#362 / #368 (27 Dec) on real Postgres: the figures on a changed quotation, from the review of 27 Dec.

The quotation can say another quantity than the enquiry (the salesperson edits it, the buyer trades a larger
one for a price), so the changed order is worked out from the quotation itself: its quantity, its price, its
currency and its terms, and our newest offer only with the quantity it was made for. 28 Dec (fix.md 28): the
order is in the summary first, and the final quotation is made from exactly that. The §23 product of
`test_price_list_db` (units of 500 pcs; 10-19 units AED 160.00, 20-99 AED 140.00, 100 and more AED 125.00;
the range AED 125.00 to 115.00)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from conftest import LIST_PRODUCT_ID
from sqlalchemy import select, text, update
from test_buyer_changes_db import (
    CLOSER,
    _agree,
    _cards,
    _latest,
    _lines,
    _ordered,
    _quoted,
    _sent,
    _with_lid,
)
from test_flow_db import MGR, SARA, approve_and_send, open_approval
from test_hand_priced_db import _hand_priced
from test_price_list_db import AI, CRM, K, list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core.contracts import OrderChange
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.negotiation import service as negotiation
from kx.crm.pricing import price_list_service as price_lists
from kx.crm.quotes import expiry
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
BY = date(2099, 2, 20)


async def _edit(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID, edits: QuoteEdits) -> None:
    async with dbs.transaction(CRM) as s:
        await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))


async def _on_deal(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> list[tuple[D | None, D | None]]:
    """The enquiry's lines: (units, pieces)."""
    return [(r.units, r.quantity) for r in (await gw.deal_context(deal_id)).requirements]


# ---------------------------------------------------------------- the quotation's quantity, not the enquiry's
async def test_the_buyers_first_quantity_after_our_salesperson_changed_it(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)  # 100 units
    await _edit(databases, deps, deal_id, QuoteEdits(lines=(LineEdit(1, quantity=D(120)),)))
    assert await _on_deal(gw, deal_id) == [(D(120), D(60_000))]  # the enquiry says what the quotation says
    await approve_and_send(databases, deps, deal_id, MGR)
    back = OrderChange(quantity=D(100), confirmed=True)
    asked = await gw.change_order(deal_id, back, "make it 100 units", CLOSER)
    assert asked.kind == "summary" and _ordered(asked) == [(D(100), D("125.00"))]
    assert await _on_deal(gw, deal_id) == [(D(100), D(50_000))]
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (3, [(D(100), D("125.00"))])


async def test_the_same_while_the_salespersons_revision_still_waits(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await _edit(databases, deps, deal_id, QuoteEdits(lines=(LineEdit(1, quantity=D(120)),)))
    old = await open_approval(databases, deal_id)
    back = OrderChange(quantity=D(100), confirmed=True)
    assert (await gw.change_order(deal_id, back, "make it 100 units", CLOSER)).kind == "revision"
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("125.00"))])  # in the waiting revision
    assert (await open_approval(databases, deal_id)).id != old.id
    assert await _cards(databases, deal_id) == []


async def test_a_change_of_one_line_leaves_the_other_as_our_salesperson_set_it(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    await _edit(databases, deps, deal_id, QuoteEdits(lines=(LineEdit(1, quantity=D(120)),)))
    await approve_and_send(databases, deps, deal_id, MGR)
    lids = OrderChange(lines=_lines(lid=15), confirmed=True)
    asked = await gw.change_order(deal_id, lids, "15 lids", CLOSER)
    assert _ordered(asked) == [(D(120), D("125.00")), (D(15), D("40.00"))]
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (3, [(D(120), D("125.00")), (D(15), D("40.00"))])


# ---------------------------------------------------------------- our offer and the quantity it was made for
async def _accepted_140(gw: CrmGatewayImpl, dbs: Databases, deps: CrmDeps) -> uuid.UUID:
    """The buyer has 100 units at AED 125.00 and got 140 at AED 121.67 in the chat: we countered once and
    they held firm (27 Dec: a price inside the range is the AI's to agree)."""
    deal_id = await _sent(gw, dbs, deps)
    met = await gw.evaluate_counter(deal_id, D("121.67"), D(140), "whatsapp")
    assert (met.kind, met.offer_unit_price) == (K.COUNTER, D("123.34"))
    took = await gw.evaluate_counter(deal_id, D("121.67"), D(140), "whatsapp")
    assert (took.kind, took.offer_unit_price) == (K.ACCEPT, D("121.67"))
    return deal_id


async def test_a_yes_with_a_date_keeps_the_quantity_the_price_was_for(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _accepted_140(gw, databases, deps)
    assert await _on_deal(gw, deal_id) == [(D(140), D(70_000))]  # named with the price: on the enquiry
    await gw.read_back_terms(deal_id, CLOSER)  # "140 units at AED 121.67: shall we go ahead?"
    dated = OrderChange(needed_by=BY, confirmed=True)
    asked = await gw.change_order(deal_id, dated, "yes, but by 20 February", CLOSER)
    assert asked.kind == "summary" and _ordered(asked) == [(D(140), D("121.67"))]
    with pytest.raises(RuleViolation) as refused:  # that yes was to another date
        await gw.mark_agreed(deal_id, CLOSER)
    assert refused.value.extra["reason"] == "terms_not_read_back"
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (2, [(D(140), D("121.67"))])
    v, _ = await _latest(databases, deal_id)
    assert v.delivery_time_text == "By 20 February 2099"


async def test_a_yes_with_the_first_quantity_has_the_price_of_that_quantity(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec: "yes, but only 100 units" to 140 units at AED 121.67: a later "yes" must not lock the 140. 28
    Dec: our price for 100 units is on the quotation they have, so the summary says it at once."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _accepted_140(gw, databases, deps)
    ctx = await gw.deal_context(deal_id)
    assert (ctx.latest_offer, ctx.latest_offer_quantity) == (D("121.67"), D(140))
    await gw.read_back_terms(deal_id, CLOSER)
    first = OrderChange(quantity=D(100), confirmed=True)
    told = await gw.change_order(deal_id, first, "yes, but only 100 units", CLOSER)
    assert told.kind == "summary" and _ordered(told) == [(D(100), D("125.00"))]
    # what changed says the price too: nobody should find out on the quotation
    assert [(c.field, c.now, c.was) for c in told.changed] == [
        ("quantity", "100 units (50,000 pcs)", "140 units (70,000 pcs)"),
        ("unit_price", "AED 125.00 per unit", "AED 121.67 per unit"),
    ]
    assert (await gw.deal_context(deal_id)).agreement is None
    with pytest.raises(RuleViolation) as refused:
        await gw.mark_agreed(deal_id, CLOSER)
    assert refused.value.extra["reason"] == "terms_not_read_back"
    (card,) = await _cards(databases, deal_id)
    assert card.status == "withdrawn"  # back to the quantity on the quotation: nothing is left to change
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("125.00"))])


# ---------------------------------------------------------------- the quotation's currency, terms and price
async def test_a_changed_order_keeps_the_currency_the_terms_and_the_price(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    edits = QuoteEdits(
        currency="USD", incoterm="CFR", freight=D(150), lines=(LineEdit(1, unit_price=D("33.50")),)
    )
    await _edit(databases, deps, deal_id, edits)
    await approve_and_send(databases, deps, deal_id, MGR)
    asked = await gw.change_order(deal_id, OrderChange(needed_by=BY), "by 20 February", CLOSER)
    assert asked.kind == "summary" and asked.order is not None
    assert (asked.order.currency, asked.order.incoterm, asked.order.freight) == ("USD", "CFR", D(150))
    assert (asked.order.subtotal, _ordered(asked)) == (D("3500.00"), [(D(100), D("33.50"))])
    await _agree(gw, deal_id)
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, v.currency, v.incoterm) == (3, "USD", "CFR")
    assert (line.quantity, line.unit_price) == (D(100), D("33.50"))
    async with databases.transaction(CRM) as s:
        freight = [ln.line_total for ln in await quotes.lines_of(s, v.id) if ln.line_type == "freight"]
    assert freight == [D(150)]


async def test_freight_for_another_quantity_or_place_is_our_salespersons(
    databases: Databases, deps: CrmDeps
) -> None:
    """The freight was priced for 100 units to one place: nobody but a person prices it again."""
    gw = CrmGatewayImpl(databases, deps)
    for change, why in (
        (OrderChange(quantity=D(120)), "the freight on the quotation has to be priced again"),
        (
            OrderChange(city="Sohar", country="OM"),
            "the delivery on the quotation is priced for another place",
        ),
    ):
        deal_id = await _sent(gw, databases, deps)
        await _edit(databases, deps, deal_id, QuoteEdits(incoterm="CFR", freight=D(500)))
        await approve_and_send(databases, deps, deal_id, MGR)
        told = await gw.change_order(deal_id, change, "please change it", CLOSER)
        assert (told.kind, told.reason) == ("person", why)
        (card,) = await _cards(databases, deal_id)
        assert (card.waits_for, card.fields[0]["why"]) == ("team", why)


async def test_a_quantity_that_goes_back_has_the_price_on_the_buyers_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    await _edit(databases, deps, deal_id, QuoteEdits(lines=(LineEdit(1, unit_price=D("120.00")),)))
    await approve_and_send(databases, deps, deal_id, MGR)  # the buyer has 100 units at AED 120.00
    for quantity, price in ((D(50), D("140.00")), (D(100), D("120.00"))):  # another tier, and back
        change = OrderChange(quantity=quantity, needed_by=BY, confirmed=True)
        asked = await gw.change_order(deal_id, change, f"{quantity} units", CLOSER)
        assert asked.kind == "summary" and _ordered(asked) == [(quantity, price)]
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(100), D("120.00"))]


async def test_two_changes_give_the_price_one_change_gives(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _accepted_140(gw, databases, deps)
    for quantity, price in ((D(110), D("125.00")), (D(140), D("121.67"))):  # our offer was for 140
        change = OrderChange(quantity=quantity, needed_by=BY, confirmed=True)
        asked = await gw.change_order(deal_id, change, f"{quantity} units", CLOSER)
        assert asked.kind == "summary" and _ordered(asked) == [(quantity, price)]


# ---------------------------------------------------------------- the item's pack was corrected (#362)
async def _pack(dbs: Databases, pieces: int) -> None:
    async with dbs.transaction(CRM) as s:
        await s.execute(update(m.Product).where(m.Product.id == LIST_PRODUCT_ID).values(carton_qty=pieces))


async def _new_tier(dbs: Databases, at: datetime | None) -> None:
    async with dbs.transaction(CRM) as s:
        await price_lists.add_tier(
            s,
            LIST_PRODUCT_ID,
            min_qty=D(200),
            max_qty=None,
            list_price=D("240.00"),
            min_price=D("220.00"),
            valid_from=at,
            now=datetime.now(UTC),
            actor=Actor.user(MGR),
        )


async def _list_of(dbs: Databases, at: datetime) -> dict[D, tuple[D | None, D, D | None, int]]:
    async with dbs.transaction(CRM) as s:
        rows = await s.execute(
            select(m.ProductPriceTier).where(
                m.ProductPriceTier.product_id == LIST_PRODUCT_ID, m.ProductPriceTier.valid_from == at
            )
        )
        return {t.min_qty: (t.max_qty, t.list_price, t.min_price, t.pieces_per_unit) for t in rows.scalars()}


async def test_one_price_list_counts_one_unit(databases: Databases, deps: CrmDeps) -> None:
    await _pack(databases, 1000)
    with pytest.raises(RuleViolation, match="per unit of 500 pcs") as refused:
        await _new_tier(databases, None)
    assert refused.value.extra["reason"] == "price_list_units"
    at = datetime.now(UTC) + timedelta(days=30)
    try:
        await _new_tier(databases, at)  # its own date: the other tiers are copied in the new unit
        assert await _list_of(databases, at) == {
            D(5): (D(9), D("320.00"), D("290.00"), 1000),
            D(10): (D(49), D("280.00"), D("255.00"), 1000),
            D(200): (None, D("240.00"), D("220.00"), 1000),
        }
    finally:
        async with databases.transaction(CRM) as s:
            for tier in (
                await s.execute(select(m.ProductPriceTier).where(m.ProductPriceTier.valid_from == at))
            ).scalars():
                await s.delete(tier)


async def test_a_list_in_two_units_is_read_in_one(databases: Databases, deps: CrmDeps) -> None:
    """25 units of 1,000 were counted as 50 units of 500 and priced with the tier per 1,000: AED 14,000
    instead of AED 7,000."""
    await _pack(databases, 1000)
    async with databases.transaction(CRM) as s:
        last = (
            await s.execute(
                select(m.ProductPriceTier).where(
                    m.ProductPriceTier.product_id == LIST_PRODUCT_ID, m.ProductPriceTier.min_qty == D(20)
                )
            )
        ).scalar_one()
        tier_id = last.id
        last.min_qty, last.list_price, last.min_price = D(20), D("280.00"), D("255.00")
        last.max_qty, last.pieces_per_unit = D(49), 1000  # 20-49 units of 1,000 = 40-98 units of 500
    try:
        gw = CrmGatewayImpl(databases, deps)
        deal_id = await list_deal(gw, qty=25_000)
        assert await _on_deal(gw, deal_id) == [(D(25), D(25_000))]
        await gw.request_quote(deal_id, AI)
        v, line = await _latest(databases, deal_id)
        assert line.quantity * line.pieces_per_unit == D(25_000)
        assert line.line_total == D("7000.00") and v.subtotal == D("7000.00")
    finally:
        async with databases.transaction(CRM) as s:
            tier = await s.get(m.ProductPriceTier, tier_id)
            assert tier is not None
            tier.min_qty, tier.list_price, tier.min_price = D(20), D("140.00"), D("127.50")
            tier.max_qty, tier.pieces_per_unit = D(99), 500


async def test_the_units_on_the_quotation_keep_their_pieces_after_the_pack_changed(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)  # 100 units of 500 pcs
    await _pack(databases, 1000)
    more = OrderChange(quantity=D(120), confirmed=True)
    done = await gw.change_order(deal_id, more, "make it 120 units", CLOSER)
    assert (done.kind, done.text) == (
        "summary",
        "quantity 120 units (60,000 pcs) instead of 100 units (50,000 pcs)",
    )
    await _agree(gw, deal_id)
    _, line = await _latest(databases, deal_id)
    assert line.quantity * line.pieces_per_unit == D(60_000)
    assert line.line_total == D("15000.00")  # 120 x AED 125.00
    ((_, pieces),) = await _on_deal(gw, deal_id)
    assert pieces == D(60_000)


# ---------------------------------------------------------------- a price that did not change
async def test_a_rounded_price_is_no_price_change(databases: Databases, deps: CrmDeps) -> None:
    """AED 0.056350 a piece became AED 28.18 per unit of 500 (28.175 rounded) on 26 Dec: an open quotation in
    pieces must not expire for it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    v, line = await _latest(databases, deal_id)

    async def listed(price: str) -> None:
        async with databases.transaction(CRM) as s:
            await s.execute(
                update(m.ProductPriceTier)
                .where(m.ProductPriceTier.product_id == LIST_PRODUCT_ID, m.ProductPriceTier.min_qty == D(100))
                .values(list_price=D(price), min_price=D("25.00"))
            )

    async def changed() -> bool:
        async with databases.transaction(CRM) as s:
            version = await s.get(m.QuoteVersion, v.id)
            assert version is not None
            return bool(await expiry.line_changes(s, version, datetime.now(UTC)))

    async with databases.transaction(CRM) as s:  # the line as it was issued before 26 Dec: per piece
        await s.execute(text("SET LOCAL session_replication_role = replica"))  # a sent line is frozen
        await s.execute(
            update(m.QuoteLine)
            .where(m.QuoteLine.id == line.id)
            .values(quantity=D(50_000), pieces_per_unit=1, unit_price=D("0.056350"))
        )
        await s.execute(
            update(m.QuoteLineTier)
            .where(m.QuoteLineTier.quote_line_id == line.id)
            .values(list_price=D("0.056350"), min_price=D("0.050000"))
        )
    try:
        await listed("28.18")
        assert not await changed()
        await listed("28.20")
        assert await changed()  # two fils more is a real change
    finally:
        async with databases.transaction(CRM) as s:
            await s.execute(
                update(m.ProductPriceTier)
                .where(m.ProductPriceTier.product_id == LIST_PRODUCT_ID, m.ProductPriceTier.min_qty == D(100))
                .values(list_price=D("125.00"), min_price=D("115.00"))
            )


# ---------------------------------------------------------------- the manager's price
async def test_the_managers_price_on_a_hand_priced_quotation_reaches_the_final_one(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _hand_priced(databases, deps, "150.00")
    await approve_and_send(databases, deps, deal_id, MGR)
    _, line = await _latest(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await negotiation.manager_offer(s, deps, deal_id, D("140.00"), actor=Actor.user(MGR), resume=False)
    await gw.read_back_terms(deal_id, CLOSER)
    await gw.mark_agreed(deal_id, CLOSER)
    v, final = await _latest(databases, deal_id)
    assert (v.kind, final.quantity, final.unit_price) == ("final", line.quantity, D("140.00"))


async def test_the_final_quote_writes_the_agreed_quantity_on_the_enquiry(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _accepted_140(gw, databases, deps)
    await gw.read_back_terms(deal_id, CLOSER)
    await gw.mark_agreed(deal_id, CLOSER)
    _, final = await _latest(databases, deal_id)
    assert (final.quantity, final.unit_price) == (D(140), D("121.67"))
    assert await _on_deal(gw, deal_id) == [(D(140), D(70_000))]


async def test_a_waiting_special_price_still_needs_the_manager_after_a_new_date(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await _edit(databases, deps, deal_id, QuoteEdits(lines=(LineEdit(1, unit_price=D("100.00")),)))
    assert (await open_approval(databases, deal_id)).kind == "special_price"  # below the minimum of 115.00
    await gw.change_order(deal_id, OrderChange(needed_by=BY, confirmed=True), "by 20 February", CLOSER)
    waiting = await open_approval(databases, deal_id)
    assert (waiting.kind, waiting.required_role) == ("special_price", "manager")
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("100.00"))])
