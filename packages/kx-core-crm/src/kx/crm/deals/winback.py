"""One win-back message three days after LOST (OPEN_QUESTIONS #232, decided 16 Dec by Hamthan; SRS §16).

The SRS said "no message after LOST". Now a daily check finds each deal LOST three days ago and opens a
`winback` task in its salesperson's inbox; the AI writes one short message from the buyer's own conversation
(why it was lost, what they wanted) for the buyer's first channel that still reaches them; the salesperson is
alerted, checks it (and may edit it or write their own) and sends it, or skips it. Nothing goes to the buyer
without that approval.

* Never after a full stop, never on a channel the buyer stopped (#147: a stop counts on its own channel).
* Never a price, discount or percentage: the price guard refuses any amount in the text before it leaves.
* It goes out through `OutboundService` like a follow-up (the buyer's contact hours, the weekly cap, the
  marketing switch); on WhatsApp outside the 24-hour window as the approved win-back template
  (`winback.template`, {{1}} the buyer's name, {{2}} the message).
* One per LOST: a deal reopened and lost again may get another. A deal lost more than ten days ago gets none
  (deals lost before this rule, or a check that did not run for a week).
* The switch `winback.enabled` turns it off (it changes SRS §16; ⚠ Arifa must approve).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.auth import Principal
from kx.core.causes import FIXES
from kx.core.contracts import DealStage, OutboundKind, OutboundRequest
from kx.core.errors import NotFound, RuleViolation, Unavailable
from kx.core.event_payloads import StaffNotice, WinbackDue
from kx.core.price_guard import check_prices
from kx.crm._shared import access, staff
from kx.crm._shared.buyer_channels import WrittenChannel, address_on
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.company import api as company_svc
from kx.crm.deals.service import contact_of, has_product
from kx.crm.deps import CrmDeps
from kx.crm.models import Consent, Contact, Deal, Task, User

KIND: Final = "winback"
WINBACK_AFTER: Final = timedelta(days=3)
WINBACK_UNTIL: Final = timedelta(days=10)
TEXT_CHARS: Final = 1000
_ORDER: Final[tuple[WrittenChannel, ...]] = ("telegram", "whatsapp", "email")  # as the follow-ups (#127)
_ACTOR: Final = Actor.system("winback")

Status = Literal["drafting", "ready", "write", "sent", "skipped"]


async def stopped_channels(session: AsyncSession, contact_id: uuid.UUID) -> set[str]:
    """The channels whose latest consent record is a stop (#147: a stop counts only where it was said)."""
    rows = (
        await session.execute(
            select(Consent.channel, Consent.status)
            .where(Consent.contact_id == contact_id)
            .order_by(Consent.at, Consent.id)
        )
    ).all()
    latest = {channel: status for channel, status in rows}  # the newest record of each channel wins
    return {channel for channel, status in latest.items() if status == "revoked"}


async def reach(session: AsyncSession, contact: Contact) -> WrittenChannel | None:
    """The buyer's first written channel that still reaches them: their preference, then Telegram, WhatsApp,
    email (the follow-ups' order); None when every channel is stopped or has no address."""
    stopped = await stopped_channels(session, contact.id)
    preferred = next((c for c in _ORDER if c == contact.preferred_channel), None)
    for channel in ((preferred,) if preferred else ()) + _ORDER:
        if channel not in stopped and address_on(contact, channel):
            return channel
    return None


async def propose(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """Daily: one `winback` task per deal LOST three to ten days ago, and the AI asked for its draft."""
    now = now or deps.now()
    if not (await deps.settings.get(session)).winback_enabled:
        return 0
    # one per LOST (the task's due time is on the same clock as `lost_at`; a deal lost again asks again)
    asked = exists().where(Task.deal_id == Deal.id, Task.kind == KIND, Task.due_at >= Deal.lost_at)
    rows = (
        await session.execute(
            select(Deal)
            .where(
                Deal.stage == DealStage.LOST.value,
                Deal.lost_at <= now - WINBACK_AFTER,
                Deal.lost_at > now - WINBACK_UNTIL,
                Deal.opted_out_at.is_(None),
                Deal.deleted_at.is_(None),
                has_product(),  # #367: a visit that never named a product has nothing to win back
                ~asked,
            )
            .with_for_update(of=Deal, skip_locked=True)
        )
    ).scalars()
    made = 0
    for deal in list(rows):
        contact = await contact_of(session, deal)
        if contact.anonymised_at is not None or (channel := await reach(session, contact)) is None:
            continue
        await _ask(session, deal, contact, channel, now)
        made += 1
    return made


async def _ask(
    session: AsyncSession, deal: Deal, contact: Contact, channel: WrittenChannel, now: datetime
) -> None:
    owner = await staff.approver_for(session, deal)
    task = Task(
        deal_id=deal.id,
        kind=KIND,
        assigned_user_id=owner.id,
        due_at=now,
        payload={"status": "drafting", "channel": channel, "draft": None, "lost_at": _iso(deal.lost_at)},
    )
    session.add(task)
    await session.flush()
    await record(
        session,
        _ACTOR,
        "deal.winback_requested",
        "deal",
        deal.id,
        after={"task_id": task.id, "channel": channel},
        timeline=Timeline(
            KIND,
            f"Win-back message due ({channel}): the AI is writing it for {owner.full_name} to check and send",
            deal.id,
            deal.primary_contact_id,
            channel=channel,
        ),
        emit=Emit(
            ev.DEAL_WINBACK_DUE,
            "deal",
            deal.id,
            WinbackDue(
                deal_ref=deal.id,
                task_ref=task.id,
                channel=channel,
                language=contact.language or "en",
                lost_reason=deal.lost_reason,
                lost_note=deal.lost_note,
            ),
        ),
    )


async def save_draft(
    session: AsyncSession, deal_id: uuid.UUID, task_ref: uuid.UUID, text: str | None
) -> bool:
    """The AI's draft (None: it could not write one) on the open task, once; the salesperson is alerted."""
    task = await session.get(Task, task_ref, with_for_update=True)
    if task is None or task.kind != KIND or task.deal_id != deal_id or task.status != "open":
        return False
    payload = task.payload or {}
    if payload.get("status") != "drafting":
        return False
    draft = (text or "").strip()[:TEXT_CHARS] or None
    task.payload = {**payload, "status": "ready" if draft else "write", "draft": draft}
    deal = await session.get(Deal, deal_id)
    owner = await session.get(User, task.assigned_user_id) if task.assigned_user_id else None
    if deal is None or owner is None:
        return True
    told = (
        f"Deal {deal.number} (LOST): the AI wrote a win-back message for the buyer. Check it in the CRM and "
        "send it, edit it or skip it; nothing goes to the buyer without you."
        if draft
        else f"Deal {deal.number} (LOST): a win-back message is due, but the AI could not write it. Write "
        "one in the CRM or skip it."
    )
    await record(
        session,
        _ACTOR,
        "deal.winback_drafted",
        "deal",
        deal.id,
        after={"task_id": task.id, "written": draft is not None},
        timeline=Timeline(
            KIND,
            "Win-back message ready for the salesperson to check" if draft else "Win-back message: write it",
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=told,
                key=f"winback:{task.id}",
            ),
        ),
    )
    return True


async def open_task(session: AsyncSession, deal: Deal, *, lock: bool = False) -> Task | None:
    stmt = (
        select(Task)
        .where(Task.deal_id == deal.id, Task.kind == KIND)
        .order_by(Task.created_at.desc())
        .limit(1)
    )
    task = (await session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
    return task


def status_of(task: Task) -> Status:
    """drafting (the AI is writing) -> ready (a draft to check) or write (no draft) -> sent or skipped (also
    when the deal was reopened before it went)."""
    payload = task.payload or {}
    if task.status != "open":
        return "sent" if payload.get("outcome") == "sent" else "skipped"
    status = payload.get("status")
    return status if status in ("ready", "write") else "drafting"


async def close_on_reopen(session: AsyncSession, deal: Deal, now: datetime) -> None:
    """A reopened deal is no longer LOST: a win-back message still waiting is dropped, so the buyer the team
    talks to again never gets one."""
    task = await open_task(session, deal, lock=True)
    if task is not None and task.status == "open":
        task.status, task.done_at = "done", now
        task.payload = {**(task.payload or {}), "outcome": "reopened"}


def _no_amounts(text: str, currency: str) -> None:
    """A win-back message offers nothing: any price, amount or percentage is refused before it leaves."""
    found = [m.raw for m in check_prices(text, (), default_currency=currency).violations]
    if found:
        raise RuleViolation(
            "a win-back message cannot carry a price, discount or percentage",
            reason="unapproved_price",
            amounts=found,
        )


async def skip(session: AsyncSession, deps: CrmDeps, deal: Deal, p: Principal) -> Task:
    """The salesperson decides the buyer gets no win-back message."""
    await access.check_contact_buyer(session, p, deal)
    task = await _waiting(session, deal)
    actor = Actor.user(p)
    task.status, task.done_at, task.done_by = "done", deps.now(), actor.user_id
    task.payload = {**(task.payload or {}), "outcome": "skipped"}
    await record(
        session,
        actor,
        "deal.winback_skipped",
        "deal",
        deal.id,
        after={"task_id": task.id},
        timeline=Timeline(KIND, "Win-back message skipped", deal.id, deal.primary_contact_id),
    )
    return task


async def send(session: AsyncSession, deps: CrmDeps, deal: Deal, p: Principal, *, text: str | None) -> Task:
    """The salesperson approves the message (the AI's draft, or their own `text`) and it goes to the buyer."""
    await access.check_contact_buyer(session, p, deal)
    if deps.sender is None:
        raise Unavailable("sending is not configured")
    if deal.opted_out_at is not None:
        raise RuleViolation("the buyer opted out; nothing can be sent (§8.1)", reason="opt_out")
    if DealStage(deal.stage) is not DealStage.LOST:
        raise RuleViolation("the deal is no longer LOST: write to the buyer as usual", reason="not_lost")
    task = await _waiting(session, deal)
    message = (text if text is not None else (task.payload or {}).get("draft") or "").strip()
    if not message and status_of(task) == "drafting":  # their own text may go before the AI's draft
        raise RuleViolation(
            "the AI is still writing the win-back message; try again in a minute", reason="drafting"
        )
    if not message:
        raise RuleViolation("write the win-back message first, or skip it", reason="empty")
    _no_amounts(message, deal.currency)
    contact = await contact_of(session, deal)
    channel = (task.payload or {}).get("channel")
    if channel not in _ORDER or channel in await stopped_channels(session, contact.id):
        channel = await reach(session, contact)
    if channel is None or not (address := address_on(contact, channel)):
        raise RuleViolation("no channel reaches this buyer any more", reason="no_address")
    message_id = await _deliver(session, deps, deal, contact, channel, address, message, task, p)
    actor = Actor.user(p)
    task.status, task.done_at, task.done_by = "done", deps.now(), actor.user_id
    task.payload = {**(task.payload or {}), "outcome": "sent", "sent": message, "channel": channel}
    await record(
        session,
        actor,
        "deal.winback_sent",
        "deal",
        deal.id,
        after={"task_id": task.id, "channel": channel, "message_ref": str(message_id)},
        timeline=Timeline(
            "message_out",
            message[:TEXT_CHARS],
            deal.id,
            contact.id,
            channel=channel,
            direction="out",
            ref_type="outbound_message",
            ref_id=str(message_id),
        ),
    )
    return task


async def _deliver(  # noqa: PLR0917 - one message, its route and who approved it
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    contact: Contact,
    channel: WrittenChannel,
    address: str,
    message: str,
    task: Task,
    p: Principal,
) -> uuid.UUID:
    """As free text; on WhatsApp outside the 24-hour window as the approved win-back template."""
    assert deps.sender is not None
    company = (await company_svc.letterhead(session, deps)).name
    request = OutboundRequest(
        channel=channel,
        to_address=address,
        kind=OutboundKind.FOLLOWUP,
        body=message,
        subject=f"{company} — {deal.number}" if channel == "email" else None,
        deal_ref=deal.id,
        contact_ref=contact.id,
        buyer_timezone=contact.timezone,
        language=contact.language,
        requested_by=f"user:{p.user_id}",
        idempotency_key=f"winback:{task.id}",
    )
    try:
        return await deps.sender.send(request)
    except RuleViolation as exc:
        if channel != "whatsapp" or exc.extra.get("reason") != "window_closed":
            raise
    template = (await deps.settings.get(session)).winback_template
    try:
        return await deps.sender.send(
            request.model_copy(
                update={
                    "body": None,
                    "template_name": template,
                    "template_params": (contact.full_name or "Customer", " ".join(message.split())),
                    "idempotency_key": f"winback:{task.id}:template",
                }
            )
        )
    except RuleViolation as exc:
        if exc.extra.get("reason") != "template":
            raise
        raise RuleViolation(
            "WhatsApp's 24-hour window is closed and the win-back template is not approved yet; send it on "
            "another channel or skip it",
            reason="template",
            cause="winback_template",
            fix=FIXES["winback_template"],
        ) from exc


async def _waiting(session: AsyncSession, deal: Deal) -> Task:
    task = await open_task(session, deal, lock=True)
    if task is None or task.status != "open":
        raise NotFound("no win-back message waits on this deal")
    return task


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at is not None else None
