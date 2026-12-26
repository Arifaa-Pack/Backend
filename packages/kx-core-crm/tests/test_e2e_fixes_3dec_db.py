"""3 Dec: the CRM fixes planned from the 2 Dec end-to-end test (docs/handoff/E2E_TEST_REPORT.md).

* WP-E6 (CRM-10, #103): a deal entered by hand gets its first quote like an AI deal.
* WP-E13 (CRM-09, #138): when the AI does not make the final quote, the staff are alerted and make it.
* WP-E8 (CRM-04): "buyer not reached" and "unclear stop" tasks reach the inbox; "Done" closes them.
* WP-E9 (CRM-03, -15, -16, -17): carton and brand figures on quote lines, the company on the contact, the
  sent PDF, no payment terms on v1 quotes, the team mobile on the letterhead.
"""

from __future__ import annotations

import dataclasses
import uuid
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import LIST_PRODUCT_ID, LIST_SKU, SALES2_ID, SALES_ID, FakeUploader, new_phone
from sqlalchemy import select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox
from test_price_list_db import list_deal

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import DealQualified, MessageReceived, make_event
from kx.core.settings import LogicalDb
from kx.crm import jobs as crm_jobs
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.contacts import phone
from kx.crm.deals import service as deals
from kx.crm.deals import takeover
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
Api = tuple[httpx.AsyncClient, Auth]


async def qualified_event(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID) -> None:
    """What the outbox relay does with `deal.qualified.v1`."""
    async with dbs.transaction(CRM) as s:
        deal = await s.get(m.Deal, deal_id)
        assert deal is not None
        payload = DealQualified(deal_ref=deal_id, contact_ref=deal.primary_contact_id)
    event = make_event(ev.DEAL_QUALIFIED, "deal", deal_id, payload)
    async with dbs.transaction(CRM) as s:
        await crm_jobs.on_deal_qualified(s, deps, event)


async def buyer_writes(dbs: Databases, deps: CrmDeps, deal_id: uuid.UUID, text: str) -> None:
    event = make_event(
        ev.MESSAGE_RECEIVED,
        "inbound_message",
        uuid.uuid4(),
        MessageReceived(
            message_ref=uuid.uuid4(),
            thread_ref=uuid.uuid4(),
            channel="whatsapp",
            from_address_hash="x" * 64,
            contact_ref=None,
            deal_ref=deal_id,
            text=text,
            received_at=deps.now(),
            provider_message_id=f"wamid.{uuid.uuid4().hex}",
        ),
    )
    async with dbs.transaction(CRM) as s:
        await crm_jobs.on_message_received(s, deps, event)


async def versions(dbs: Databases, deal_id: uuid.UUID) -> list[m.QuoteVersion]:
    async with dbs.transaction(CRM) as s:
        stmt = (
            select(m.QuoteVersion)
            .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
            .where(m.Quote.deal_id == deal_id)
            .order_by(m.QuoteVersion.version_no)
        )
        return list((await s.execute(stmt)).scalars())


async def open_tasks(dbs: Databases, deal_id: uuid.UUID, kind: str) -> list[m.Task]:
    async with dbs.transaction(CRM) as s:
        stmt = select(m.Task).where(m.Task.deal_id == deal_id, m.Task.kind == kind, m.Task.status == "open")
        return list((await s.execute(stmt)).scalars())


async def inbox_of(client: httpx.AsyncClient, deal_id: uuid.UUID) -> list[dict[str, Any]]:
    return [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]


