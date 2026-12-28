"""The frontend team's backend requests, second part (19 Dec, docs/handoff/FRONTEND_REQUESTS_19DEC.md, #355):
fields, filters and lists for the screens; no rule of the product changes (BE-03 refuses a delete that would
break an open deal; BE-04 keeps the live authenticator until a replacement is confirmed)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal as D

import httpx
import pytest
from conftest import LIST_CATEGORY, MATERIAL, MGR_ID, SALES2_ID, SALES_ID, assign, new_phone
from sqlalchemy import func, select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_auth_db import Env, bearer, email_login, new_user, totp_login
from test_auth_db import env as env  # noqa: PLC0414 - re-export the `env` fixture
from test_flow_db import SARA
from test_won_lost_db import agreed_deal

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import AiRole, ChangeField, RequirementPatch
from kx.core.db import Databases
from kx.core.passwords import totp_now
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.orders import service as orders

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM


async def _product(dbs: Databases, *, list_prices: tuple[str, ...] = ("0.40", "0.35")) -> m.Product:
    """A fresh product of the price-list category with two tiers (the shared seed products stay untouched)."""
    tag = uuid.uuid4().hex[:8]
    async with dbs.transaction(CRM) as s:
        product = m.Product(
            sku=f"FE-{tag}", name=f"Tray {tag}", category_code=LIST_CATEGORY, moq=1_000, unit="pcs"
        )
        s.add(product)
        await s.flush()
        for i, price in enumerate(list_prices):
            s.add(
                m.ProductPriceTier(
                    product_id=product.id,
                    min_qty=D(1_000 * (10**i)),
                    max_qty=None if i == len(list_prices) - 1 else D(1_000 * (10 ** (i + 1)) - 1),
                    list_price=D(price),
                    min_price=D(price) - D("0.05"),
                    created_by=MGR_ID,
                )
            )
    return product


async def test_the_product_list_shows_its_list_price_and_a_category_is_corrected(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    """BE-08: `list_price_from` (the lowest current list price, never the minimum); BE-20: the manager
    corrects an item's category; an unknown category is a 422 that says so."""
    client, _ = api
    product = await _product(databases)
    rows = (await client.get("/v1/products", params={"category": LIST_CATEGORY})).json()
    (row,) = [r for r in rows if r["id"] == str(product.id)]
    assert (D(row["list_price_from"]), row["currency"]) == (D("0.35"), "AED")
    assert "min_price" not in row and "0.30" not in str(row)  # the minimum stays off the list
    url = f"/v1/products/{product.id}"
    bad = await client.patch(url, json={"category_code": f"NOPE-{uuid.uuid4().hex[:4]}"})
    assert bad.status_code == 422 and bad.json()["reason"] == "unknown_category"
    code = f"TRAYS-{uuid.uuid4().hex[:4].upper()}"  # in capitals, as the workbook reads codes back
    async with databases.transaction(CRM) as s:
        s.add(m.ProductCategory(code=code, name="Trays"))
    ok = await client.patch(url, json={"category_code": code})
    assert ok.status_code == 200 and ok.json()["category_code"] == code


