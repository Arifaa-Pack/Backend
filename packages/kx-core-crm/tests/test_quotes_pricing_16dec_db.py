"""Step 11 of the 16 Dec build plan (WP-H12b, Hamthan's 15-16 Dec decisions): quotes and pricing.

* #218 / #214: the deal's quotes page carries each version's lines, its approval with the names, and when
  and where it was sent; approvals name the people beside their ids.
* #192 / #197: an edited tier that overlaps another names that tier.
* #212 / #210: the price-list upload is previewed first (old and new price, the quotes it would expire); bad
  rows answer 422 with every row; a big price move needs an extra confirm.
* #322: the salesperson adds the freight as its own line; the AI sees it apart from the products.
* #148: "here and by email": the same approved quotation also goes by email, with its own grant.
* #206: a quote that cannot be made names its line and cause, and the manager hears of a catalogue gap.
"""

from __future__ import annotations

import io
import uuid
from decimal import Decimal as D

import httpx
import pytest
from conftest import LIST_CATEGORY, LIST_PRODUCT_ID, LIST_SKU, MGR_ID, SALES_ID, assign
from openpyxl import Workbook  # type: ignore[import-untyped]
from sqlalchemy import func, select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_flow_db import SARA, approve_and_send, outbox
from test_price_list_db import list_deal

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch
from kx.core.db import Databases
from kx.core.identity import new_id
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM
AI = AiRole.QUOTATION
COLUMNS = ("sku", "min_qty", "max_qty", "list_price", "min_price", "currency")


