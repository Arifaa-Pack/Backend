"""#368 (26 Dec, Hamthan) on real Postgres: the quotation follows what the buyer changes in the chat.

"The delivery date is filled in, with a warning that it is customer-requested timing; before the quotation is
sent the changes go into the waiting draft." 28 Dec (fix.md 28): after it is sent every change is saved at
once, the whole order is shown again, and one clear yes makes the final quotation, never a revision per
mention. The §23 product of `test_price_list_db` (units of 500 pcs; 10-19 units AED 160.00, 20-99 AED 140.00,
100 and more AED 125.00, minimum 115.00)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D

import httpx
import pytest
from conftest import LIST_CATEGORY, MGR_ID, PRICE_LIST_FROM
from sqlalchemy import func, select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_flow_db import MGR, SARA, approve_and_send, open_approval, outbox
from test_price_list_db import AI, CRM, K, list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import (
    AiRole,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    RequirementPatch,
)
from kx.core.db import Databases
from kx.core.errors import Conflict, RuleViolation
from kx.core.identity import new_id
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import CHECK_DATE, LineEdit, QuoteEdits
from kx.crm._shared.schemas import QuoteVersionOut
from kx.crm.approvals import service as approvals
from kx.crm.change_requests import service as change_requests
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CLOSER = AiRole.DEAL_CLOSER


async def _latest(dbs: Databases, deal_id: uuid.UUID) -> tuple[m.QuoteVersion, m.QuoteLine]:
    async with dbs.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None
        return v, (await quotes.lines_of(s, v.id))[0]


async def _cards(dbs: Databases, deal_id: uuid.UUID) -> list[m.ChangeRequest]:
    async with dbs.transaction(CRM) as s:
        rows = await s.execute(select(m.ChangeRequest).where(m.ChangeRequest.deal_id == deal_id))
        return list(rows.scalars())


async def _owner(dbs: Databases, deal_id: uuid.UUID) -> m.User:
    """The salesperson the round robin gave the deal to: another one for each test."""
    async with dbs.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        owner = await s.get(m.User, deal.owner_user_id)
        assert owner is not None
        return owner


async def _line_id(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> uuid.UUID:
    return (await gw.deal_context(deal_id)).requirements[0].requirement_id


async def _sent(gw: CrmGatewayImpl, dbs: Databases, deps: CrmDeps, qty: int = 50_000) -> uuid.UUID:
    deal_id = await list_deal(gw, qty=qty)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(dbs, deps, deal_id, MGR)
    return deal_id


# ---------------------------------------------------------------- the buyer's date on the quotation
async def test_the_buyers_date_fills_the_quotation_with_a_warning(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)  # the buyer needs it by 31 January 2099
    await gw.request_quote(deal_id, AI)
    v, _ = await _latest(databases, deal_id)
    assert (v.delivery_time_text, v.delivery_from_buyer) == ("By 31 January 2099", True)
    assert v.approver_summary is not None and CHECK_DATE in v.approver_summary
    assert QuoteVersionOut.model_validate(v).delivery_warning == CHECK_DATE
    # live check, 27 Dec: their own date came back to them as "our usual delivery time"
    told = await gw.delivery_estimate(deal_id)
    assert told is None or "2099" not in (told.lead_time_text or "")
    await approve_and_send(databases, deps, deal_id, MGR)
    v, _ = await _latest(databases, deal_id)
    told = await gw.delivery_estimate(deal_id)
    assert told is not None and told.lead_time_text == "By 31 January 2099"  # now it is our word
    assert QuoteVersionOut.model_validate(v).delivery_warning is None  # the salesperson stood by the date
    async with databases.transaction(CRM) as s:
        again = await quotes.revise_quote(
            s, deps, deal_id, QuoteEdits(lines=(LineEdit(1, unit_price=D("120.00")),)), Actor.user(SARA)
        )
        # approved once: not asked again and no second warning
        assert (again.delivery_time_text, again.delivery_from_buyer) == ("By 31 January 2099", False)


async def test_the_salespersons_date_stays_until_the_buyer_names_another(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    async with databases.transaction(CRM) as s:
        v2 = await quotes.revise_quote(
            s, deps, deal_id, QuoteEdits(delivery_time_text="By 10 February 2099"), Actor.user(SARA)
        )
        assert (v2.delivery_time_text, v2.delivery_from_buyer) == ("By 10 February 2099", False)
    # a change of the quantity does not bring the old date back
    await gw.update_requirement(deal_id, RequirementPatch(units=D(120)), AI)
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, line.quantity, v.delivery_time_text) == (2, D(120), "By 10 February 2099")
    # another date from the buyer does, with the warning
    await gw.update_requirement(deal_id, RequirementPatch(needed_by=date(2099, 2, 20)), AI)
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.delivery_time_text, v.delivery_from_buyer) == (2, "By 20 February 2099", True)


# ---------------------------------------------------------------- before it is sent: in the waiting draft
async def test_a_change_before_sending_goes_into_the_waiting_draft(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    first, _ = await _latest(databases, deal_id)
    old = await open_approval(databases, deal_id)
    await gw.update_requirement(
        deal_id, RequirementPatch(requirement_id=await _line_id(gw, deal_id), units=D(40)), AI
    )
    v, line = await _latest(databases, deal_id)
    assert (v.id, v.version_no, v.kind, v.status) == (first.id, 1, "initial", "pending_approval")
    assert (line.quantity, line.unit_price, line.line_total) == (D(40), D("140.00"), D("5600.00"))
    assert (v.subtotal, v.total) == (D("5600.00"), D("5880.00"))
    assert v.approver_summary is not None
    assert "quantity 40 units (20,000 pcs) instead of 100 units (50,000 pcs)" in v.approver_summary
    assert v.change_summary is None  # the buyer has no earlier quotation to compare with
    # the approval of the old figures is gone, whoever still has it on the screen; a fresh one is open
    fresh = await open_approval(databases, deal_id)
    assert fresh.id != old.id and fresh.kind == "initial"
    with pytest.raises(Conflict, match="cancelled"):
        async with databases.transaction(CRM) as s:
            await approvals.decide(s, deps, old.id, MGR, decision="approve")
    async with databases.transaction(CRM) as s:
        count = select(func.count()).where(m.QuoteVersion.quote_id == v.quote_id)
        assert await s.scalar(count) == 1
        ((_, snap),) = await quotes.tiers_of(s, v.id)
        assert snap is not None and snap.min_price == D("127.50")
    await approve_and_send(databases, deps, deal_id, MGR)


async def test_the_salespersons_price_stays_in_the_same_tier(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    async with databases.transaction(CRM) as s:
        await quotes.revise_quote(
            s, deps, deal_id, QuoteEdits(lines=(LineEdit(1, unit_price=D("120.00")),)), Actor.user(SARA)
        )
    await gw.update_requirement(deal_id, RequirementPatch(units=D(150)), AI)
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, line.quantity, line.unit_price) == (2, D(150), D("120.00"))
    assert (await open_approval(databases, deal_id)).kind == "revision"
    await gw.update_requirement(deal_id, RequirementPatch(units=D(50)), AI)  # another tier: its list price
    _, line = await _latest(databases, deal_id)
    assert (line.quantity, line.unit_price) == (D(50), D("140.00"))


async def test_a_draft_that_can_no_longer_be_priced_goes_to_the_salesperson(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    old = await open_approval(databases, deal_id)
    await gw.update_requirement(deal_id, RequirementPatch(units=D(5)), AI)  # below the minimum order of 10
    v, _ = await _latest(databases, deal_id)
    assert v.status == "superseded"  # nobody can approve the 100 units any more
    async with databases.transaction(CRM) as s:
        approval = await s.get(m.Approval, old.id)
        assert approval is not None and approval.status == "cancelled"
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.fields[0]["requested"]) == ("quantity", "5 units (2,500 pcs)")


# ---------------------------------------------------------------- after it is sent: the summary, then one yes
async def _agree(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> None:
    """The AI shows the whole order and the buyer says a clear yes to it."""
    await gw.read_back_terms(deal_id, CLOSER)
    await gw.mark_agreed(deal_id, CLOSER)


def _ordered(result: OrderChangeResult) -> list[tuple[D | None, D | None]]:
    """The summary's lines: (quantity, our price)."""
    assert result.order is not None
    return [(ln.quantity, ln.unit_price) for ln in result.order.lines]


