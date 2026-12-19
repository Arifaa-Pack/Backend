"""Media library API for content editors (`/v1/cms/media`). See `service.py` for the two-step upload."""

# No `from __future__ import annotations` here: FastAPI resolves the dependencies' annotations at runtime.

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from kx.cms._shared.access import EDITORS, actor_name_of, actor_of
from kx.cms._shared.localized import BASE_LOCALE
from kx.cms.content.schemas_api import (
    AltIn,
    ConfirmIn,
    DeletedMediaOut,
    MediaOut,
    MediaUseOut,
    UploadIn,
    UploadOut,
)
from kx.cms.deps import CmsDeps
from kx.cms.media import service
from kx.cms.models import MediaAsset
from kx.core.auth import Principal, Role, require_role
from kx.core.settings import LogicalDb


def _out(deps: CmsDeps, a: MediaAsset) -> MediaOut:
    return MediaOut(
        id=str(a.id),
        src=f"{deps.media_base_url.rstrip('/')}/{a.object_key}",
        filename=a.filename,
        content_type=a.content_type,
        size_bytes=a.size_bytes,
        width=a.width,
        height=a.height,
        alt=a.alt,
        created_at=a.created_at,
    )


def _deleted(deps: CmsDeps, a: MediaAsset) -> DeletedMediaOut:
    assert a.deleted_at is not None
    return DeletedMediaOut(
        **_out(deps, a).model_dump(),
        deleted_at=a.deleted_at,
        deleted_by=a.deleted_by,
        deleted_by_name=a.deleted_by_name,
        delete_reason=a.delete_reason,
    )


def _use(u: service.MediaUse) -> MediaUseOut:
    en = u.data.get(BASE_LOCALE) or {}
    title = next((str(en[f]) for f in ("title", "name", "company_name", "question") if en.get(f)), u.key)
    status = "draft" if not u.published else ("changed" if u.draft else "published")
    return MediaUseOut(collection=u.collection, key=u.key, title=title, status=status, fields=u.fields)


def build_media_router(deps: CmsDeps) -> APIRouter:
    r = APIRouter(prefix="/v1/cms/media", tags=["cms"])
    Session = Annotated[AsyncSession, Depends(deps.databases.dependency(LogicalDb.CMS), scope="function")]  # noqa: N806
    Editor = Annotated[Principal, Depends(require_role(*EDITORS))]  # noqa: N806
    Manager = Annotated[Principal, Depends(require_role(Role.MANAGER))]  # noqa: N806 - the MD passes too

    @r.get("", response_model=list[MediaOut])
    async def list_media(
        s: Session,
        _: Editor,
        kind: Annotated[str | None, Query(pattern="^(image|video|application|model)$")] = None,
    ) -> list[MediaOut]:
        """The library, newest first (`kind` = image, video, application (PDF) or model (3D))."""
        return [_out(deps, a) for a in await service.list_assets(s, kind=kind)]

    @r.get("/deleted", response_model=list[DeletedMediaOut])
    async def deleted_media(s: Session, _: Manager) -> list[DeletedMediaOut]:
        """#355 (19 Dec), manager / MD: the deleted files, newest first (who, when, why), to restore one."""
        return [_deleted(deps, a) for a in await service.deleted_assets(s)]

    @r.get("/{asset_id}/usage", response_model=list[MediaUseOut])
    async def media_usage(asset_id: str, s: Session, _: Editor) -> list[MediaUseOut]:
        """#355 (19 Dec): the documents that use this file (their draft or live version) and in which
        fields (`en.photos.0`), before an editor deletes or replaces it."""
        return [_use(u) for u in await service.usage(s, asset_id)]

    @r.post("/uploads", response_model=UploadOut, status_code=201)
    async def start_upload(body: UploadIn, s: Session, p: Editor) -> UploadOut:
        """Step 1: ask where to upload. PUT the file to `upload_url` with `headers`, then confirm. Accepted:
        WebP, JPEG, PNG, AVIF, SVG (15 MB), MP4, WebM (300 MB), PDF (30 MB), GLB 3D models (50 MB)."""
        t = await service.start_upload(
            s,
            deps.storage,
            filename=body.filename,
            content_type=body.content_type,
            size=body.size,
            sha256=body.sha256,
            alt=body.alt,
            actor=actor_of(p),
        )
        return UploadOut(
            asset_id=t.asset_id,
            object_key=t.object_key,
            upload_url=t.upload_url,
            headers=t.headers,
            already_uploaded=t.already_uploaded,
        )

    @r.post("/{asset_id}/confirm", response_model=MediaOut)
    async def confirm(asset_id: str, body: ConfirmIn, s: Session, p: Editor) -> MediaOut:
        """Step 2: the browser's PUT succeeded; the file joins the library."""
        a = await service.confirm(
            s, deps.storage, asset_id, width=body.width, height=body.height, actor=actor_of(p)
        )
        return _out(deps, a)

    @r.patch("/{asset_id}", response_model=MediaOut)
    async def update_alt(asset_id: str, body: AltIn, s: Session, p: Editor) -> MediaOut:
        """Alt text per language (accessibility and SEO) and / or #355 a new file name (only the name in
        the library changes; the file's address and the pages that use it stay the same)."""
        asset = await service.update_alt(s, asset_id, body.alt, actor=actor_of(p), filename=body.filename)
        return _out(deps, asset)

    @r.delete("/{asset_id}", response_model=MediaOut)
    async def delete_media(asset_id: str, s: Session, p: Editor, reason: str | None = None) -> MediaOut:
        """4 Dec: SOFT delete: off the library list; pages that use the file keep it; the manager or the MD
        restores it (`POST /v1/cms/media/{id}/restore`)."""
        asset = await service.soft_delete(
            s, asset_id, actor=actor_of(p), actor_name=actor_name_of(p), reason=reason, now=datetime.now(UTC)
        )
        return _out(deps, asset)

    @r.post("/{asset_id}/restore", response_model=MediaOut)
    async def restore_media(asset_id: str, s: Session, p: Manager) -> MediaOut:
        """4 Dec, manager / MD: bring a deleted file back to the library."""
        return _out(deps, await service.restore(s, asset_id, actor=actor_of(p)))

    return r