async def test_a_product_on_an_open_deal_is_not_deleted(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-03: 409 `product_in_use` while an open deal has it on a line; once the deal is closed the soft delete
    goes through and Deleted items finds it by its code."""
    client, _ = api
    product = await _product(databases)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_sku=product.sku, quantity=D(5_000)), AiRole.QUOTATION
    )
    refused = await client.request("DELETE", f"/v1/products/{product.id}", json={"reason": "old item"})
    assert refused.status_code == 409 and refused.json()["reason"] == "product_in_use"
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.Deal)
            .where(m.Deal.id == deal_id)
            .values(stage="LOST", lost_reason="other", lost_at=func.now())
        )
    done = await client.request("DELETE", f"/v1/products/{product.id}", json={"reason": "old item"})
    assert done.status_code == 200, done.text
    found = (await client.get("/v1/deleted", params={"kind": "product", "q": product.sku})).json()
    assert [x["id"] for x in found] == [str(product.id)]


async def test_orders_name_the_buyer_the_product_and_the_value_and_the_md_board_counts_them(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-07: the order row names the buyer, the product (and how many more lines), the quantity and the final
    quotation's total. BE-25: the MD board counts the won deal (won deals, best sellers, sales by hour / day /
    month); BE-10: `compare=previous` adds the period of the same length just before, on every board."""
    client, _ = api
    deal_id = await agreed_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        await orders.record_payment(s, deps, deal_id, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        order = await orders.mark_won(s, deps, deal_id, Actor.user(SARA))
        version = await s.get(m.QuoteVersion, order.final_quote_version_id)
        deal = await s.get(m.Deal, deal_id)
        assert version is not None and deal is not None and deal.won_at is not None
        total, won_day = version.total, deal.won_at.date()
    page = (await client.get("/v1/orders", params={"limit": 100})).json()
    (row,) = [o for o in page["items"] if o["id"] == str(order.id)]
    assert row["product"] and row["more_lines"] == 0 and row["unit"]
    assert D(row["quantity"]) > 0 and D(row["value"]) == total and row["currency"]
    assert "buyer_name" in row and "company_name" in row

    period = {"period_from": str(won_day - timedelta(days=1)), "period_to": str(won_day + timedelta(days=1))}
    md = await client.get("/v1/dashboards/md", params={**period, "compare": "previous"})
    assert md.status_code == 200, md.text
    board = md.json()
    assert board["won_deals"] >= 1 and board["best_sellers"] and board["sales_by_day"]
    assert all(set(p) == {"key", "deals", "won_aed"} for p in board["sales_by_hour"])
    assert set(board["website"]) == {"website_deals", "became_buyers"}
    assert isinstance(board["escalated_count"], int)
    before = board["previous"]
    assert before["period_to"] == str(won_day - timedelta(days=2))  # three days just before
    assert before["period_from"] == str(won_day - timedelta(days=4)) and before["previous"] is None
    manager = (await client.get("/v1/dashboards/manager", params={**period, "compare": "previous"})).json()
    assert manager["previous"]["period_to"] == str(won_day - timedelta(days=2))
    plain = (await client.get("/v1/dashboards/manager", params=period)).json()
    assert plain["previous"] is None
    wrong = await client.get("/v1/dashboards/md", params={**period, "compare": "last-year"})
    assert wrong.status_code == 422


async def test_stock_rows_say_what_the_item_is_and_who_changed_it_with_its_history(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    """BE-09: the product's code and name or the material's name, who changed the row last and when, and the
    row's history newest first with the person's name."""
    client, auth = api
    product = await _product(databases)
    auth.as_(Role.MANAGER, MGR_ID)
    first = await client.put(
        "/v1/stock", json={"product_id": str(product.id), "quantity": "100", "unit": "pcs"}
    )
    assert first.status_code == 200, first.text
    second = await client.put(
        "/v1/stock", json={"product_id": str(product.id), "quantity": "80", "unit": "pcs"}
    )
    row = second.json()
    assert (row["product_sku"], row["product_name"], row["source"]) == (product.sku, product.name, "manual")
    assert row["updated_by"] == str(MGR_ID) and row["updated_by_name"] == "The Manager" and row["updated_at"]
    history = (await client.get(f"/v1/stock/{row['id']}/history")).json()
    assert [D(str(h["after"]["quantity"])) for h in history] == [D(80), D(100)]
    assert {h["actor_name"] for h in history} == {"The Manager"}
    raw = await client.put("/v1/stock", json={"material_code": MATERIAL, "quantity": "7.5", "unit": "kg"})
    assert raw.json()["material_name"] == "Aluminium coil 8011"
    listed = {r["id"]: r for r in (await client.get("/v1/stock")).json()}
    assert listed[row["id"]]["product_sku"] == product.sku
    assert (await client.get(f"/v1/stock/{uuid.uuid4()}/history")).status_code == 404


async def test_requests_page_by_offset_and_count_open_and_closed(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-21: `offset` pages the list (it stays a list); `/change-requests/counts` gives the open and closed
    totals with the same filters."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    for kind in ("question", "printing", "payment"):  # one card each (every change shares one, 28 Dec)
        await gw.raise_change_request(
            deal_id,
            kind,
            f"please change the {kind}",
            (ChangeField(field=kind, requested="x"),),
            AiRole.DEAL_CLOSER,
        )
    params = {"deal_id": str(deal_id)}
    one = (await client.get("/v1/change-requests", params={**params, "limit": 2})).json()
    two = (await client.get("/v1/change-requests", params={**params, "limit": 2, "offset": 2})).json()
    assert len(one) == 2 and len(two) == 1 and not {c["id"] for c in one} & {c["id"] for c in two}
    assert (await client.get("/v1/change-requests/counts", params=params)).json() == {"open": 3, "closed": 0}
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.ChangeRequest)
            .where(m.ChangeRequest.deal_id == deal_id, m.ChangeRequest.type == "printing")
            .values(status="declined", decline_reason="not possible")
        )
    counts = (await client.get("/v1/change-requests/counts", params=params)).json()
    assert counts == {"open": 2, "closed": 1}
    narrowed = await client.get("/v1/change-requests/counts", params={**params, "type": "question"})
    assert narrowed.json() == {"open": 1, "closed": 0}


async def test_deleted_items_are_searched_dated_and_paged(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-24: `q` (what it was or the reason), `from` / `to` (the days of the delete) and `offset`."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    tag = uuid.uuid4().hex[:8]
    async with databases.transaction(CRM) as s:
        tasks = [m.Task(deal_id=deal_id, kind="phone_unreached", payload={}) for _ in range(3)]
        s.add_all(tasks)
        await s.flush()
        ids = [str(t.id) for t in tasks]
    for task_id in ids:
        r = await client.request("DELETE", f"/v1/tasks/{task_id}", json={"reason": f"duplicate {tag}"})
        assert r.status_code == 200, r.text
    found = (await client.get("/v1/deleted", params={"q": f"DUPLICATE {tag}"})).json()
    assert sorted(x["id"] for x in found) == sorted(ids)
    day = date.fromisoformat(found[0]["deleted_at"][:10])
    first = (await client.get("/v1/deleted", params={"q": tag, "limit": 2})).json()
    rest = (await client.get("/v1/deleted", params={"q": tag, "limit": 2, "offset": 2})).json()
    assert len(first) == 2 and len(rest) == 1
    window = {"q": tag, "from": str(day - timedelta(days=1)), "to": str(day + timedelta(days=1))}
    assert len((await client.get("/v1/deleted", params=window)).json()) == 3
    later = {"q": tag, "from": str(day + timedelta(days=2))}
    assert (await client.get("/v1/deleted", params=later)).json() == []
    upside = {"from": str(day), "to": str(day - timedelta(days=3))}
    assert (await client.get("/v1/deleted", params=upside)).status_code == 422


async def test_settings_have_a_label_and_a_unit_and_texts_a_title(
    api: tuple[httpx.AsyncClient, Auth],
) -> None:
    """BE-27: each setting's screen label and unit (a label per part for business hours); each text a title."""
    client, _ = api
    settings = {x["key"]: x for x in (await client.get("/v1/settings")).json()}
    assert (settings["quote.validity_days"]["label"], settings["quote.validity_days"]["unit"]) == (
        "Quotation validity",
        "days",
    )
    assert settings["approval.alert_hours"]["parts"] == {"start": "From", "end": "To", "tz": "Time zone"}
    assert all(x["label"] for x in settings.values())  # every setting in the database has its label
    texts = {x["key"]: x for x in (await client.get("/v1/texts")).json()}
    assert texts["ai.stop_confirm"]["title"] == "Confirm a stop"
    assert all(x["title"] for x in texts.values())


async def test_an_internal_note_is_on_the_timeline_with_its_author_and_never_reaches_the_ai(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-29: the deal's salesperson writes a note: kind `note` with their name; another salesperson may not;
    blank text is a 422; the note is not in the AI's deal context and is never sent for translation."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await assign(databases, deal_id, SALES_ID)
    note = f"Buyer prefers calls after 4 pm, ask about the lids {uuid.uuid4().hex[:6]}"
    auth.as_(Role.SALES, SALES2_ID)
    assert (await client.post(f"/v1/deals/{deal_id}/notes", json={"text": note})).status_code == 403
    auth.as_(Role.SALES, SALES_ID)
    blank = await client.post(f"/v1/deals/{deal_id}/notes", json={"text": "   "})
    assert blank.status_code == 422 and blank.json()["reason"] == "empty_note"
    r = await client.post(f"/v1/deals/{deal_id}/notes", json={"text": note})
    assert r.status_code == 201, r.text
    line = r.json()
    assert (line["kind"], line["summary"], line["actor_name"], line["direction"]) == (
        "note",
        note,
        "Sara",
        "internal",
    )
    timeline = (await client.get(f"/v1/deals/{deal_id}/timeline")).json()["items"]
    assert any(t["kind"] == "note" and t["actor_name"] == "Sara" for t in timeline)
    assert note not in repr(await gw.deal_context(deal_id))  # the AI's view of the deal
    async with databases.transaction(CRM) as s:
        sent = await s.scalar(
            select(func.count())
            .select_from(m.OutboxEvent)
            .where(
                m.OutboxEvent.event_type == ev.MESSAGE_RECORDED, m.OutboxEvent.payload["text"].astext == note
            )
        )
    assert sent == 0


async def test_a_new_authenticator_waits_beside_the_live_one_until_its_first_code(env: Env) -> None:
    """BE-04: starting a replacement no longer switches the live authenticator off: the sign-in still offers
    it and its codes still work; a code of the old app at the confirm step says "scan the newest QR code"; the
    first right code of the new app makes it the live one, and the old app's codes stop working."""
    email, password, _ = await new_user(env, "sales")
    first = await email_login(env, email, password)
    new_password = "a-much-longer-passphrase-2026"
    changed = await env.client.post(
        "/v1/auth/password",
        json={"current_password": password, "new_password": new_password},
        headers=bearer(first),
    )
    assert changed.status_code == 204
    enrol = (await env.client.post("/v1/auth/totp/enrol", headers=bearer(first))).json()
    old = enrol["secret"]
    confirm = {"code": totp_now(old, env.clock())}
    assert (
        await env.client.post("/v1/auth/totp/confirm", json=confirm, headers=bearer(first))
    ).status_code == 204
    mfa = await totp_login(env, email, new_password, old)
    started = await env.client.post("/v1/auth/totp/enrol", headers=bearer(mfa))  # set up a new phone
    assert started.status_code == 200, started.text
    new = started.json()["secret"]
    still = await totp_login(env, email, new_password, old)  # methods still ["totp", "email"]
    env.clock.at += timedelta(seconds=30)
    stale = await env.client.post(
        "/v1/auth/totp/confirm", json={"code": totp_now(old, env.clock())}, headers=bearer(still)
    )
    assert stale.status_code == 401 and "scan the newest QR code" in stale.json()["detail"]
    env.clock.at += timedelta(seconds=30)
    fresh = {"code": totp_now(new, env.clock())}
    assert (
        await env.client.post("/v1/auth/totp/confirm", json=fresh, headers=bearer(still))
    ).status_code == 204
    await totp_login(env, email, new_password, new)  # the new phone signs in
    challenge = (
        await env.client.post("/v1/auth/login", json={"email": email, "password": new_password})
    ).json()
    env.clock.at += timedelta(seconds=30)
    body = {"challenge_token": challenge["challenge_token"], "code": totp_now(old, env.clock())}
    assert (
        await env.client.post("/v1/auth/mfa/totp", json=body)
    ).status_code == 401  # the old phone does not
