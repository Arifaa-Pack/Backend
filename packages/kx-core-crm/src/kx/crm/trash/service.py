"""4 Dec (the owner): CRUD for all data, every delete a SOFT delete, a deleted-items list for the manager and
the MD (what, who, when, why) with restore, and the MD never deleted.

The per-kind rules (who may delete what is the router's):

* a deal with an order or a payment is never deleted (it is part of the accounts: cancel the order instead);
  a deleted deal stops its AI and follow-ups, and is hidden from the lists and from the AI;
* a contact with open deals is not deleted (delete or close the deals first); a buyer's legal erase is the
  separate, irreversible anonymise (§22, #124/#132);
* a deleted product is switched off for the AI and quoting; restored, it is switched on again; a product on
  a line of an open deal is not deleted (BE-03, 19 Dec);
* a user: never the MD, never yourself; deleting ends their sessions (inactive), restoring lets them sign in.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import exists, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.core.errors import Conflict, Forbidden, NotFound, RuleViolation
from kx.crm._shared import trash
from kx.crm._shared.journal import Actor
from kx.crm.deals import api as deals
from kx.crm.deps import CrmDeps
from kx.crm.models import AuditEvent, Deal, DealRequirement, Order, Payment, User
from kx.crm.quotes import api as quotes
from kx.crm.rules import OPEN_STAGES


@dataclass(frozen=True, slots=True)
class DeletedItem:
    kind: str
    id: uuid.UUID
    label: str
    deleted_at: datetime
    deleted_by: str | None
    deleted_by_name: str | None
    reason: str | None
    how: str  # "screen" (a person) or the system job's name


async def delete(
    session: AsyncSession, kind: str, row_id: uuid.UUID, *, actor: Actor, reason: str | None, now: datetime
) -> Any:
    row = await trash.get_row(session, kind, row_id)
    if kind == "deal":
        if await session.scalar(select(exists().where(Order.deal_id == row.id))) or await session.scalar(
            select(exists().where(Payment.deal_id == row.id))
        ):
            raise Conflict(
                "a deal with an order or a payment is never deleted: cancel the order", reason="has_order"
            )
        row.ai_enabled = False
        # the follow-ups already in the queue are cancelled too: before 27 Dec only the mark was set, so the
        # buyer still got "any update on our quotation?" for an enquiry that no longer existed
        await deals.pause(session, row, actor, now)
    elif kind == "contact":
        open_deal = await session.scalar(
            select(Deal.id).where(
                deals.deals_of(row.id),
                Deal.deleted_at.is_(None),
                Deal.stage.in_([s.value for s in OPEN_STAGES]),
            )
        )
        if open_deal is not None:
            raise Conflict("this contact has open deals: delete or close them first", reason="has_deals")
    elif kind == "product":
        if await _on_open_deal(session, row.id):
            raise Conflict(
                "this product is on an open deal: close the deal or remove the product line first",
                reason="product_in_use",
            )
        row.is_active = False
    elif kind == "user":
        if row.role == "md":
            raise RuleViolation("the MD account is protected: it is never deleted", reason="md_protected")
        if str(row.id) == actor.id:
            raise Forbidden("nobody deletes their own account")
        row.is_active = False
    await trash.soft_delete(session, kind, row, actor=actor, reason=reason, now=now)
    return row


async def _on_open_deal(session: AsyncSession, product_id: uuid.UUID) -> bool:
    """BE-03 (19 Dec): a product on a line of an open deal is not deleted (its quotation is still being made
    or negotiated); old quotations and orders keep showing a deleted product."""
    found = await session.scalar(
        select(DealRequirement.id)
        .join(Deal, Deal.id == DealRequirement.deal_id)
        .where(
            DealRequirement.product_id == product_id,
            DealRequirement.deleted_at.is_(None),
            Deal.deleted_at.is_(None),
            Deal.stage.in_([s.value for s in OPEN_STAGES]),
        )
        .limit(1)
    )
    return found is not None


async def restore(session: AsyncSession, kind: str, row_id: uuid.UUID, *, actor: Actor) -> Any:
    row = await trash.get_row(session, kind, row_id)
    await trash.restore(session, kind, row, actor=actor)
    if kind in ("product", "user"):
        row.is_active = True
    if kind == "deal" and DealStage(row.stage) in OPEN_STAGES:
        row.ai_enabled = True  # the follow-ups stay paused until the salesperson resumes them
    return row


@asynccontextmanager
async def order_followed(
    session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor
) -> AsyncIterator[None]:
    """#368 (26 Dec): a product line leaves the deal or comes back, and a quotation that still waits for
    approval says the same; a deal whose only unclear line is gone may have everything now (28 Dec). The
    caller holds the deal row."""
    before = await quotes.order_facts(session, deal.id)
    yield
    await deals.order_saved(session, deps, deal, before, actor)


async def restore_item(
    session: AsyncSession, deps: CrmDeps, kind: str, row_id: uuid.UUID, *, actor: Actor
) -> None:
    line = await session.get(DealRequirement, row_id) if kind == "requirement" else None
    if line is None:
        await restore(session, kind, row_id, actor=actor)
        return
    deal = await deals.get_deal(session, line.deal_id, lock=True)
    async with order_followed(session, deps, deal, actor):
        await restore(session, kind, row_id, actor=actor)


_SEARCHED: Final = 2000  # BE-24: the newest deleted rows per kind that a search looks through


async def deleted_items(
    session: AsyncSession,
    kind: str | None,
    limit: int,
    *,
    q: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    offset: int = 0,
) -> list[DeletedItem]:
    """Newest first: what, who (the person's name), when, why and how. BE-24 (19 Dec): `q` finds words in what
    it was or in the reason (any case), `since` / `until` bound the time of the delete, `offset` pages."""
    kinds = [kind] if kind else list(trash.KINDS)
    needle = (q or "").strip().lower()
    items: list[DeletedItem] = []
    for k in kinds:
        model = trash.KINDS[k]
        stmt = select(model).where(model.deleted_at.is_not(None))
        if since is not None:
            stmt = stmt.where(model.deleted_at >= since)
        if until is not None:
            stmt = stmt.where(model.deleted_at < until)
        rows = (
            await session.execute(
                stmt.order_by(model.deleted_at.desc()).limit(_SEARCHED if needle else offset + limit)
            )
        ).scalars()
        for r in rows:
            assert r.deleted_at is not None
            if needle and needle not in f"{trash.label(k, r)} {r.delete_reason or ''}".lower():
                continue
            items.append(
                DeletedItem(
                    kind=k,
                    id=r.id,  # type: ignore[attr-defined]
                    label=trash.label(k, r),
                    deleted_at=r.deleted_at,
                    deleted_by=r.deleted_by,
                    deleted_by_name=None,
                    reason=r.delete_reason,
                    how="screen",
                )
            )
    items.sort(key=lambda i: i.deleted_at, reverse=True)
    items = items[offset : offset + limit]
    ids = {uuid.UUID(i.deleted_by) for i in items if i.deleted_by and _is_uuid(i.deleted_by)}
    names = dict(
        (await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).tuples().all()
    )
    return [
        DeletedItem(
            kind=i.kind,
            id=i.id,
            label=i.label,
            deleted_at=i.deleted_at,
            deleted_by=i.deleted_by,
            deleted_by_name=names.get(uuid.UUID(i.deleted_by))
            if i.deleted_by and _is_uuid(i.deleted_by)
            else None,
            reason=i.reason,
            how="screen" if i.deleted_by and _is_uuid(i.deleted_by) else (i.deleted_by or "system"),
        )
        for i in items
    ]


# #199 (16 Dec): the audit trail's names for a kind (a deal line's edits are recorded as deal_requirement)
_ENTITY_TYPES: Final[dict[str, tuple[str, ...]]] = {"requirement": ("requirement", "deal_requirement")}
# never shown in the deleted item's details: secrets, hashes and the AI's check state
_HIDDEN: Final = frozenset({"contact_check"})


async def history(session: AsyncSession, kind: str, row_id: uuid.UUID) -> list[dict[str, Any]]:
    """#199 (16 Dec): the record's whole history, oldest first: who changed what (before and after), its
    deletes and restores, with the people's names."""
    rows = list(
        (
            await session.execute(
                select(AuditEvent)
                .where(
                    AuditEvent.entity_type.in_(_ENTITY_TYPES.get(kind, (kind,))),
                    AuditEvent.entity_id == str(row_id),
                )
                .order_by(AuditEvent.at, AuditEvent.id)
            )
        ).scalars()
    )
    ids = {uuid.UUID(a.actor_id) for a in rows if _is_uuid(a.actor_id)}
    names = dict(
        (await session.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).tuples().all()
    )
    return [
        {
            "action": a.action,
            "at": a.at,
            "actor": a.actor_id,
            "actor_name": names.get(uuid.UUID(a.actor_id)) if _is_uuid(a.actor_id) else None,
            "before": a.before,
            "after": a.after,
        }
        for a in rows
    ]


async def deleted_item(
    session: AsyncSession, kind: str, row_id: uuid.UUID
) -> tuple[DeletedItem, dict[str, Any]]:
    """#199 (16 Dec): one deleted record in full for the manager and the MD: what it was (every field, never a
    secret or a hash), who deleted it, when, why and how."""
    row = await trash.get_row(session, kind, row_id, lock=False)
    if row.deleted_at is None:
        raise NotFound(f"this {kind} is not deleted")
    details = {
        a.key: getattr(row, a.key)
        for a in sa_inspect(type(row)).column_attrs
        if a.key not in _HIDDEN and not a.key.endswith(("_hash", "_enc"))
    }
    item = next(
        (i for i in await deleted_items(session, kind, 500) if i.id == row_id),
        None,
    )
    if item is None:  # older than the newest 500 of its kind: described without the person's name
        item = DeletedItem(
            kind=kind,
            id=row_id,
            label=trash.label(kind, row),
            deleted_at=row.deleted_at,
            deleted_by=row.deleted_by,
            deleted_by_name=None,
            reason=row.delete_reason,
            how="screen" if row.deleted_by and _is_uuid(row.deleted_by) else (row.deleted_by or "system"),
        )
    return item, details


def _is_uuid(text: str) -> bool:
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True