# ---------------------------------------------------------------- WP-E6: a manual deal is quoted too
async def test_a_manual_deal_with_a_full_requirement_gets_its_first_quote(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    body = {
        "product_text": "750 ml containers with lids",
        "product_sku": LIST_SKU,
        "quantity": "50000",
        "delivery_country": "AE",
        "phone": new_phone(),
        "name": "Walk-in buyer",
    }
    r = await client.post("/v1/deals", json=body)
    assert r.status_code == 201, r.text
    deal_id = uuid.UUID(r.json()["id"])
    await qualified_event(databases, deps, deal_id)
    drafted = await versions(databases, deal_id)
    assert len(drafted) == 1  # the automatic quotation, waiting for Sara's approval 1
    await qualified_event(databases, deps, deal_id)  # a second event (a replay) does not draft again
    assert len(await versions(databases, deal_id)) == 1


async def test_a_manual_deal_without_a_catalogue_item_asks_a_person_to_price_it(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    body = {
        "product_text": "printed pizza boxes",
        "phone": new_phone(),
        "name": "Walk-in buyer",
    }  # #103: a name
    r = await client.post("/v1/deals", json=body)
    assert r.status_code == 201, r.text
    deal_id = uuid.UUID(r.json()["id"])
    await qualified_event(databases, deps, deal_id)
    assert await versions(databases, deal_id) == []
    assert len(await open_tasks(databases, deal_id, "pricing_needed")) == 1


async def test_an_ai_deal_is_drafted_at_full_qualification_once(databases: Databases, deps: CrmDeps) -> None:
    """#246 (16 Dec): an AI deal gets its first quote as soon as it is fully qualified, with no price word
    from the buyer; it waits for Approval 1 as usual. The AI's own request in the same turn, and a replayed
    event, find the version waiting and never draft a second one (both take the deal row first)."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await qualified_event(databases, deps, deal_id)
    drafted = await versions(databases, deal_id)
    assert [(v.version_no, v.status) for v in drafted] == [(1, "pending_approval")]
    await gw.request_quote(deal_id, AiRole.QUOTATION)  # the AI's request_quote after try_qualify
    await qualified_event(databases, deps, deal_id)  # a replay
    assert [v.id for v in await versions(databases, deal_id)] == [drafted[0].id]
    # D9: the AI's line from quote.submitted is stored once; a redelivered event never replaces it
    await gw.set_cover_note(deal_id, "Tell us about regular orders.", AiRole.QUOTATION)
    await gw.set_cover_note(deal_id, "Another line.", AiRole.QUOTATION)
    assert [v.cover_note for v in await versions(databases, deal_id)] == ["Tell us about regular orders."]


async def test_an_ai_deal_quoted_by_the_ai_first_is_not_drafted_again(
    databases: Databases, deps: CrmDeps
) -> None:
    """The other order of the same race: the AI's request_quote drafted first; the event then drafts nothing."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    await qualified_event(databases, deps, deal_id)
    assert len(await versions(databases, deal_id)) == 1


# ---------------------------------------------------------------- WP-E13: staff make the final quote
async def test_staff_make_the_final_quote_only_after_a_sent_quote(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)
    url = f"/v1/deals/{deal_id}/final-quote"
    auth.as_(Role.SALES, SALES_ID)
    early = await client.post(url, json={})
    assert early.status_code == 422 and early.json()["reason"] == "quote_not_sent"
    await approve_and_send(databases, deps, deal_id, SARA)
    auth.as_(Role.ADMIN, uuid.uuid4())
    assert (await client.post(url)).status_code == 403  # Admin / IT does not work on deals
    auth.as_(Role.SALES, SALES2_ID)
    assert (await client.post(url)).status_code == 403  # Ravi: not his deal
    auth.as_(Role.SALES, SALES_ID)
    made = await client.post(url, json={"note": "agreed on the phone"})
    assert made.status_code == 200, made.text
    assert made.json()["kind"] == "final"
    again = await client.post(url)  # a double click returns the same final version
    assert again.status_code == 200 and again.json()["id"] == made.json()["id"]
    async with databases.transaction(CRM) as s:
        summaries = list(
            (
                await s.execute(
                    select(m.TimelineEvent.summary).where(
                        m.TimelineEvent.deal_id == deal_id, m.TimelineEvent.kind == "final_quote"
                    )
                )
            ).scalars()
        )
    assert len(summaries) == 1 and "staff fallback" in summaries[0] and "agreed on the phone" in summaries[0]


async def test_a_buyer_the_ai_does_not_answer_after_a_sent_quote_alerts_the_salesperson(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    await buyer_writes(databases, deps, deal_id, "Thanks, let me check")  # the AI answers this one
    assert await open_tasks(databases, deal_id, "final_quote_needed") == []
    async with databases.transaction(CRM) as s:  # Sara takes WhatsApp over: the AI is quiet there
        deal = await deals.get_deal(s, deal_id, lock=True)
        await takeover.take_over(s, deal, ("whatsapp",), Actor.user(SARA), "manual", now=deps.now())
    await buyer_writes(databases, deps, deal_id, "OK, we accept the price")
    await buyer_writes(databases, deps, deal_id, "please send the invoice")  # chatty: still one task
    tasks = await open_tasks(databases, deal_id, "final_quote_needed")
    assert len(tasks) == 1 and tasks[0].payload["reason"] == "taken_over"
    notices = [
        n for n in await outbox(databases, ev.STAFF_NOTICE, deal_id) if "final-quote-needed" in n["key"]
    ]
    assert len(notices) == 1
    auth.as_(Role.SALES, SALES_ID)
    assert [i["kind"] for i in await inbox_of(client, deal_id)].count("final_quote_needed") == 1
    assert (await client.post(f"/v1/deals/{deal_id}/final-quote")).status_code == 200
    assert await open_tasks(databases, deal_id, "final_quote_needed") == []  # the final version closed it


# ---------------------------------------------------------------- WP-E8: inbox tasks and "Done"
async def test_buyer_not_reached_is_one_inbox_task_that_closes_when_the_number_answers(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)

    async def number(status: str, *reasons: tuple[str, phone.Severity]) -> None:
        """The buyer's number in `status`, and the salesperson told each (reason, severity)."""
        async with databases.transaction(CRM) as s:
            deal = await deals.get_deal(s, deal_id)
            await s.execute(
                update(m.Contact).where(m.Contact.id == deal.primary_contact_id).values(phone_status=status)
            )
            for reason, severity in reasons:
                await phone.tell_salesperson(s, deal, reason, severity=severity)

    async def signal(name: phone.Signal) -> None:
        async with databases.transaction(CRM) as s:
            deal = await deals.get_deal(s, deal_id)
            contact = await s.get(m.Contact, deal.primary_contact_id)
            assert contact is not None
            await phone.apply_signal(s, contact, name, deps.now())

    async def unreached() -> list[dict[str, Any]]:
        return [i for i in await inbox_of(client, deal_id) if i["kind"] == "phone_unreached"]

    auth.as_(Role.SALES, SALES_ID)
    await number(
        "unknown",
        ("the quote was not sent: no WhatsApp number", "held"),
        ("the WhatsApp number is not confirmed; the quote was sent there", "warning"),
    )
    items = await unreached()
    assert len(items) == 1 and "the quote was not sent" in items[0]["title"]  # the stronger reason stays
    await signal("delivered")  # the number works now
    assert await unreached() == []
    # "Not confirmed" stays while the number only takes deliveries; the buyer's own answer clears it.
    await number("unknown", ("the WhatsApp number is not confirmed; the quote was sent there", "warning"))
    await signal("delivered")
    assert len(await unreached()) == 1
    await signal("reply")
    assert await unreached() == []


async def test_done_closes_a_task_for_its_people_only(api: Api, databases: Databases, deps: CrmDeps) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        await phone.tell_salesperson(s, await deals.get_deal(s, deal_id), "no answer on the phone")
        priced = m.Task(deal_id=deal_id, kind="pricing_needed", assigned_user_id=SALES_ID, payload={})
        s.add(priced)
        await s.flush()
        priced_id = priced.id
    (task,) = await open_tasks(databases, deal_id, "phone_unreached")
    done = f"/v1/tasks/{task.id}/done"
    auth.as_(Role.SALES, SALES2_ID)
    assert (await client.post(done)).status_code == 403
    auth.as_(Role.ADMIN, uuid.uuid4())
    assert (await client.post(done)).status_code == 403
    auth.as_(Role.SALES, SALES_ID)
    first = await client.post(done)
    assert first.status_code == 200 and first.json()["status"] == "done"
    assert (await client.post(done)).json()["status"] == "done"  # idempotent
    refused = await client.post(f"/v1/tasks/{priced_id}/done")
    assert refused.status_code == 422 and refused.json()["reason"] == "closes_itself"


# ---------------------------------------------------------------- WP-E9: data the CRM screens need
async def test_quote_lines_carry_cartons_and_brand_and_no_payment_terms(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """#362: the shared item's price list is per piece here (as before 26 Dec), so the 100 units of 500 the
    deal counts are quoted as 50,000 pcs and the screen works the units out from the item's pack. The item
    is put back after, for the later files."""
    client, auth = api
    async with databases.transaction(CRM) as s:
        product = await s.get(m.Product, LIST_PRODUCT_ID)
        assert product is not None
        before = (product.carton_qty, product.brand, product.moq)
        product.carton_qty, product.brand, product.moq = 500, "ARF", 10  # the MOQ counts units (#362)
    try:
        deal_id = await sara_deal(databases, deps)
        (version,) = await versions(databases, deal_id)
        assert version.payment_terms_text is None  # #7: never on a v1 quote
        auth.as_(Role.SALES, SALES_ID)
        body = (await client.get(f"/v1/quote-versions/{version.id}")).json()
        (line,) = body["lines"]
        assert (line["brand"], line["carton_qty"], D(line["cartons"])) == ("ARF", 500, D(100))
        assert D(line["carton_price"]) == D(line["unit_price"]) * 500
        assert (line["priced_per_unit"], D(line["pieces"])) == (False, D(50_000))
    finally:
        async with databases.transaction(CRM) as s:
            await s.execute(
                update(m.Product)
                .where(m.Product.id == LIST_PRODUCT_ID)
                .values(carton_qty=before[0], brand=before[1], moq=before[2])
            )


async def test_staff_open_the_pdf_that_was_sent(
    api: Api, databases: Databases, deps: CrmDeps, uploader: FakeUploader
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)
    (version,) = await versions(databases, deal_id)
    auth.as_(Role.SALES, SALES_ID)
    url = f"/v1/quote-versions/{version.id}/pdf"
    assert (await client.get(url)).status_code == 404  # not sent yet: no PDF
    await approve_and_send(databases, deps, deal_id, SARA)
    (sent,) = await versions(databases, deal_id)
    assert sent.pdf_s3_key is not None
    r = await client.get(url)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.content == uploader.objects[sent.pdf_s3_key]  # the stored file, never a re-render
    auth.as_(Role.SALES, SALES2_ID)
    assert (await client.get(url)).status_code in (403, 404)  # not Ravi's deal


async def test_the_contact_carries_its_company(api: Api, databases: Databases, deps: CrmDeps) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)  # the buyer said "Gulf Catering"
    auth.as_(Role.SALES, SALES_ID)
    detail = (await client.get(f"/v1/deals/{deal_id}")).json()
    assert detail["contact"]["company"]["name"] == "Gulf Catering"
    contact = (await client.get(f"/v1/contacts/{detail['contact']['id']}")).json()
    assert contact["company"] == detail["contact"]["company"]


async def test_the_team_mobile_is_set_with_the_company_details(api: Api) -> None:
    client, _ = api  # the MD, with MFA
    r = await client.patch("/v1/company", json={"team_mobile": "+971 50 123 4567"})
    assert r.status_code == 200, r.text
    assert r.json()["printed"]["team_mobile"] == "+971 50 123 4567"
    bad = await client.patch("/v1/company", json={"team_mobile": "call Sara"})
    assert bad.status_code == 422


async def test_production_refuses_to_send_a_quote_with_a_placeholder_letterhead(
    databases: Databases, deps: CrmDeps
) -> None:
    """CRM-18: the test letterhead has no TRN, phone or e-mail. Local and staging send it; production does
    not, so a buyer never gets a quote with a missing or "REPLACE" TRN."""
    production = dataclasses.replace(deps, production=True)
    deal_id = await sara_deal(databases, production)
    with pytest.raises(RuleViolation) as refused:
        await approve_and_send(databases, production, deal_id, SARA)
    assert refused.value.extra["reason"] == "letterhead_incomplete"
    fields = refused.value.extra["fields"]
    assert isinstance(fields, list) and {"trn", "phone", "email"} <= set(fields)
