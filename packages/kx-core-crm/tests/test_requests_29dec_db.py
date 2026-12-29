"""29 Dec (the review of fix.md 5, 6, 12, 28, 32) on real Postgres: what happens to a request, a price and a
yes when something else moved meanwhile: a revision that waits, another product, a refused or stopped version, a
quotation that expired, two people at the same second.

The §23 product of `test_price_list_db` (units of 500 pcs; 100 units and more AED 125.00, minimum 115.00)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from conftest import LIST_CATEGORY, LIST_PRODUCT_ID, MGR_ID, PRICE_LIST_FROM, SALES_ID, assign
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_buyer_changes_db import CLOSER, _agree, _cards, _latest, _quoted
from test_flow_db import MGR, SARA, approve_and_send, open_approval, outbox
from test_price_list_db import AI, CRM, list_deal, units_of_500  # noqa: F401 - the units fixture
from test_requests_28dec_db import _asked_too_low, _sent

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import ChangeField, DealStage, OrderChange
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.identity import new_id
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.approvals import service as approvals
from kx.crm.change_requests import service as change_requests
from kx.crm.change_requests.cards import open_card
from kx.crm.deals import followups
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.negotiation import final_quote, order_changes
from kx.crm.negotiation import service as negotiation
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
Api = tuple[httpx.AsyncClient, Auth]
SARAS = Actor.user(SARA)


async def _revise(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID, **edits: object) -> m.QuoteVersion:
    async with dbs.transaction(CRM) as s:
        return await quotes.revise_quote(s, deps, deal_id, QuoteEdits(**edits), SARAS)  # type: ignore[arg-type]


async def _status(dbs: Databases, version_id: uuid.UUID) -> str:
    async with dbs.transaction(CRM) as s:
        return str(await s.scalar(select(m.QuoteVersion.status).where(m.QuoteVersion.id == version_id)))


async def _new_product(dbs: Databases, *, price: str | None) -> str:
    """Another catalogue item, in units of 500 pcs; without a price our price list does not cover it."""
    sku = f"NEW-{uuid.uuid4().hex[:8].upper()}"
    async with dbs.transaction(CRM) as s:
        item = m.Product(
            id=new_id(), sku=sku, name="Tray 900 ml", category_code=LIST_CATEGORY, carton_qty=500
        )
        s.add(item)
        await s.flush()
        if price is not None:
            s.add(
                m.ProductPriceTier(
                    product_id=item.id,
                    min_qty=D(1),
                    max_qty=None,
                    list_price=D(price),
                    min_price=D(price) - 5,
                    pieces_per_unit=500,
                    valid_from=PRICE_LIST_FROM,
                    created_by=MGR_ID,
                )
            )
    return sku


# ---------------------------------------------------------------- the manager's price while a revision waits
async def test_the_managers_price_goes_into_the_quotation_that_waits(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The buyer was told 100 and the quotation that followed still said 125."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    waiting = await _revise(databases, deps, deal_id, delivery_time_text="By 10 February 2099")
    auth.as_(Role.MANAGER, MGR_ID)
    body = {"unit_price": "100", "quantity": "100", "accept": True}
    done = await client.post(f"/v1/change-requests/{card.id}/price", json=body)
    assert done.status_code == 200, done.text

    version, line = await _latest(databases, deal_id)
    assert (version.id, version.status, line.unit_price) == (waiting.id, "pending_approval", D("100.00"))
    assert version.delivery_time_text == "By 10 February 2099"
    step = await open_approval(databases, deal_id)
    assert (step.kind, step.assigned_user_id) == ("revision", SALES_ID)  # the manager approved it just now
    await approve_and_send(databases, deps, deal_id, SARA)
    assert (await gw.deal_context(deal_id)).latest_offer == D("100.00")
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(100), D("100.00"))]


async def test_two_prices_for_one_order_are_refused(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """What waits is a quotation for something else: the manager reads why, and nothing is told to the buyer."""
    client, auth = api
    deal_id, card = await _asked_too_low(databases, deps)
    async with databases.transaction(CRM) as s:
        item = quotes.ManualLine(
            description="A printed box", quantity=D(10), unit="pcs", unit_price=D("5.00")
        )
        await quotes.manual_quote(s, deps, deal_id, [item], delivery_time_text="10 days", actor=SARAS)
    auth.as_(Role.MANAGER, MGR_ID)
    refused = await client.post(f"/v1/change-requests/{card.id}/price", json={"unit_price": "100"})
    assert (refused.status_code, refused.json()["reason"]) == (422, "revision_waiting")
    assert "version 2" in refused.json()["detail"]
    assert await outbox(databases, ev.SPECIAL_PRICE_SET, deal_id) == []


async def test_a_price_the_manager_gave_is_not_asked_again(databases: Databases, deps: CrmDeps) -> None:
    """The salesperson quotes it: the same price for as much needs no second approval, a lower one does."""
    deal_id, _ = await _asked_too_low(databases, deps)
    async with databases.transaction(CRM) as s:
        await negotiation.manager_offer(s, deps, deal_id, D("100.00"), actor=Actor.user(MGR))
    await _revise(databases, deps, deal_id, lines=(LineEdit(1, unit_price=D("100.00")),))
    assert (await open_approval(databases, deal_id)).kind == "revision"
    await _revise(databases, deps, deal_id, lines=(LineEdit(1, unit_price=D("99.00")),))
    lower = await open_approval(databases, deal_id)
    assert (lower.kind, lower.reason) == ("special_price", "below_minimum")
    fewer = (LineEdit(1, unit_price=D("100.00"), quantity=D(90)),)  # another step of the list: minimum 127.50
    await _revise(databases, deps, deal_id, lines=fewer)
    assert (await open_approval(databases, deal_id)).kind == "special_price"


# ---------------------------------------------------------------- another product ends the price they asked
@pytest.mark.parametrize("price", ["80.00", None])
async def test_a_price_asked_for_one_product_never_moves_to_another(
    databases: Databases, deps: CrmDeps, price: str | None
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    sku = await _new_product(databases, price=price)
    change = OrderChange(product_sku=sku, confirmed=True)
    done = await gw.change_order(deal_id, change, "I take the 900 ml tray instead", CLOSER)
    async with databases.transaction(CRM) as s:
        held = await s.get(m.ChangeRequest, card.id)
        assert held is not None and (held.status, held.answer) == ("withdrawn", None)
    assert (await gw.deal_context(deal_id)).open_request != "special_price"
    new = next(c for c in await _cards(databases, deal_id) if c.type == "product")
    if price is None:  # nobody had been asked for the price of the new one while the old request was open
        assert (done.kind, new.waits_for) == ("person", "team")
        assert len(await outbox(databases, ev.CHANGE_REQUESTED, deal_id)) == 1
    else:
        assert (done.kind, new.waits_for) == ("summary", "buyer")
        assert done.order is not None and done.order.lines[0].unit_price == D("80.00")


# ---------------------------------------------------------------- a quantity our list does not cover
async def test_the_quotation_made_by_hand_answers_a_quantity_without_a_price(
    databases: Databases, deps: CrmDeps
) -> None:
    """ "No price for this quantity" stayed open after the quotation went out: no follow-ups, and no yes."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=2_500)  # 5 units, the minimum order is 10
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AI)
    (card,) = await _cards(databases, deal_id)
    assert (card.type, card.status, card.waits_for) == ("quantity", "open", "team")
    async with databases.transaction(CRM) as s:
        line = quotes.ManualLine(
            description="Container 750 ml",
            quantity=D(5),
            unit="pcs",
            unit_price=D("170.00"),
            product_id=LIST_PRODUCT_ID,
            pieces_per_unit=500,
        )
        await quotes.manual_quote(s, deps, deal_id, [line], delivery_time_text="10 days", actor=SARAS)
    step = await open_approval(databases, deal_id)
    assert step.kind == "special_price"  # no minimum is known for 5 units
    async with databases.transaction(CRM) as s:
        await approvals.decide(s, deps, step.id, MGR, decision="approve")
    await approve_and_send(databases, deps, deal_id, SARA)
    (card,) = await _cards(databases, deal_id)
    assert card.status == "resolved"
    async with databases.transaction(CRM) as s:
        assert await followups.on_hold(s, await deals.get_deal(s, deal_id)) is None
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(5), D("170.00"))]


