"""Staff notifications (D71; OPEN_QUESTIONS #2, decided 1 Dec).

Every staff user has CRM in-app notifications and browser notifications (Web Push, also with the CRM tab
closed) switched on, plus WhatsApp; email can be added. Automation sends the WhatsApp / email / call side
of an alert; this slice keeps the in-app list and wakes the person's browsers. One notification per person
and event (idempotent: a redelivered event adds nothing).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Final

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.logging import get_logger
from kx.crm.deps import CrmDeps
from kx.crm.models import Notification, PushSubscription, User

log = get_logger(__name__)
GONE: Final = frozenset({404, 410})
_PAGE: Final = 50


async def notify_staff(
    session: AsyncSession,
    deps: CrmDeps,
    user_ids: Iterable[uuid.UUID],
    *,
    kind: str,
    title: str,
    body: str | None = None,
    deal_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
    dedup_key: str,
) -> int:
    """Store the notification for each person (in-app is always on) and push their browsers when they have
    `browser` among their alert channels. Returns how many new notifications were stored."""
    made = 0
    for user_id in dict.fromkeys(user_ids):
        user = await session.get(User, user_id)
        if user is None or not user.is_active:
            continue
        stmt = (
            pg_insert(Notification)
            .values(
                user_id=user_id,
                kind=kind,
                title=title[:300],
                body=(body or "")[:2000] or None,
                deal_id=deal_id,
                request_id=request_id,
                dedup_key=dedup_key[:300],
            )
            .on_conflict_do_nothing(index_elements=["user_id", "dedup_key"])
            .returning(Notification.id)
        )
        if (await session.execute(stmt)).scalar_one_or_none() is None:
            continue  # this person already has it (a redelivered event)
        made += 1
        if "browser" in user.alert_channels:
            await push_browsers(session, deps, user_id)
    return made


async def push_browsers(session: AsyncSession, deps: CrmDeps, user_id: uuid.UUID) -> int:
    """Wake every browser of the person; a subscription the push service no longer knows is deleted."""
    if deps.push is None:
        return 0
    subs = list(
        (await session.execute(select(PushSubscription).where(PushSubscription.user_id == user_id))).scalars()
    )
    sent = 0
    for sub in subs:
        try:
            status = await deps.push.push(sub.endpoint)
        except Exception:  # a push is a convenience: the in-app notification is already stored
            log.warning("notifications.push_failed", user_id=str(user_id), exc_info=True)
            status = 0
        if status in GONE:
            await session.delete(sub)
        elif 200 <= status < 300:
            sub.last_ok_at, sub.failures = deps.now(), 0
            sent += 1
        else:
            sub.failures += 1
    await session.flush()
    return sent


async def list_for(
    session: AsyncSession, user_id: uuid.UUID, *, unread_only: bool, before: datetime | None = None
) -> tuple[list[Notification], int]:
    """The person's newest notifications (a page) and how many are unread."""
    stmt = select(Notification).where(Notification.user_id == user_id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    if before is not None:
        stmt = stmt.where(Notification.created_at < before)
    rows = list((await session.execute(stmt.order_by(Notification.created_at.desc()).limit(_PAGE))).scalars())
    unread = await session.scalar(
        select(func.count()).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    )
    return rows, int(unread or 0)


async def mark_read(
    session: AsyncSession, user_id: uuid.UUID, now: datetime, ids: Iterable[uuid.UUID] | None = None
) -> int:
    """Mark the person's own notifications read (all of them when `ids` is None)."""
    stmt = update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    if ids is not None:
        stmt = stmt.where(Notification.id.in_(list(ids)))
    result = await session.execute(stmt.values(read_at=now))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def subscribe(
    session: AsyncSession, user_id: uuid.UUID, endpoint: str, user_agent: str | None
) -> PushSubscription:
    """Register a browser (the same endpoint moves to the person now signed in on it)."""
    await session.execute(delete(PushSubscription).where(PushSubscription.endpoint == endpoint))
    sub = PushSubscription(user_id=user_id, endpoint=endpoint, user_agent=(user_agent or "")[:300] or None)
    session.add(sub)
    await session.flush()
    return sub


async def unsubscribe(session: AsyncSession, user_id: uuid.UUID, endpoint: str) -> int:
    result = await session.execute(
        delete(PushSubscription).where(
            PushSubscription.user_id == user_id, PushSubscription.endpoint == endpoint
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
