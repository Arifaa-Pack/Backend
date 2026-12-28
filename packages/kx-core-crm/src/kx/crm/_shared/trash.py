"""4 Dec (the owner): every delete is a SOFT delete. The row stays (hidden from every list, every screen and
the AI) and the manager and the MD see what was deleted, by whom, when and why, and can restore it. Each
delete and restore is a journalled state change (audit + timeline + outbox, `journal.record`).

Shared code: no slice is imported here; each slice's router decides who may delete what.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Final

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import Conflict, NotFound
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.models import Company, Contact, Deal, DealRequirement, Product, Task, User
from kx.crm.models.base import SoftDeleted

# #303 (16 Dec): what hides a buyer and their deals after a confirmed data-deletion request (erased 30 days
# later unless the manager restores the buyer, which brings back the deals hidden with them)
DELETION_REASON: Final = "The buyer asked for their data to be deleted (#303)"

KINDS: Final[dict[str, type[SoftDeleted]]] = {
    "deal": Deal,
    "requirement": DealRequirement,
    "contact": Contact,
    "company": Company,
    "product": Product,
    "task": Task,
    "user": User,
}


def live[S: Select[Any]](stmt: S, model: type[SoftDeleted]) -> S:
    """Only the rows nobody deleted."""
    return stmt.where(model.deleted_at.is_(None))


def label(kind: str, row: Any) -> str:
    """What the deleted-items list shows for the row (enough to recognise it)."""
    match kind:
        case "deal":
            return f"Deal {row.number}"
        case "requirement":
            return f"Line '{row.product_text or 'product'}'"
        case "contact":
            return str(row.full_name or row.email or row.phone_e164 or row.whatsapp_e164 or "contact")
        case "company":
            return str(row.name)
        case "product":
            return f"{row.sku} {row.name}"
        case "task":
            return f"Task {row.kind}: {row.title}" if getattr(row, "title", None) else f"Task {row.kind}"
        case "user":
            return f"{row.full_name} ({row.email}, {row.role})"
    return kind


async def get_row(session: AsyncSession, kind: str, row_id: uuid.UUID, *, lock: bool = True) -> Any:
    model = KINDS.get(kind)
    if model is None:
        raise NotFound(f"nothing called {kind!r} can be deleted or restored")
    row = await session.get(model, row_id, with_for_update=lock)
    if row is None:
        raise NotFound(f"{kind} not found")
    return row


async def soft_delete(
    session: AsyncSession, kind: str, row: Any, *, actor: Actor, reason: str | None, now: datetime
) -> None:
    if row.deleted_at is not None:
        raise Conflict(f"this {kind} is already deleted", reason="already_deleted")
    row.deleted_at, row.deleted_by, row.delete_reason = now, actor.id, (reason or None)
    await session.flush()
    deal_id = row.id if kind == "deal" else getattr(row, "deal_id", None)
    await record(
        session,
        actor,
        f"{kind}.deleted",
        kind,
        row.id,
        before={"label": label(kind, row)},
        after={"reason": reason, "deleted_by": actor.id},
        timeline=Timeline("deleted", f"{label(kind, row)} deleted: {reason or 'no reason given'}", deal_id)
        if deal_id
        else None,
    )


async def restore(session: AsyncSession, kind: str, row: Any, *, actor: Actor) -> None:
    if row.deleted_at is None:
        raise Conflict(f"this {kind} is not deleted", reason="not_deleted")
    before = {
        "deleted_at": row.deleted_at.isoformat(),
        "deleted_by": row.deleted_by,
        "reason": row.delete_reason,
    }
    they_asked = kind == "contact" and row.delete_reason == DELETION_REASON
    row.deleted_at, row.deleted_by, row.delete_reason = None, None, None
    if they_asked or (kind == "contact" and row.erase_after is not None):  # #303: never erased then
        row.erase_after, row.erase_reminded_at = None, None
        hidden = select(Deal).where(
            Deal.primary_contact_id == row.id,
            Deal.deleted_at.is_not(None),
            Deal.delete_reason == DELETION_REASON,
        )
        for deal in (await session.execute(hidden)).scalars().all():
            await restore(session, "deal", deal, actor=actor)
        visits = select(Contact).where(  # 28 Dec: the website visits hidden with them, and their enquiries
            Contact.same_as_id == row.id,
            Contact.deleted_at.is_not(None),
            Contact.delete_reason == DELETION_REASON,
        )
        for visit in (await session.execute(visits)).scalars().all():
            await restore(session, "contact", visit, actor=actor)
    await session.flush()
    deal_id = row.id if kind == "deal" else getattr(row, "deal_id", None)
    await record(
        session,
        actor,
        f"{kind}.restored",
        kind,
        row.id,
        before=before,
        after={"label": label(kind, row)},
        timeline=Timeline("restored", f"{label(kind, row)} restored", deal_id) if deal_id else None,
    )
