"""4 Dec (the owner): CRUD for all data; every delete is a SOFT delete; the manager and the MD see the deleted
items (what, who, when, why) and restore them; the MD is never deleted.

| Route | Who |
|---|---|
| `DELETE /v1/deals/{id}`, `/contacts/{id}`, `/companies/{id}`, `/products/{id}`, `/tasks/{id}` | manager,
  MD (MFA) |
| `DELETE /v1/deals/{deal_id}/requirements/{id}` (one product line) | whoever may edit the deal |
| `DELETE /v1/users/{id}` | admin, manager (not admin / MD accounts), MD (MFA); never the MD, never yourself |
| `GET /v1/deleted`, `GET /v1/deleted/{kind}/{id}/history` | manager / MD |
| `POST /v1/deleted/{kind}/{id}/restore` | manager / MD (MFA) |

Every delete takes an optional `reason` (shown in the deleted-items list).
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa
from kx.core.errors import NotFound, RuleViolation
from kx.crm._shared import access
from kx.crm._shared.api_context import ApiContext, HumanManager, Manager, Staff
from kx.crm._shared.journal import Actor
from kx.crm.deals import api as deals
from kx.crm.models import DealRequirement, User
from kx.crm.trash import service

Kind = Literal["deal", "requirement", "contact", "company", "product", "task", "user"]
UserAdmin = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN, Role.MANAGER, Role.MD))]


class DeleteIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class DeletedOut(BaseModel):
    kind: Kind
    id: uuid.UUID
    label: str  # what it was ("Deal D-2026-00031", "8342AC-ARF-1X1000-PCS 8342 ALU CONTAINER")
    deleted_at: datetime
    deleted_by: str | None  # the user id (or the system job)
    deleted_by_name: str | None
    reason: str | None
    how: str  # "screen" (a person) or the job's name


class DeletedResult(BaseModel):
    kind: Kind
    id: uuid.UUID
    deleted: bool


class HistoryOut(BaseModel):
    action: str
    at: datetime
    actor: str
    actor_name: str | None = None  # #199: the person's name (null for the AI or a system job)
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class DeletedDetailOut(DeletedOut):
    """#199 (16 Dec): one deleted record in full: what it was, who deleted it, when, why, and its history."""

    details: dict[str, Any]
    history: list[HistoryOut]


