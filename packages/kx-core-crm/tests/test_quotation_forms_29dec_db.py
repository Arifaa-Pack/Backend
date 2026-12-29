"""29 Dec, the last review of the quotation forms (fix.md 17-19, 38, 44) on real Postgres: nobody saves over a change
they did not see, what a form says is what the enquiry says, no price below the minimum goes out without the manager,
no day behind us is printed, and a request about payment or samples is never closed by a quotation.

The §23 product of `test_price_list_db` (units of 500 pcs; 100 units and more AED 125.00, minimum 115.00)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import MGR_ID, SALES_ID, assign, complete, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_buyer_changes_db import CLOSER, _cards, _latest
from test_flow_db import MGR, SARA, approve_and_send, decide, open_approval, outbox
from test_price_list_db import AI, CRM, units_of_500  # noqa: F401 - the units fixture
from test_quotation_forms_28dec_db import _form, _refusal, _sent
from test_requests_29dec_db import _new_product

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ChangeField, ContactPatch, OrderChange, RequirementPatch
from kx.core.db import Databases
from kx.core.identity import new_id
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import offers
from kx.crm.quotes import service as quotes
from kx.crm.quotes.form import form_for
from kx.crm.quotes.order import order_now

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
Api = tuple[httpx.AsyncClient, Auth]
SARAS = Actor.user(SARA)
TODAY = datetime.now(UTC).date()


def _body(form: dict[str, Any], **said: Any) -> dict[str, Any]:
    """The Revise form as the screen sends it: everything it shows, and what it was opened with."""
    return {
        "base_version_id": form["version_id"],
        "order_key": form["order_key"],
        "lines": [{k: ln[k] for k in ("line_no", "quantity", "unit_price")} for ln in form["lines"]],
        **{k: form[k] or "" for k in ("delivery_time_text", "delivery_place", "cover_note", "buyer_note")},
        "incoterm": form["incoterm"],
        **said,
    }


async def _enquiry(dbs: Databases, deal_id: uuid.UUID) -> m.DealRequirement:
    async with dbs.transaction(CRM) as s:
        return (
            await s.execute(select(m.DealRequirement).where(m.DealRequirement.deal_id == deal_id).limit(1))
        ).scalar_one()


async def _deal_of(dbs: Databases, deps: CrmDeps, *skus: str) -> uuid.UUID:
    """Sara's deal with 10 units of each item, quoted from the price list and sent."""
    gw = CrmGatewayImpl(dbs, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    for n, sku in enumerate(skus):
        patch = RequirementPatch(
            product_sku=sku,
            units=D(10),
            delivery_country="AE",
            needed_by=date(2099, 1, 31),
            same_deal=n > 0 or None,
        )
        await gw.update_requirement(deal_id, patch, AI)
    await gw.set_contact(deal_id, ContactPatch(name="Ahmed", company="Gulf Catering"), AI)
    await complete(gw, deal_id)
    await assign(dbs, deal_id, SALES_ID)
    await gw.request_quote(deal_id, AI)
    await approve_and_send(dbs, deps, deal_id, SARA)
    return deal_id


# ---------------------------------------------------------------- nobody saves over a change they did not see
@pytest.mark.parametrize("sent", [False, True])
async def test_a_form_opened_before_the_buyers_change_is_refused(
    api: Api, databases: Databases, deps: CrmDeps, sent: bool
) -> None:
    """Sara opened Revise to add the freight; the buyer wrote "make it 150"; her form saved 100 again. The version
    that waits is rewritten in place, and one that was sent is not touched, so its id told her nothing."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await (_sent if sent else sara_deal)(databases, deps)
    form = await _form(client, deal_id)
    if sent:
        await gw.change_order(deal_id, OrderChange(quantity=D(150)), "make it 150 units", CLOSER)
    else:
        await gw.update_requirement(deal_id, RequirementPatch(units=D(150)), AI)
    now = await _form(client, deal_id)
    assert (now["version_id"], D(now["lines"][0]["quantity"])) == (form["version_id"], D(150))
    url = f"/v1/deals/{deal_id}/quotes/revise"
    assert _refusal(await client.post(url, json=_body(form, freight="90"))) == (409, "old_version")
    manual = {
        "base_version_id": form["version_id"],
        "order_key": form["order_key"],
        "lines": [{"description": "Container", "quantity": "100", "unit_price": "125.00"}],
    }
    assert _refusal(await client.post(f"/v1/deals/{deal_id}/quotes/manual", json=manual)) == (
        409,
        "old_version",
    )
    assert (await _enquiry(databases, deal_id)).quantity == D(150)
    done = await client.post(url, json=_body(now, freight="90"))
    assert done.status_code == 201, done.text
    again = await client.post(url, json=_body(now, freight="90"))  # a double click is no old copy
    assert (again.status_code, again.json()["unchanged"]) == (201, True)


async def test_the_quantity_typed_back_is_the_order_again(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The buyer said 150 in the chat; on the phone they agreed on the 100 of the quotation at another price. The
    quotation said 100, and the enquiry, the summary and the final quotation still said 150."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    await gw.change_order(deal_id, OrderChange(quantity=D(150)), "make it 150 units", CLOSER)
    form = await _form(client, deal_id)
    line = {"line_no": 1, "quantity": "100", "unit_price": "120.00"}
    done = await client.post(f"/v1/deals/{deal_id}/quotes/revise", json=_body(form, lines=[line]))
    assert done.status_code == 201, done.text
    assert (await _enquiry(databases, deal_id)).quantity == D(100)
    assert D((await _form(client, deal_id))["lines"][0]["quantity"]) == D(100)


# ---------------------------------------------------------------- the manager sees every price below the minimum
async def test_an_expired_quotation_is_revised_at_todays_prices(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """Quoted at 200 (minimum 195), expired, today's minimum 220: revised at 200 it asked nobody."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    sku = await _new_product(databases, price="200.00")
    deal_id = await _deal_of(databases, deps, sku)
    version, line = await _latest(databases, deal_id)
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.ProductPriceTier)
            .where(m.ProductPriceTier.product_id == line.product_id)
            .values(list_price=D("230.00"), min_price=D("220.00"))
        )
        over = TODAY - timedelta(days=2)
        await s.execute(
            update(m.QuoteVersion)
            .where(m.QuoteVersion.id == version.id)
            .values(status="expired", valid_until=over)
        )
    form = await _form(client, deal_id)
    (shown,) = form["lines"]
    assert (D(shown["unit_price"]), D(shown["quoted_price"])) == (
        D(230),
        D(200),
    )  # the old one stands beside it
    url = f"/v1/deals/{deal_id}/quotes/revise"
    old_price = [{"line_no": 1, "quantity": "10", "unit_price": "200.00"}]
    checked = await client.post(f"{url}/check", json=_body(form, lines=old_price))
    assert (checked.json()["needs_manager"], checked.json()["reason"]) == (True, "below_minimum")
    done = await client.post(url, json=_body(form, lines=old_price))
    assert done.json()["manager_step"]["state"] == "waiting"


