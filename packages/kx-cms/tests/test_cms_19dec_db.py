"""19 Dec (#353 #354 #355): one packing field, the checked rich text, and the editor's screens: the list's
columns, bulk actions, the display order, search, one version in full, deleted media, where a file is used
and renaming it. None of it changes what the AI reads: the same packing words, the text without formatting."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from kx.cms import CmsDeps, ContentService, ManifestCache, build_public_router, plain_document
from kx.cms.content.admin_router import build_admin_router
from kx.cms.content.schemas import Product
from kx.cms.media.router import build_media_router
from kx.cms.models import MediaAsset
from kx.core import events as ev
from kx.core.auth import Principal, Role, current_principal
from kx.core.db import Databases
from kx.core.errors import RuleViolation, install_problem_handlers
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
ACTOR = "user:test"
FAMILY = {"en": {"name": "Aluminium Containers", "short": "Containers"}, "ar": {"name": "حاويات ألمنيوم"}}
EDITOR = Principal("user:ed", uuid.uuid4(), Role.CONTENT_EDITOR, mfa=True, is_human=True, name="Edna Editor")
MANAGER = Principal("user:mg", uuid.uuid4(), Role.MANAGER, mfa=True, is_human=True, name="Manny Manager")


def product(ref: str, **extra: Any) -> dict[str, Any]:
    """A product as an editor or an old ERP draft saved it before 19 Dec: the packing still in `qty`."""
    return {"en": {"family": "containers", "ref": ref, "name": "Aluminium Container & Lid", **extra}}


@pytest.fixture
async def dbs(databases: Databases) -> Databases:
    async with databases.transaction(LogicalDb.CMS) as s:
        await s.execute(
            text(
                "TRUNCATE cms.versions, cms.documents, cms.media_assets, cms.audit_log, "
                "cms.outbox_events, cms.inbox_events"
            )
        )
        await s.execute(text("UPDATE cms.state SET revision = 0"))
    return databases


async def publish(dbs: Databases, collection: str, key: str, data: dict[str, Any]) -> None:
    svc = ContentService()
    async with dbs.transaction(LogicalDb.CMS) as s:
        await svc.save_draft(s, collection, key, data, actor=ACTOR)
        await svc.publish(s, collection, key, actor=ACTOR)


async def outbox(dbs: Databases) -> list[tuple[str, dict[str, Any]]]:
    async with dbs.transaction(LogicalDb.CMS) as s:
        rows = await s.execute(text("SELECT event_type, payload FROM cms.outbox_events ORDER BY sequence"))
        return [(r[0], r[1]) for r in rows.all()]


class Who:
    principal = EDITOR


def _app(dbs: Databases, who: type[Who]) -> FastAPI:
    app = FastAPI()
    install_problem_handlers(app)
    deps = CmsDeps(databases=dbs, preview_secret="test-preview-secret", media_base_url="https://media.test")
    app.include_router(build_admin_router(deps))
    app.include_router(build_media_router(deps))
    app.include_router(build_public_router(deps, ManifestCache(dbs, check_seconds=0)))
    app.dependency_overrides[current_principal] = lambda: who.principal
    return app


def client(dbs: Databases, who: type[Who] = Who) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=_app(dbs, who)), base_url="http://cms")


async def test_one_packing_field_and_the_same_words_for_the_ai(dbs: Databases) -> None:
    """#353: an old `qty` moves into "Pieces per unit"; the AI's knowledge text, the site map and the CRM's
    product details carry the same words; the website still finds a read-only `qty`."""
    await publish(dbs, "families", "containers", FAMILY)
    await publish(dbs, "products", "ac-8325", product("8325", qty="1 x 1000 pcs"))
    svc = ContentService()
    async with dbs.transaction(LogicalDb.CMS) as s:
        live = (await svc.get(s, "products", "ac-8325")).published
        doc = await plain_document(s, "products", "ac-8325", "en")
    assert live is not None and "qty" not in live.data["en"]
    assert live.data["en"]["specs"] == {"pieces_per_carton": "1 x 1000 pcs"}
    assert doc is not None and "packing 1 x 1000 pcs" in doc.text
    (p,) = (await ManifestCache(dbs, check_seconds=0).manifest()).products
    assert p.packing == "1 x 1000 pcs" and p.specs == {}  # given once, as before
    crm = [e for t, e in await outbox(dbs) if t == ev.CATALOGUE_PRODUCT_PUBLISHED]
    assert crm[-1]["spec"]["packing"] == "1 x 1000 pcs"
    async with client(dbs) as c:
        data = (await c.get("/v1/content/products/ac-8325")).json()["product"]["data"]
    assert data["qty"] == "1 x 1000 pcs" and data["specs"]["pieces_per_carton"] == "1 x 1000 pcs"
    schema = Product.model_json_schema()
    assert "qty" not in schema["properties"]
    assert schema["$defs"]["Specs"]["properties"]["pieces_per_carton"]["title"] == "Pieces per unit"
    assert schema["$defs"]["Specs"]["properties"]["units_per_carton"]["title"] == "Units per shipping carton"


async def test_rich_text_is_checked_and_the_ai_reads_plain_words(dbs: Databases) -> None:
    """#354: bold, italic, lists, headings and safe links are kept for the website; HTML and unsafe links are
    refused; the AI's knowledge text gets the words without the formatting."""
    await publish(dbs, "families", "containers", FAMILY)
    rich = "## Strong lids\n\n**Oven safe** and *freezer safe*.\n\n- 1000 ml\n- [Ask us](/contact)"
    await publish(dbs, "products", "ac-8325", product("8325", description=rich))
    svc = ContentService()
    async with dbs.transaction(LogicalDb.CMS) as s:
        live = (await svc.get(s, "products", "ac-8325")).published
        doc = await plain_document(s, "products", "ac-8325", "en")
    assert live is not None and live.data["en"]["description"] == rich  # kept for the website
    assert doc is not None and "Oven safe and freezer safe." in doc.text and "Ask us" in doc.text
    assert "**" not in doc.text and "](/contact)" not in doc.text and "## " not in doc.text
    for bad in ("<b>bold</b>", "[click](javascript:alert(1))", "![lid](https://x.test/lid.png)", "# Title"):
        async with dbs.transaction(LogicalDb.CMS) as s:
            with pytest.raises(RuleViolation) as refused:
                await svc.save_draft(s, "products", "ac-9", product("9", description=bad), actor=ACTOR)
        assert refused.value.extra["reason"] == "cms_invalid"
    schema = Product.model_json_schema()
    assert schema["properties"]["description"]["x-format"] == "rich-text"
    assert schema["properties"]["erp_match"]["x-admin"] is True


