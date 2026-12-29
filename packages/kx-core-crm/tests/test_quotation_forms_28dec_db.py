"""28 Dec (Hamthan's live test, fix.md 17-19, 33, 38, 39, 44) on real Postgres: the quotation forms of the CRM.

* A form starts with the order as it is discussed now and shows the buyer's own price beside ours.
* What it shows is what is saved; an old copy is refused, and the same form sent twice makes nothing new.
* A price our list does not have goes to the manager under its own name, and the salesperson sees on the deal who
  it waits for and what the manager decided.

The §23 product of `test_price_list_db` (units of 500 pcs; 10-19 units AED 160.00, 100 and more AED 125.00, minimum
115.00).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal as D
from typing import Any

import httpx
import pytest
from conftest import LIST_CATEGORY, LIST_PRODUCT_ID, MGR_ID, SALES_ID, assign
from sqlalchemy import func, select, update
from test_api_db import Auth
from test_api_db import api as api  # noqa: PLC0414 - re-export the `api` fixture
from test_approvals_db import sara_deal
from test_buyer_changes_db import CLOSER
from test_flow_db import MGR, SARA, approve_and_send, decide, open_approval, outbox
from test_price_list_db import CRM, list_deal, units_of_500  # noqa: F401 - the units fixture

from kx.core import events as ev
from kx.core.auth import Role
from kx.core.contracts import OrderChange
from kx.core.db import Databases
from kx.crm import models as m
from kx.crm._shared.quote_edits import CHECK_DATE
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
Api = tuple[httpx.AsyncClient, Auth]
SPOON = {"description": "White Spoon-HD", "quantity": "40", "unit_price": "12.50"}


async def _sent(dbs: Databases, deps: CrmDeps) -> uuid.UUID:
    """Sara's deal: 100 units at AED 125.00, sent."""
    deal_id = await sara_deal(dbs, deps)
    await approve_and_send(dbs, deps, deal_id, SARA)
    return deal_id


async def _form(client: httpx.AsyncClient, deal_id: uuid.UUID) -> dict[str, Any]:
    r = await client.get(f"/v1/deals/{deal_id}/quotes/form")
    assert r.status_code == 200, r.text
    return dict(r.json())


async def _shown(client: httpx.AsyncClient, deal_id: uuid.UUID) -> dict[str, Any]:
    """The version the deal page shows: the newest one that was not replaced."""
    versions = (await client.get(f"/v1/deals/{deal_id}/quotes")).json()
    return dict(max((v for v in versions if v["status"] != "superseded"), key=lambda v: v["version_no"]))


async def _made(dbs: Databases, deal_id: uuid.UUID) -> tuple[int, int]:
    """How many versions the deal has, and how many alerts "to approve" went out."""
    async with dbs.transaction(CRM) as s:
        n = await s.scalar(
            select(func.count())
            .select_from(m.QuoteVersion)
            .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
            .where(m.Quote.deal_id == deal_id)
        )
    return n or 0, len(await outbox(dbs, ev.QUOTE_SUBMITTED, deal_id))


def _refusal(r: httpx.Response) -> tuple[int, str]:
    return r.status_code, r.json()["reason"]


