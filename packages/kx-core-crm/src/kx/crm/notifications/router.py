"""D71 (#2): the CRM bell (in-app notifications) and the browser push subscriptions."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session` alias.

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import Unavailable
from kx.crm._shared.api_context import ApiContext, Staff
from kx.crm.notifications import service


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    title: str
    body: str | None
    deal_id: uuid.UUID | None
    request_id: uuid.UUID | None = Field(
        default=None, description="28 Dec: the request it is about, to open it"
    )
    created_at: datetime
    read_at: datetime | None


class NotificationsOut(BaseModel):
    items: list[NotificationOut]
    unread: int


class ReadIn(BaseModel):
    ids: list[uuid.UUID] | None = Field(default=None, max_length=500, description="None: every one")


class SubscriptionIn(BaseModel):
    """What the browser's `PushManager.subscribe()` returned. The keys are kept for a later payload; the
    push itself carries none (the service worker reads `GET /v1/notifications`)."""

    endpoint: str = Field(min_length=10, max_length=2000, pattern=r"^https://")


class PublicKeyOut(BaseModel):
    public_key: str  # the `applicationServerKey` for `PushManager.subscribe()`


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(tags=["notifications"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    @r.get("/notifications", response_model=NotificationsOut)
    async def notifications(
        s: Session,
        p: Staff,
        unread: Annotated[bool, Query()] = False,
        before: Annotated[datetime | None, Query()] = None,
    ) -> NotificationsOut:
        """The signed-in person's newest notifications (50 a page, `before` = the oldest one shown)."""
        assert p.user_id is not None
        rows, count = await service.list_for(s, p.user_id, unread_only=unread, before=before)
        return NotificationsOut(items=[NotificationOut.model_validate(n) for n in rows], unread=count)

    @r.post("/notifications/read", status_code=204)
    async def read(body: ReadIn, s: Session, p: Staff) -> None:
        assert p.user_id is not None
        await service.mark_read(s, p.user_id, deps.now(), body.ids)

    @r.get("/push/public-key", response_model=PublicKeyOut)
    async def public_key(p: Staff) -> PublicKeyOut:
        if deps.push is None:
            raise Unavailable("browser notifications are not configured (VAPID key)")
        return PublicKeyOut(public_key=deps.push.public_key)

    @r.post("/push/subscriptions", status_code=204)
    async def subscribe(body: SubscriptionIn, request: Request, s: Session, p: Staff) -> None:
        assert p.user_id is not None
        await service.subscribe(s, p.user_id, body.endpoint, request.headers.get("user-agent"))

    @r.post("/push/subscriptions/remove", status_code=204)
    async def unsubscribe(body: SubscriptionIn, s: Session, p: Staff) -> None:
        assert p.user_id is not None
        await service.unsubscribe(s, p.user_id, body.endpoint)

    return r