async def test_the_editors_list_bulk_order_search_and_versions(dbs: Databases) -> None:
    """#355: the list says who made and changed each document, shows its first picture and a missing
    Arabic; bulk actions go one by one; the order changes without a draft; search reads the text only."""
    await publish(dbs, "families", "containers", FAMILY)
    photo = [{"url": "https://media.test/ac-8325.webp"}]
    async with client(dbs) as c:
        first = {"en": {**product("8325")["en"], "photos": photo, "specs": {"capacity": "500 ml"}}}
        first["ar"] = {"name": "حاوية ألمنيوم"}
        assert (await c.put("/v1/cms/collections/products/ac-8325", json={"data": first})).status_code == 200
        assert (
            await c.put("/v1/cms/collections/products/ac-8342", json={"data": product("8342")})
        ).is_success
        assert (await c.post("/v1/cms/collections/products/ac-8342/publish", json={})).is_success
        listed = {d["key"]: d for d in (await c.get("/v1/cms/collections/products")).json()}
        one, two = listed["ac-8325"], listed["ac-8342"]
        assert one["title"] == "Aluminium Container & Lid (8325, 500 ml)"
        assert (one["created_by"], one["updated_by"]) == ("Edna Editor", "Edna Editor")
        assert one["thumbnail"] == "https://media.test/ac-8325.webp" and two["thumbnail"] is None
        assert one["missing_arabic"] is False and two["missing_arabic"] is True

        bulk = await c.post(
            "/v1/cms/collections/products/bulk",
            json={"action": "publish", "keys": ["ac-8325", "ac-8342", "nope"], "note": "launch"},
        )
        assert bulk.status_code == 200
        body = bulk.json()
        assert body["done"] == ["ac-8325"]
        assert {r["key"]: r["reason"] for r in body["refused"]} == {
            "ac-8342": "cms_no_draft",
            "nope": "not_found",
        }

        before = len(await outbox(dbs))
        order = await c.put("/v1/cms/order/products", json={"keys": ["ac-8342"]})
        assert order.json()["keys"] == ["ac-8342", "ac-8325"]
        assert [d["key"] for d in (await c.get("/v1/cms/collections/products")).json()] == [
            "ac-8342",
            "ac-8325",
        ]
        (moved,) = [e for t, e in (await outbox(dbs))[before:] if t == ev.CONTENT_PUBLISHED]
        assert "products" in moved["tags"] and "family:containers" in moved["tags"]
        assert (await c.get("/v1/cms/collections/products/ac-8342")).json()["draft"] is None  # no draft
        unknown = await c.put("/v1/cms/order/products", json={"keys": ["ghost"]})
        assert unknown.status_code == 422 and unknown.json()["reason"] == "cms_order_unknown"

        hits = (await c.get("/v1/cms/search", params={"q": "8342"})).json()
        assert [(h["collection"], h["key"], h["status"]) for h in hits] == [
            ("products", "ac-8342", "published")
        ]
        assert (await c.get("/v1/cms/search", params={"q": "family"})).json() == []  # a field's name
        arabic = (await c.get("/v1/cms/search", params={"q": "حاويات"})).json()
        assert [h["key"] for h in arabic] == ["containers"]

        v1 = await c.get("/v1/cms/collections/products/ac-8325/versions/1")
        assert v1.status_code == 200 and v1.json()["data"]["en"]["ref"] == "8325"
        assert (await c.get("/v1/cms/collections/products/ac-8325/versions/9")).status_code == 404

        gone = await c.post(
            "/v1/cms/collections/products/bulk",
            json={"action": "delete", "keys": ["ac-8342"], "reason": "old"},
        )
        assert gone.json()["done"] == ["ac-8342"]
    Who.principal = MANAGER
    try:
        async with client(dbs) as c:
            deleted = (await c.get("/v1/cms/deleted")).json()
            assert [(d["key"], d["title"], d["delete_reason"]) for d in deleted] == [
                ("ac-8342", "Aluminium Container & Lid (8342)", "old")
            ]
            detail = (await c.get("/v1/cms/deleted/products/ac-8342")).json()
            assert detail["title"] == "Aluminium Container & Lid (8342)"
    finally:
        Who.principal = EDITOR