async def test_a_change_is_saved_at_once_and_the_buyers_yes_makes_the_final_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    """28 Dec (fix.md 13, 28, 32): the AI said 60 kg and went back to 40 kg one message later, and nothing
    showed on the Requests page."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    asked = await gw.change_order(deal_id, OrderChange(quantity=D(120)), "what about 120 units?", CLOSER)
    now, was = "120 units (60,000 pcs)", "100 units (50,000 pcs)"
    assert (asked.kind, asked.text) == ("summary", f"quantity {now} instead of {was}")
    assert [(c.field, c.now, c.was) for c in asked.changed] == [("quantity", now, was)]
    assert (await gw.deal_context(deal_id)).requirements[0].units == D(120)  # the enquiry says it already
    more = await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 2, 20)), "and by 20 February?", CLOSER
    )
    assert more.kind == "summary" and more.order is not None
    assert (more.order.subtotal, more.order.needed_by) == (D("15000.00"), date(2099, 2, 20))
    assert [c.field for c in more.order.changes] == ["quantity", "delivery_date"]
    assert _ordered(more) == [(D(120), D("125.00"))]  # the same tier: the same price
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")  # no revised quotation for it

    # one card holds both; it waits for the buyer, so nobody is alerted
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.waits_for, card.status) == ("quantity", "buyer", "open")
    assert [(r["field"], r["current"], r["requested"]) for r in card.fields] == [
        ("quantity", was, now),
        ("delivery_date", "31 January 2099", "20 February 2099"),
    ]
    assert card.buyer_text == "what about 120 units?\nand by 20 February?"
    assert await outbox(databases, ev.CHANGE_REQUESTED, deal_id) == []

    await _agree(gw, deal_id)
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, v.kind, v.status) == (2, "final", "pending_approval")
    assert (line.quantity, line.unit_price) == (D(120), D("125.00"))
    assert (v.delivery_time_text, v.delivery_from_buyer) == ("By 20 February 2099", True)
    assert v.buyer_confirmed_at is not None and v.approver_summary is not None
    assert (
        QuoteVersionOut.model_validate(v).buyer_confirmed_at == v.buyer_confirmed_at
    )  # the deal page says so
    # 30 Dec: on the final one never "the buyer changed": a colleague may have
    assert f"Different from the last quotation: quantity {now} instead of {was}" in v.approver_summary
    (card,) = await _cards(databases, deal_id)
    assert (card.waits_for, card.resolved_version_id) == ("approval", v.id)
    await approve_and_send(databases, deps, deal_id, MGR)
    (card,) = await _cards(databases, deal_id)
    assert (card.status, card.resolved_version_id) == ("resolved", v.id)  # it went out with the change


async def test_only_a_yes_to_the_latest_summary_counts(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(120)), "120 units please", CLOSER)
    first = await gw.read_back_terms(deal_id, CLOSER)
    assert (first.state, first.asks) == ("shown", 1)
    assert (await gw.read_back_terms(deal_id, CLOSER)).asks == 2  # the same order, asked again
    assert (await gw.deal_context(deal_id)).agreement == "to_confirm"
    await gw.change_order(deal_id, OrderChange(quantity=D(130)), "or 130?", CLOSER)
    ctx = await gw.deal_context(deal_id)
    assert ctx.agreement is None and ctx.order is not None and ctx.order.state == "open"
    with pytest.raises(RuleViolation) as refused:
        await gw.mark_agreed(deal_id, CLOSER)  # "yes" to the 120
    assert refused.value.extra["reason"] == "terms_not_read_back"
    assert (await gw.read_back_terms(deal_id, CLOSER)).asks == 1
    await gw.mark_agreed(deal_id, CLOSER)
    assert await _quoted(databases, deal_id) == (2, [(D(130), D("125.00"))])


async def test_the_same_change_again_is_no_yes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    change = OrderChange(quantity=D(120))
    assert (await gw.change_order(deal_id, change, "what about 120?", CLOSER)).kind == "summary"
    again = await gw.change_order(deal_id, change, "so 120 units", CLOSER)
    assert again.kind == "same" and _ordered(again) == [(D(120), D("125.00"))]
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")


# ---------------------------------------------------------------- a quotation of several products
async def _with_lid(gw: CrmGatewayImpl, dbs: Databases, deps: CrmDeps) -> uuid.UUID:
    """The quotation the buyer has: 100 units of 500 pcs of the container (AED 125.00) and 12 units of 400
    pcs of its lid (10 units and more: AED 40.00)."""
    sku = f"LID-{uuid.uuid4().hex[:8].upper()}"
    async with dbs.transaction(CRM) as s:
        lid = m.Product(
            id=new_id(),
            sku=sku,
            name="Lid 750 ml",
            category_code=LIST_CATEGORY,
            carton_qty=400,
            moq=10,
            default_lead_days_min=10,
            default_lead_days_max=14,
        )
        s.add(lid)
        await s.flush()
        s.add(
            m.ProductPriceTier(
                product_id=lid.id,
                min_qty=D(10),
                max_qty=None,
                list_price=D("40.00"),
                min_price=D("36.00"),
                pieces_per_unit=400,
                valid_from=PRICE_LIST_FROM,
                created_by=MGR_ID,
            )
        )
    deal_id = await list_deal(gw)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_sku=sku, units=D(12), same_deal=True), AiRole.LEAD_QUALIFICATION
    )
    await gw.request_quote(deal_id, AI)
    await approve_and_send(dbs, deps, deal_id, MGR)
    return deal_id


def _lines(**quantities: int) -> tuple[LineQuantity, ...]:
    numbers = {"container": 1, "lid": 2}
    return tuple(LineQuantity(line_no=numbers[n], quantity=D(q)) for n, q in quantities.items())


async def _quoted(dbs: Databases, deal_id: uuid.UUID) -> tuple[int, list[tuple[D, D]]]:
    async with dbs.transaction(CRM) as s:
        v = await quotes.latest_version(s, deal_id)
        assert v is not None
        return v.version_no, [(ln.quantity, ln.unit_price) for ln in await quotes.lines_of(s, v.id)]


async def test_one_yes_changes_every_line_of_the_summary(databases: Databases, deps: CrmDeps) -> None:
    """The live check of 27 Dec: the buyer agreed to 15 units of both products and the revision had them on
    one line only."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    both = OrderChange(lines=_lines(container=120, lid=15))
    asked = await gw.change_order(deal_id, both, "120 and 15 lids?", CLOSER)
    assert asked.kind == "summary" and _ordered(asked) == [(D(120), D("125.00")), (D(15), D("40.00"))]
    assert asked.text == (
        "quantity 120 units (60,000 pcs) instead of 100 units (50,000 pcs) (line 1); "
        "quantity 15 units (6,000 pcs) instead of 12 units (4,800 pcs) (line 2)"
    )
    assert (await _quoted(databases, deal_id))[0] == 1
    await gw.change_order(deal_id, OrderChange(needed_by=date(2099, 2, 20)), "by 20 February", CLOSER)
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (2, [(D(120), D("125.00")), (D(15), D("40.00"))])
    v, _ = await _latest(databases, deal_id)
    assert v.delivery_time_text == "By 20 February 2099" and v.approver_summary is not None
    assert "quantity 15 units (6,000 pcs) instead of 12 units (4,800 pcs) (line 2)" in v.approver_summary


