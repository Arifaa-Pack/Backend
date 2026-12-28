"""D71 (#2): staff-alert events become CRM notifications (in-app + browser). Automation handles the same
events for WhatsApp, email and calls; here only the bell and the push. One notification per person and
event. 28 Dec (fix.md 5): one about a request opens that request."""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import (
    ChangeRequested,
    DealAssigned,
    NegotiationPaused,
    QuoteSubmitted,
    StaffContact,
    StaffNotice,
    parse_payload,
)
from kx.core.events import Event
from kx.crm.deps import CrmDeps
from kx.crm.notifications.service import notify_staff


def _ids(*groups: tuple[StaffContact, ...] | StaffContact | None) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for g in groups:
        if g is None:
            continue
        out.extend(c.user_ref for c in (g if isinstance(g, tuple) else (g,)))
    return out


async def on_staff_alert(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    key = f"{event.event_type}:{event.event_id}"
    match event.event_type:
        case ev.STAFF_NOTICE:
            n = parse_payload(event, StaffNotice)
            await notify_staff(
                session,
                deps,
                _ids(n.notify),
                kind="notice",
                title=n.text,
                body=n.detail or None,
                deal_id=n.deal_ref,
                request_id=n.card_ref,
                dedup_key=n.key,
            )
        case ev.QUOTE_SUBMITTED:
            q = parse_payload(event, QuoteSubmitted)
            what = "Special price" if q.kind == "special_price" else f"{q.kind.title()} quote"
            await notify_staff(
                session,
                deps,
                _ids(q.approver),
                kind="buyer_agreed" if q.kind == "final" else "approval",
                title=q.headline or f"{what} {q.quote_number} ({q.total_display}) waits for your approval",
                body=q.detail or None,
                deal_id=q.deal_ref,
                dedup_key=key,
            )
        case ev.NEGOTIATION_PAUSED:
            p = parse_payload(event, NegotiationPaused)
            title = (
                f"Deal {p.deal_number}: the buyer asks below the minimum"
                if p.reason in ("below_range", "concessions_exhausted")
                else f"Deal {p.deal_number}: the AI needs the team (review)"
            )
            await notify_staff(
                session,
                deps,
                _ids(p.alert, p.notify),
                kind="below_minimum" if p.reason in ("below_range", "concessions_exhausted") else "review",
                title=p.headline or title.replace("Deal :", "A deal:"),
                body=p.detail or None,
                deal_id=p.deal_ref,
                request_id=p.card_ref,
                dedup_key=key,
            )
        case ev.CHANGE_REQUESTED:
            c = parse_payload(event, ChangeRequested)
            await notify_staff(
                session,
                deps,
                _ids(c.assigned_to, c.notify),
                kind="change_request",
                title=c.headline
                or f"Deal {c.deal_number}: a {c.type} change request".replace("Deal :", "A deal:"),
                body=c.detail or None,
                deal_id=c.deal_ref,
                request_id=c.change_request_ref,
                dedup_key=key,
            )
        case ev.DEAL_ASSIGNED:
            a = parse_payload(event, DealAssigned)
            await notify_staff(
                session,
                deps,
                _ids(a.assigned_to),
                kind="assigned",
                title=f"Deal {a.deal_number} is now yours ({a.reason.replace('_', ' ')})",
                deal_id=a.deal_ref,
                dedup_key=key,
            )
        case _:
            return


ALERT_EVENTS = (
    ev.STAFF_NOTICE,
    ev.QUOTE_SUBMITTED,
    ev.NEGOTIATION_PAUSED,
    ev.CHANGE_REQUESTED,
    ev.DEAL_ASSIGNED,
)
