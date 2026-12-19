"""The CMS admin API for content editors (`/v1/cms`, SRS §7). Staff sign in through the CRM's login
(`/v1/auth`); the content editor role (SRS §3, D54) edits and publishes content and has no CRM access. Admin,
manager and MD may do the same.

Every content type is described by `GET /v1/cms/collections` (its JSON Schema), so the admin screens can draw
a form for each collection without a code change when a field is added.
"""

# No `from __future__ import annotations` here: FastAPI resolves the dependencies' annotations at runtime.

from datetime import datetime
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kx.cms._shared.access import EDITORS, actor_name_of, actor_of
from kx.cms._shared.localized import BASE_LOCALE
from kx.cms._shared.paths import preview_path
from kx.cms.content.reader import site_settings, thumbnails
from kx.cms.content.schemas import COLLECTIONS
from kx.cms.content.schemas_api import (
    BulkIn,
    BulkOut,
    BulkRefusal,
    CollectionInfo,
    DocumentOut,
    DocumentSummary,
    OrderIn,
    OrderOut,
    PreviewIn,
    PreviewOut,
    PublishIn,
    SaveDraftIn,
    SearchHitOut,
    VersionOut,
    VersionSummary,
)
from kx.cms.content.service import DocumentView, VersionView
from kx.cms.deps import CmsDeps
from kx.cms.preview import service as preview
from kx.core.auth import Principal, Role, require_role
from kx.core.errors import DomainError, NotFound, Unavailable
from kx.core.settings import LogicalDb

TITLES: Final = {
    "site": "Site settings",
    "pages": "Pages",
    "families": "Product families",
    "products": "Products",
    "tour_chapters": "Factory tour chapters",
    "stations": "Quality line stations",
    "faqs": "FAQs",
    "certificates": "Certificates",
    "clients": "Client logos",
    "industries": "Industries",
    "stories": "Customer stories",
    "leadership": "Leadership",
}


def _version(v: VersionView | None) -> VersionOut | None:
    return VersionOut.model_validate(v) if v else None


def _document(d: DocumentView) -> DocumentOut:
    return DocumentOut(
        collection=d.collection,
        key=d.key,
        sort_order=d.sort_order,
        updated_at=d.updated_at,
        draft=_version(d.draft),
        published=_version(d.published),
    )


# Codes, ids and names that are the same in every language (never "missing Arabic")
_SAME_IN_EVERY_LANGUAGE: Final = frozenset(
    {
        "ref",
        "code",
        "family",
        "range",
        "path",
        "clip",
        "industry",
        "page",
        "product",
        "timezone",
        "valid_until",
    }
)


def _title_of(en: dict[str, Any], key: str, collection: str = "") -> str:
    """The name editors know a document by. #355: a product reads "name (ref, size)" so the list tells the
    catalogue's many "Aluminium Container" apart."""
    title = next((str(en[f]) for f in ("title", "name", "company_name", "question") if en.get(f)), key)
    if collection == "products":
        raw = en.get("specs")
        specs: dict[str, Any] = raw if isinstance(raw, dict) else {}
        extra = [str(x) for x in (en.get("ref"), specs.get("capacity") or specs.get("dimensions")) if x]
        title = f"{title} ({', '.join(extra)})" if extra else title
    return title


def _missing_arabic(data: dict[str, Any]) -> bool:
    """#355: an English text field with no Arabic words yet (the website shows the English there)."""
    en, ar = data.get(BASE_LOCALE) or {}, data.get("ar") or {}
    return any(
        isinstance(v, str)
        and v.strip()
        and k not in _SAME_IN_EVERY_LANGUAGE
        and not str(ar.get(k) or "").strip()
        for k, v in en.items()
    )


def _status(published: bool, draft: bool) -> Literal["draft", "published", "changed"]:
    return "draft" if not published else ("changed" if draft else "published")


