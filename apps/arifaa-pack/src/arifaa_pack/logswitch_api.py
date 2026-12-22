"""WP-G11 (9 Dec): the DEBUG switch over HTTP, for the admin or the MD after a two-step login.

`GET /v1/admin/logging/debug` shows the window; `POST` opens it (for everything, or one deal by id or number,
1 to 240 minutes); `DELETE` closes it (everything, or `?deal=` one deal). The CLI twin is `kx log debug`.
No `from __future__ import annotations` here: FastAPI reads the dependency types at runtime.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from arifaa_pack import logswitch
from arifaa_pack.debugstory import find_deal
from kx.core.auth import Principal, Role, require_human_mfa
from kx.core.errors import NotFound
from kx.core.settings import LogicalDb

Admin = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN))]  # the MD holds every role (D70)


class OpenDebug(BaseModel):
    deal: str | None = Field(None, description="Deal id or number (e.g. D-2026-00042); empty = everything")
    minutes: int = Field(60, ge=1, le=logswitch.MAX_MINUTES)


class DebugWindowOut(BaseModel):
    open: str
    all_until: str | None
    deals: dict[str, str]
    set_by: str | None


def _out(window: logswitch.Window) -> DebugWindowOut:
    return DebugWindowOut(
        open=window.describe(),
        all_until=window.all_until.isoformat() if window.all_until else None,
        deals={d: t.isoformat() for d, t in window.deals.items()},
        set_by=window.set_by,
    )


def _who(p: Principal) -> str:
    return f"{p.name or p.subject} ({p.role.value})"


async def _deal_id(container: Any, ref: str) -> uuid.UUID:
    async with container.databases.transaction(LogicalDb.CRM) as s:
        row = await find_deal(s, ref)
    if row is None:
        raise NotFound(f"no deal with id or number {ref!r}")
    return uuid.UUID(str(row["id"]))


def build_router() -> APIRouter:
    router = APIRouter(prefix="/v1/admin/logging", tags=["admin"])

    @router.get("/debug", response_model=DebugWindowOut, summary="The DEBUG log window now open")
    async def status(request: Request, _: Admin) -> DebugWindowOut:
        c = request.app.state.container
        window = await logswitch.aread(c.redis, c.core.company_code)
        return _out(window.live(datetime.now(UTC)))

    @router.post(
        "/debug", response_model=DebugWindowOut, summary="Open DEBUG logs for everything or one deal"
    )
    async def open_debug(request: Request, body: OpenDebug, p: Admin) -> DebugWindowOut:
        c = request.app.state.container
        deal = await _deal_id(c, body.deal) if body.deal else None
        current = await logswitch.aread(c.redis, c.core.company_code)
        window = logswitch.opened(current, deal=deal, minutes=body.minutes, who=_who(p))
        scope = f"deal {deal} for {body.minutes} min" if deal else f"everything for {body.minutes} min"
        return _out(await logswitch.awrite(c.redis, c.core.company_code, window, scope=scope))

    @router.delete("/debug", response_model=DebugWindowOut, summary="Close the DEBUG window (or one deal)")
    async def close_debug(request: Request, p: Admin, deal: str | None = None) -> DebugWindowOut:
        c = request.app.state.container
        deal_id = await _deal_id(c, deal) if deal else None
        current = await logswitch.aread(c.redis, c.core.company_code)
        window = logswitch.closed(current, deal=deal_id, who=_who(p))
        scope = f"closed deal {deal_id}" if deal_id else "closed everything"
        return _out(await logswitch.awrite(c.redis, c.core.company_code, window, scope=scope))

    return router