async def test_lines_named_in_two_messages_are_on_one_card(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(lines=_lines(container=120)), "120 containers?", CLOSER)
    asked = await gw.change_order(deal_id, OrderChange(lines=_lines(lid=15)), "and 15 lids?", CLOSER)
    assert _ordered(asked) == [(D(120), D("125.00")), (D(15), D("40.00"))]
    (card,) = await _cards(databases, deal_id)
    assert [(r["line_no"], r["requested"]) for r in card.fields] == [
        (1, "120 units (60,000 pcs)"),
        (2, "15 units (6,000 pcs)"),
    ]
    # "no, only the lid": the container is as on the quotation again
    back = await gw.change_order(deal_id, OrderChange(lines=_lines(container=100)), "only the lid", CLOSER)
    assert back.order is not None and [c.line_no for c in back.order.changes] == [2]
    (card,) = await _cards(databases, deal_id)
    assert [(r["line_no"], r["state"]) for r in card.fields] == [(1, "withdrawn"), (2, "open")]
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("125.00")), (D(15), D("40.00"))])


async def test_a_quantity_without_its_line_is_asked_never_guessed(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    unclear = await gw.change_order(
        deal_id, OrderChange(quantity=D(15), confirmed=True), "make it 15", CLOSER
    )
    assert unclear.kind == "which_line"
    assert unclear.text.startswith("1. 100 units (50,000 pcs) of Aluminium container")
    assert "; 2. 12 units (4,800 pcs) of Lid 750 ml" in unclear.text
    assert await _cards(databases, deal_id) == []
    assert (await _quoted(databases, deal_id)) == (1, [(D(100), D("125.00")), (D(12), D("40.00"))])


async def test_our_offer_stays_when_another_line_changes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    offer = await gw.evaluate_counter(deal_id, D("110.00"), None, "whatsapp")
    assert offer.offer_unit_price == D("121.67")
    more_lids = OrderChange(lines=_lines(lid=15), confirmed=True)
    asked = await gw.change_order(deal_id, more_lids, "ok, and 15 lids", CLOSER)
    assert _ordered(asked) == [(D(100), D("121.67")), (D(15), D("40.00"))]
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("121.67")), (D(15), D("40.00"))])


