"""§20.11 admin settings in automation (11 Nov plan WP28): regional WhatsApp numbers and message templates."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from kx.automation.admin.router import build_router
from kx.core.auth import Principal, Role, current_principal
from kx.core.errors import install_problem_handlers

pytestmark = pytest.mark.db
ADMIN = Principal("admin", uuid.uuid4(), Role.ADMIN, mfa=True, is_human=True)


@pytest.fixture
async def client(auto_db: Any) -> AsyncIterator[tuple[httpx.AsyncClient, list[Principal]]]:
    who = [ADMIN]
    app = FastAPI()
    install_problem_handlers(app)
    app.include_router(build_router(auto_db))
    app.dependency_overrides[current_principal] = lambda: who[0]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, who


async def test_whatsapp_template_waits_for_meta_then_is_usable(
    client: tuple[httpx.AsyncClient, list[Principal]],
) -> None:
    c, _ = client
    body = {
        "channel": "whatsapp",
        "name": "staff_reopen",
        "language": "en",
        "body": "{{1}} from {{2}} here about your order - reply to continue.",
    }
    body = body | {"name": f"staff_reopen_{uuid.uuid4().hex[:6]}"}
    r = await c.put("/v1/admin/message-templates", json=body)
    assert r.status_code == 200 and r.json()["provider_status"] == "submitted" and r.json()["version"] == 1
    v1 = r.json()["id"]
    r = await c.put("/v1/admin/message-templates", json=body | {"body": "fixed typo {{1}} {{2}}"})
    assert r.json()["id"] == v1  # not approved yet: changed in place
    r = await c.post(f"/v1/admin/message-templates/{v1}/status", json={"provider_status": "approved"})
    assert r.json()["provider_status"] == "approved" and r.json()["live"]

    # 18 Nov: editing the live version never stops it: a new version waits for Meta under its own name
    r = await c.put("/v1/admin/message-templates", json=body | {"body": "changed text {{1}} {{2}}"})
    v2 = r.json()
    assert v2["provider_status"] == "submitted" and v2["version"] == 2 and not v2["live"]
    assert v2["provider_name"] == f"{body['name']}_v2"
    versions = {
        t["version"]: t
        for t in (await c.get("/v1/admin/message-templates")).json()
        if t["name"] == body["name"]
    }
    assert versions[1]["live"] and versions[1]["body"] == "fixed typo {{1}} {{2}}"  # still the one sent

    r = await c.post(f"/v1/admin/message-templates/{v2['id']}/status", json={"provider_status": "approved"})
    assert r.json()["live"]
    versions = {
        t["version"]: t
        for t in (await c.get("/v1/admin/message-templates")).json()
        if t["name"] == body["name"]
    }
    assert versions[1]["provider_status"] == "superseded" and versions[2]["live"]  # history kept
    current = [
        t
        for t in (await c.get("/v1/admin/message-templates?current_only=true")).json()
        if t["name"] == body["name"]
    ]
    assert [t["version"] for t in current] == [2]


async def test_email_template_edits_go_live_and_keep_history(
    client: tuple[httpx.AsyncClient, list[Principal]],
) -> None:
    c, who = client
    who[0] = Principal("mgr", uuid.uuid4(), Role.MANAGER, mfa=True, is_human=True)  # managers edit too
    body = {
        "channel": "email",
        "name": f"followup_{uuid.uuid4().hex[:6]}",
        "language": "en",
        "subject": "Your quotation",
        "body": "Hi {{1}}, any questions about the quotation?",
    }
    first = (await c.put("/v1/admin/message-templates", json=body)).json()
    second = (
        await c.put("/v1/admin/message-templates", json=body | {"body": "Hello {{1}}, shall we go ahead?"})
    ).json()
    assert first["live"] and second["live"] and second["version"] == 2 and second["provider_name"] is None
    versions = {
        t["version"]: t["provider_status"]
        for t in (await c.get("/v1/admin/message-templates")).json()
        if t["name"] == body["name"]
    }
    assert versions == {1: "superseded", 2: "approved"}
    who[0] = Principal("sales", uuid.uuid4(), Role.SALES, mfa=True, is_human=True)
    assert (await c.put("/v1/admin/message-templates", json=body)).status_code == 403


async def test_regional_numbers_and_admin_only(client: tuple[httpx.AsyncClient, list[Principal]]) -> None:
    c, who = client
    accounts = (await c.get("/v1/admin/channel-accounts")).json()
    assert accounts and "secret_ref" not in accounts[0]
    r = await c.patch(f"/v1/admin/channel-accounts/{accounts[0]['id']}", json={"countries": ["SA", "AE"]})
    assert r.status_code == 200 and r.json()["countries"] == ["SA", "AE"]
    who[0] = Principal("sales", uuid.uuid4(), Role.SALES, mfa=True, is_human=True)
    assert (
        await c.patch(f"/v1/admin/channel-accounts/{accounts[0]['id']}", json={"is_default": True})
    ).status_code == 403


# ---------------------------------------------------------------- WP-E7 (API-01): set-up on a fresh install
BOT = {
    "channel": "telegram",
    "provider": "telegram_bot",
    "external_account_id": "7000001",
    "display_name": "Arifa bot",
    "address": "@ArifaPackbot",
    "secret_ref": "env:KX_AUTO_TELEGRAM__BOT_TOKEN",
    "purpose": "customer",
    "is_default": True,
}


async def test_admin_adds_channel_accounts_without_sql(
    client: tuple[httpx.AsyncClient, list[Principal]],
) -> None:
    c, who = client
    r = await c.post("/v1/admin/channel-accounts", json=BOT)
    assert r.status_code == 201, r.text
    bot = r.json()
    assert bot["channel"] == "telegram" and bot["is_default"] and "secret_ref" not in bot
    assert bot["id"] in {a["id"] for a in (await c.get("/v1/admin/channel-accounts")).json()}

    # the same provider account twice, and a second default for telegram / customer, are refused
    assert (await c.post("/v1/admin/channel-accounts", json=BOT)).status_code == 409
    second = BOT | {"external_account_id": "7000002", "address": "@ArifaPack2bot"}
    assert (await c.post("/v1/admin/channel-accounts", json=second)).status_code == 409
    r = await c.post("/v1/admin/channel-accounts", json=second | {"is_default": False})
    assert r.status_code == 201
    # making the second one default by an edit is refused too (unset the first one first)
    assert (
        await c.patch(f"/v1/admin/channel-accounts/{r.json()['id']}", json={"is_default": True})
    ).status_code == 409

    # a regional WhatsApp number: the number and the countries are stored the way routing matches them
    ksa = {
        "channel": "whatsapp",
        "provider": "meta_cloud",
        "external_account_id": "100000000000009",
        "display_name": "Arifa Pack KSA",
        "address": "+966 50 123 4567",
        "secret_ref": "env:KX_AUTO_WHATSAPP__ACCESS_TOKEN",
        "region": "ksa",
        "countries": ["sa"],
    }
    r = await c.post("/v1/admin/channel-accounts", json=ksa)
    assert r.status_code == 201 and r.json()["address"] == "+966501234567" and r.json()["countries"] == ["SA"]
    assert (
        await c.post("/v1/admin/channel-accounts", json=ksa | {"provider": "stalwart"})
    ).status_code == 422

    # #168 (16 Dec): the manager manages the channel accounts too (with the authenticator); a salesperson
    # never; nobody without the authenticator
    who[0] = Principal("manager", uuid.uuid4(), Role.MANAGER, mfa=True, is_human=True)
    assert (await c.get("/v1/admin/channel-accounts")).status_code == 200
    third = BOT | {"external_account_id": "7000003", "is_default": False}
    assert (await c.post("/v1/admin/channel-accounts", json=third)).status_code == 201
    who[0] = Principal("sales", uuid.uuid4(), Role.SALES, mfa=True, is_human=True)
    fourth = BOT | {"external_account_id": "7000004", "is_default": False}
    assert (await c.post("/v1/admin/channel-accounts", json=fourth)).status_code == 403
    who[0] = Principal("admin", uuid.uuid4(), Role.ADMIN, mfa=False, is_human=True)
    assert (await c.post("/v1/admin/channel-accounts", json=fourth)).status_code == 403


async def test_launch_day_template_import_is_safe_to_run_again(auto_db: Any) -> None:
    from kx.automation.admin.service import import_templates, parse_templates
    from kx.automation.models import MessageTemplate
    from kx.core.settings import LogicalDb

    entries = parse_templates(
        [
            # the same text as the seeded, approved quote_ready: left alone
            {"channel": "whatsapp", "name": "quote_ready", "body": "Your quote {{1}} total {{2}}"},
            {"channel": "email", "name": "quote_sent", "subject": "Your quote", "body": "Dear {{1}}"},
            {"channel": "whatsapp", "name": "welcome", "body": "Hello {{1}}", "provider_status": "approved"},
            {
                "channel": "whatsapp",
                "name": "draft_one",
                "body": "not approved",
                "provider_status": "approved",
            },
        ]
    )
    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        first = await import_templates(s, entries, by="system:test")
    assert first.unchanged == ["whatsapp/quote_ready/en v1"]
    assert first.created == ["email/quote_sent/en v1 approved", "whatsapp/welcome/en v1 approved"]
    assert first.approved == ["whatsapp/draft_one/en v1"]  # Meta's approval recorded on the same text

    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        again = await import_templates(s, entries, by="system:test")
    assert again.created == again.updated == again.approved == [] and len(again.unchanged) == 4

    # a changed text of a live WhatsApp template is a new version waiting for Meta; v1 keeps sending
    changed = parse_templates([{"channel": "whatsapp", "name": "quote_ready", "body": "Quote {{1}}: {{2}}"}])
    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        report = await import_templates(s, changed, by="system:test")
        rows = (
            (
                await s.execute(
                    select(MessageTemplate)
                    .where(MessageTemplate.name == "quote_ready")
                    .order_by(MessageTemplate.version)
                )
            )
            .scalars()
            .all()
        )
    assert report.updated == ["whatsapp/quote_ready/en v2 submitted"]
    assert [(t.version, t.provider_status, t.provider_name) for t in rows] == [
        (1, "approved", None),
        (2, "submitted", "quote_ready_v2"),
    ]
