"""WP-H8 b (step 7, 16 Dec): who the buyer is, in the CRM.

* #179 / #187: the contact check shows the buyer's name, email, phone and country once; a yes is the double
  tick (✓✓); a changed detail loses it and only that detail is shown again.
* #180: the board by buyer: one card per buyer with their deals; a website visitor not identified yet says so.
* #216 / #217 / #297: staff correct a phone or email (one that belongs to another buyer is refused with the
  reason); "these details now belong to a new buyer" moves it with a note and keeps it on the old buyer as an
  expired detail; anonymising the old buyer removes those values.
* #182: a returning browser gives the salesperson "probably <buyer>", once; nothing of that buyer's is used.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from conftest import MD_ID, SALES2_ID, SALES_ID, Seed, assign, new_phone
from sqlalchemy import select
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture

from kx.core.auth import Role
from kx.core.contracts import AiRole, ContactPatch, RequirementPatch
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.retention.service import anonymise_contact

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("cost_mode")]
Api = tuple[httpx.AsyncClient, Auth]
ROLE = AiRole.CONTACT_CAPTURE


async def visitor(gw: CrmGatewayImpl) -> uuid.UUID:
    return await gw.resolve_deal("web_chat", None, uuid.uuid4())


async def with_details(gw: CrmGatewayImpl, deal: uuid.UUID, name: str = "Ahmed Khan") -> tuple[str, str]:
    email, phone = f"{uuid.uuid4().hex[:8]}@buyer.ae", new_phone()
    await gw.set_contact(deal, ContactPatch(name=name, email=email, phone=phone), ROLE)
    await gw.update_requirement(deal, RequirementPatch(product_text="Foil roll", delivery_country="AE"), ROLE)
    return email, phone


async def test_the_check_shows_the_details_once_and_a_yes_is_the_double_tick(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal = await visitor(gw)
    assert (await gw.contact_check(deal, ROLE)).details == ()  # nothing to check yet
    email, phone = await with_details(gw, deal)
    view = await gw.contact_check(deal, ROLE)
    assert view.details == (("name", "Ahmed Khan"), ("email", email), ("phone", phone), ("country", "AE"))
    assert (await gw.contact_check(deal, ROLE)).details == ()  # never twice
    assert not (await gw.deal_context(deal)).contact.confirmed
    assert await gw.confirm_contact(deal, (), ROLE)
    assert (await gw.deal_context(deal)).contact.confirmed  # ✓✓
    fixed = new_phone()
    await gw.set_contact(deal, ContactPatch(phone=fixed), ROLE)
    assert not (await gw.deal_context(deal)).contact.confirmed  # a changed detail loses the tick
    assert (await gw.contact_check(deal, ROLE)).details == (("phone", fixed),)  # only the changed detail
    assert await gw.confirm_contact(deal, (), ROLE)


async def test_a_detail_the_buyer_says_is_wrong_stays_unconfirmed_until_corrected(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal = await visitor(gw)
    await with_details(gw, deal)
    await gw.contact_check(deal, ROLE)
    assert not await gw.confirm_contact(deal, ("phone",), ROLE)  # the rest is confirmed, not the phone
    assert not (await gw.deal_context(deal)).contact.confirmed
    assert (await gw.contact_check(deal, ROLE)).details == ()  # the same wrong phone is not shown again
    right = new_phone()
    await gw.set_contact(deal, ContactPatch(phone=right), ROLE)
    assert (await gw.contact_check(deal, ROLE)).details == (("phone", right),)
    assert await gw.confirm_contact(deal, (), ROLE)
    async with databases.transaction(LogicalDb.CRM) as s:
        lines = list(
            await s.scalars(
                select(m.TimelineEvent.summary).where(
                    m.TimelineEvent.deal_id == deal, m.TimelineEvent.kind == "contact"
                )
            )
        )
    assert any("not right" in x for x in lines) and any("(✓✓)" in x for x in lines)


async def test_the_board_by_buyer_holds_each_buyers_deals(
    api: Api, databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    first = await visitor(gw)
    email, _ = await with_details(gw, first, name="Board Buyer")
    second = await gw.open_deal(first, RequirementPatch(product_text="Paper cups"), ROLE)  # #115
    stranger = await visitor(gw)  # a website visitor who gave nothing yet
    buyer = (await gw.deal_context(first)).contact.contact_id
    unknown = (await gw.deal_context(stranger)).contact.contact_id
    auth.as_(Role.MD, MD_ID)
    rows = (await client.get("/v1/deals", params={"contact_id": str(buyer)})).json()["items"]
    assert {r["id"] for r in rows} == {str(first), str(second)}
    assert {(r["buyer_name"], r["buyer_identified"], r["buyer_confirmed"]) for r in rows} == {
        ("Board Buyer", True, False)
    }
    (card,) = (await client.get("/v1/deals/buyers", params={"contact_id": str(buyer)})).json()["items"]
    assert (card["name"], card["email"], card["identified"], card["confirmed"]) == (
        "Board Buyer",
        email,
        True,
        False,
    )
    assert {d["id"] for d in card["deals"]} == {str(first), str(second)}
    # #180 (17 Dec): each row says what the deal is for (the line's product, else the buyer's words)
    assert {d["id"]: d["products"] for d in card["deals"]}[str(second)] == ["Paper cups"]
    assert {r["id"]: r["products"] for r in rows}[str(second)] == ["Paper cups"]
    params = {"contact_id": str(unknown)}  # #367: nobody named a product, so only `visits` lists it
    assert (await client.get("/v1/deals/buyers", params=params)).json()["items"] == []
    (lone,) = (await client.get("/v1/deals/buyers", params={**params, "visits": "true"})).json()["items"]
    assert lone["identified"] is False and [d["id"] for d in lone["deals"]] == [str(stranger)]
    page = await client.get("/v1/deals/buyers", params={"limit": 1})
    assert page.status_code == 200 and len(page.json()["items"]) == 1 and page.json()["next_cursor"]
    nxt = await client.get("/v1/deals/buyers", params={"limit": 1, "cursor": page.json()["next_cursor"]})
    assert (
        nxt.status_code == 200
        and nxt.json()["items"][0]["contact_id"] != page.json()["items"][0]["contact_id"]
    )
    detail = (await client.get(f"/v1/deals/{first}")).json()
    assert detail["contact_id"] == str(buyer) and detail["buyer_name"] == "Board Buyer"
    owner = uuid.UUID(detail["owner_user_id"])  # §3: a salesperson sees only the buyers of their own deals
    for who, seen in ((owner, 1), (SALES2_ID if owner == SALES_ID else SALES_ID, 0)):
        auth.as_(Role.SALES, who)
        found = (await client.get("/v1/deals/buyers", params={"contact_id": str(buyer)})).json()["items"]
        assert len(found) == seen


async def test_staff_correct_a_phone_and_move_details_to_a_new_buyer(
    api: Api, databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    client, auth = api
    gw = CrmGatewayImpl(databases, deps)
    old_phone, old_email = new_phone(), f"{uuid.uuid4().hex[:8]}@old.ae"
    old_deal = await gw.resolve_deal("whatsapp", old_phone, None)
    await gw.set_contact(old_deal, ContactPatch(name="Old Owner", email=old_email), ROLE)
    new_deal = await visitor(gw)
    await gw.set_contact(new_deal, ContactPatch(name="New Owner"), ROLE)
    for deal in (old_deal, new_deal):
        await assign(databases, deal, SALES_ID)
    old_id = (await gw.deal_context(old_deal)).contact.contact_id
    new_id = (await gw.deal_context(new_deal)).contact.contact_id
    auth.as_(Role.SALES, SALES_ID)
    refused = await client.patch(f"/v1/contacts/{new_id}", json={"phone": old_phone})
    assert refused.status_code == 409 and "another buyer" in refused.json()["detail"]  # D-4, never merged
    note = "Called the buyer: the number moved with them to their new company"
    claimed = await client.post(
        f"/v1/contacts/{new_id}/claim-details", json={"phone": old_phone, "email": old_email, "note": note}
    )
    assert claimed.status_code == 200, claimed.text
    assert (claimed.json()["phone_e164"], claimed.json()["email"]) == (old_phone, old_email)
    old = (await client.get(f"/v1/contacts/{old_id}")).json()
    assert (old["phone_e164"], old["whatsapp_e164"], old["email"]) == (None, None, None)
    assert {(x["kind"], x["value"], x["note"]) for x in old["expired_details"]} == {
        ("phone", old_phone, note),
        ("email", old_email, note),
    }
    fixed = new_phone()
    corrected = await client.patch(f"/v1/contacts/{new_id}", json={"phone": fixed, "note": "typo"})
    assert corrected.status_code == 200 and corrected.json()["phone_e164"] == fixed
    assert ("phone", old_phone, "typo") in {
        (x["kind"], x["value"], x["note"]) for x in corrected.json()["expired_details"]
    }
    assert (
        await client.post(f"/v1/contacts/{new_id}/claim-details", json={"note": "nothing"})
    ).status_code == 422
    async with databases.transaction(LogicalDb.CRM) as s:  # the old buyer is anonymised later
        contact = await s.get(m.Contact, old_id)
        assert contact is not None
        await anonymise_contact(s, contact, "test", deps.now())
    async with databases.transaction(LogicalDb.CRM) as s:
        values = list(
            await s.scalars(
                select(m.ContactExpiredDetail.value).where(m.ContactExpiredDetail.contact_id == old_id)
            )
        )
    assert values and all(v is None for v in values)


async def test_a_returning_browser_gives_the_salesperson_probably_the_buyer_once(
    api: Api, databases: Databases, deps: CrmDeps, seed: Seed
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    earlier = await visitor(gw)
    await gw.set_contact(earlier, ContactPatch(name="Fatima", email=f"{uuid.uuid4().hex[:8]}@b.ae"), ROLE)
    today = await visitor(gw)
    await gw.note_probable_buyer(today, (earlier,), ROLE)
    await gw.note_probable_buyer(today, (earlier,), ROLE)  # the second visit message: no second note
    async with databases.transaction(LogicalDb.CRM) as s:
        notes = list(
            await s.scalars(
                select(m.TimelineEvent.summary).where(
                    m.TimelineEvent.deal_id == today, m.TimelineEvent.kind == "probable_buyer"
                )
            )
        )
    assert len(notes) == 1 and notes[0].startswith("Probably Fatima")
    assert (await gw.deal_context(today)).contact.name is None  # nothing of hers is used (D-4)
    client, auth = api  # the line links to the saved buyer (17 Dec: the API now returns ref_type / ref_id)
    auth.as_(Role.MD, MD_ID)
    lines = (await client.get(f"/v1/deals/{today}/timeline")).json()["items"]
    (line,) = [x for x in lines if x["kind"] == "probable_buyer"]
    saved = (await gw.deal_context(earlier)).contact.contact_id
    assert (line["ref_type"], line["ref_id"]) == ("contact", str(saved))
