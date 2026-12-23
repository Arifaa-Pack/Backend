"""The media library (SRS §7): photos, MP4 videos, PDFs and 3D model files in the file store (#360: MinIO on
the server in v1; Cloudflare R2, D45, before v2).

Uploads go straight from the editor's browser to the store with a short-lived signed URL, so large files never
pass through the API (its body limit stays small). Two steps:

1. `POST /v1/cms/media/uploads` with the file's name, type, size and SHA-256: the API answers the signed URL.
   The object key is content-addressed (`cms/media/<sha256>.<ext>`), so the same file uploaded twice is one
   asset, and a changed file is a new URL (no cache can ever serve a stale photo).
2. `POST /v1/cms/media/{id}/confirm` once the browser's PUT succeeded: the API checks the object is there.

Large factory films can also be a YouTube / Vimeo link (`MediaRef.url`) instead of a file.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Protocol, runtime_checkable

from sqlalchemy import Text, cast, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.cms._shared.journal import record
from kx.cms.models import Document, MediaAsset, Version
from kx.core.errors import NotFound, RuleViolation, Unavailable
from kx.core.identity import new_id

ALLOWED: Final[dict[str, str]] = {
    "image/webp": "webp",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/avif": "avif",
    "image/svg+xml": "svg",
    "video/mp4": "mp4",
    "video/webm": "webm",
    "application/pdf": "pdf",
    "model/gltf-binary": "glb",
}
MAX_BYTES: Final[dict[str, int]] = {
    "image": 15_000_000,
    # #360 (23 Dec): 95 MB, not 300: v1 uploads reach the server's MinIO through Cloudflare's proxy, whose
    # free plan refuses a request body over 100 MB. Back to 300 MB when the store is R2 again (own endpoint)
    "video": 95_000_000,
    "application": 30_000_000,
    "model": 50_000_000,
}
_SHA256: Final = re.compile(r"^[0-9a-f]{64}$")


@runtime_checkable
class MediaStorage(Protocol):
    """Implemented by the app over the file store's S3 API client (MinIO in v1, R2 before v2)."""

    async def presign_put(self, key: str, content_type: str, size: int) -> tuple[str, dict[str, str]]: ...
    async def exists(self, key: str) -> bool: ...


async def _storage_call[T](call: Awaitable[T]) -> T:
    """#276 (16 Dec): media storage that is set but cannot be reached answers a clear 503, never a crash."""
    try:
        return await call
    except Exception as exc:
        raise Unavailable(
            "media storage cannot be reached right now: try again in a minute",
            cause="cms_media_unreachable",
        ) from exc


@dataclass(frozen=True, slots=True)
class UploadTicket:
    asset_id: str
    object_key: str
    upload_url: str | None  # None: this file is already in the library
    headers: dict[str, str]
    already_uploaded: bool


def object_key(sha256: str, content_type: str) -> str:
    return f"cms/media/{sha256}.{ALLOWED[content_type]}"


def check_file(content_type: str, size: int, sha256: str) -> None:
    if content_type not in ALLOWED:
        raise RuleViolation(f"file type {content_type} is not accepted", reason="cms_media_type")
    limit = MAX_BYTES[content_type.split("/", 1)[0]]
    if not 0 < size <= limit:
        raise RuleViolation(
            f"files of this type may be at most {limit // 1_000_000} MB", reason="cms_media_size"
        )
    if not _SHA256.match(sha256):
        raise RuleViolation("sha256 must be 64 lower-case hex characters", reason="cms_media_hash")


async def start_upload(
    s: AsyncSession,
    storage: MediaStorage | None,
    *,
    filename: str,
    content_type: str,
    size: int,
    sha256: str,
    alt: dict[str, str],
    actor: str,
) -> UploadTicket:
    check_file(content_type, size, sha256)
    existing = (await s.execute(select(MediaAsset).where(MediaAsset.sha256 == sha256))).scalar_one_or_none()
    if existing is not None and existing.confirmed:
        return UploadTicket(str(existing.id), existing.object_key, None, {}, already_uploaded=True)
    if storage is None:
        raise Unavailable("media storage is not set: no file can be uploaded", cause="cms_media_unset")
    key = object_key(sha256, content_type)
    url, headers = await _storage_call(storage.presign_put(key, content_type, size))
    if existing is None:
        existing = MediaAsset(
            id=new_id(),
            object_key=key,
            sha256=sha256,
            filename=filename[:300],
            content_type=content_type,
            size_bytes=size,
            alt=alt,
            created_by=actor,
        )
        s.add(existing)
        await s.flush()
    return UploadTicket(str(existing.id), key, url, headers, already_uploaded=False)


async def _asset(s: AsyncSession, asset_id: str) -> MediaAsset:
    try:
        row = await s.get(MediaAsset, uuid.UUID(asset_id))
    except ValueError:
        row = None
    if row is None:
        raise NotFound("media asset not found")
    return row