async def test_the_summary_has_our_last_offer_never_the_buyers_price(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    for quantity, price in ((D(150), D("120.00")), (D(110), D("125.00"))):
        deal_id = await _sent(gw, databases, deps)
        offer = await gw.evaluate_counter(deal_id, D("110.00"), D(140), "whatsapp")
        assert (offer.kind, offer.offer_unit_price) == (K.COUNTER, D("120.00"))  # for 140 units
        change = OrderChange(quantity=quantity, needed_by=date(2099, 2, 20), confirmed=True)
        asked = await gw.change_order(deal_id, change, "ok, make it so", CLOSER)
        # fewer than the offer was made for: the quotation's own price
        assert _ordered(asked) == [(quantity, price)]
        await _agree(gw, deal_id)
        assert await _quoted(databases, deal_id) == (2, [(quantity, price)])


async def test_a_new_date_alone_keeps_the_lines(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    asked = await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 3, 1), confirmed=True), "deliver by 1 March", CLOSER
    )
    assert asked.text == "delivery by 1 March 2099 instead of 31 January 2099"
    assert _ordered(asked) == [(D(100), D("125.00"))]
    await _agree(gw, deal_id)
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, v.kind, line.quantity, line.unit_price) == (2, "final", D(100), D("125.00"))
    assert v.delivery_time_text == "By 1 March 2099"