def _xlsx(rows: list[tuple[object, ...]]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(list(COLUMNS))
    for r in rows:
        ws.append(list(r))
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def _tier_count(dbs: Databases) -> int:
    async with dbs.transaction(CRM) as s:
        return int(await s.scalar(select(func.count()).select_from(m.ProductPriceTier)) or 0)


# ---------------------------------------------------------------- #218 / #214 the quotes page and names
async def test_the_quotes_page_shows_lines_the_approval_with_names_and_when_it_was_sent(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    auth.as_(Role.MANAGER, MGR_ID)
    (v,) = (await client.get(f"/v1/deals/{deal_id}/quotes")).json()
    ((line),) = v["lines"]
    assert (D(line["unit_price"]), line["line_type"]) == (D("0.25"), "product")
    assert (v["approval"]["status"], v["approval"]["decided_by_name"]) == ("approved", "Sara")
    assert v["sent_at"] is not None and v["sent_channels"] == ["whatsapp"]
    one = (await client.get(f"/v1/quote-versions/{v['id']}")).json()
    assert (one["approval"], one["sent_channels"]) == (v["approval"], ["whatsapp"])
    decided = (await client.get("/v1/approvals", params={"status": "decided", "limit": 100})).json()
    mine = [a for a in decided["items"] if a["quote_version_id"] == v["id"]]
    assert mine and mine[0]["decided_by_name"] == "Sara"  # "Approved by Sara", not a user id


# ---------------------------------------------------------------- #192 / #197 an overlapping edit
async def test_an_edited_tier_that_overlaps_another_names_it(
    api: tuple[httpx.AsyncClient, Auth],
) -> None:
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    tiers = (await client.get(f"/v1/products/{LIST_PRODUCT_ID}/price-tiers")).json()
    low = next(t for t in tiers if D(t["min_qty"]) == 5_000 and t["status"] == "current")
    r = await client.patch(f"/v1/price-tiers/{low['id']}", json={"max_qty": "20000"})
    assert r.status_code == 422 and r.json()["reason"] == "tier_overlap"
    assert "10,000 - 49,999 units" in r.json()["detail"]
    r = await client.patch(f"/v1/price-tiers/{low['id']}", json={"max_qty": "4000"})
    assert r.status_code == 422 and r.json()["reason"] == "tier_bounds"


# ---------------------------------------------------------------- #364 (26 Dec): the date a price list starts
async def test_a_price_lists_start_date_can_be_changed_for_all_its_quantities(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    """Hamthan, 26 Dec: "the valid from date cannot be edited". One date for the whole list: every quantity
    moves with it, so none is left without a price; a date that would leave the item without a price, or jump
    over another price list, is refused with its reason."""
    client, auth = api
    auth.as_(Role.MANAGER, MGR_ID)
    async with databases.transaction(CRM) as s:
        product = m.Product(
            sku=f"VF-{uuid.uuid4().hex[:6]}",
            name="Valid from",
            category_code=LIST_CATEGORY,
            is_quotable=False,
            carton_qty=500,
        )
        s.add(product)
        await s.flush()
        url = f"/v1/products/{product.id}/price-tiers"
    low = {"min_qty": "5", "max_qty": "9", "list_price": "320", "valid_from": "2099-02-01T00:00:00Z"}
    first = (await client.post(url, json=low)).json()
    await client.post(url, json={**low, "min_qty": "10", "max_qty": None, "list_price": "300"})

    # a scheduled list moved to a past day counts at once, both quantities, and the item can be quoted
    r = await client.patch(f"/v1/price-tiers/{first['id']}", json={"valid_from": "2026-01-05"})
    assert r.status_code == 200, r.text
    rows = (await client.get(url)).json()
    assert [(t["status"], t["valid_from"][:10]) for t in rows] == [
        ("current", "2026-01-04")
    ] * 2  # 00:00 Dubai
    async with databases.transaction(CRM) as s:
        assert (await s.get_one(m.Product, product.id)).is_quotable
        audit = (
            await s.execute(
                select(m.AuditEvent.after).where(
                    m.AuditEvent.entity_id == first["id"], m.AuditEvent.action == "price_tier.updated"
                )
            )
        ).scalar_one()
        assert audit["tiers_moved"] == 2
        assert audit["pieces_per_unit"] == 500  # #362: the history knows its quantities are units

    # the only price list cannot start later: the item would have no price until then
    r = await client.patch(f"/v1/price-tiers/{first['id']}", json={"valid_from": "2099-01-01"})
    assert (r.status_code, r.json()["reason"]) == (422, "price_list_gap")
    # a second list in 2099: the first may not jump over it
    await client.post(url, json={**low, "valid_from": "2099-01-01"})
    r = await client.patch(f"/v1/price-tiers/{first['id']}", json={"valid_from": "2100-01-01"})
    assert (r.status_code, r.json()["reason"]) == (422, "price_list_order")
    assert "1 Jan 2099" in r.json()["detail"]


# ---------------------------------------------------------------- #212 / #210 the price-list preview
async def test_the_price_list_preview_saves_nothing_and_shows_old_new_and_expiring_quotes(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await sara_deal(databases, deps)  # 50,000 pcs at the 0.25 list price
    await approve_and_send(databases, deps, deal_id, SARA)
    auth.as_(Role.MANAGER, MGR_ID)
    before = await _tier_count(databases)
    file = _xlsx(
        [
            (LIST_SKU, 5_000, 9_999, "0.32", "0.29", "AED"),
            (LIST_SKU, 10_000, 49_999, "0.28", "0.255", "AED"),
            (LIST_SKU, 50_000, None, "0.26", "0.23", "AED"),
        ]
    )
    r = await client.post("/v1/price-list/import", params={"dry_run": "true"}, content=file)
    body = r.json()
    assert r.status_code == 200 and (body["dry_run"], body["saved"], body["errors"]) == (True, 0, [])
    top = next(t for t in body["tiers"] if D(t["min_qty"]) == 50_000)
    assert (D(top["old_price"]), D(top["new_price"]), D(top["move_pct"]), top["big"]) == (
        D("0.25"),
        D("0.26"),
        D("4.0"),
        False,
    )
    assert body["needs_confirm"] is False and D(body["big_change_pct"]) == D(30)
    assert str(deal_id) in {q["deal_id"] for q in body["expiring_quotes"]}
    assert await _tier_count(databases) == before  # the preview saved nothing
    big = _xlsx([(LIST_SKU, 50_000, None, "0.40", "0.30", "AED")])  # +60 %: needs the extra confirm
    r = await client.post("/v1/price-list/import", content=big)
    assert r.status_code == 422 and r.json()["reason"] == "price_list_big_change"
    assert r.json()["big_changes"][0]["sku"] == LIST_SKU
    preview = (await client.post("/v1/price-list/import", params={"dry_run": "true"}, content=big)).json()
    assert preview["needs_confirm"] is True
    assert await _tier_count(databases) == before


# ---------------------------------------------------------------- #322 the freight line
async def test_the_freight_is_its_own_line_and_the_ai_sees_it_apart(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await sara_deal(databases, deps)
    await approve_and_send(databases, deps, deal_id, SARA)
    async with databases.transaction(CRM) as s:
        v2 = await quotes.revise_quote(
            s,
            deps,
            deal_id,
            quotes.QuoteEdits(freight=D(1500), freight_description="Freight to Riyadh", incoterm="DAP"),
            Actor.user(SARA),
        )
        (product, _), (freight, snap) = await quotes.tiers_of(s, v2.id)
        assert (product.line_type, freight.line_type, freight.product_id, snap) == (
            "product",
            "freight",
            None,
            None,
        )
        assert (freight.description, freight.line_total, v2.subtotal) == (
            "Freight to Riyadh",
            D(1500),
            D(12_500) + D(1500),
        )
    await approve_and_send(databases, deps, deal_id, SARA)
    view = (await gw.deal_context(deal_id)).latest_quote
    assert view is not None and len(view.lines) == 1 and view.freight == D(1500)  # one product, freight apart
    async with databases.transaction(CRM) as s:  # a later revision keeps it; 0 removes it
        later = quotes.QuoteEdits(delivery_time_text="12 working days")
        v3 = await quotes.revise_quote(s, deps, deal_id, later, Actor.user(SARA))
        assert [ln.line_type for ln, _ in await quotes.tiers_of(s, v3.id)] == ["product", "freight"]
        v4 = await quotes.revise_quote(s, deps, deal_id, quotes.QuoteEdits(freight=D(0)), Actor.user(SARA))
        assert [ln.line_type for ln, _ in await quotes.tiers_of(s, v4.id)] == ["product"]


# ---------------------------------------------------------------- #148 here and by email
async def _confirm_details(gw: CrmGatewayImpl, deal_id: uuid.UUID, email: str) -> None:
    """The buyer reads their details, the email among them, and says yes."""
    view = await gw.contact_check(deal_id, AiRole.CONTACT_CAPTURE)
    assert ("email", email) in view.details
    await gw.confirm_contact(deal_id, (), AiRole.CONTACT_CAPTURE)


async def test_here_and_by_email_sends_the_same_quotation_by_email_too(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    email = f"buyer-{uuid.uuid4().hex[:8]}@example.com"  # an address no other buyer holds
    deal_id = await sara_deal(databases, deps)  # waiting for Sara's approval
    assert await gw.quote_by_email_too(deal_id, AI) == "no_email"  # ask for the address first
    await gw.set_contact(deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE)
    assert await gw.quote_by_email_too(deal_id, AI) == "unconfirmed"  # #406: only to a confirmed address
    await _confirm_details(gw, deal_id, email)
    assert await gw.quote_by_email_too(deal_id, AI) == "on_approval"
    approved = await approve_and_send(databases, deps, deal_id, SARA)
    assert approved["channel"] == "whatsapp"  # here, as always
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)
    assert (copy["why"], copy["channel"], copy["to_address"]) == ("also_email", "email", email)
    assert copy["pdf_s3_key"] == approved["pdf_s3_key"]  # the same quotation
    assert await gw.quote_by_email_too(deal_id, AI) == "already"


async def test_by_email_too_after_the_quote_went_out_sends_it_at_once(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    email = f"buyer-{uuid.uuid4().hex[:8]}@example.com"
    deal_id = await sara_deal(databases, deps)
    approved = await approve_and_send(databases, deps, deal_id, SARA)
    await gw.set_contact(deal_id, ContactPatch(email=email), AiRole.CONTACT_CAPTURE)
    assert await gw.quote_by_email_too(deal_id, AI) == "unconfirmed"
    assert (
        await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id) == []
    )  # nothing to an unchecked address
    await _confirm_details(gw, deal_id, email)  # their yes sends it, without asking again
    assert await gw.quote_by_email_too(deal_id, AI) == "already"
    (copy,) = await outbox(databases, ev.QUOTE_RESEND_REQUESTED, deal_id)
    assert (copy["why"], copy["pdf_s3_key"]) == ("also_email", approved["pdf_s3_key"])
    async with databases.transaction(CRM) as s:
        channels = set(
            (
                await s.execute(
                    select(m.QuoteSendGrant.channel)
                    .join(m.QuoteVersion, m.QuoteVersion.id == m.QuoteSendGrant.quote_version_id)
                    .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
                    .where(m.Quote.deal_id == deal_id)
                )
            ).scalars()
        )
    assert channels == {"whatsapp", "email"}


# ---------------------------------------------------------------- #206 a quote that cannot be made
async def test_a_quote_that_cannot_be_made_names_the_line_and_warns_the_manager(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    sku = f"T206-{uuid.uuid4().hex[:8]}"
    async with databases.transaction(CRM) as s:  # a catalogue item nobody priced yet
        s.add(m.Product(id=new_id(), sku=sku, name="Aluminium tray 450 ml", category_code=LIST_CATEGORY))
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await list_deal(gw)
    async with databases.transaction(CRM) as s:
        product = (await s.execute(select(m.Product).where(m.Product.sku == sku))).scalar_one()
        (req,) = (
            await s.execute(select(m.DealRequirement).where(m.DealRequirement.deal_id == deal_id))
        ).scalars()
        req.product_id = product.id
    await assign(databases, deal_id, SALES_ID)
    auth.as_(Role.SALES, SALES_ID)
    r = await client.post(f"/v1/deals/{deal_id}/quotes")
    body = r.json()
    assert r.status_code == 422 and (body["reason"], body["sku"]) == ("price_missing", sku)
    assert body["requirement_id"] == str(req.id) and "quote it by hand" in body["detail"]
    notices = await outbox(databases, ev.STAFF_NOTICE, deal_id)
    assert any(sku in n["text"] and "has no price" in n["text"] for n in notices)  # kept despite the 422
