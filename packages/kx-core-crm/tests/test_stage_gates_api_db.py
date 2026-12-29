"""WP-E28 (4 Dec live test) on real Postgres, through the staff API: a stage needs what it stands for.

Hamthan moved a website-chat deal with no product, no contact and no quote NEW -> QUALIFIED -> QUOTATION ->
NEGOTIATION with the stage button, and every move answered 200. The SRS (§5 stage rules, §7A.1, §8, §15.1)
gives each stage its proof; these tests replay that session and each move that must be refused, and the real
path that must still work.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import SALES_ID, assign
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_change_requests_db import raise_delivery
from test_flow_db import MGR, SARA, approve_and_send, open_approval, outbox
from test_price_list_db import list_deal

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, CounterVerdictKind, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.approvals import service as approvals
from kx.crm.change_requests import service as change_requests
from kx.crm.deals import service as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.negotiation import service as negotiation
from kx.crm.orders import service as orders
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
Api = tuple[httpx.AsyncClient, Auth]


async def _move(client: httpx.AsyncClient, deal_id: uuid.UUID, to: str, **extra: Any) -> httpx.Response:
    version = (await client.get(f"/v1/deals/{deal_id}")).json()["version"]
    return await client.post(
        f"/v1/deals/{deal_id}/stage", json={"to": to, "expected_version": version, **extra}
    )


async def _stage(client: httpx.AsyncClient, deal_id: uuid.UUID) -> str:
    return str((await client.get(f"/v1/deals/{deal_id}")).json()["stage"])


def _refused(r: httpx.Response, reason: str) -> dict[str, Any]:
    assert r.status_code == 422, r.text
    body: dict[str, Any] = r.json()
    assert body["reason"] == reason, body
    return body


async def test_the_4_dec_session_is_refused_at_every_step(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The deal from the screenshots: a website visitor, requirements [], every field missing."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await assign(databases, deal_id, SALES_ID)
    auth.as_(Role.SALES, SALES_ID)
    deal = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert deal["stage"] == "NEW" and deal["requirements"] == []
    assert deal["next_stages"] == ["LOST"]  # the screen offers nothing it cannot do

    body = _refused(await _move(client, deal_id, "QUALIFIED"), "needs_qualified")
    assert body["fields"] == ["product", "contact_phone_or_email", "contact_name"]
    assert (await _move(client, deal_id, "QUOTATION")).status_code == 422  # not on the stage map from NEW
    assert (await _move(client, deal_id, "NEGOTIATION")).status_code == 422
    assert await _stage(client, deal_id) == "NEW"
    # a product description alone is not enough: still no way to reach the buyer
    await gw.update_requirement(deal_id, RequirementPatch(product_text="foil containers"), AiRole.PRODUCT)
    body = _refused(await _move(client, deal_id, "QUALIFIED"), "needs_qualified")
    assert body["fields"] == ["contact_phone_or_email", "contact_name"]
    assert await _stage(client, deal_id) == "NEW"


async def test_a_manual_qualified_goes_through_the_qualify_step(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """#103: a person's judgement accepts BASIC (a product and a channel), exactly like the AI's step: the
    level is kept and `deal.qualified` is announced (the Requirement Summary goes out). The old move set
    QUALIFIED with no level and no event, so the buyer never got the summary."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    email = f"buyer{uuid.uuid4().hex[:8]}@example.com"
    deal_id = await gw.resolve_deal("email", email, None)  # the buyer wrote from it: a verified channel
    await gw.update_requirement(deal_id, RequirementPatch(product_text="foil containers"), AiRole.PRODUCT)
    assert (await gw.deal_context(deal_id)).stage is DealStage.NEW  # nothing moves by itself with this
    auth.as_(Role.MANAGER, uuid.uuid4())
    deal = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert deal["next_stages"] == ["QUALIFIED", "LOST"]
    r = await _move(client, deal_id, "QUALIFIED")
    assert r.status_code == 200, r.text
    assert (r.json()["stage"], r.json()["qualification"]) == ("QUALIFIED", "basic")
    assert len(await outbox(databases, ev.DEAL_QUALIFIED, deal_id)) == 1