async def test_no_to_the_change_puts_the_enquiry_back(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    change = OrderChange(quantity=D(120), needed_by=date(2099, 2, 20), city="Sharjah")
    await gw.change_order(deal_id, change, "what about 120 by 20 February, to Sharjah?", CLOSER)
    held = await gw.drop_change(deal_id, CLOSER)
    assert held is not None and held.changes == () and held.lines[0].quantity == D(100)
    (line,) = (await gw.deal_context(deal_id)).requirements
    assert (line.units, line.needed_by, line.delivery_city) == (D(100), date(2099, 1, 31), None)
    (card,) = await _cards(databases, deal_id)
    assert (card.status, {r["state"] for r in card.fields}) == ("withdrawn", {"withdrawn"})
    assert await gw.drop_change(deal_id, CLOSER) is None  # nothing is open any more
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")


async def test_what_the_crm_cannot_decide(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    same = await gw.change_order(
        deal_id, OrderChange(quantity=D(100), needed_by=date(2099, 1, 31)), "100 units by 31 Jan", CLOSER
    )
    assert same.kind == "same" and "100 units (50,000 pcs)" in same.text
    past = await gw.change_order(deal_id, OrderChange(needed_by=date(2024, 1, 5)), "by 5 January", CLOSER)
    assert (past.kind, past.reason) == ("bad_date", "past_date")
    assert await _cards(databases, deal_id) == []
    small = await gw.change_order(deal_id, OrderChange(quantity=D(5)), "only 5 units", CLOSER)
    assert (small.kind, small.reason) == ("person", "the quantity is below the minimum order")
    assert small.order is not None and not small.order.complete
    assert small.order.waiting == ("our price for 5 units (2,500 pcs)",)
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.buyer_text, card.waits_for) == ("quantity", "only 5 units", "team")
    (told,) = await outbox(databases, ev.CHANGE_REQUESTED, deal_id)  # 27 Dec: the manager hears it too
    owner = await _owner(databases, deal_id)
    assert told["assigned_to"]["name"] == owner.full_name
    assert [n["name"] for n in told["notify"]] == ["The Manager"]
    with pytest.raises(RuleViolation) as refused:  # no yes to an order without our price
        await gw.read_back_terms(deal_id, CLOSER)
    assert refused.value.extra["reason"] == "order_not_ready"
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")


async def test_a_date_the_salesperson_already_answered_is_their_call(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AI)
    async with databases.transaction(CRM) as s:
        await quotes.revise_quote(
            s, deps, deal_id, QuoteEdits(delivery_time_text="By 10 February 2099"), Actor.user(SARA)
        )
    await approve_and_send(databases, deps, deal_id, MGR)
    again = await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 1, 31), confirmed=True), "I said 31 January", CLOSER
    )
    assert again.kind == "person"
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.fields[0]["requested"]) == ("delivery", "31 January 2099")