# ---------------------------------------------------------------- what a form starts with (17, 33)
async def test_a_form_starts_with_the_quantity_discussed_and_the_buyers_price(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """14:25 on 28 Dec: a quotation for 40 kg went out although the buyer wanted 60 kg."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    for words in ("150 units at AED 100?", "100, my last price"):
        await gw.evaluate_counter(deal_id, D("100.00"), D(150), "telegram", words=words)
    form = await _form(client, deal_id)
    (line,) = form["lines"]
    now = {k: line[k] for k in ("quantity", "unit_price", "quoted_quantity", "quoted_price", "asked_price")}
    assert {k: D(v) for k, v in now.items()} == {
        "quantity": D(150),
        "unit_price": D(120),  # our last offer for it, which the AI gave in the chat
        "quoted_quantity": D(100),
        "quoted_price": D(125),
        "asked_price": D(100),
    }
    assert (form["version_no"], form["status"], form["waits_for"]) == (1, "sent", None)
    talk = form["price_talk"]  # the Special price form
    said = ("unit_price", "quantity", "quoted_price", "offer_price")
    assert [D(talk[k]) for k in said] == [D(100), D(150), D(125), D(120)]


async def test_a_place_and_a_date_stand_in_their_own_fields(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """ "Send to Qatar" stood in the delivery time, the date was gone and the quotation still said EXW."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    before = await _form(client, deal_id)
    assert (before["delivery"], before["check_delivery"], before["incoterm"]) == ("collect", False, "EXW")
    there = OrderChange(city="Murzuk", country="QA", collect=False)
    await gw.change_order(deal_id, there, "send to qatar, murzuk", CLOSER)
    form = await _form(client, deal_id)
    assert (form["delivery"], form["place"], form["delivery_place"]) == ("deliver", *["Murzuk, Qatar"] * 2)
    assert form["delivery_time_text"] == before["delivery_time_text"] and "2099" in form["delivery_time_text"]
    assert form["check_delivery"] is True  # the quotation still says collection: Incoterm and freight
    place = f"/v1/deals/{deal_id}/quotes/revise"
    bad = await client.post(place, json={"delivery_time_text": "send to Qatar"})
    assert _refusal(bad) == (422, "delivery_time_no_date")
    done = await client.post(
        place, json={"delivery_place": form["delivery_place"], "incoterm": "DAP", "freight": "900"}
    )
    assert done.status_code == 201, done.text
    assert (await _form(client, deal_id))["check_delivery"] is False


# ---------------------------------------------------------------- what it shows is what is saved (18, 19)
async def test_the_form_shows_the_price_that_will_be_saved(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    url, before = f"/v1/deals/{deal_id}/quotes/revise", await _made(databases, deal_id)
    fewer = {"base_version_id": (await _form(client, deal_id))["version_id"]} | {
        "lines": [{"line_no": 1, "quantity": "15"}]
    }
    check = await client.post(f"{url}/check", json=fewer)
    assert check.status_code == 200, check.text
    said = check.json()
    assert (D(said["lines"][0]["unit_price"]), said["needs_manager"], said["unchanged"]) == (
        D(160),
        False,
        False,
    )
    low = {**fewer, "lines": [{"line_no": 1, "quantity": "15", "unit_price": "100"}]}
    warned = (await client.post(f"{url}/check", json=low)).json()
    assert (warned["needs_manager"], warned["reason_text"], warned["manager_name"]) == (
        True,
        "the price is below the minimum",
        "The Manager",
    )
    assert await _made(databases, deal_id) == before  # a check saves nothing
    saved = await client.post(url, json=fewer)
    assert saved.status_code == 201, saved.text
    assert [D(ln["unit_price"]) for ln in saved.json()["lines"]] == [D(160)]
    assert D(saved.json()["total"]) == D(said["total"])


async def test_an_old_copy_of_the_form_is_refused(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """15:09-15:11 on 28 Dec: an old copy showed AED 312, the system saved 301 and it was sent."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    url = f"/v1/deals/{deal_id}/quotes/revise"
    old = (await _form(client, deal_id))["version_id"]

    def at(price: str) -> dict[str, Any]:
        return {"base_version_id": old, "lines": [{"line_no": 1, "quantity": "100", "unit_price": price}]}

    first = await client.post(url, json=at("120"))
    assert (first.status_code, first.json()["version_no"]) == (201, 2)
    late = await client.post(url, json=at("122"))
    assert _refusal(late) == (409, "old_version") and "version 2 is the newest" in late.json()["detail"]
    # what the old copy says is what waits already: a double click, not a mistake
    same = await client.post(url, json=at("120"))
    assert (same.status_code, same.json()["id"], same.json()["unchanged"]) == (201, first.json()["id"], True)
    assert [D(ln["unit_price"]) for ln in (await _shown(client, deal_id))["lines"]] == [D(120)]


async def test_the_same_form_sent_again_makes_nothing_new(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    for url, body in (
        (f"/v1/deals/{deal_id}/quotes/revise", {"lines": [{"line_no": 1, "unit_price": "110"}]}),
        (f"/v1/deals/{deal_id}/quotes/manual", {"lines": [SPOON], "delivery_time_text": "10 working days"}),
    ):
        first = await client.post(url, json=body)
        assert (first.status_code, first.json()["unchanged"]) == (201, False), first.text
        once = await _made(databases, deal_id)
        for _ in range(2):
            again = await client.post(url, json=body)
            assert (again.json()["id"], again.json()["unchanged"]) == (first.json()["id"], True)
        assert await _made(databases, deal_id) == once
        assert (await _form(client, deal_id))["waits_for"] == "The Manager"


async def test_nothing_different_from_what_the_buyer_has_is_refused(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    url = f"/v1/deals/{deal_id}/quotes/revise"
    assert _refusal(await client.post(url, json={"note": "again"})) == (422, "no_changes")
    lower = {"lines": [{"line_no": 1, "unit_price": "110"}]}
    assert (await client.post(url, json=lower)).status_code == 201
    await decide(databases, deps, deal_id, MGR, "correct", "Say when it is ready")
    assert _refusal(await client.post(url, json=lower)) == (422, "no_changes")  # sent back like this
    answered = await client.post(url, json={**lower, "note": "It is in the delivery time"})
    assert (answered.status_code, answered.json()["version_no"]) == (201, 3)


async def _revise(client: httpx.AsyncClient, deal_id: uuid.UUID, **said: Any) -> dict[str, Any]:
    """Send the Revise form as the screen does: everything it shows, with what the salesperson changed."""
    form = await _form(client, deal_id)
    body = {
        "base_version_id": form["version_id"],
        "lines": [
            {k: line[k] for k in ("line_no", "quantity", "unit_price")}
            for line in form["lines"]
            if line["line_no"] is not None and line["replaces"] is None
        ],
        **{k: form[k] or "" for k in ("delivery_time_text", "delivery_place", "cover_note")},
        "incoterm": form["incoterm"],
        **said,
    }
    r = await client.post(f"/v1/deals/{deal_id}/quotes/revise", json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


async def test_an_emptied_place_or_cover_note_is_gone(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """The form showed an empty delivery place, and the old one was still printed."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    v2 = await _revise(client, deal_id, delivery_place="Dubai", incoterm="DAP", cover_note="Open to discuss.")
    assert (v2["delivery_place"], v2["cover_note"]) == ("Dubai", "Open to discuss.")
    form = await _form(client, deal_id)
    assert (form["delivery_place"], form["cover_note"]) == ("Dubai", "Open to discuss.")
    assert (await _revise(client, deal_id))["unchanged"] is True
    v3 = await _revise(client, deal_id, cover_note="")
    assert (v3["version_no"], v3["delivery_place"], v3["cover_note"] or None) == (3, "Dubai", None)
    v4 = await _revise(client, deal_id, delivery_place="", incoterm="EXW")
    assert (v4["version_no"], v4["delivery_place"], v4["incoterm"]) == (4, None, "EXW")


async def test_the_date_on_the_form_is_the_one_saved(api: Api, databases: Databases, deps: CrmDeps) -> None:
    """The buyer wants it earlier. Left as it is, their date keeps the warning to verify it; the earlier one
    typed back is what the salesperson can do, and it is not filled in again."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    assert (await _form(client, deal_id))["delivery_warning"] is None  # a salesperson approved that date
    await gw.change_order(
        deal_id, OrderChange(needed_by=date(2099, 1, 20)), "we need it by 20 January", CLOSER
    )
    form = await _form(client, deal_id)
    assert (form["delivery_time_text"], form["delivery_warning"]) == ("By 20 January 2099", CHECK_DATE)
    theirs = await _revise(client, deal_id)
    assert (theirs["delivery_time_text"], theirs["delivery_from_buyer"]) == ("By 20 January 2099", True)
    ours = await _revise(client, deal_id, delivery_time_text="By 31 January 2099")
    assert (ours["delivery_time_text"], ours["delivery_from_buyer"]) == ("By 31 January 2099", False)
    after = await _form(client, deal_id)
    assert (after["delivery_time_text"], after["delivery_warning"]) == ("By 31 January 2099", None)


async def test_the_place_the_buyer_named_since_stands_in_the_form(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    exact = "Dubai, Jebel Ali gate 4"  # the salesperson's own words for it
    await _revise(client, deal_id, delivery_place=exact, incoterm="DAP")
    await approve_and_send(databases, deps, deal_id, SARA)
    await gw.change_order(deal_id, OrderChange(city="Dubai", country="AE", collect=False), "to Dubai", CLOSER)
    there = OrderChange(city="Murzuk", country="QA", collect=False)
    await gw.change_order(deal_id, there, "send it to Murzuk in Qatar", CLOSER)
    form = await _form(client, deal_id)
    assert (form["delivery_place"], form["check_delivery"]) == ("Murzuk, Qatar", True)
    v3 = await _revise(client, deal_id, delivery_place="Murzuk, Qatar: warehouse 2")
    assert v3["delivery_place"] == "Murzuk, Qatar: warehouse 2"
    form = await _form(client, deal_id)  # the quotation that waits has it already, in better words
    assert (form["delivery_place"], form["check_delivery"]) == ("Murzuk, Qatar: warehouse 2", False)


async def test_a_product_the_buyer_took_instead_is_not_shown_as_the_quoted_one(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(databases, deps)
    async with databases.transaction(CRM) as s:
        s.add(m.Product(sku="FOIL-30", name="Aluminium foil 30 cm", category_code=LIST_CATEGORY))
    await gw.change_order(deal_id, OrderChange(product_sku="FOIL-30"), "no, the foil 30 cm instead", CLOSER)
    (line,) = (await _form(client, deal_id))["lines"]
    assert (line["description"], line["line_no"]) == ("Aluminium foil 30 cm", 1)
    assert line["replaces"] is not None and "750 ml" in line["replaces"]
    assert line["unit_price"] is None and line["why"]


async def test_the_first_manual_form_shows_what_the_quotation_will_print(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await list_deal(CrmGatewayImpl(databases, deps))  # they need it by 31 January 2099
    await assign(databases, deal_id, SALES_ID)
    form = await _form(client, deal_id)
    assert (form["version_id"], form["delivery_time_text"]) == (None, "By 31 January 2099")
    assert form["delivery_warning"] == CHECK_DATE
    url = f"/v1/deals/{deal_id}/quotes/manual"
    body = {"lines": [SPOON], "delivery_time_text": form["delivery_time_text"], "incoterm": "EXW"}
    made = (await client.post(url, json=body)).json()
    assert (made["delivery_time_text"], made["delivery_warning"]) == ("By 31 January 2099", CHECK_DATE)


async def test_a_manual_quotation_is_in_the_currency_its_prices_were_typed_in(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    """The buyer asks for dollars while the first quotation waits: AED 12.50 never becomes USD 12.50."""
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await sara_deal(databases, deps)
    assert (await _form(client, deal_id))["asked_currency"] is None
    async with databases.transaction(CRM) as s:
        await s.execute(update(m.Deal).where(m.Deal.id == deal_id).values(currency="USD"))
    form = await _form(client, deal_id)
    assert (form["currency"], form["asked_currency"]) == ("AED", "USD")
    url = f"/v1/deals/{deal_id}/quotes/manual"
    for typed_in in ("AED", "USD"):
        checked = await client.post(f"{url}/check", json={"lines": [SPOON], "currency": typed_in})
        assert checked.json()["currency"] == typed_in
    made = (await client.post(url, json={"lines": [SPOON], "currency": form["currency"]})).json()
    assert (made["currency"], D(made["lines"][0]["unit_price"])) == ("AED", D("12.50"))
    bad = await client.post(url, json={"lines": [SPOON], "currency": "EUR"})
    assert _refusal(bad) == (422, "currency")


# ---------------------------------------------------------------- a manual quotation (38, 39)
async def test_a_manual_quotation_says_why_the_manager_is_asked_and_how_it_is_delivered(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    url = f"/v1/deals/{deal_id}/quotes/manual"
    body = {
        "lines": [SPOON],
        "delivery_time_text": "By 9 January 2027",
        "incoterm": "DAP",
        "delivery_place": "Dubai, United Arab Emirates",
        "freight": "150",
        "freight_description": "Delivery to Dubai",
    }
    before = await _made(databases, deal_id)
    said = (await client.post(f"{url}/check", json=body)).json()
    assert (said["needs_manager"], said["reason_text"]) == (True, "no catalogue price for this item")
    assert D(said["subtotal"]) == D(40) * D("12.50") + D(150)
    assert await _made(databases, deal_id) == before
    listed = {**SPOON, "product_id": str(LIST_PRODUCT_ID), "unit_price": "140", "pieces_per_unit": 500}
    free = await client.post(f"{url}/check", json={**body, "lines": [listed]})
    assert (free.status_code, free.json()["needs_manager"]) == (200, False)  # 40 units: minimum 127.50
    place = await client.post(url, json={**body, "delivery_time_text": "to Dubai"})
    assert _refusal(place) == (422, "delivery_time_no_date")

    made = (await client.post(url, json=body)).json()
    assert (made["incoterm"], made["delivery_place"], made["delivery_time_text"]) == (
        "DAP",
        "Dubai, United Arab Emirates",
        "By 9 January 2027",
    )
    assert [(ln["line_type"], ln["description"], ln["by_hand"]) for ln in made["lines"]] == [
        ("product", "White Spoon-HD", True),
        ("freight", "Delivery to Dubai", False),
    ]
    a = await open_approval(databases, deal_id)
    assert (a.kind, a.reason, a.required_role) == ("special_price", "no_catalogue_price", "manager")
    asked = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert asked["reason"] == "no_catalogue_price"
    assert asked["headline"].startswith("Manager approval on D-") and "Special" not in asked["headline"]
    auth.as_(Role.MANAGER, MGR_ID)
    inbox = [i for i in (await client.get("/v1/inbox")).json() if i["deal_id"] == str(deal_id)]
    assert [i["title"].split(": ", 1)[1] for i in inbox] == ["no catalogue price for this item"]


async def test_a_price_below_the_minimum_keeps_its_own_name(
    databases: Databases, deps: CrmDeps, api: Api
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    lower = {"lines": [{"line_no": 1, "unit_price": "110"}]}
    made = await client.post(f"/v1/deals/{deal_id}/quotes/revise", json=lower)
    assert made.json()["manager_step"]["reason_text"] == "the price is below the minimum"
    asked = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert asked["headline"].startswith("Special price to approve on D-")


async def test_a_hand_price_the_manager_approved_is_not_asked_again(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    manual = {"lines": [SPOON], "delivery_time_text": "10 working days"}
    assert (await client.post(f"/v1/deals/{deal_id}/quotes/manual", json=manual)).status_code == 201
    await decide(databases, deps, deal_id, MGR)
    await approve_and_send(databases, deps, deal_id, SARA)
    url = f"/v1/deals/{deal_id}/quotes/revise"

    async def asks(**line: str) -> tuple[bool, str | None]:
        r = await client.post(f"{url}/check", json={"lines": [{"line_no": 1, **line}]})
        assert r.status_code == 200, r.text
        return r.json()["needs_manager"], r.json()["reason"]

    assert await asks(quantity="60", unit_price="12.50") == (False, None)
    assert await asks(quantity="40", unit_price="13") == (False, None)
    assert await asks(quantity="40", unit_price="12") == (True, "no_catalogue_price")
    assert await asks(quantity="30", unit_price="12.50") == (True, "no_catalogue_price")


# ---------------------------------------------------------------- the manager's part, for everybody (44)
async def _manual(client: httpx.AsyncClient, deal_id: uuid.UUID, price: str = "12.50") -> dict[str, Any]:
    body = {"lines": [{**SPOON, "unit_price": price}], "delivery_time_text": "10 working days"}
    r = await client.post(f"/v1/deals/{deal_id}/quotes/manual", json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


async def _told(dbs: Databases, deal_id: uuid.UUID) -> list[dict[str, Any]]:
    """What the salesperson was told about a decision (the MD's own notice of a manager's step aside)."""
    notices = await outbox(dbs, ev.STAFF_NOTICE, deal_id)
    return [n for n in notices if str(n["key"]).startswith("decided:")]


async def _label(client: httpx.AsyncClient, deal_id: uuid.UUID) -> str | None:
    """The small label on the deal's card on the Leads page; the deal page says the same."""
    number = (await client.get(f"/v1/deals/{deal_id}")).json()
    listed = (await client.get("/v1/deals", params={"q": number["number"]})).json()["items"]
    (card,) = [d for d in listed if d["id"] == str(deal_id)]
    assert card["manager_approval"] == number["manager_approval"]
    label: str | None = card["manager_approval"]
    return label


async def test_everybody_sees_who_a_quotation_waits_for_and_who_approved_it(
    api: Api, databases: Databases, deps: CrmDeps
) -> None:
    client, auth = api
    deal_id = await _sent(databases, deps)
    auth.as_(Role.SALES, SALES_ID)
    assert (await _shown(client, deal_id))["manager_step"] is None and await _label(client, deal_id) is None
    await _manual(client, deal_id)
    seen = []
    for role, who in ((Role.SALES, SALES_ID), (Role.MANAGER, MGR_ID)):
        auth.as_(role, who)
        shown = await _shown(client, deal_id)
        seen.append(shown["manager_step"])
        assert shown["approval"]["assigned_user_name"] == "The Manager"
    assert seen[0] == seen[1]  # the salesperson reads what the manager reads
    box = seen[0]
    assert (box["state"], box["made"], box["manager_name"], box["manager_role"], box["asked_by_name"]) == (
        "waiting",
        "manual",
        "The Manager",
        "manager",
        "Sara",
    )
    assert box["reason_text"] == "no catalogue price for this item"
    assert await _label(client, deal_id) == "waiting"

    await decide(databases, deps, deal_id, MGR)  # the manager's price approval; the salesperson's is next
    shown = await _shown(client, deal_id)
    assert (shown["manager_step"]["state"], shown["approval"]["assigned_user_name"]) == ("approved", "Sara")
    assert await _label(client, deal_id) == "approved"
    number = (await client.get(f"/v1/deals/{deal_id}")).json()["number"]
    told = (await outbox(databases, ev.QUOTE_SUBMITTED, deal_id))[-1]
    assert told["approver"]["name"] == "Sara"
    assert told["headline"] == f"The Manager approved your manual quotation for {number}"
    assert await _told(databases, deal_id) == []  # one alert, not two

    await approve_and_send(databases, deps, deal_id, MGR)  # the manager approves the second step too
    assert (await _shown(client, deal_id))["manager_step"]["state"] == "sent"
    assert await _label(client, deal_id) is None
    (notice,) = await _told(databases, deal_id)
    assert [p["name"] for p in notice["notify"]] == ["Sara"]
    assert notice["text"] == (
        f"The Manager approved your manual quotation for {number}: it goes to the buyer now"
    )
    timeline = (await client.get(f"/v1/deals/{deal_id}/timeline")).json()
    lines = [t["summary"] for t in (timeline["items"] if isinstance(timeline, dict) else timeline)]
    assert any("no catalogue price for this item): approved by The Manager" in ln for ln in lines)


@pytest.mark.parametrize(
    ("decision", "state", "said"),
    [
        ("correct", "correction", "asks for a correction of your manual quotation for"),
        ("reject", "rejected", "rejected your manual quotation for"),
    ],
)
async def test_a_correction_or_a_refusal_reaches_the_salesperson_with_the_note(
    api: Api, databases: Databases, deps: CrmDeps, decision: str, state: str, said: str
) -> None:
    client, auth = api
    auth.as_(Role.SALES, SALES_ID)
    deal_id = await _sent(databases, deps)
    await _manual(client, deal_id)
    await decide(databases, deps, deal_id, MGR, decision, "The cost went up, use 14")
    shown = await _shown(client, deal_id)
    box = shown["manager_step"]
    assert (box["state"], box["note"], box["reason"]) == (
        state,
        "The cost went up, use 14",
        "no_catalogue_price",
    )
    (notice,) = await _told(databases, deal_id)
    assert said in notice["text"] and "The cost went up, use 14" in notice["text"]
    assert [p["name"] for p in notice["notify"]] == ["Sara"] and await _label(client, deal_id) is None
    # the Revise button of the box works, also after a refusal
    revised = await client.post(
        f"/v1/deals/{deal_id}/quotes/revise",
        json={
            "base_version_id": shown["id"],
            "lines": [{"line_no": 1, "quantity": "40", "unit_price": "14"}],
        },
    )
    assert revised.status_code == 201, revised.text
    assert revised.json()["manager_step"]["state"] == "waiting"
    assert (await _shown(client, deal_id))["id"] == revised.json()["id"]
