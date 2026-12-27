"""#368 (26 Dec, Hamthan) on real Postgres: the quotation follows what the buyer changes in the chat.

"The delivery date is filled in, with a warning that it is customer-requested timing; before the quotation is
sent the changes go into the waiting draft; after it is sent ONE new revision, after the customer confirms it
in the chat, never one per mention." The §23 product of `test_price_list_db` (units of 500 pcs; 10-19 units
AED 160.00, 20-99 AED 140.00, 100 and more AED 125.00, minimum 115.00)."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D

import pytest
from conftest import LIST_CATEGORY, MGR_ID, PRICE_LIST_FROM
from sqlalchemy import func, select
from test_flow_db import MGR, SARA, approve_and_send, open_approval
from test_price_list_db import AI, CRM, K, list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core.contracts import AiRole, LineQuantity, OrderChange, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import Conflict
from kx.core.identity import new_id
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import CHECK_DATE, LineEdit, QuoteEdits
from kx.crm._shared.schemas import QuoteVersionOut
from kx.crm.approvals import service as approvals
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


# ---------------------------------------------------------------- after it is sent: one revision, on their yes
async def test_one_revision_after_the_buyers_yes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    asked = await gw.change_order(deal_id, OrderChange(quantity=D(120)), "what about 120 units?", CLOSER)
    assert (asked.kind, asked.text) == (
        "ask",
        "120 units (60,000 pcs) instead of 100 units (50,000 pcs)",
    )
    more = await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 2, 20)), "and by 20 February?", CLOSER
    )
    assert more.kind == "ask" and "120 units" in more.text and "20 February 2099" in more.text
    ctx = await gw.deal_context(deal_id)
    assert ctx.pending_change == more.text and ctx.revision_waiting is None
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")  # nothing drafted yet

    done = await gw.change_order(deal_id, OrderChange(confirmed=True), "yes please", CLOSER)
    assert done.kind == "revision"
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, v.kind, v.status) == (2, "revision", "pending_approval")
    assert (line.quantity, line.unit_price) == (D(120), D("125.00"))  # the same tier: the same price
    assert (v.delivery_time_text, v.delivery_from_buyer) == ("By 20 February 2099", True)
    assert v.change_summary == "Updated as you asked: quantity 120 units (60,000 pcs), the delivery time."
    ctx = await gw.deal_context(deal_id)
    assert ctx.pending_change is None and ctx.revision_waiting is not None
    assert "120 units" in ctx.revision_waiting and "125" not in ctx.revision_waiting
    assert await _cards(databases, deal_id) == []  # the approval is the salesperson's only task

    # one more change while it waits: into the same revision, with a fresh approval
    old = await open_approval(databases, deal_id)
    again = await gw.change_order(
        deal_id, OrderChange(quantity=D(130), confirmed=True), "make it 130", CLOSER
    )
    assert again.kind == "revision"
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, line.quantity) == (2, D(130))
    assert (await open_approval(databases, deal_id)).id != old.id
    await approve_and_send(databases, deps, deal_id, MGR)
    assert (await gw.deal_context(deal_id)).latest_quote is not None


async def test_naming_the_same_change_again_is_a_yes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    change = OrderChange(quantity=D(120))
    assert (await gw.change_order(deal_id, change, "what about 120?", CLOSER)).kind == "ask"
    assert (await gw.change_order(deal_id, change, "so 120 units", CLOSER)).kind == "revision"


async def test_saving_a_change_twice_from_one_message_is_no_yes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    change = OrderChange(quantity=D(120), first_mention=True)
    for _ in range(2):
        assert (await gw.change_order(deal_id, change, "what about 120?", CLOSER)).kind == "ask"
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


async def test_one_yes_changes_every_line_we_read_back(databases: Databases, deps: CrmDeps) -> None:
    """The live check of 27 Dec: the buyer agreed to 15 units of both products and the revision had them on
    one line only."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    both = OrderChange(lines=_lines(container=120, lid=15))
    asked = await gw.change_order(deal_id, both, "120 and 15 lids?", CLOSER)
    assert asked.kind == "ask"
    container, lid = asked.text.split("; ")
    assert container.startswith("120 units (60,000 pcs) of Aluminium container")
    assert lid.startswith("15 units (6,000 pcs) of Lid 750 ml")
    assert lid.endswith("instead of 12 units (4,800 pcs)")
    assert (await _quoted(databases, deal_id))[0] == 1

    yes = OrderChange(confirmed=True, needed_by=date(2099, 2, 20))
    assert (await gw.change_order(deal_id, yes, "yes, by 20 February", CLOSER)).kind == "revision"
    assert await _quoted(databases, deal_id) == (2, [(D(120), D("125.00")), (D(15), D("40.00"))])
    v, _ = await _latest(databases, deal_id)
    assert v.delivery_time_text == "By 20 February 2099" and v.approver_summary is not None
    assert "quantity 120 units (60,000 pcs) of" in v.approver_summary
    assert "quantity 15 units (6,000 pcs) of" in v.approver_summary
    # the buyer reads which product each new quantity is for
    assert v.change_summary is not None and v.change_summary.endswith(", the delivery time.")
    assert v.change_summary.startswith("Updated as you asked: 120 units (60,000 pcs) of Aluminium container")
    assert "15 units (6,000 pcs) of Lid 750 ml" in v.change_summary
    waiting = (await gw.deal_context(deal_id)).revision_waiting
    assert waiting is not None and waiting.startswith("1. 120 units") and "; 2. 15 units" in waiting


