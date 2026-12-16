"""#288 (16 Dec, Hamthan): the import history the catalogue screen shows: every ERP import, product workbook
upload and price-list upload, when, who, the file name, the rows, what was created and updated, the errors and
the CMS drafts. Read from the audit log, which every upload already writes (no table of its own).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.models import AuditEvent, User

KINDS: Final[dict[str, str]] = {
    "catalogue.erp_imported": "erp",
    "catalogue.workbook_applied": "workbook",
    "price_list.imported": "price_list",
}
# what each kind's audit record calls its counts
_COUNTS: Final[dict[str, tuple[str, str, str, str]]] = {  # rows, created, updated, CMS drafts
    "erp": ("rows", "created", "updated", "cms_products_updated"),
    "workbook": ("", "products_created", "products_updated", "website_drafts"),
    "price_list": ("rows", "", "", ""),
}


@dataclass(frozen=True, slots=True)
class ImportRun:
    kind: str  # erp | workbook | price_list
    at: datetime
    by: str  # the user id (or the system job)
    by_name: str | None
    file_name: str | None
    rows: int | None
    created: int | None
    updated: int | None
    errors: int
    cms_drafts: int | None
    details: dict[str, Any]  # the whole record (counts, warnings counted)


def _int(after: dict[str, Any], key: str) -> int | None:
    value = after.get(key) if key else None
    return int(value) if isinstance(value, int | float | str) and str(value).lstrip("-").isdigit() else None


def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


async def import_history(session: AsyncSession, limit: int = 100) -> list[ImportRun]:
    """Newest first."""
    rows = list(
        (
            await session.execute(
                select(AuditEvent)
                .where(AuditEvent.action.in_(list(KINDS)))
                .order_by(AuditEvent.at.desc(), AuditEvent.id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    ids = {u for a in rows if (u := _uuid(a.actor_id)) is not None}
    names = dict(
        (await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).tuples().all()
    )
    out: list[ImportRun] = []
    for a in rows:
        kind, after = KINDS[a.action], dict(a.after or {})
        rows_key, created_key, updated_key, drafts_key = _COUNTS[kind]
        actor = _uuid(a.actor_id)
        out.append(
            ImportRun(
                kind=kind,
                at=a.at,
                by=a.actor_id,
                by_name=names.get(actor) if actor else None,
                file_name=after.get("file_name"),
                rows=_int(after, rows_key),
                created=_int(after, created_key),
                updated=_int(after, updated_key),
                errors=_int(after, "errors_count") or 0,
                cms_drafts=_int(after, drafts_key),
                details=after,
            )
        )
    return out
