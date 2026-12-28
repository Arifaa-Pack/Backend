"""Staff alerts: the §16 reminder ladder (approvals and change requests) and the below-minimum alert.

Everything runs in alert hours 08:00-22:00 Asia/Dubai only; outside them a step waits for 08:00.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.automation._shared.channels import ChannelError
from kx.automation._shared.ladder import LadderTicket
from kx.automation._shared.ports import ApprovalStatusReader, Clock, TaskScheduler, utc_now
from kx.automation._shared.settings import AutomationSettings
from kx.automation.calls.channel import (
    CALL_STATUS,
    PROVIDER,
    TERMINAL_STATUSES,
    AlertScript,
    CallbackUrls,
    Digit,
    alert_texml,
    approval_alert_script,
    bridge_texml,
    change_request_script,
    escalation_script,
    negotiation_paused_script,
)
from kx.automation.models import CallAttempt, CallPurpose
from kx.automation.repo import advisory_lock, is_suppressed
from kx.core.causes import with_why
from kx.core.contracts import MessageSender, OutboundKind, OutboundRequest
from kx.core.db import Databases
from kx.core.errors import NotFound, RuleViolation
from kx.core.event_payloads import NegotiationPaused, StaffContact
from kx.core.identity import normalise_phone, recipient_hash
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.core.texts import TEXTS

log = get_logger(__name__)
_REQUESTED_BY: Final = "system:alerts"
_SUBJECT: Final = 120
_AGAIN: Final[dict[str, str]] = {"remind": "Reminder: ", "escalate": "Still waiting: "}


@dataclass(frozen=True, slots=True)
class AlertNote:
    """27 Dec: what an alert email and the Telegram notice say: the headline, the facts to act on and the link
    that opens the deal (the WhatsApp templates and the calls keep their one short line)."""

    headline: str
    detail: str = ""
    link: str | None = None

    @classmethod
    def of(
        cls, settings: AutomationSettings, deal_ref: uuid.UUID | None, headline: str, detail: str = ""
    ) -> AlertNote:
        crm = (settings.crm_url or "").rstrip("/")
        return cls(headline, detail, f"{crm}/deals/{deal_ref}" if crm and deal_ref is not None else None)

    @property
    def body(self) -> str:
        opens = f"Open the deal: {self.link}" if self.link else "Open the CRM for the details."
        return "\n\n".join(p for p in (self.headline, self.detail, opens) if p)


class Caller(Protocol):
    """D43: Telnyx TeXML today; an Asterisk adapter can implement the same call later."""

    async def place_call(self, to_e164: str, texml: str, status_callback_url: str) -> str: ...


def callback_urls(settings: AutomationSettings) -> CallbackUrls:
    t = settings.telnyx
    return CallbackUrls(
        settings.public_base_url, t.callback_secret.get_secret_value(), t.callback_ttl_seconds
    )


class KillSwitchReader(Protocol):
    async def engaged(self, channel: str) -> bool: ...


class CallBridge:
    """kx.core.contracts.ClickToCall (§14, D21): the salesperson presses Call on the deal; their own phone
    rings first ("Connecting you to the buyer for deal D-..."), then the buyer is dialled with the company
    number as caller ID. The buyer's call stop (§8.1 step 2: one suppression list, checked before every
    call) and the calls kill switch (D35) are checked before anything rings. One ring per click
    (`idempotency_key`). The attempt row is the call log; Telnyx status callbacks keep it current."""

    def __init__(
        self,
        databases: Databases,
        settings: AutomationSettings,
        caller: Caller,
        kill_switch: KillSwitchReader,
        clock: Clock = utc_now,
    ) -> None:
        self._db = databases
        self._settings = settings
        self._caller = caller
        self._kill = kill_switch
        self._now = clock

    async def bridge(
        self,
        *,
        deal_ref: uuid.UUID,
        contact_ref: uuid.UUID | None,
        staff_e164: str,
        buyer_e164: str,
        idempotency_key: str,
    ) -> uuid.UUID:
        staff, buyer = normalise_phone(staff_e164), normalise_phone(buyer_e164)
        if await self._kill.engaged("phone"):
            raise RuleViolation("outbound calls are switched off", reason="kill_switch")
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await advisory_lock(s, f"click-to-call:{idempotency_key}")
            existing = await s.scalar(
                select(CallAttempt.id).where(CallAttempt.idempotency_key == idempotency_key)
            )
            if existing is not None:
                return existing
            if await is_suppressed(s, "phone", recipient_hash("phone", buyer), contact_ref):
                raise RuleViolation("the buyer asked not to be called", reason="opt_out")
            attempt = CallAttempt(
                purpose="click_to_call",
                deal_ref=deal_ref,
                to_e164=staff,
                provider=PROVIDER,
                idempotency_key=idempotency_key,
            )
            s.add(attempt)
            await s.flush()
            attempt_id = attempt.id
        intro = TEXTS.get("staff.call_intro", "en", company=self._settings.company_name or "the company")
        try:
            sid = await self._caller.place_call(
                staff,
                bridge_texml(intro, buyer, self._settings.telnyx),
                callback_urls(self._settings).status(attempt_id),
            )
        except ChannelError as exc:
            log.warning(
                "click_to_call.failed", attempt_id=str(attempt_id), error=exc.detail, **with_why({}, exc)
            )
            async with self._db.transaction(LogicalDb.AUTOMATION) as s:
                await s.execute(
                    update(CallAttempt)
                    .where(CallAttempt.id == attempt_id)
                    .values(status="failed", ended_at=self._now())
                )
            raise RuleViolation("the call could not be started; try again", reason="call_failed") from exc
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(
                update(CallAttempt).where(CallAttempt.id == attempt_id).values(provider_call_id=sid)
            )
        return attempt_id


class VoiceAlerts:
    """Places scripted alert calls and keeps `call_attempts` current from Telnyx callbacks."""

    def __init__(
        self, databases: Databases, settings: AutomationSettings, caller: Caller, clock: Clock = utc_now
    ) -> None:
        self._db = databases
        self._settings = settings
        self._caller = caller
        self._now = clock

    async def call(
        self,
        *,
        purpose: CallPurpose,
        to: str,
        script: AlertScript,
        attempt_no: int,
        approval_ref: uuid.UUID | None = None,
        deal_ref: uuid.UUID | None = None,
    ) -> uuid.UUID | None:
        """Place one call. Idempotent per (approval, attempt_no): a retried job does not ring twice."""
        to_e164 = normalise_phone(to)
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            if approval_ref is not None and await self._already_called(s, approval_ref, attempt_no, purpose):
                return None
            attempt = CallAttempt(
                purpose=purpose,
                approval_ref=approval_ref,
                deal_ref=deal_ref,
                to_e164=to_e164,
                provider=PROVIDER,
                attempt_no=attempt_no,
            )
            s.add(attempt)
            await s.flush()
            attempt_id = attempt.id
        urls = callback_urls(self._settings)
        texml = alert_texml(script, urls.gather(attempt_id), self._settings.telnyx)
        try:
            sid = await self._caller.place_call(to_e164, texml, urls.status(attempt_id))
        except ChannelError as exc:
            log.warning("ivr.call_failed", attempt_id=str(attempt_id), error=exc.detail, **with_why({}, exc))
            await self._update(attempt_id, status="failed", ended_at=self._now())
            return attempt_id
        await self._update(attempt_id, provider_call_id=sid)
        return attempt_id

    async def _already_called(
        self, s: AsyncSession, approval_ref: uuid.UUID, attempt_no: int, purpose: CallPurpose
    ) -> bool:
        await advisory_lock(s, f"call:{approval_ref}:{attempt_no}")
        return (
            await s.execute(
                select(CallAttempt.id).where(
                    CallAttempt.approval_ref == approval_ref,
                    CallAttempt.attempt_no == attempt_no,
                    CallAttempt.purpose == purpose,
                )
            )
        ).first() is not None

    async def _update(self, attempt_id: uuid.UUID, **values: object) -> None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(update(CallAttempt).where(CallAttempt.id == attempt_id).values(**values))

    async def record_digits(self, s: AsyncSession, attempt_id: uuid.UUID, digits: str) -> uuid.UUID | None:
        """Store the key pressed; returns the approval to escalate when the approver pressed 2.

        An unknown attempt raises NotFound: answering "the manager is being alerted" when nothing was recorded
        would promise an escalation that never happens."""
        row = (
            await s.execute(
                update(CallAttempt)
                .where(CallAttempt.id == attempt_id)
                .values(digits_pressed=digits, status="answered")
                .returning(CallAttempt.approval_ref)
            )
        ).one_or_none()
        if row is None:
            raise NotFound("call attempt not found")
        return row.approval_ref if digits == Digit.ESCALATE.value else None

    async def record_status(
        self, s: AsyncSession, attempt_id: uuid.UUID, call_sid: str, call_status: str
    ) -> None:
        status = CALL_STATUS.get(call_status)
        if status is None:
            return
        now = self._now()
        values: dict[str, object] = {"status": status, "provider_call_id": call_sid}
        if status == "answered":
            values["started_at"] = now
        if status in TERMINAL_STATUSES:
            values["ended_at"] = now
        # A terminal or answered row never moves back to ringing/queued (callbacks can arrive out of order).
        settled = (
            ("answered", *TERMINAL_STATUSES) if status in {"queued", "ringing"} else tuple(TERMINAL_STATUSES)
        )
        await s.execute(
            update(CallAttempt)
            .where(CallAttempt.id == attempt_id, CallAttempt.status.not_in(settled))
            .values(**values)
        )


# §16 ladder steps: 1 = at once, 2 = WhatsApp reminder, 3 = alert call, 4 = escalation to the manager
ALERT, REMIND, CALL, ESCALATE = 1, 2, 3, 4


class ApprovalLadder:
    """§16 staff reminders for approvals and change requests (§13.5), in alert hours only:

    0 min CRM notification + WhatsApp to the approver, 30 min WhatsApp reminder, 60 min alert call
    (scripted, not AI), 120 min escalation to the manager (WhatsApp + call). Every step first asks the CRM
    whether the item still waits; a decided one never rings anyone. Pressing 1 on the call stops the
    calls to the approver; pressing 2 escalates now. The escalation still happens if nothing was decided.
    Calls never approve anything: approval needs MFA in the CRM."""

    def __init__(
        self,
        *,
        databases: Databases,
        settings: AutomationSettings,
        approvals: ApprovalStatusReader,
        voice: VoiceAlerts,
        sender: MessageSender,
        scheduler: TaskScheduler,
        clock: Clock = utc_now,
    ) -> None:
        self._db = databases
        self._settings = settings
        self._approvals = approvals
        self._voice = voice
        self._sender = sender
        self._scheduler = scheduler
        self._now = clock

    async def start(self, ticket: LadderTicket) -> None:
        await self._scheduler.schedule_ladder_step(
            ticket, ALERT, self._settings.alert_window.next_open(self._now())
        )

    def _when(self, ticket: LadderTicket, step: int) -> datetime | None:
        if step in (REMIND, CALL):
            idx = step - REMIND
            return ticket.remind_at[idx] if idx < len(ticket.remind_at) else None
        return ticket.escalate_at if step == ESCALATE else None

    async def _next(self, ticket: LadderTicket, step: int) -> None:
        for nxt in range(step + 1, ESCALATE + 1):
            if (at := self._when(ticket, nxt)) is not None:
                await self._scheduler.schedule_ladder_step(ticket, nxt, max(at, self._now()))
                return

    async def step(self, ticket: LadderTicket, step: int) -> None:
        if not await self._approvals.is_pending(ticket.ref):
            log.debug("alerts.ladder_done", kind=ticket.kind, step=step)  # decided: nothing left to chase
            return
        window, now = self._settings.alert_window, self._now()
        if not window.contains(now):
            opens = window.next_open(now)
            log.info("alerts.ladder_waiting", kind=ticket.kind, step=step, until=opens.isoformat())
            await self._scheduler.schedule_ladder_step(ticket, step, opens)
            return
        digits = await self._digits(ticket.ref)
        pressed = ",".join(sorted(digits)) or "none"
        log.info("alerts.ladder_step", kind=ticket.kind, step=step, replies=pressed)
        if Digit.ESCALATE.value in digits or step >= ESCALATE:
            await self._escalate(ticket)
            return
        acknowledged = Digit.ACKNOWLEDGE.value in digits
        a = self._settings.alerts
        match step:
            case 1 if ticket.kind in ("below_range", "review"):  # #101 at 0 min: "please answer by HH:MM"
                await self._message(
                    ticket, ticket.approver, a.negotiation_paused_template, (self._by(ticket),), "alert"
                )
            case 1:
                template = (
                    a.approval_request_template if ticket.kind == "approval" else a.change_request_template
                )
                await self._message(ticket, ticket.approver, template, (ticket.title,), "alert")
            case 2 if not acknowledged:  # D66: the reminder goes to the person's preferred channel
                for person in (ticket.approver, *ticket.also_remind):
                    await self._remind(ticket, person)
            case 3 if not acknowledged and ticket.approver.phone:
                script = (
                    approval_alert_script(ticket.title)
                    if ticket.kind == "approval"
                    else negotiation_paused_script(self._by(ticket))
                    if ticket.kind == "below_range"
                    else change_request_script(ticket.title, question=ticket.question)
                )
                await self._voice.call(
                    purpose=ticket.purpose,
                    to=ticket.approver.phone,
                    attempt_no=CALL,
                    script=script,
                    approval_ref=ticket.ref,
                    deal_ref=ticket.deal_ref,
                )
            case _:
                pass
        await self._next(ticket, step)

    async def _message(
        self, ticket: LadderTicket, to: StaffContact, template: str, params: tuple[str, ...], tag: str
    ) -> None:
        await _notify(
            self._sender,
            to,
            template,
            params,
            self._note(ticket, _AGAIN.get(tag, "")),
            key=f"ladder:{ticket.ref}:{tag}:{to.user_ref}",
            deal_ref=ticket.deal_ref,
        )

    def _note(self, ticket: LadderTicket, again: str = "") -> AlertNote:
        headline = f"{again}{ticket.headline or ticket.title}"
        return AlertNote.of(self._settings, ticket.deal_ref, headline, ticket.detail)

    def _by(self, ticket: LadderTicket) -> str:
        at = ticket.respond_by or ticket.escalate_at
        return at.astimezone(ZoneInfo(self._settings.alerts.timezone)).strftime("%H:%M")

    async def _remind(self, ticket: LadderTicket, to: StaffContact) -> None:
        """The 30-minute reminder: by email when the person chose email (#101), else WhatsApp. A refused or
        failed email falls back to WhatsApp, so the reminder is never lost."""
        if to.preferred == "email" and to.email:
            note = self._note(ticket, _AGAIN["remind"])
            try:
                await self._sender.send(
                    OutboundRequest(
                        channel="email",
                        to_address=to.email,
                        kind=OutboundKind.MD_NOTICE,
                        subject=note.headline[:_SUBJECT],
                        body=note.body,
                        deal_ref=ticket.deal_ref,
                        requested_by=_REQUESTED_BY,
                        idempotency_key=f"ladder:{ticket.ref}:remind:{to.user_ref}:email",
                    )
                )
            except Exception:
                log.warning("ladder.email_reminder_failed", ref=str(ticket.ref), exc_info=True)
            else:
                return
        await self._message(
            ticket, to, self._settings.alerts.approval_reminder_template, (ticket.title,), "remind"
        )

    async def _digits(self, ref: uuid.UUID) -> set[str]:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            rows = await s.execute(
                select(CallAttempt.digits_pressed).where(
                    CallAttempt.approval_ref == ref, CallAttempt.digits_pressed.is_not(None)
                )
            )
            return {d for d in rows.scalars() if d}

    async def _escalate(self, ticket: LadderTicket) -> None:
        manager = ticket.escalate_to
        if manager is None:  # the approver already is the top of the chain
            log.info("ladder.no_escalation_target", ref=str(ticket.ref))
            return
        params = (ticket.title, ticket.approver.name)
        await self._message(ticket, manager, self._settings.alerts.escalation_template, params, "escalate")
        if manager.phone:
            await self._voice.call(
                purpose=ticket.purpose,
                to=manager.phone,
                attempt_no=ESCALATE,
                script=escalation_script(*params),
                approval_ref=ticket.ref,
                deal_ref=ticket.deal_ref,
            )


class PauseAlerts:
    """Below-range pause (T6): the buyer was promised an answer within 60 minutes, so manager and MD
    are told at once (WhatsApp + call), inside alert hours."""

    def __init__(self, settings: AutomationSettings, voice: VoiceAlerts, sender: MessageSender) -> None:
        self._settings = settings
        self._voice = voice
        self._sender = sender

    async def alert(self, paused: NegotiationPaused) -> None:
        """§17 "Buyer pushes below the minimum": the salesperson is alerted at once (WhatsApp + call), the
        manager is notified (WhatsApp)."""
        respond_by = paused.respond_by.astimezone(ZoneInfo(self._settings.alerts.timezone)).strftime("%H:%M")
        note = paused_note(self._settings, paused)
        await notify_staff(
            self._sender,
            paused.notify,
            self._settings.alerts.negotiation_paused_template,
            (respond_by,),
            key=f"paused:{paused.deal_ref}:{_stamp(paused.respond_by)}:notify",
            deal_ref=paused.deal_ref,
            note=note,
        )
        for contact in paused.alert:
            await _notify(
                self._sender,
                contact,
                self._settings.alerts.negotiation_paused_template,
                (respond_by,),
                note,
                key=f"paused:{paused.deal_ref}:{_stamp(paused.respond_by)}:{contact.user_ref}",
                deal_ref=paused.deal_ref,
            )
            if contact.phone and paused.reason in ("below_range", "concessions_exhausted"):
                await self._voice.call(  # a review request (#113) is a message only, no call
                    purpose="below_range_alert",
                    to=contact.phone,
                    attempt_no=1,
                    script=negotiation_paused_script(respond_by),
                    deal_ref=paused.deal_ref,
                )


def paused_note(settings: AutomationSettings, p: NegotiationPaused) -> AlertNote:
    """27 Dec: the below-minimum alert email said only "12:22", the time to answer by."""
    by = p.respond_by.astimezone(ZoneInfo(settings.alerts.timezone)).strftime("%H:%M")
    headline = p.headline or f"Deal {p.deal_number} needs you by {by}"
    return AlertNote.of(settings, p.deal_ref, headline, p.detail)


async def notify_staff(
    sender: MessageSender,
    contacts: tuple[StaffContact, ...],
    template: str,
    params: tuple[str, ...],
    *,
    key: str,
    deal_ref: uuid.UUID | None,
    not_before: datetime | None = None,
    note: AlertNote | None = None,
) -> None:
    """One notice to each staff contact on every channel they chose (§17 "notified"), inside alert hours via
    `not_before`. `note`: what the email and the Telegram notice say, else the template's line."""
    note = note or AlertNote(" — ".join(p for p in params if p))
    for contact in contacts:
        await _notify(
            sender,
            contact,
            template,
            params,
            note,
            key=f"{key}:{contact.user_ref}",
            deal_ref=deal_ref,
            not_before=not_before,
        )


async def _notify(
    sender: MessageSender,
    contact: StaffContact,
    template: str,
    params: tuple[str, ...],
    note: AlertNote,
    *,
    key: str,
    deal_ref: uuid.UUID | None,
    not_before: datetime | None = None,
) -> None:
    """WhatsApp to a staff member who chose WhatsApp (D4: `StaffContact.whatsapp` is set only then), and an
    email too when the person added email to their alert channels (D71, #2: every channel they have)."""
    if contact.email_alerts and contact.email:
        await _email(sender, contact, note, key=key, deal_ref=deal_ref, not_before=not_before)
    if contact.telegram:  # #149 (16 Dec): the staff member linked their Telegram from the CRM
        await _telegram(sender, contact, note, key=key, deal_ref=deal_ref, not_before=not_before)
    to = contact.whatsapp
    if to is None:
        return
    try:
        await sender.send(
            OutboundRequest(
                channel="whatsapp",
                to_address=to,
                kind=OutboundKind.MD_NOTICE,
                template_name=template,
                template_params=params,
                deal_ref=deal_ref,
                not_before=not_before,
                requested_by=_REQUESTED_BY,
                idempotency_key=key,
            )
        )
    except RuleViolation as exc:  # the call still goes out; a refused WhatsApp must not stop it
        log.warning(
            "alerts.whatsapp_refused",
            reason=exc.extra.get("reason"),
            user_ref=str(contact.user_ref),
            **with_why({}, exc),
        )


async def _email(
    sender: MessageSender,
    contact: StaffContact,
    note: AlertNote,
    *,
    key: str,
    deal_ref: uuid.UUID | None,
    not_before: datetime | None,
) -> None:
    assert contact.email is not None
    try:
        await sender.send(
            OutboundRequest(
                channel="email",
                to_address=contact.email,
                kind=OutboundKind.MD_NOTICE,
                subject=note.headline[:_SUBJECT],
                body=note.body,
                deal_ref=deal_ref,
                not_before=not_before,
                requested_by=_REQUESTED_BY,
                idempotency_key=f"{key}:email",
            )
        )
    except Exception:  # the WhatsApp and the call still go; a refused email must not stop them
        log.warning("alerts.email_refused", user_ref=str(contact.user_ref), exc_info=True)


async def _telegram(
    sender: MessageSender,
    contact: StaffContact,
    note: AlertNote,
    *,
    key: str,
    deal_ref: uuid.UUID | None,
    not_before: datetime | None,
) -> None:
    """#149 (16 Dec): the notice on the staff member's own Telegram chat (useful before WhatsApp is live)."""
    assert contact.telegram is not None
    try:
        await sender.send(
            OutboundRequest(
                channel="telegram",
                to_address=contact.telegram,
                kind=OutboundKind.MD_NOTICE,
                body=note.body,
                deal_ref=deal_ref,
                not_before=not_before,
                requested_by=_REQUESTED_BY,
                idempotency_key=f"{key}:telegram",
            )
        )
    except Exception:  # the WhatsApp, the email and the call still go; a refused Telegram must not stop them
        log.warning("alerts.telegram_refused", user_ref=str(contact.user_ref), exc_info=True)


def _stamp(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y%m%dT%H%M")