async def test_a_request_from_before_the_update_takes_a_new_change(
    databases: Databases, deps: CrmDeps
) -> None:
    """D-2026-00093 on the live data: "delivery to Qatar" was saved without the row's state, and the buyer's
    next change ("make it 20 units") failed on it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    now = datetime.now(UTC)
    async with databases.transaction(CRM) as s:
        old = m.ChangeRequest(
            id=new_id(),
            alert_ref=new_id(),
            deal_id=deal_id,
            type="delivery",
            buyer_text="send to Qatar",
            fields=[{"field": "delivery_place", "current": None, "requested": "send to Qatar"}],
            status="in_progress",
            assigned_to=SALES_ID,
            sla_due_at=now,
            waits_since=now,
        )
        s.add(old)
    done = await gw.change_order(deal_id, OrderChange(quantity=D(120)), "make it 120 units", CLOSER)
    assert done.kind == "noted" and done.order is not None
    assert done.order.waiting == ("delivery place: send to Qatar",)  # that one still waits for our team
    (card,) = await _cards(databases, deal_id)
    assert [(r["field"], r["state"]) for r in card.fields] == [
        ("delivery_place", "open"),
        ("quantity", "open"),
    ]
    assert card.waits_for == "team"


# ---------------------------------------------------------------- a refused or stopped version
async def test_after_a_refused_special_price_our_quotation_can_be_agreed_to(
    databases: Databases, deps: CrmDeps
) -> None:
    """The AI tells the buyer no and repeats our offer; their "ok, then your price" was not taken."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id, card = await _asked_too_low(databases, deps)
    first, _ = await _latest(databases, deal_id)
    special = await _revise(databases, deps, deal_id, lines=(LineEdit(1, unit_price=D("110.00")),))
    step = await open_approval(databases, deal_id)
    assert step.kind == "special_price"
    async with databases.transaction(CRM) as s:
        await approvals.decide(s, deps, step.id, MGR, decision="reject", note="Too low")
    assert (await _status(databases, special.id), await _status(databases, first.id)) == (
        "superseded",
        "sent",
    )
    async with databases.transaction(CRM) as s:
        held = await s.get(m.ChangeRequest, card.id)
        assert held is not None and held.status == "declined"
    ctx = await gw.deal_context(deal_id)
    assert ctx.latest_offer == D("121.67") and ctx.order is not None and ctx.order.complete
    await _agree(gw, deal_id)
    assert (await _quoted(databases, deal_id))[1] == [(D(100), D("121.67"))]