async def test_media_deleted_list_usage_and_rename(dbs: Databases) -> None:
    """#355: where a library file is used (draft or live, which field), renaming it keeps its address, and the
    manager's list of deleted files to restore from."""
    await publish(dbs, "families", "containers", FAMILY)
    asset_id = uuid.uuid4()
    async with dbs.transaction(LogicalDb.CMS) as s:
        s.add(
            MediaAsset(
                id=asset_id,
                object_key="img/ab/lid.webp",
                sha256="a" * 64,
                filename="IMG_0042.webp",
                content_type="image/webp",
                size_bytes=1000,
                alt={},
                confirmed=True,
                created_by=ACTOR,
            )
        )
    await publish(dbs, "products", "ac-8325", product("8325", photos=[{"asset_id": str(asset_id)}]))
    async with client(dbs) as c:
        (row,) = (await c.get("/v1/cms/collections/products")).json()
        assert row["thumbnail"] == "https://media.test/img/ab/lid.webp"
        used = (await c.get(f"/v1/cms/media/{asset_id}/usage")).json()
        assert used == [
            {
                "collection": "products",
                "key": "ac-8325",
                "title": "Aluminium Container & Lid",
                "status": "published",
                "fields": ["en.photos.0"],
            }
        ]
        renamed = await c.patch(f"/v1/cms/media/{asset_id}", json={"filename": "lid-8325.webp"})
        assert renamed.json()["filename"] == "lid-8325.webp"
        assert renamed.json()["src"] == "https://media.test/img/ab/lid.webp"  # the same file and address
        bad = await c.patch(f"/v1/cms/media/{asset_id}", json={"filename": "../etc/passwd"})
        assert bad.status_code == 422
        assert (await c.delete(f"/v1/cms/media/{asset_id}", params={"reason": "blurred"})).is_success
        assert (await c.get("/v1/cms/media/deleted")).status_code == 403  # manager and MD only
    Who.principal = MANAGER
    try:
        async with client(dbs) as c:
            (gone,) = (await c.get("/v1/cms/media/deleted")).json()
            assert (gone["id"], gone["delete_reason"], gone["deleted_by_name"]) == (
                str(asset_id),
                "blurred",
                "Edna Editor",
            )
    finally:
        Who.principal = EDITOR
