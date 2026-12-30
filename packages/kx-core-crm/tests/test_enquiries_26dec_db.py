"""26 Dec (Hamthan's picks) on real Postgres: how an enquiry is opened, corrected and counted.

#367 an enquiry without a product is hidden and closed after 30 days; #370 a correction changes the product on
the same enquiry; #372 cartons are counted by the item's own carton; #373 a past delivery date is refused."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from conftest import MGR_ID, Seed, new_phone
from sqlalchemy import func, select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_flow_db import MGR, SARA, approve_and_send
from test_price_list_db import list_deal
from test_units_and_cartons_db import _packed

from kx.core.auth import Role
from kx.core.contracts import (
    AiRole,
    ChangeField,
    ContactPatch,
    DealStage,
    RequirementPatch,
    RequirementView,
)
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deals import empty_deals, winback
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.LEAD_QUALIFICATION
FOIL_30 = RequirementPatch(product_text="Aluminium foil 31 cm", quantity=D(50), unit="rolls")


async def _open(gw: CrmGatewayImpl, first: RequirementPatch | None = None) -> uuid.UUID:
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    if first is not None:
        await gw.update_requirement(deal_id, first, AI)
    return deal_id


async def _line(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> RequirementView:
    (line,) = (await gw.deal_context(deal_id)).requirements
    return line


async def _refused(gw: CrmGatewayImpl, deal_id: uuid.UUID, patch: RequirementPatch) -> RuleViolation:
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(deal_id, patch, AI)
    return info.value


# ---------------------------------------------------------------- #370 a correction
async def test_a_correction_keeps_the_same_enquiry(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, FOIL_30)
    line = await _line(gw, deal_id)
    fix = RequirementPatch(
        requirement_id=line.requirement_id, product_text="Aluminium foil 47 cm", corrects=True
    )
    await gw.update_requirement(deal_id, fix, AI)
    now = await _line(gw, deal_id)
    assert (now.requirement_id, now.product_text, now.quantity) == (
        line.requirement_id,
        "Aluminium foil 47 cm",
        D(50),
    )
    ctx = await gw.deal_context(deal_id)
    assert ctx.other_open_deals == ()  # no second enquiry, so no orphan either
    async with databases.transaction(CRM) as s:
        lines = await s.execute(
            select(m.TimelineEvent.summary).where(
                m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == "requirement"
            )
        )
        assert any(
            "The buyer corrected the product: Aluminium foil 47 cm x 50 rolls instead of Aluminium foil 31 cm"
            in text
            for text in lines.scalars()
        )


async def test_a_correction_without_the_flag_still_asks_the_ai(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """The AI has to say which of the two it is; nothing is guessed from the words (#301)."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, RequirementPatch(product_text="98325 aluminium container", quantity=D(20000)))
    other = RequirementPatch(product_text="98345 aluminium container")
    assert (await _refused(gw, deal_id, other)).extra["reason"] == "new_product"
    await gw.update_requirement(deal_id, other.model_copy(update={"corrects": True}), AI)  # the only line
    assert (await _line(gw, deal_id)).product_text == "98345 aluminium container"


async def test_a_corrected_item_is_matched_and_counted_again(
    databases: Databases, seed: Seed, deps: CrmDeps, price_list: str
) -> None:
    """The matched catalogue item goes with the wrong product: before, only the words changed and the
    quotation would have priced the first item. The pieces stay, counted in the new item's units."""
    await _packed(databases, seed.product_sku, "1*1000 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, RequirementPatch(product_sku=seed.product_sku, units=D(8)))
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="another container, 750 ml", corrects=True), AI
    )
    line = await _line(gw, deal_id)
    assert (line.product_sku, line.product_text) == (None, "another container, 750 ml")
    assert (line.quantity, line.unit, line.pieces_per_unit) == (D(8000), "pcs", 1)
    await gw.update_requirement(
        deal_id, RequirementPatch(requirement_id=line.requirement_id, product_sku=price_list), AI
    )
    line = await _line(gw, deal_id)
    assert (line.product_sku, line.quantity) == (price_list, D(8000))


