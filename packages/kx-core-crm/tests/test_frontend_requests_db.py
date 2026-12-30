"""The frontend team's backend requests (19 Dec, docs/handoff/FRONTEND_REQUESTS_19DEC.md): usability only."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from conftest import SALES_ID, new_phone
from sqlalchemy import func, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core.auth import Role
from kx.core.contracts import AiRole, ChangeField, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("cost_mode")]
CRM = LogicalDb.CRM


async def test_a_companys_deals_and_when_each_deal_started(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-13: the company's deals (contact_id was there, #180); BE-26: created_at on the list and the deal."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    ours, other = (
        await gw.resolve_deal("whatsapp", new_phone(), None),
        await gw.resolve_deal("whatsapp", new_phone(), None),
    )
    for deal_id in (ours, other):  # #367: a deal without a product is not listed
        await gw.update_requirement(deal_id, RequirementPatch(product_text="Paper cups"), AiRole.PRODUCT)
    company_id = uuid.uuid4()
    async with databases.transaction(CRM) as s:
        s.add(m.Company(id=company_id, name=f"Najd Packaging {company_id.hex[:6]}"))
        await s.flush()
        await s.execute(update(m.Deal).where(m.Deal.id == ours).values(company_id=company_id))
    page: dict[str, Any] = (
        await client.get("/v1/deals", params={"company_id": str(company_id), "limit": 100})
    ).json()
    assert [d["id"] for d in page["items"]] == [str(ours)] and str(other) not in str(page)
    assert page["items"][0]["created_at"]
    assert (await client.get(f"/v1/deals/{ours}")).json()["created_at"]


async def test_requests_and_the_inbox_name_the_buyer_and_company(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-23: the buyer's name and company on each request card and inbox item."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.set_contact(deal_id, ContactPatch(name="Faisal Al-Harbi"), AiRole.CONTACT_CAPTURE)
    company_id = uuid.uuid4()
    async with databases.transaction(CRM) as s:
        s.add(m.Company(id=company_id, name="Najd Packaging Trading"))
        await s.flush()
        await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(company_id=company_id))
    fields = (ChangeField(field="delivery_time", requested="5 days"),)
    await gw.raise_change_request(
        deal_id, "delivery", "Can you deliver in 5 days?", fields, AiRole.ORCHESTRATOR
    )
    cards = (await client.get("/v1/change-requests", params={"deal_id": str(deal_id)})).json()
    assert [(c["buyer_name"], c["company_name"], c["buyer_identified"]) for c in cards] == [
        ("Faisal Al-Harbi", "Najd Packaging Trading", True)
    ]
    one = (await client.get(f"/v1/change-requests/{cards[0]['id']}")).json()
    assert one["buyer_name"] == "Faisal Al-Harbi"
    items = [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]
    assert all(i["buyer_name"] == "Faisal Al-Harbi" for i in items)


async def test_the_deal_list_finds_a_deal_by_buyer_company_or_number_and_shows_the_company(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-11: `q` over the deal number, the buyer, the company and the products; company and value."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    tag = uuid.uuid4().hex[:8]
    await gw.set_contact(deal_id, ContactPatch(name=f"Mariam {tag}"), AiRole.CONTACT_CAPTURE)
    company_id = uuid.uuid4()
    async with databases.transaction(CRM) as s:
        s.add(m.Company(id=company_id, name=f"Gulf Foods {tag}"))
        await s.flush()
        await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(company_id=company_id))
        number = (await s.get(m.Deal, deal_id)).number  # type: ignore[union-attr]

    async def found(q: str) -> list[dict[str, Any]]:
        return list((await client.get("/v1/deals", params={"q": q, "limit": 100})).json()["items"])

    by_name, by_company, by_number = (
        await found(f"mariam {tag}"),
        await found(f"FOODS {tag}"),
        await found(number),
    )
    assert [d["id"] for d in by_name] == [d["id"] for d in by_company] == [str(deal_id)]
    assert str(deal_id) in {d["id"] for d in by_number}
    row = by_name[0]
    assert (row["company_name"], row["value"]) == (f"Gulf Foods {tag}", None)  # no quotation yet
    assert await found(f"nobody-{tag}") == []
    assert (await client.get("/v1/deals", params={"q": "x"})).status_code == 422  # two letters at least


async def test_several_tasks_are_marked_done_in_one_call_each_by_its_own_rules(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-32: one call; a task the CRM closes itself is refused with its reason, the others still close."""
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    async with databases.transaction(CRM) as s:
        tasks = [
            m.Task(deal_id=deal_id, kind="phone_unreached", assigned_user_id=SALES_ID, payload={}),
            m.Task(deal_id=deal_id, kind="phone_unreached", assigned_user_id=SALES_ID, payload={}),
            m.Task(deal_id=deal_id, kind="pricing_needed", assigned_user_id=SALES_ID, payload={}),
        ]
        s.add_all(tasks)
        await s.flush()
        first, second, priced = (str(t.id) for t in tasks)
    auth.as_(Role.SALES, SALES_ID)
    missing = str(uuid.uuid4())
    r = await client.post("/v1/tasks/done", json={"ids": [first, second, priced, missing, first]})
    assert r.status_code == 200, r.text
    assert r.json()["done"] == [first, second]
    assert {(x["id"], x["reason"]) for x in r.json()["refused"]} == {
        (priced, "closes_itself"),
        (missing, "not_found"),
    }