async def test_quotation_and_negotiation_need_the_quote(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await assign(databases, deal_id, SALES_ID)
    auth.as_(Role.SALES, SALES_ID)
    assert (await client.get(f"/v1/deals/{deal_id}")).json()["next_stages"] == ["LOST"]
    _refused(await _move(client, deal_id, "QUOTATION"), "needs_quote_sent")  # no quote sent
    assert await _stage(client, deal_id) == "QUALIFIED"

    assert (await client.post(f"/v1/deals/{deal_id}/quotes")).status_code == 201  # drafted, Approval 1 next
    deal = (await client.get(f"/v1/deals/{deal_id}")).json()  # #319 / #320: still QUALIFIED, with the badge
    assert (deal["stage"], deal["quotation_in_progress"]) == ("QUALIFIED", True)
    _refused(await _move(client, deal_id, "QUOTATION"), "needs_quote_sent")  # drafted is not sent

    await approve_and_send(databases, deps, deal_id, SARA)  # sent: QUOTATION by itself (#319)
    deal = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert (deal["stage"], deal["quotation_in_progress"]) == ("QUOTATION", False)
    assert deal["next_stages"] == ["NEGOTIATION", "LOST"]
    _refused(await _move(client, deal_id, "READY_TO_CLOSE"), "needs_final_quote")  # not the final quote
    r = await _move(client, deal_id, "NEGOTIATION", reason="buyer replied on the phone")
    assert r.status_code == 200 and r.json()["stage"] == "NEGOTIATION"
    r = await _move(client, deal_id, "QUOTATION")  # #327: no way back; a revised quote keeps NEGOTIATION
    assert r.status_code == 422


async def test_payment_and_won_have_their_own_actions(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """WON creates the order (and records the advance, #193): the stage button would skip both records. #321:
    no PAYMENT stage; a payment never moves the stage and a WON deal takes a later balance."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    async with databases.transaction(CRM) as s:  # §15.1: no advance before the final quote is out
        with pytest.raises(RuleViolation, match="READY_TO_CLOSE"):
            await orders.record_payment(s, deps, deal_id, Actor.user(SARA))
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    await approve_and_send(databases, deps, deal_id, SARA)  # Approval 2 -> READY_TO_CLOSE
    auth.as_(Role.SALES, SALES_ID)
    assert await _stage(client, deal_id) == "READY_TO_CLOSE"
    assert (await client.get(f"/v1/deals/{deal_id}")).json()["next_stages"] == ["NEGOTIATION", "LOST"]
    _refused(await _move(client, deal_id, "WON"), "own_action")
    assert (await client.post(f"/v1/deals/{deal_id}/payments", json={})).status_code == 201
    assert await _stage(client, deal_id) == "READY_TO_CLOSE"  # a payment never moves the stage
    advance = {"amount": "5000", "currency": "AED", "paid_on": str(deps.now().date())}
    assert (await client.post(f"/v1/deals/{deal_id}/won", json={"advance": advance})).status_code == 201
    assert await _stage(client, deal_id) == "WON"
    assert (
        await client.post(f"/v1/deals/{deal_id}/payments", json={"amount": "1000", "currency": "AED"})
    ).status_code == 201


async def test_the_buyer_reopening_the_price_still_moves_back(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """§7A.1 / §5: READY_TO_CLOSE -> NEGOTIATION when the buyer reopens the price stays a person's move."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    await approve_and_send(databases, deps, deal_id, SARA)
    auth.as_(Role.SALES, SALES_ID)
    r = await _move(client, deal_id, "NEGOTIATION", reason="buyer asks for a lower price")
    assert r.status_code == 200 and r.json()["stage"] == "NEGOTIATION"
    # the final quote is still the latest version: the buyer may go back to it
    assert r.json()["next_stages"] == ["READY_TO_CLOSE", "LOST"]


# ---------------------------------------------------------------- the same kind of hole elsewhere (WP-E28)
async def _sent_deal(databases: Databases, deps: CrmDeps) -> uuid.UUID:
    """A deal whose first quote passed Approval 1 and was sent: QUOTATION."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    await approve_and_send(databases, deps, deal_id, SARA)
    return deal_id


async def _final_deal(databases: Databases, deps: CrmDeps) -> uuid.UUID:
    """A deal whose final quote passed Approval 2: READY_TO_CLOSE."""
    deal_id = await _sent_deal(databases, deps)
    agreeing = CrmGatewayImpl(databases, deps)
    await agreeing.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await agreeing.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    await approve_and_send(databases, deps, deal_id, SARA)
    return deal_id


async def test_no_revision_after_the_final_quote_until_the_buyer_reopens_the_price(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """§5 / §7A.1: after Approval 2 the quote is not revised (before, it went to Approval 2 again and re-sent a
    final quote, even on a WON deal). Once the buyer reopens the price, a revision is a revision: Approval 1,
    and the deal stays in NEGOTIATION (#327, 16 Dec); the final quote comes again only when the buyer agrees
    (§5 step 9, §14.1)."""
    client, auth = api
    deal_id = await _final_deal(databases, deps)
    auth.as_(Role.SALES, SALES_ID)
    revise = f"/v1/deals/{deal_id}/quotes/revise"
    _refused(await client.post(revise, json={"delivery_place": "Dubai"}), "stage")
    assert (await _move(client, deal_id, "NEGOTIATION", reason="buyer reopens the price")).status_code == 200
    r = await client.post(revise, json={"delivery_place": "Dubai"})
    assert r.status_code == 201, r.text
    assert await _stage(client, deal_id) == "NEGOTIATION"  # #327: a revised quote keeps NEGOTIATION
    assert (await open_approval(databases, deal_id)).kind == "revision"  # Approval 1, not Approval 2


async def test_a_change_request_is_resolved_only_by_a_newer_version(
    databases: Databases, deps: CrmDeps
) -> None:
    """§13.4 "Resolved (new version sent)": the quote the buyer asked to change cannot answer the request."""
    deal_id = await _sent_deal(databases, deps)
    cr = await raise_delivery(databases, deps, deal_id)
    assert cr.quote_version_id is not None
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as refused:
            await change_requests.resolve(s, deps, cr.id, cr.quote_version_id, SARA)
    assert refused.value.extra["reason"] == "no_new_version"


async def test_the_managers_special_price_only_lowers_an_open_quote(
    databases: Databases, deps: CrmDeps
) -> None:
    """§12.2 rule 1: a special price never raises what the buyer was offered; none on a closed deal."""
    deal_id = await _sent_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        sent = await quotes.latest_version(s, deal_id)
        assert sent is not None
        offer = (await quotes.lines_of(s, sent.id))[0].unit_price
        with pytest.raises(RuleViolation) as refused:
            await negotiation.manager_offer(s, deps, deal_id, offer + D("0.01"), actor=Actor.user(MGR))
    assert refused.value.extra["reason"] == "above_offer"
    async with databases.transaction(CRM) as s:
        deal = await deal_svc.get_deal(s, deal_id, lock=True)
        await deal_svc.move_stage(
            s, deal, DealStage.LOST, Actor.user(MGR), now=deps.now(), lost_reason="budget"
        )
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as refused:
            await negotiation.manager_offer(s, deps, deal_id, offer - D("0.01"), actor=Actor.user(MGR))
    assert refused.value.extra["reason"] == "stage"


async def test_shipped_goes_without_a_tracking_number_and_no_date_is_in_the_future(
    databases: Databases, deps: CrmDeps
) -> None:
    """27 Dec (Hamthan): "tracking is not needed, no need of it"; a reference given is kept (§15.3)."""
    deal_id = await _final_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        await orders.record_payment(s, deps, deal_id, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        order = await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        await orders.update_order_status(s, deps, order.id, "ready", Actor.user(SARA))
    tomorrow = deps.now().date() + timedelta(days=1)
    async with databases.transaction(CRM) as s:
        with pytest.raises(RuleViolation) as refused:
            await orders.update_order_status(
                s, deps, order.id, "shipped", Actor.user(SARA), tracking_ref="BL-9", on_date=tomorrow
            )
    assert refused.value.extra["reason"] == "on_date"
    async with databases.transaction(CRM) as s:
        done = await orders.update_order_status(
            s, deps, order.id, "shipped", Actor.user(SARA), tracking_ref="  "
        )
        assert (done.status, done.tracking_ref) == ("shipped", None)
    async with databases.transaction(CRM) as s:
        done = await orders.update_order_status(
            s, deps, order.id, "delivered", Actor.user(SARA), tracking_ref="BL-9"
        )
        assert (done.status, done.tracking_ref) == ("delivered", "BL-9")


async def test_a_special_price_rejected_on_the_approval_screen_is_a_decline(
    databases: Databases, deps: CrmDeps
) -> None:
    """#101 / §12.2 rule 4: the buyer's below-minimum request is closed (the AI stops holding it), as with the
    "Decline" button. 28 Dec (decision 5): the AI tells the buyer at once; the manager's note stays with us."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent_deal(databases, deps)
    for _ in range(6):  # the ladder's steps first; below the floor with none left: the manager decides
        verdict = await gw.evaluate_counter(deal_id, D("0.15"), D(50_000), "whatsapp")
        if verdict.kind is CounterVerdictKind.NEEDS_MANAGER:
            break
    assert verdict.kind is CounterVerdictKind.NEEDS_MANAGER
    assert (await gw.deal_context(deal_id)).open_request == "special_price"
    edits = quotes.QuoteEdits(lines=(quotes.LineEdit(1, unit_price=D("0.20")),))
    async with databases.transaction(CRM) as s:  # the salesperson proposes a special price
        await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))
    special = await open_approval(databases, deal_id)
    assert special.kind == "special_price"
    async with databases.transaction(CRM) as s:
        await approvals.decide(s, deps, special.id, MGR, decision="reject", note="AED 0.23 is our best")
    assert (await gw.deal_context(deal_id)).open_request is None
    (told,) = await outbox(databases, ev.CHANGE_REQUEST_CLOSED, deal_id)
    assert (told["type"], told["status"], told["what"]) == (
        "price",
        "declined",
        "AED 0.15 per piece for 50,000 pcs",
    )
    assert told["decline_reason"] == "Our manager cannot give this price"
    async with databases.transaction(CRM) as s:
        kinds = (await s.execute(select(m.Task.kind).where(m.Task.deal_id == deal_id))).scalars().all()
        assert "tell_buyer_decline" not in kinds


async def test_the_managers_special_price_goes_to_the_buyer_at_once(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """#156 (decided 4 Dec): no salesperson approval; the CRM announces the price so the AI tells the buyer on
    their chat channel. Kept by the manager (resume_ai false), nothing is announced."""
    client, auth = api
    deal_id = await _sent_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        sent = await quotes.latest_version(s, deal_id)
        assert sent is not None
        line = (await quotes.lines_of(s, sent.id))[0]
    auth.as_(Role.MANAGER, uuid.uuid4())
    kept = {"unit_price": str(line.unit_price - D("0.02")), "resume_ai": False}
    assert (await client.post(f"/v1/deals/{deal_id}/offer", json=kept)).status_code == 204
    assert await outbox(databases, ev.SPECIAL_PRICE_SET, deal_id) == []
    price = line.unit_price - D("0.03")  # below the kept one: a special price only lowers the offer
    r = await client.post(f"/v1/deals/{deal_id}/offer", json={"unit_price": str(price)})
    assert r.status_code == 204, r.text
    (told,) = await outbox(databases, ev.SPECIAL_PRICE_SET, deal_id)
    assert (D(told["unit_price"]), told["currency"], D(told["quantity"])) == (
        price,
        sent.currency,
        line.quantity,
    )


# ---------------------------------------------------------------- 4 Dec SRS review: pricing (WP-E31)
async def test_no_negotiation_after_the_final_quote(databases: Databases, deps: CrmDeps) -> None:
    """§5 / §7A.1: after Approval 2 a ladder step or a second final quote would supersede the approved final;
    the salesperson reopens the price by moving the deal back to NEGOTIATION."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _final_deal(databases, deps)
    with pytest.raises(RuleViolation) as refused:
        await gw.evaluate_counter(deal_id, D("0.22"), None, "whatsapp")
    assert refused.value.extra["reason"] == "stage"
    with pytest.raises(RuleViolation):
        await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)


async def test_an_accepted_larger_quantity_is_the_final_quotes_quantity(
    databases: Databases, deps: CrmDeps
) -> None:
    """§12.3 / §14.2: the AI confirms the quantity the CRM's answer is for, and the final is drafted with it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent_deal(databases, deps)  # 50,000 x AED 0.25 (the 50,000+ tier)
    verdict = await gw.evaluate_counter(deal_id, D("0.25"), D(70_000), "whatsapp")
    assert (verdict.kind, verdict.quantity) == (CounterVerdictKind.ACCEPT, D(70_000))
    await gw.read_back_terms(deal_id, AiRole.DEAL_CLOSER)  # 19 Dec: confirm twice
    await gw.mark_agreed(deal_id, AiRole.DEAL_CLOSER)
    async with databases.transaction(CRM) as s:
        final = await quotes.latest_version(s, deal_id)
        assert final is not None and final.kind == "final"
        (line,) = await quotes.lines_of(s, final.id)
    assert (line.quantity, line.unit_price, line.line_total) == (D(70_000), D("0.25"), D("17500.0000"))


async def test_a_quantity_in_another_tier_gets_that_tiers_list_price(
    databases: Databases, deps: CrmDeps
) -> None:
    """§12.2 rule 5: "the new tier's list price applies" (before: 10,000 x 0.28 -> 50,000 x 0.28)."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw, qty=10_000)
    await assign(databases, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    await approve_and_send(databases, deps, deal_id, SARA)
    edits = quotes.QuoteEdits(lines=(quotes.LineEdit(1, quantity=D(50_000)),))
    async with databases.transaction(CRM) as s:
        v2 = await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))
        (line,) = await quotes.lines_of(s, v2.id)
    assert (line.quantity, line.unit_price) == (D(50_000), D("0.25"))
    typed = quotes.QuoteEdits(lines=(quotes.LineEdit(1, quantity=D(50_000), unit_price=D("0.28")),))
    async with databases.transaction(CRM) as s:  # above the new tier's list price: refused
        with pytest.raises(RuleViolation, match="list price"):
            await quotes.revise_quote(s, deps, deal_id, typed, Actor.user(SARA))