async def test_lines_named_in_two_messages_wait_for_one_yes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(lines=_lines(container=120)), "120 containers?", CLOSER)
    asked = await gw.change_order(deal_id, OrderChange(lines=_lines(lid=15)), "and 15 lids?", CLOSER)
    assert asked.kind == "ask" and "120 units" in asked.text and "15 units" in asked.text
    done = await gw.change_order(deal_id, OrderChange(confirmed=True), "yes", CLOSER)
    assert done.kind == "revision"
    assert await _quoted(databases, deal_id) == (2, [(D(120), D("125.00")), (D(15), D("40.00"))])


async def test_a_yes_to_a_part_changes_nothing_they_did_not_mean(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    both = OrderChange(lines=_lines(container=120, lid=15))
    await gw.change_order(deal_id, both, "120 and 15 lids?", CLOSER)
    part = OrderChange(lines=_lines(lid=15), confirmed=True)
    again = await gw.change_order(deal_id, part, "yes, 15 for the lid", CLOSER)
    assert again.kind == "ask" and "120 units" in again.text  # asked once more, never guessed
    assert (await _quoted(databases, deal_id))[0] == 1
    only = part.model_copy(update={"instead": True})
    assert (await gw.change_order(deal_id, only, "no, only the lid", CLOSER)).kind == "revision"
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("125.00")), (D(15), D("40.00"))])


async def test_a_quantity_without_its_line(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    unclear = await gw.change_order(
        deal_id, OrderChange(quantity=D(15), confirmed=True), "make it 15", CLOSER
    )
    assert unclear.kind == "person"  # the salesperson has the buyer's words
    assert [c.buyer_text for c in await _cards(databases, deal_id)] == ["make it 15"]
    assert (await _quoted(databases, deal_id))[0] == 1

    deal_id = await _with_lid(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(lines=_lines(lid=15)), "15 lids?", CLOSER)
    done = await gw.change_order(deal_id, OrderChange(quantity=D(20), confirmed=True), "make it 20", CLOSER)
    assert done.kind == "revision"  # about the line we had just asked them about
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("125.00")), (D(20), D("40.00"))])


async def test_our_offer_stays_when_another_line_changes(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _with_lid(gw, databases, deps)
    offer = await gw.evaluate_counter(deal_id, D("110.00"), None, "whatsapp")
    assert offer.offer_unit_price == D("121.67")
    more_lids = OrderChange(lines=_lines(lid=15), confirmed=True)
    assert (await gw.change_order(deal_id, more_lids, "ok, and 15 lids", CLOSER)).kind == "revision"
    assert await _quoted(databases, deal_id) == (2, [(D(100), D("121.67")), (D(15), D("40.00"))])


async def test_a_revision_keeps_our_last_offer_never_the_buyers_price(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    for quantity, price in ((D(140), D("120.00")), (D(110), D("125.00"))):
        deal_id = await _sent(gw, databases, deps)
        offer = await gw.evaluate_counter(deal_id, D("110.00"), D(140), "whatsapp")
        assert (offer.kind, offer.offer_unit_price) == (K.COUNTER, D("120.00"))  # for 140 units
        await gw.change_order(
            deal_id,
            OrderChange(quantity=quantity, needed_by=date(2099, 2, 20), confirmed=True),
            "ok, make it so",
            CLOSER,
        )
        v, line = await _latest(databases, deal_id)
        # fewer than the offer was made for: the quotation's own price, for the salesperson to decide
        assert (v.version_no, line.quantity, line.unit_price) == (2, quantity, price)


async def test_a_new_date_alone_keeps_the_lines(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 3, 1), confirmed=True), "deliver by 1 March", CLOSER
    )
    v, line = await _latest(databases, deal_id)
    assert (v.version_no, line.quantity, line.unit_price) == (2, D(100), D("125.00"))
    assert (v.delivery_time_text, v.change_summary) == (
        "By 1 March 2099",
        "Updated as you asked: the delivery time.",
    )
    assert (await open_approval(databases, deal_id)).kind == "revision"


async def test_no_to_the_change_keeps_the_quotation(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(120)), "what about 120?", CLOSER)
    await gw.drop_change(deal_id, CLOSER)
    ctx = await gw.deal_context(deal_id)
    assert ctx.pending_change is None and ctx.latest_quote is not None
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
    assert small.kind == "person"
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.buyer_text) == ("quantity", "only 5 units")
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


async def test_no_revision_while_the_manager_decides_a_special_price(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    for ask in (D("105.00"), D("100.00")):  # the second one below the minimum goes to the manager
        await gw.evaluate_counter(deal_id, ask, None, "whatsapp")
    change = await gw.change_order(
        deal_id, OrderChange(quantity=D(120), confirmed=True), "make it 120 units", CLOSER
    )
    assert change.kind == "person"
    v, _ = await _latest(databases, deal_id)
    assert (v.version_no, v.status) == (1, "sent")