async def test_a_salesperson_lists_who_can_cover_them_without_the_users_list(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases
) -> None:
    """BE-12 (§9.3): the active salespeople and managers, never the caller, never an inactive or deleted
    account, an admin, the MD or a content editor; id, name and role only. The users list stays closed."""
    client, auth = api
    tag = uuid.uuid4().hex[:6]
    people = {  # key: (role, active); "deleted" is soft-deleted below
        "cover": ("sales", True),
        "boss": ("manager", True),
        "gone": ("sales", False),
        "deleted": ("sales", True),
        "it": ("admin", True),
        "web": ("content_editor", True),
    }
    ids: dict[str, uuid.UUID] = {}
    async with databases.transaction(CRM) as s:
        for key, (role, active) in people.items():
            ids[key] = uuid.uuid4()
            s.add(
                m.User(
                    id=ids[key],
                    email=f"{key}.{tag}@example.com",
                    full_name=f"{key.title()} {tag}",
                    role=role,
                    is_active=active,
                )
            )
        await s.flush()
        await s.execute(update(m.User).where(m.User.id == ids["deleted"]).values(deleted_at=func.now()))
    auth.as_(Role.SALES, SALES_ID)
    r = await client.get("/v1/users/backups")
    assert r.status_code == 200, r.text
    rows = r.json()
    names = {x["full_name"] for x in rows}
    assert {f"Cover {tag}", f"Boss {tag}"} <= names
    assert not names & {f"{k.title()} {tag}" for k in ("gone", "deleted", "it", "web")}
    assert str(SALES_ID) not in {x["id"] for x in rows}
    async with databases.transaction(CRM) as s:  # else the round robin gives them other tests' deals
        await s.execute(update(m.User).where(m.User.id.in_(ids.values())).values(is_active=False))
    assert all(set(x) == {"id", "full_name", "role"} and x["role"] in ("sales", "manager") for x in rows)
    assert (await client.get("/v1/users")).status_code == 403


async def test_requests_are_filtered_by_type_person_escalation_and_the_buyers_words(
    api: tuple[httpx.AsyncClient, Auth], databases: Databases, deps: CrmDeps
) -> None:
    """BE-22: type, assigned_to, escalated and q (the buyer's words or their English); nothing else changes."""
    client, _ = api
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    tag = uuid.uuid4().hex[:8]
    for kind, words in (("question", f"faster please {tag}"), ("printing", f"اطبعوا الشعار {tag}")):
        await gw.raise_change_request(
            deal_id, kind, words, (ChangeField(field=kind, requested=words),), AiRole.DEAL_CLOSER
        )
    async with databases.transaction(CRM) as s:
        await s.execute(
            update(m.ChangeRequest)
            .where(m.ChangeRequest.deal_id == deal_id, m.ChangeRequest.type == "printing")
            .values(escalated_at=func.now(), buyer_text_en=f"print the logo {tag}", assigned_to=SALES_ID)
        )

    async def types(**params: Any) -> list[str]:
        r = await client.get("/v1/change-requests", params={"deal_id": str(deal_id), **params})
        assert r.status_code == 200, r.text
        return sorted(x["type"] for x in r.json())

    assert await types() == ["printing", "question"]
    assert await types(type="question") == ["question"]
    assert await types(escalated="true") == ["printing"]
    assert await types(escalated="false") == ["question"]
    assert await types(assigned_to=str(SALES_ID)) == ["printing"]
    assert await types(q=f"logo {tag}") == ["printing"]  # the English translation
    assert await types(q=f"FASTER PLEASE {tag}") == ["question"]  # the buyer's own words, any case
    assert await types(q="nothing like this") == []