def _days(zone: ZoneInfo, first: date | None, last: date | None) -> tuple[datetime | None, datetime | None]:
    """BE-24: the days `first` .. `last` (both included, the company's time) as a time window."""
    since = datetime.combine(first, time.min, zone) if first else None
    until = datetime.combine(last + timedelta(days=1), time.min, zone) if last else None
    if since and until and until <= since:
        raise RuleViolation("the end date must be on or after the start date", reason="period")
    return since, until


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(tags=["deleted items"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    async def drop(s: AsyncSession, kind: str, row_id: uuid.UUID, p: Principal, body: DeleteIn | None) -> Any:
        return await service.delete(
            s, kind, row_id, actor=Actor.user(p), reason=body.reason if body else None, now=deps.now()
        )

    def done(kind: Kind, row_id: uuid.UUID) -> DeletedResult:
        return DeletedResult(kind=kind, id=row_id, deleted=True)

    @r.delete("/deals/{deal_id}", response_model=DeletedResult)
    async def delete_deal(
        deal_id: uuid.UUID, s: Session, p: HumanManager, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a deal (manager / MD, MFA). 409 `has_order` when it has an order or a payment."""
        await drop(s, "deal", deal_id, p, body)
        return done("deal", deal_id)

    @r.delete("/deals/{deal_id}/requirements/{requirement_id}", response_model=DeletedResult)
    async def delete_line(
        deal_id: uuid.UUID, requirement_id: uuid.UUID, s: Session, p: Staff, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete one product line of a deal (whoever may edit the deal). #368 (26 Dec): a quotation that
        still waits for approval follows (without the line; withdrawn when it was the only one)."""
        line = await s.get(DealRequirement, requirement_id)
        if line is None or line.deal_id != deal_id:
            raise NotFound("requirement not found on this deal")
        deal = await deals.get_deal(s, deal_id, lock=True)
        await access.check_edit(s, p, deal)
        async with service.order_followed(s, deps, deal, Actor.user(p)):
            await drop(s, "requirement", requirement_id, p, body)
        return done("requirement", requirement_id)

    @r.delete("/contacts/{contact_id}", response_model=DeletedResult)
    async def delete_contact(
        contact_id: uuid.UUID, s: Session, p: HumanManager, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a contact (manager / MD, MFA). 409 `has_deals` while they have open deals. The legal
        erase of a buyer's data is `POST /v1/deals/{id}/buyer/erase` (irreversible, §22)."""
        await drop(s, "contact", contact_id, p, body)
        return done("contact", contact_id)

    @r.delete("/companies/{company_id}", response_model=DeletedResult)
    async def delete_company(
        company_id: uuid.UUID, s: Session, p: HumanManager, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a company (manager / MD, MFA)."""
        await drop(s, "company", company_id, p, body)
        return done("company", company_id)

    @r.delete("/products/{product_id}", response_model=DeletedResult)
    async def delete_product(
        product_id: uuid.UUID, s: Session, p: HumanManager, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a catalogue item (manager / MD, MFA): switched off for the AI and quoting too."""
        await drop(s, "product", product_id, p, body)
        return done("product", product_id)

    @r.delete("/tasks/{task_id}", response_model=DeletedResult)
    async def delete_task(
        task_id: uuid.UUID, s: Session, p: HumanManager, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a task (manager / MD, MFA)."""
        await drop(s, "task", task_id, p, body)
        return done("task", task_id)

    @r.delete("/users/{user_id}", response_model=DeletedResult)
    async def delete_user(
        user_id: uuid.UUID, s: Session, p: UserAdmin, body: DeleteIn | None = None
    ) -> DeletedResult:
        """Soft delete a staff account: never the MD (422 `md_protected`), never your own; 21 Dec: the manager
        may delete an admin's account like the admin. The person can no longer sign in; restore lets them
        back."""
        target = await s.get(User, user_id)
        if target is None:
            raise NotFound("user not found")
        await drop(s, "user", user_id, p, body)
        return done("user", user_id)

    @r.get("/deleted", response_model=list[DeletedOut])
    async def list_deleted(
        s: Session,
        _: Manager,
        *,
        kind: Kind | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
        q: Annotated[str | None, Query(max_length=200)] = None,
        from_: Annotated[date | None, Query(alias="from")] = None,
        to: date | None = None,
        offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
    ) -> list[DeletedOut]:
        """Manager / MD: everything deleted, newest first, with who deleted it, when, why and how. BE-24
        (19 Dec): `q` (words of what it was or of the reason), `from` / `to` (the days of the delete, the
        company's time, both included) and `offset` (the rows already shown) for the next page."""
        since, until = _days(ZoneInfo((await deps.settings.get(s)).alert_hours.tz or "Asia/Dubai"), from_, to)
        found = await service.deleted_items(s, kind, limit, q=q, since=since, until=until, offset=offset)
        return [DeletedOut.model_validate(i, from_attributes=True) for i in found]

    @r.get("/deleted/{kind}/{row_id}", response_model=DeletedDetailOut)
    async def deleted_detail(kind: Kind, row_id: uuid.UUID, s: Session, _: Manager) -> DeletedDetailOut:
        """#199 (16 Dec), manager / MD: one deleted record in full (`details`: every field, never a secret),
        who deleted it, when, why, and its whole history (`history`: who changed what, oldest first). 404 when
        it is not deleted."""
        item, details = await service.deleted_item(s, kind, row_id)
        return DeletedDetailOut.model_validate(
            {
                **DeletedOut.model_validate(item, from_attributes=True).model_dump(),
                "details": details,
                "history": [HistoryOut.model_validate(h) for h in await service.history(s, kind, row_id)],
            }
        )

    @r.get("/deleted/{kind}/{row_id}/history", response_model=list[HistoryOut])
    async def deleted_history(kind: Kind, row_id: uuid.UUID, s: Session, _: Manager) -> list[HistoryOut]:
        """Manager / MD: the item's whole history, oldest first: who changed what, its deletes and restores
        (#199, 16 Dec: before, only the deletes and restores)."""
        return [HistoryOut.model_validate(h) for h in await service.history(s, kind, row_id)]

    @r.post("/deleted/{kind}/{row_id}/restore", response_model=DeletedResult)
    async def restore(kind: Kind, row_id: uuid.UUID, s: Session, p: HumanManager) -> DeletedResult:
        """Manager / MD (MFA): bring a deleted item back (a product and a user are switched on again; a deal's
        AI is on again, its follow-ups stay paused until the salesperson resumes them; a product line comes
        back into a quotation that still waits for approval)."""
        await service.restore_item(s, deps, kind, row_id, actor=Actor.user(p))
        return DeletedResult(kind=kind, id=row_id, deleted=False)

    return r