def _summary(d: DocumentView, thumbs: dict[str, str | None]) -> DocumentSummary:
    latest = d.draft or d.published
    data = latest.data if latest else {}
    en = data.get(BASE_LOCALE, {}) or {}
    return DocumentSummary(
        key=d.key,
        title=_title_of(en, d.key, d.collection),
        sort_order=d.sort_order,
        updated_at=d.updated_at,
        status=_status(d.published is not None, d.draft is not None),
        published_version=d.published.number if d.published else None,
        draft_revision=d.draft.revision if d.draft else None,
        created_by=d.created_by,
        updated_by=(latest.author_name or latest.author) if latest else None,
        thumbnail=thumbs.get(d.key),
        missing_arabic=_missing_arabic(data),
    )


class DeleteIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class DeletedDocumentOut(BaseModel):
    collection: str
    key: str
    title: str | None = None  # #355: its name in the last version (what the editors knew it by)
    deleted_at: datetime
    deleted_by: str | None
    deleted_by_name: str | None
    delete_reason: str | None


class DeletedDocumentDetailOut(DeletedDocumentOut):
    """#199 (17 Dec): a deleted document in full: every version, newest first (its content, who, when)."""

    versions: list[VersionOut]


def build_admin_router(deps: CmsDeps) -> APIRouter:  # noqa: PLR0915 - one small handler per route
    r = APIRouter(prefix="/v1/cms", tags=["cms"])
    session = deps.databases.dependency(LogicalDb.CMS)
    Session = Annotated[AsyncSession, Depends(session, scope="function")]  # noqa: N806 - a type alias
    Editor = Annotated[Principal, Depends(require_role(*EDITORS))]  # noqa: N806
    Manager = Annotated[Principal, Depends(require_role(Role.MANAGER))]  # noqa: N806 - the MD passes too
    svc = deps.service

    async def product_pages(s: AsyncSession) -> bool:
        return bool((await site_settings(s)).get("product_pages"))

    @r.get("/collections", response_model=list[CollectionInfo])
    async def collections(_: Editor) -> list[CollectionInfo]:
        """Every content type with its JSON Schema (fields, types, limits), to draw the editor forms."""
        return [
            CollectionInfo(
                name=n, title=TITLES.get(n, n), single=n == "site", json_schema=m.model_json_schema()
            )
            for n, m in COLLECTIONS.items()
        ]

    @r.get("/collections/{collection}", response_model=list[DocumentSummary])
    async def list_documents(collection: str, s: Session, _: Editor) -> list[DocumentSummary]:
        """The documents of one content type, in display order, with their state (draft / published /
        changed = live with unpublished edits)."""
        docs = await svc.list_documents(s, collection)
        latest = {d.key: (d.draft or d.published) for d in docs}
        english = {k: (v.data.get(BASE_LOCALE) or {}) if v else {} for k, v in latest.items()}
        thumbs = await thumbnails(s, english, deps.media_base_url)
        return [_summary(d, thumbs) for d in docs]

    @r.post("/collections/{collection}/bulk", response_model=BulkOut)
    async def bulk(collection: str, body: BulkIn, s: Session, p: Editor) -> BulkOut:
        """#355 (19 Dec): publish, unpublish or delete (soft) several documents at once. Each one is done on
        its own: a refused one (no draft, family not live ...) is listed in `refused` with its reason and the
        others go ahead."""
        pages = await product_pages(s)
        done: list[str] = []
        refused: list[BulkRefusal] = []
        for key in dict.fromkeys(body.keys):
            try:
                async with s.begin_nested():
                    await _one(collection, key, body, s, p, pages)
                done.append(key)
            except DomainError as exc:
                reason = str(exc.extra.get("reason") or exc.code)
                refused.append(BulkRefusal(key=key, reason=reason, detail=exc.detail))
        return BulkOut(done=done, refused=refused)

    async def _one(  # noqa: PLR0917 - the bulk loop's one step
        collection: str, key: str, body: BulkIn, s: AsyncSession, p: Principal, pages: bool
    ) -> None:
        who = {"actor": actor_of(p)}
        if body.action == "publish":
            await svc.publish(
                s, collection, key, **who, note=body.note, product_pages=pages, actor_name=actor_name_of(p)
            )
        elif body.action == "unpublish":
            await svc.unpublish(s, collection, key, **who, product_pages=pages)
        else:
            await svc.delete(
                s,
                collection,
                key,
                **who,
                actor_name=actor_name_of(p),
                reason=body.reason,
                product_pages=pages,
            )

    @r.put("/order/{collection}", response_model=OrderOut)
    async def reorder(collection: str, body: OrderIn, s: Session, p: Editor) -> OrderOut:
        """#355 (19 Dec): the new display order (drag and drop). The keys sent come first, in that order; the
        ones left out follow in their current order. No draft is made; the website re-renders its lists."""
        keys = await svc.reorder(
            s, collection, body.keys, actor=actor_of(p), product_pages=await product_pages(s)
        )
        return OrderOut(keys=keys)

    @r.get("/search", response_model=list[SearchHitOut])
    async def search(
        s: Session, _: Editor, q: Annotated[str, Query(min_length=2, max_length=100)]
    ) -> list[SearchHitOut]:
        """#355 (19 Dec): every document (any collection, not deleted) whose key or text (the draft, else the
        live version; English or Arabic) contains the words; at most 50."""
        return [
            SearchHitOut(
                collection=h.collection,
                key=h.key,
                title=_title_of(h.data.get(BASE_LOCALE) or {}, h.key, h.collection),
                status=_status(h.status != "draft", h.status != "published"),
            )
            for h in await svc.search(s, q.strip())
        ]

    @r.get("/collections/{collection}/{key}", response_model=DocumentOut)
    async def get_document(collection: str, key: str, s: Session, _: Editor) -> DocumentOut:
        """One document: its open draft (with `revision`, needed to save) and its live version."""
        return _document(await svc.get(s, collection, key))

    @r.put("/collections/{collection}/{key}", response_model=VersionOut)
    async def save_draft(collection: str, key: str, body: SaveDraftIn, s: Session, p: Editor) -> VersionOut:
        """Save the draft (creates the document when new). Send the `revision` you loaded; if a colleague
        saved meanwhile the answer is 409 and nothing is overwritten. Prices are refused (422 `cms_price`)."""
        v = await svc.save_draft(
            s,
            collection,
            key,
            body.data,
            actor=actor_of(p),
            revision=body.revision,
            sort_order=body.sort_order,
            actor_name=actor_name_of(p),
        )
        return VersionOut.model_validate(v)

    @r.post("/collections/{collection}/{key}/publish", response_model=VersionOut)
    async def publish(collection: str, key: str, body: PublishIn, s: Session, p: Editor) -> VersionOut:
        """Put the draft live. The website re-renders the affected pages within about a minute; the AI's
        knowledge and the CRM product record follow automatically."""
        v = await svc.publish(
            s,
            collection,
            key,
            actor=actor_of(p),
            note=body.note,
            product_pages=await product_pages(s),
            actor_name=actor_name_of(p),
        )
        return VersionOut.model_validate(v)

    @r.post("/collections/{collection}/{key}/unpublish", status_code=204)
    async def unpublish(collection: str, key: str, s: Session, p: Editor) -> Response:
        """Take the document off the website (versions are kept; publish again to bring it back)."""
        await svc.unpublish(s, collection, key, actor=actor_of(p), product_pages=await product_pages(s))
        return Response(status_code=204)

    @r.delete("/collections/{collection}/{key}/draft", status_code=204)
    async def discard_draft(collection: str, key: str, s: Session, p: Editor) -> Response:
        """Throw the open draft away (a document that was never published disappears with it)."""
        await svc.discard_draft(s, collection, key, actor=actor_of(p))
        return Response(status_code=204)

    @r.delete("/collections/{collection}/{key}", status_code=204)
    async def delete_document(
        collection: str, key: str, s: Session, p: Editor, body: DeleteIn | None = None
    ) -> Response:
        """4 Dec: SOFT delete. A live document first comes off the website; every version is kept; the
        manager or the MD restores it from `GET /v1/cms/deleted` (as a draft)."""
        await svc.delete(
            s,
            collection,
            key,
            actor=actor_of(p),
            actor_name=actor_name_of(p),
            reason=body.reason if body else None,
            product_pages=await product_pages(s),
        )
        return Response(status_code=204)

    @r.get("/deleted", response_model=list[DeletedDocumentOut])
    async def deleted(s: Session, _: Manager) -> list[DeletedDocumentOut]:
        """4 Dec, manager / MD: every deleted document, newest first: what, who, when, why."""
        docs = await svc.deleted(s)
        data = await svc.latest_data(s, [d.id for d in docs])
        return [
            DeletedDocumentOut.model_validate(d, from_attributes=True).model_copy(
                update={"title": _title_of(data.get(d.id, {}).get(BASE_LOCALE) or {}, d.key, d.collection)}
            )
            for d in docs
        ]

    @r.get("/deleted/{collection}/{key}", response_model=DeletedDocumentDetailOut)
    async def deleted_document(collection: str, key: str, s: Session, _: Manager) -> DeletedDocumentDetailOut:
        """#199 (17 Dec), manager / MD: one deleted document in full: who deleted it, when and why, and every
        version, newest first (what it said, who saved or published it, when)."""
        doc, versions = await svc.deleted_document(s, collection, key)
        listed = DeletedDocumentOut.model_validate(doc, from_attributes=True)
        if versions:
            listed.title = _title_of(versions[0].data.get(BASE_LOCALE) or {}, key, collection)
        return DeletedDocumentDetailOut(
            **listed.model_dump(), versions=[VersionOut.model_validate(v) for v in versions]
        )

    @r.post("/deleted/{collection}/{key}/restore", status_code=204)
    async def undelete(collection: str, key: str, s: Session, p: Manager) -> Response:
        """4 Dec, manager / MD: bring a deleted document back as a DRAFT (publish it to go live again)."""
        await svc.undelete(s, collection, key, actor=actor_of(p))
        return Response(status_code=204)

    @r.get("/collections/{collection}/{key}/versions", response_model=list[VersionSummary])
    async def versions(collection: str, key: str, s: Session, _: Editor) -> list[VersionSummary]:
        """Every version, newest first (each publish is kept)."""
        return [VersionSummary.model_validate(v) for v in await svc.versions(s, collection, key)]

    @r.get("/collections/{collection}/{key}/versions/{number}", response_model=VersionOut)
    async def version(collection: str, key: str, number: int, s: Session, _: Editor) -> VersionOut:
        """#355 (19 Dec): one version in full (what it said), to compare it before restoring it."""
        return VersionOut.model_validate(await svc.version(s, collection, key, number))

    @r.post("/collections/{collection}/{key}/versions/{number}/restore", response_model=VersionOut)
    async def restore(collection: str, key: str, number: int, s: Session, p: Editor) -> VersionOut:
        """Copy an earlier version into the draft; publish it to go live again."""
        v = await svc.restore(s, collection, key, number, actor=actor_of(p), actor_name=actor_name_of(p))
        return VersionOut.model_validate(v)

    async def document_path(s: AsyncSession, body: PreviewIn) -> str | None:
        """The page the document shows on (its draft content first, so an edited page path is honoured).
        None when no document is named or it does not exist yet: the preview then opens the home page."""
        if not body.collection or not body.key:
            return None
        try:
            d = await svc.get(s, body.collection, body.key)
        except NotFound:
            return None
        latest = d.draft or d.published
        en = (latest.data.get(BASE_LOCALE) if latest else None) or {}
        return preview_path(
            body.collection, body.key, en, product_pages=await product_pages(s), locale=body.locale
        )

    @r.post("/preview-token", response_model=PreviewOut)
    async def preview_token(p: Editor, s: Session, body: PreviewIn | None = None) -> PreviewOut:
        """A 30-minute token that makes the website show drafts (Next.js draft mode). Send the open document
        (`collection`, `key`, `locale`) and the link opens its page (`&path=`); without a body, or for a
        document not saved yet, it opens the home page."""
        if not deps.website_url:  # #275 (16 Dec): a clear answer, never a crash, when the site is not set
            raise Unavailable(
                "the website preview address is not set: the preview cannot open the website",
                cause="cms_preview_unset",
                fix="set the website's address for the CMS (KX_APP_WEBSITE_URL) and restart the API",
            )
        token, expires = preview.issue(deps.preview_secret, actor_of(p), deps.clock())
        path = await document_path(s, body) if body else None
        url = preview.preview_url(deps.website_url, token, path)
        return PreviewOut(token=token, expires_at=expires, url=url, path=path)

    return r