async def test_a_correction_goes_into_the_quotation_that_waits_but_not_a_sent_one(
    databases: Databases, seed: Seed, deps: CrmDeps, price_list: str
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    line = await _line(gw, deal_id)
    fix = RequirementPatch(
        requirement_id=line.requirement_id, product_text="a tray we do not make yet", corrects=True
    )
    async with databases.transaction(CRM) as s:
        first = await s.scalar(
            select(m.QuoteVersion)
            .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
            .where(m.Quote.deal_id == deal_id)
        )
        assert first is not None and first.status == "pending_approval"
    await gw.update_requirement(deal_id, fix, AI)  # no list price: a person prices it, the draft is gone
    async with databases.transaction(CRM) as s:
        again = await s.get(m.QuoteVersion, first.id)
        assert again is not None and again.status == "superseded"

    sent = await list_deal(gw)
    await gw.request_quote(sent, AiRole.QUOTATION)
    await approve_and_send(databases, deps, sent, MGR)
    fix = fix.model_copy(update={"requirement_id": (await _line(gw, sent)).requirement_id})
    assert (await _refused(gw, sent, fix)).extra["reason"] == "quote_sent"


async def test_a_deleted_line_takes_its_waiting_quotation_with_it(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps, price_list: str
) -> None:
    """#368: before, the draft stayed for approval after staff deleted the product it is for."""
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    more = {"product_sku": price_list, "quantity": "20000", "unit": "pcs"}
    assert (await client.post(f"/v1/deals/{deal_id}/requirements", json=more)).status_code == 201
    first, second = [r.requirement_id for r in (await gw.deal_context(deal_id)).requirements]
    await gw.request_quote(deal_id, AiRole.QUOTATION)

    async def waiting() -> list[int]:
        """The number of lines on each version that waits for approval."""
        async with databases.transaction(CRM) as s:
            lines = select(func.count()).where(m.QuoteLine.quote_version_id == m.QuoteVersion.id)
            rows = await s.execute(
                select(lines.scalar_subquery())
                .select_from(m.QuoteVersion)
                .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                .where(m.Quote.deal_id == deal_id, m.QuoteVersion.status == "pending_approval")
            )
            return list(rows.scalars())

    assert await waiting() == [2]
    assert (await client.delete(f"/v1/deals/{deal_id}/requirements/{second}")).status_code == 200
    assert await waiting() == [1]
    assert (await client.post(f"/v1/deleted/requirement/{second}/restore")).status_code == 200
    assert await waiting() == [2]
    for line in (first, second):
        assert (await client.delete(f"/v1/deals/{deal_id}/requirements/{line}")).status_code == 200
    assert await waiting() == []


# ---------------------------------------------------------------- #372 cartons
async def test_cartons_are_counted_by_the_items_own_carton(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*400 PCS", units_per_carton=2)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, RequirementPatch(product_sku=seed.product_sku))
    await gw.update_requirement(deal_id, RequirementPatch(quantity=D("2.5"), unit="cartons"), AI)
    line = await _line(gw, deal_id)
    assert (line.units, line.quantity) == (D(5), D(2000))  # before: 3 units (a carton read as one unit)


async def test_cartons_without_a_carton_unknown_are_asked_about(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    await _packed(databases, seed.product_sku, "1*400 PCS")
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, RequirementPatch(product_sku=seed.product_sku))
    cartons = RequirementPatch(quantity=D(3), unit="cartons")
    refused = (await _refused(gw, deal_id, cartons)).extra
    # the AI's one question names what a unit holds: "do you mean 3 units (1,200 pcs)?"
    assert (refused["reason"], refused["unit"], refused["pieces_per_unit"]) == ("carton_unknown", "pcs", 400)
    # an item not matched yet keeps the buyer's words, and is counted once it is matched
    loose = await _open(gw, RequirementPatch(product_text="a container", quantity=D(3), unit="cartons"))
    assert ((await _line(gw, loose)).quantity, (await _line(gw, loose)).unit) == (D(3), "cartons")
    await _packed(databases, seed.product_sku, "1*400 PCS", units_per_carton=2)
    match = RequirementPatch(
        requirement_id=(await _line(gw, loose)).requirement_id, product_sku=seed.product_sku
    )
    await gw.update_requirement(loose, match, AI)
    assert (await _line(gw, loose)).units == D(6)


# ---------------------------------------------------------------- #373 dates
async def test_a_past_delivery_date_is_refused_for_everyone(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _open(gw, FOIL_30)
    bad = await _refused(gw, deal_id, RequirementPatch(needed_by=date(2025, 1, 1)))
    assert bad.extra["reason"] == "past_date" and "1 January 2025 has already passed" in bad.detail
    soon = datetime.now(UTC).date() + timedelta(days=20)
    await gw.update_requirement(deal_id, RequirementPatch(needed_by=soon), AI)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        (line,) = await deals.requirements_of(s, deal_id)
        with pytest.raises(RuleViolation):
            await deals.patch_requirement(
                s, deal, RequirementPatch(needed_by=date(2025, 1, 1)), Actor.user(SARA)
            )
        line.needed_by = date(2025, 1, 1)  # a date that passed since: the staff form sends it back as it is
        await s.flush()
        await deals.patch_requirement(
            s, deal, RequirementPatch(needed_by=date(2025, 1, 1), delivery_city="Dubai"), Actor.user(SARA)
        )
        assert line.delivery_city == "Dubai"


# ---------------------------------------------------------------- a returning buyer with several products
@pytest.mark.parametrize("known_by", ["phone", "telegram"])
async def test_every_enquiry_of_the_visit_goes_with_the_recognised_buyer(
    databases: Databases, seed: Seed, deps: CrmDeps, known_by: str
) -> None:
    """27 Dec: a returning buyer named three products (#371: three enquiries) and then proved who they are. Only
    the last enquiry moved to them; the two others stayed on an empty visitor nobody could reach. 28 Dec: the
    proof is a message from the phone they typed, or their yes on Telegram; typing alone moves nothing."""
    gw, phone, chat = CrmGatewayImpl(databases, deps), new_phone(), str(uuid.uuid4().int)[:10]
    if known_by == "phone":
        old = await gw.resolve_deal("whatsapp", phone, None)
    else:
        old = await gw.resolve_deal("telegram", chat, None)
    await gw.update_requirement(old, FOIL_30, AI)
    visitor = uuid.uuid4()
    first = await gw.resolve_deal("web_chat", None, visitor)
    await gw.update_requirement(first, RequirementPatch(product_text="98325 container", quantity=D(10)), AI)
    others = [
        await gw.open_deal(first, RequirementPatch(product_text=text, quantity=D(5)), AI)
        for text in ("8389 container", "baking paper")
    ]
    if known_by == "phone":
        await gw.set_contact(first, ContactPatch(phone=phone), AI)
        async with databases.transaction(CRM) as s:
            assert (await deals.get_deal(s, first)).primary_contact_id != (
                await deals.get_deal(s, old)
            ).primary_contact_id
        await gw.resolve_deal("whatsapp", phone, None, current=old)  # they write from it
    else:
        assert (await gw.link_telegram(first, chat, AI)).ask_known
        assert await gw.answer_known(first, "yes", AI)
    async with databases.transaction(CRM) as s:
        buyer = (await deals.get_deal(s, old)).primary_contact_id
        assert {(await deals.get_deal(s, d)).primary_contact_id for d in (first, *others)} == {buyer}
    listed = {o.products for o in (await gw.deal_context(first)).other_open_deals}
    assert any("8389" in p for p in listed) and any("baking paper" in p for p in listed)
    number = (await gw.deal_context(others[0])).number
    assert await gw.other_deal(first, number) == others[0]  # the AI can go to it again
    # the website chat goes on with its own three, and hears nothing of the buyer's older one
    site = gw.for_visit(visitor)
    seen = {o.products for o in (await site.deal_context(first)).other_open_deals}
    assert len(seen) == 2 and not any("foil" in p.lower() for p in seen)
    assert await gw.resolve_deal("web_chat", None, visitor, current=others[1]) == others[1]


# ---------------------------------------------------------------- #367 enquiries without a product
async def test_an_enquiry_without_a_product_is_not_on_the_board(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    gw = CrmGatewayImpl(databases, deps)
    hello = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    number = (await gw.deal_context(hello)).number
    counted = (await client.get("/v1/dashboard/summary")).json()["deals_by_stage"].get("NEW", 0)

    async def listed(**params: str) -> bool:
        rows = (await client.get("/v1/deals", params={"limit": "100", **params})).json()["items"]
        return str(hello) in [r["id"] for r in rows]

    assert not await listed() and await listed(visits="true") and await listed(q=number)
    cards = (await client.get("/v1/deals/buyers", params={"limit": "100"})).json()["items"]
    assert str(hello) not in [d["id"] for c in cards for d in c["deals"]]
    # 27 Dec: the Visitors list shows what they wrote last (there is no name and no product to show)
    for direction, text in (("in", "hi"), ("in", "do you ship to Oman?"), ("out", "Yes! What do you need?")):
        await gw.record_message(hello, direction, "web_chat", text, AI)
    visits = (await client.get("/v1/deals", params={"limit": "100", "visits": "true"})).json()["items"]
    (row,) = [r for r in visits if r["id"] == str(hello)]
    assert (row["last_message"], row["messages"]) == ("do you ship to Oman?", 2) and row["last_message_at"]
    await gw.update_requirement(hello, FOIL_30, AI)  # now it is an enquiry
    assert await listed() and not await listed(visits="true")
    after = (await client.get("/v1/dashboard/summary")).json()["deals_by_stage"]["NEW"]
    assert after == counted + 1


async def test_a_buyer_who_asks_for_a_person_is_on_the_board_without_a_product(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.pause_ai(deal_id, "human_requested", AI)
    question = await gw.resolve_deal("web_chat", None, uuid.uuid4())  # 27 Dec: only our answer is missing
    asked = ChangeField(field="question", requested="Do you hold ISO 22000?")
    await gw.raise_change_request(question, "question", asked.requested, (asked,), AI)
    rows = (await client.get("/v1/deals", params={"limit": "100"})).json()["items"]
    assert {str(deal_id), str(question)} <= {r["id"] for r in rows}


async def test_empty_enquiries_close_after_30_quiet_days(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    hello = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    named = await _open(gw, FOIL_30)
    fresh = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    form = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    asked = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.pause_ai(asked, "human_requested", AI)
    card = await gw.resolve_deal("web_chat", None, uuid.uuid4())  # its question still waits for our answer
    words = ChangeField(field="question", requested="Do you hold ISO 22000?")
    await gw.raise_change_request(card, "question", words.requested, (words,), AI)
    await gw.set_contact(form, ContactPatch(name="Omar"), AI)
    named_only = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.set_contact(named_only, ContactPatch(name="Huda"), AI)
    old = datetime.now(UTC) - timedelta(days=31)
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Deal).where(m.Deal.id == form).values(source="web_form"))
        for deal_id in (hello, named, form, asked, card, named_only):
            await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(created_at=old))
            await s.execute(update(m.TimelineEvent).where(m.TimelineEvent.deal_id == deal_id).values(at=old))
        assert await empty_deals.close_empty(s, deps) >= 1
    async with databases.transaction(CRM) as s:
        kept = (named, fresh, form, asked, card)
        stages = {i: (await deals.get_deal(s, i)).stage for i in (hello, *kept)}
        assert stages == {hello: "LOST", **dict.fromkeys(kept, "NEW")}
        assert (await deals.get_deal(s, named_only)).stage == "LOST"  # 27 Dec: a name alone asks for nothing
        # nothing to win back three days later, and the visitor who returns gets a new one
        later = replace(deps, clock=lambda: datetime.now(UTC) + timedelta(days=4))
        await winback.propose(s, later)
        tasks = await s.execute(select(m.Task.id).where(m.Task.deal_id == hello))
        assert tasks.first() is None
    assert (await gw.deal_context(hello)).stage is DealStage.LOST