async def test_a_revision_nobody_approved_does_not_stop_the_buyers_yes(
    databases: Databases, deps: CrmDeps
) -> None:
    """The salesperson's own revision is rejected; the buyer never saw it and agrees to what they have. The
    colleague's "make the final quotation" works as well."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await _revise(databases, deps, deal_id, delivery_time_text="By 10 February 2099")
    step = await open_approval(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await approvals.decide(s, deps, step.id, MGR, decision="reject", note="Keep the January date")
        assert await final_quote.fallback_quote(s, await deals.get_deal(s, deal_id)) is not None
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and ctx.order.complete
    assert ctx.order.delivery_time == "By 31 January 2099"  # not the refused one's
    async with databases.transaction(CRM) as s:
        final = await final_quote.staff_final_quote(s, deps, deal_id, actor=SARAS)
        assert (final.kind, final.delivery_time_text) == ("final", "By 31 January 2099")


async def test_a_colleague_makes_the_final_quotation_after_a_stopped_one(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await _agree(gw, deal_id)
    change = OrderChange(quantity=D(120), confirmed=True)
    await gw.change_order(deal_id, change, "please make it 120", CLOSER)  # stops the final one
    async with databases.transaction(CRM) as s:
        final = await final_quote.staff_final_quote(s, deps, deal_id, actor=SARAS)
        assert final.version_no == 3
    assert (await _quoted(databases, deal_id))[1] == [(D(120), D("125.00"))]


async def test_a_declined_date_leaves_no_trace_on_the_next_quotation(
    databases: Databases, deps: CrmDeps
) -> None:
    """The salesperson quoted "10-14 working days"; the date of a declined change came back in the summary."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await _revise(databases, deps, deal_id, delivery_time_text="10-14 working days")
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.change_order(deal_id, OrderChange(needed_by=date(2099, 1, 5)), "by 5 January", CLOSER)
    await _agree(gw, deal_id)
    assert (await _latest(databases, deal_id))[0].delivery_time_text == "By 5 January 2099"
    (card,) = await _cards(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await change_requests.decline(s, deps, card.id, "We cannot deliver that early", MGR)
    order = (await gw.deal_context(deal_id)).order
    assert order is not None and order.delivery_time == "10-14 working days"
    await _agree(gw, deal_id)
    assert (await _latest(databases, deal_id))[0].delivery_time_text == "10-14 working days"


# ---------------------------------------------------------------- a quotation that expired
@pytest.mark.parametrize("marked", [True, False], ids=["marked by the nightly check", "past its last day"])
async def test_an_expired_quotation_says_so_until_a_new_one_is_made(
    databases: Databases, deps: CrmDeps, marked: bool
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    view = await gw.read_back_terms(deal_id, CLOSER)
    assert view.complete
    version, _ = await _latest(databases, deal_id)
    over = {"valid_until": datetime.now(UTC).date() - timedelta(days=2)}
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.QuoteVersion)
            .where(m.QuoteVersion.id == version.id)
            .values(**over, **({"status": "expired"} if marked else {}))
        )
    ctx = await gw.deal_context(deal_id)
    assert ctx.quote_expired and ctx.order is not None and not ctx.order.complete
    for act in (
        gw.evaluate_counter(deal_id, D("120.00"), None, "telegram", words="120 and we are done"),
        gw.mark_agreed(deal_id, CLOSER),  # the yes to yesterday's summary
    ):
        with pytest.raises(RuleViolation) as refused:
            await act
        assert refused.value.extra["reason"] == "quote_expired"
    await gw.request_quote(deal_id, AI)
    ctx = await gw.deal_context(deal_id)
    assert not ctx.quote_expired and ctx.revision_waiting is not None