async def test_the_managers_price_for_one_line_leaves_the_other_one_with_them(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The quotation waits for the manager because of line 2; they answer the buyer's price for line 1. It went
    straight to the salesperson, and nobody had decided line 2."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    first, second = [await _new_product(databases, price=p) for p in ("200.00", "300.00")]
    deal_id = await _deal_of(databases, deps, first, second)
    for words in ("AED 150 for the first one", "150, my final offer"):
        await gw.evaluate_counter(deal_id, D("150.00"), None, "telegram", words=words)
    (card,) = await _cards(databases, deal_id)
    async with databases.transaction(CRM) as s:
        edits = QuoteEdits(lines=(LineEdit(2, unit_price=D("250.00")),))
        version = await quotes.revise_quote(s, deps, deal_id, edits, SARAS)
    assert (await open_approval(databases, deal_id)).kind == "special_price"
    auth.as_(Role.MANAGER, MGR_ID)
    body = {"unit_price": "150", "quantity": "10", "accept": True}
    done = await client.post(f"/v1/change-requests/{card.id}/price", json=body)
    assert done.status_code == 200, done.text
    step = await open_approval(databases, deal_id)
    assert (step.quote_version_id, step.kind) == (version.id, "special_price")
    await decide(databases, deps, deal_id, MGR)  # line 2 is decided: now the salesperson
    assert (await open_approval(databases, deal_id)).kind != "special_price"


async def test_a_price_for_a_printed_box_is_none_of_the_foil(databases: Databases, deps: CrmDeps) -> None:
    deal_id = await _sent(databases, deps)
    version, line = await _latest(databases, deal_id)
    async with databases.transaction(CRM) as s:
        quote = await s.get(m.Quote, version.quote_id)
        assert quote is not None
        made = await quotes.manual_quote(
            s,
            deps,
            deal_id,
            [
                quotes.ManualLine(description="Printed box", quantity=D(5), unit_price=D(90), unit="pcs"),
                quotes.ManualLine(
                    description="Foil", quantity=D(100), unit_price=D(120), unit="pcs", product_id=line.product_id,
                    pieces_per_unit=500,
                ),
            ],
            delivery_time_text="By 31 January 2099",
            actor=SARAS,
        )  # fmt: skip
        s.add(
            m.NegotiationRound(
                id=new_id(),
                deal_id=deal_id,
                quote_version_id=made.id,
                round_no=1,
                channel="telegram",
                verdict="exception",
                offered_unit_price=D(90),
                offered_quantity=D(5),
            )
        )
        await s.flush()
        assert await offers.granted_on(s, deal_id, "AED", today=TODAY) == ()


# ---------------------------------------------------------------- a day behind us, and a detail taken off
@pytest.mark.parametrize("theirs", [True, False])
async def test_a_day_that_has_passed_is_not_printed_again(
    databases: Databases, deps: CrmDeps, theirs: bool
) -> None:
    """The buyer's own day, or one a salesperson typed as we write it: from the day after, no form fills it in and
    no summary says it."""
    day = TODAY + timedelta(days=2)
    said = f"By {day.day} {day:%B %Y}"
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    if theirs:
        await gw.update_requirement(deal_id, RequirementPatch(needed_by=day), AI)
    else:
        async with databases.transaction(CRM) as s:
            await quotes.revise_quote(s, deps, deal_id, QuoteEdits(delivery_time_text=said), SARAS)
    await approve_and_send(databases, deps, deal_id, SARA)
    for days, printed in ((0, said), (5, None)):
        then = datetime.now(UTC) + timedelta(days=days)
        at = replace(deps, clock=lambda then=then: then)
        async with databases.transaction(CRM) as s:
            deal = await s.get(m.Deal, deal_id)
            assert deal is not None
            assert (await form_for(s, at, deal)).delivery_time_text == printed
            assert (await order_now(s, at, deal)).delivery_time == printed


async def test_a_detail_taken_off_a_line_is_gone(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """The screen said "Product line saved", and the old date stayed."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await sara_deal(databases, deps)
    line = await _enquiry(databases, deal_id)
    url = f"/v1/deals/{deal_id}/requirements/{line.id}"
    done = await client.patch(url, json={"needed_by": None, "delivery_city": None})
    assert done.status_code == 200, done.text
    now = await _enquiry(databases, deal_id)
    assert (now.needed_by, now.delivery_city, now.delivery_country) == (None, None, "AE")
    assert (now.quantity, now.product_id) == (line.quantity, line.product_id)


# ---------------------------------------------------------------- payment terms and samples are answered
@pytest.mark.parametrize(
    ("kind", "field", "words"),
    [("payment", "payment_terms", "30 days credit?"), ("samples", "samples", "can you send 2 samples?")],
)
async def test_a_quotation_does_not_answer_payment_or_samples(
    api: Api, databases: Databases, deps: CrmDeps, kind: Any, field: str, words: str
) -> None:
    """Approving a revision closed "30 days credit?", the reminders stopped and the buyer heard nothing."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    fields = (ChangeField(field=field, requested=words),)
    cr_id = await gw.raise_change_request(deal_id, kind, words, fields, CLOSER)
    shown = (await client.get(f"/v1/change-requests/{cr_id}")).json()
    assert "revise" not in shown["actions"] and "answer" in shown["actions"]
    edits = {"lines": [{"line_no": 1, "unit_price": "120.00"}]}
    refused = await client.post(f"/v1/change-requests/{cr_id}/revise", json=edits)
    assert _refusal(refused) == (422, "question_needs_answer")
    done = await client.post(f"/v1/deals/{deal_id}/quotes/revise", json=edits)
    assert done.status_code == 201, done.text
    await approve_and_send(databases, deps, deal_id, SARA)
    assert [c.status for c in await _cards(databases, deal_id)] == ["open"]


# ---------------------------------------------------------------- the notes
async def test_the_notes_stay_where_they_were_written(api: Api, databases: Databases, deps: CrmDeps) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    url = f"/v1/deals/{deal_id}/quotes/revise"
    form = await _form(client, deal_id)
    body = _body(
        form, lines=[{"line_no": 1, "quantity": "100", "unit_price": "110.00"}], cover_note="",
        note="He buys 3 times a year.\nPlease agree.", buyer_note="Prices updated",
    )  # fmt: skip
    done = await client.post(url, json=body)
    assert done.status_code == 201, done.text
    alert = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert (
        "Note: He buys 3 times a year. Please agree." in alert["detail"]
    )  # the manager decides with the reason
    form = await _form(client, deal_id)
    assert (form["buyer_note"], form["cover_note"]) == ("Prices updated", None)

    async with databases.transaction(CRM) as s:  # the AI's own line comes a few seconds later
        await quotes.set_cover_note(s, deal_id, "Happy to talk it over!", Actor.ai(AiRole.QUOTATION))
    assert (await _form(client, deal_id))["cover_note"] is None
    again = await client.post(url, json=_body(form, freight="50"))
    assert (again.status_code, again.json()["change_summary"]) == (201, "Prices updated")


# ---------------------------------------------------------------- the final quotation after a refused revision
async def test_the_final_form_starts_from_the_quotation_the_buyer_has(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    async with databases.transaction(CRM) as s:
        edits = QuoteEdits(lines=(LineEdit(1, unit_price=D("117.00")),))
        await quotes.revise_quote(s, deps, deal_id, edits, SARAS)
    await decide(databases, deps, deal_id, SARA, "reject", "not at this price")
    r = await client.get(f"/v1/deals/{deal_id}/quotes/form", params={"final": True})
    assert r.status_code == 200, r.text
    final = r.json()
    assert (final["version_no"], D(final["lines"][0]["unit_price"])) == (1, D("125.00"))
    assert (await _form(client, deal_id))["version_no"] == 2  # Revise goes on from the refused one