# ---------------------------------------------------------------- one offer is one request (fix.md 6)
async def test_a_quantity_named_while_the_manager_decides_is_in_the_same_request(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """The live test: "AED 300, final offer", then "and 60 kg" were two requests, and neither said both."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    for ask in (D("105.00"), D("100.00")):  # the second one below the minimum goes to the manager
        await gw.evaluate_counter(deal_id, ask, None, "whatsapp", words=f"{ask} is my offer")
    more = await gw.change_order(
        deal_id, OrderChange(quantity=D(120), confirmed=True), "make it 120 units", CLOSER
    )
    assert more.kind == "noted" and more.order is not None
    assert more.order.waiting == ("the price they asked for: AED 100.00 per unit for 120 units (60,000 pcs)",)
    price = next(c for c in await _cards(databases, deal_id) if c.type == "price")
    assert price.ask is not None and (price.ask["unit_price"], price.ask["quantity"]) == ("100", "120")
    assert price.buyer_text.endswith("100.00 is my offer\nmake it 120 units")
    assert price.asked_again == 0
    told = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert told["text"].startswith("Price request: AED 100.00 per unit for 120 units (60,000 pcs) (D-")
    assert "the buyer changed it (before: AED 100.00 per unit for 100 units" in told["text"]
    owner = await _owner(databases, deal_id)
    assert {n["name"] for n in told["notify"]} == {"The Manager", owner.full_name}
    assert told["card_ref"] == str(price.id)
    auth.as_(Role.SALES, owner.id)
    listed = (await client.get("/v1/change-requests", params={"deal_id": str(deal_id)})).json()
    assert [c["type"] for c in listed] == ["price"]
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")


# ---------------------------------------------------------------- the order is locked after their yes
async def test_a_locked_order_opens_only_when_the_buyer_asks_for_a_change(
    databases: Databases, deps: CrmDeps
) -> None:
    """28 Dec (decision 14): the final quotation waited for approval; the salesperson must not approve an
    order the buyer has changed."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await _agree(gw, deal_id)
    final, _ = await _latest(databases, deal_id)
    old = await open_approval(databases, deal_id)
    wondering = await gw.change_order(deal_id, OrderChange(quantity=D(120)), "and 120 units?", CLOSER)
    assert (wondering.kind, wondering.reason) == ("locked", "order_locked")
    assert (await gw.deal_context(deal_id)).agreement == "locked"

    change = OrderChange(quantity=D(120), confirmed=True)
    asked = await gw.change_order(deal_id, change, "please change it to 120 units", CLOSER)
    assert asked.kind == "summary" and _ordered(asked) == [(D(120), D("125.00"))]
    ctx = await gw.deal_context(deal_id)
    assert ctx.agreement is None and ctx.latest_quote is not None  # the quotation they have is valid again
    async with databases.transaction(CRM) as s:
        stopped, approval = await s.get(m.QuoteVersion, final.id), await s.get(m.Approval, old.id)
        assert stopped is not None and stopped.status == "superseded"
        assert approval is not None and approval.status == "cancelled"
    told = (await outbox(databases, ev.STAFF_NOTICE, deal_id))[-1]
    assert "the buyer changed the order after their yes" in told["text"]
    assert [n["user_ref"] for n in told["notify"]] == [str(old.assigned_user_id)]
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (3, [(D(120), D("125.00"))])


async def test_a_change_after_the_final_quotation_was_sent_goes_back_to_negotiation(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await _agree(gw, deal_id)
    await approve_and_send(databases, deps, deal_id, SARA)
    assert (await gw.deal_context(deal_id)).stage is DealStage.READY_TO_CLOSE
    change = OrderChange(quantity=D(120), confirmed=True)
    asked = await gw.change_order(deal_id, change, "sorry, change it to 120 units", CLOSER)
    assert asked.kind == "summary" and _ordered(asked) == [(D(120), D("125.00"))]
    assert (await gw.deal_context(deal_id)).stage is DealStage.NEGOTIATION
    await _agree(gw, deal_id)
    assert await _quoted(databases, deal_id) == (3, [(D(120), D("125.00"))])
    assert (await open_approval(databases, deal_id)).kind == "final"


# ---------------------------------------------------------------- the salesperson says no to a change
async def test_a_declined_change_is_not_on_the_enquiry_any_more(databases: Databases, deps: CrmDeps) -> None:
    """fix.md 15: the salesperson declined the date, and the AI went on with it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    await gw.change_order(deal_id, OrderChange(needed_by=date(2099, 1, 5)), "by 5 January", CLOSER)
    await _agree(gw, deal_id)
    (card,) = await _cards(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await change_requests.decline(s, deps, card.id, "We cannot deliver that early", MGR)
    (line,) = (await gw.deal_context(deal_id)).requirements
    assert (line.units, line.needed_by) == (D(100), date(2099, 1, 31))
    (closed,) = await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id)
    assert (closed["status"], closed["type"]) == ("declined", "quantity")
    assert closed["what"] == "quantity 120 units (60,000 pcs); delivery date 5 January 2099"
    async with databases.transaction(CRM) as s:  # the final quotation with the refused date is stopped
        v = await quotes.latest_version(s, deal_id)
        assert v is not None and (v.version_no, v.status) == (2, "superseded")
    ctx = await gw.deal_context(deal_id)  # the quotation they have is the valid one again
    assert ctx.latest_quote is not None and ctx.latest_quote.version_no == 1 and ctx.agreement is None


# ---------------------------------------------------------------- the summary before the first quotation
async def test_the_buyers_yes_before_the_first_quotation_is_on_it(
    databases: Databases, deps: CrmDeps
) -> None:
    """fix.md 28, decision 8: no price yet. The quotation goes to the salesperson at once; it says whether the
    buyer confirmed the details."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and (ctx.order.kind, ctx.order.complete) == ("first", True)
    assert ctx.order.subtotal is None and ctx.order.lines[0].unit_price is None
    await gw.request_quote(deal_id, AI)
    v, _ = await _latest(databases, deal_id)
    assert v.buyer_confirmed_at is None
    told = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert "Not confirmed by the buyer yet" in told["detail"]
    shown = await gw.read_back_terms(deal_id, AI)
    assert (shown.kind, shown.state) == ("first", "shown")
    await gw.mark_agreed(deal_id, AI)
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.kind) == (1, "initial") and v.buyer_confirmed_at is not None
    # a change after that yes: what they confirmed is not what the quotation says any more
    await gw.update_requirement(deal_id, RequirementPatch(units=D(120)), AI)
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and ctx.order.state == "open"
    v, line = await _latest(databases, deal_id)
    assert line.quantity == D(120) and v.buyer_confirmed_at is None