# ---------------------------------------------------------------- another country, another VAT
async def test_a_revision_has_the_vat_of_the_place_it_goes_to_now(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    first, _ = await _latest(databases, deal_id)
    assert first.vat_rate == D("5.00")
    await gw.change_order(deal_id, OrderChange(city="Doha", country="QA"), "send it to Doha", CLOSER)
    auth.as_(Role.SALES, SALES_ID)
    form = {"base_version_id": str(first.id), "delivery_time_text": "By 10 February 2099"}
    shown = await client.post(f"/v1/deals/{deal_id}/quotes/revise/check", json=form)
    assert shown.status_code == 200, shown.text
    assert D(shown.json()["vat_amount"]) == 0
    second = await _revise(databases, deps, deal_id, delivery_time_text="By 10 February 2099")
    assert (second.vat_rate, second.total) == (D(0), D("12500.00"))


# ---------------------------------------------------------------- the request follows its quotation
@pytest.mark.parametrize("keeps_it", [True, False], ids=["with the change", "without it"])
async def test_a_corrected_quotation_still_answers_the_request(
    databases: Databases, deps: CrmDeps, keeps_it: bool
) -> None:
    """The salesperson revised from the request, then corrected that quotation from the deal page: the request
    kept waiting for the replaced version and never closed."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(120)), "120 units", CLOSER)
    (card,) = await _cards(databases, deal_id)
    made = await _revise(databases, deps, deal_id, lines=(LineEdit(1, quantity=D(120)),))
    async with databases.transaction(CRM) as s:
        await change_requests.link_revision(s, deps, card.id, made.id, SARA)
    quantity = D(120) if keeps_it else D(100)
    again = await _revise(
        databases,
        deps,
        deal_id,
        lines=(LineEdit(1, quantity=quantity),),
        delivery_time_text="By 1 March 2099",
    )
    (card,) = await _cards(databases, deal_id)
    if keeps_it:
        assert (card.waits_for, card.resolved_version_id) == ("approval", again.id)
        await approve_and_send(databases, deps, deal_id, SARA)
        (card,) = await _cards(databases, deal_id)
        assert (card.status, card.resolved_version_id) == ("resolved", again.id)
    else:
        assert (card.waits_for, card.status, card.resolved_version_id) == ("team", "in_progress", None)


# ---------------------------------------------------------------- two people at the same second
async def test_a_colleague_and_a_buyers_message_never_block_each_other(
    databases: Databases, deps: CrmDeps
) -> None:
    """A buyer's message locks the deal and then the request. The buttons locked them the other way round, so
    the two waited for each other until the database stopped one of them."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(5)), "only 5 units", CLOSER)
    (card,) = await _cards(databases, deal_id)

    async def press_start() -> None:
        async with databases.transaction(CRM) as s:
            await change_requests.start(s, deps, card.id, SARA)

    async with asyncio.timeout(20):
        async with databases.transaction(CRM) as s:  # the buyer's message
            await deals.get_deal(s, deal_id, lock=True)
            button = asyncio.create_task(press_start())
            await asyncio.sleep(0.5)
            # the sweeps leave a deal somebody works on for the next time
            async with databases.transaction(CRM) as sweep:
                later = datetime.now(UTC) + timedelta(days=30)
                await change_requests.sweep_escalations(sweep, deps, later)
                await approvals.sweep_overdue(sweep, deps, later)
            held = await open_card(s, deal_id, "quantity")
            assert held is not None and held.status == "open" and held.escalated_at is None
        await button
    (card,) = await _cards(databases, deal_id)
    assert card.status == "in_progress"


async def test_what_waits_is_shown_after_the_managers_price(databases: Databases, deps: CrmDeps) -> None:
    """The context the AI answers from while the revision with the manager's price waits."""
    deal_id, _ = await _asked_too_low(databases, deps)
    await _revise(databases, deps, deal_id, delivery_time_text="By 10 February 2099")
    async with databases.transaction(CRM) as s:
        await negotiation.manager_offer(s, deps, deal_id, D("110.00"), quantity=D(200), actor=Actor.user(MGR))
        text = await order_changes.revision_waiting(s, await deals.get_deal(s, deal_id))
    assert text is not None and text.startswith("200 units (100,000 pcs)")
    ctx = await CrmGatewayImpl(databases, deps).deal_context(deal_id)
    assert ctx.stage is DealStage.NEGOTIATION and ctx.requirements[0].units == D(200)
    assert (await _latest(databases, deal_id))[1].unit_price == D("110.00")


# ---------------------------------------------------------------- "ok, at your price"
async def test_a_price_they_give_up_waits_for_nobody(databases: Databases, deps: CrmDeps) -> None:
    """30 Dec (live check): "200 for the lids?", then "ok i take it at your price, send the final one": the order still
    waited for our team to decide the 200."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    wish = (ChangeField(field="price", requested="AED 100.00 per unit for the lid"),)
    await gw.raise_change_request(deal_id, "other", "and 100 for the lid", wish, CLOSER)
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and ctx.order.waiting and not ctx.order.complete
    assert await gw.take_our_price(deal_id, CLOSER) and not await gw.take_our_price(deal_id, CLOSER)
    ctx = await gw.deal_context(deal_id)
    assert ctx.order is not None and ctx.order.complete and ctx.open_request is None
    assert [c.status for c in await _cards(databases, deal_id)] == ["withdrawn"]

    deal_id, _ = await _asked_too_low(databases, deps)  # the manager's price request as well
    assert await gw.take_our_price(deal_id, CLOSER)
    assert [c.status for c in await _cards(databases, deal_id)] == ["withdrawn"]
    assert (await gw.read_back_terms(deal_id, CLOSER)).complete