async def confirm(
    s: AsyncSession,
    storage: MediaStorage | None,
    asset_id: str,
    *,
    width: int | None,
    height: int | None,
    actor: str,
) -> MediaAsset:
    asset = await _asset(s, asset_id)
    if not asset.confirmed:
        if storage is None:
            raise Unavailable("media storage is not set: no file can be uploaded", cause="cms_media_unset")
        if not await _storage_call(storage.exists(asset.object_key)):
            raise RuleViolation(
                "the file has not arrived in storage yet; upload it, then confirm", reason="cms_media_missing"
            )
        asset.confirmed = True
    asset.width, asset.height = width or asset.width, height or asset.height
    await record(s, actor=actor, action="media_confirmed", detail={"asset": asset_id, "file": asset.filename})
    return asset


async def update_alt(
    s: AsyncSession, asset_id: str, alt: dict[str, str] | None, *, actor: str, filename: str | None = None
) -> MediaAsset:
    """Alt text per language and / or #355 (19 Dec) a new file name. Only the name shown in the library
    changes: the stored file, its address and every page that uses it stay the same."""
    asset = await _asset(s, asset_id)
    if alt:
        asset.alt = {**asset.alt, **{k: v for k, v in alt.items() if v}}
        await record(s, actor=actor, action="media_alt", detail={"asset": asset_id})
    if filename and filename.strip() and filename.strip() != asset.filename:
        old, asset.filename = asset.filename, filename.strip()
        await record(
            s,
            actor=actor,
            action="media_renamed",
            detail={"asset": asset_id, "from": old, "to": asset.filename},
        )
    return asset


async def deleted_assets(s: AsyncSession, *, limit: int = 500) -> list[MediaAsset]:
    """#355: the deleted library files, newest first (the manager's and the MD's list to restore from)."""
    q = select(MediaAsset).where(MediaAsset.deleted_at.is_not(None)).order_by(MediaAsset.deleted_at.desc())
    return list((await s.execute(q.limit(limit))).scalars().all())


@dataclass(frozen=True, slots=True)
class MediaUse:
    collection: str
    key: str
    data: dict[str, Any]  # the version that uses the file (the draft first, else the live one)
    published: bool
    draft: bool
    fields: list[str]  # where: "en.photos.0", "ar.hero"


def _where(value: Any, asset_id: str, path: str, out: list[str]) -> None:
    if isinstance(value, dict):
        if value.get("asset_id") == asset_id:
            out.append(path)
        for k, v in value.items():
            _where(v, asset_id, f"{path}.{k}" if path else str(k), out)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _where(v, asset_id, f"{path}.{i}", out)


async def usage(s: AsyncSession, asset_id: str) -> list[MediaUse]:
    """#355 (19 Dec): every document (not deleted) whose draft or live version uses the file, and in which
    fields, so an editor sees what changes before deleting or replacing it."""
    asset = await _asset(s, asset_id)
    needle = str(asset.id)
    rows = await s.execute(
        select(Document, Version)
        .join(Version, Version.document_id == Document.id)
        .where(
            Document.deleted_at.is_(None),
            Version.number.in_([Document.draft_version, Document.published_version]),
            cast(Version.data, Text).contains(needle),
        )
        .order_by(Document.collection, Document.sort_order, Document.key, Version.number.desc())
    )
    found: dict[tuple[str, str], MediaUse] = {}
    for doc, version in rows:
        fields: list[str] = []
        _where(version.data, needle, "", fields)
        ident = (doc.collection, doc.key)
        if fields and ident not in found:  # the newest version first: the draft when there is one
            found[ident] = MediaUse(
                collection=doc.collection,
                key=doc.key,
                data=version.data,
                published=doc.published_version is not None,
                draft=doc.draft_version is not None,
                fields=fields,
            )
    return list(found.values())


async def list_assets(s: AsyncSession, *, kind: str | None = None, limit: int = 200) -> list[MediaAsset]:
    q = select(MediaAsset).where(MediaAsset.confirmed.is_(True), MediaAsset.deleted_at.is_(None))
    if kind:
        q = q.where(MediaAsset.content_type.startswith(f"{kind}/"))
    return list((await s.execute(q.order_by(MediaAsset.created_at.desc()).limit(limit))).scalars().all())


async def soft_delete(
    s: AsyncSession, asset_id: str, *, actor: str, actor_name: str | None, reason: str | None, now: datetime
) -> MediaAsset:
    """4 Dec (the owner): a SOFT delete: the file leaves the library list but stays in storage and in every
    page that already uses it; the manager or the MD can restore it."""
    asset = await _asset(s, asset_id)
    asset.deleted_at, asset.deleted_by, asset.delete_reason = now, actor, reason
    asset.deleted_by_name = actor_name
    await record(s, actor=actor, action="media_deleted", detail={"asset": asset_id, "reason": reason})
    return asset


async def restore(s: AsyncSession, asset_id: str, *, actor: str) -> MediaAsset:
    asset = await _asset(s, asset_id)
    asset.deleted_at = asset.deleted_by = asset.deleted_by_name = asset.delete_reason = None
    await record(s, actor=actor, action="media_restored", detail={"asset": asset_id})
    return asset
