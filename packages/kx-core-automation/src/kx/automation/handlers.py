"""Reactions to events from other packages (CRM). Each handler runs at most once per event
(`inbox_once` in the automation DB, same transaction); if it raises, the inbox row rolls back and
the event is retried, so every side effect below is idempotent (idempotency keys / queueing locks).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from kx.automation._shared.ladder import LadderTicket
from kx.automation._shared.outbox import emit
from kx.automation._shared.ports import Clock, TaskScheduler, utc_now
from kx.automation._shared.sending import TRANSIENT_REASONS, _send_or_skip
from kx.automation._shared.settings import AutomationSettings
from kx.automation.alerts.service import AlertNote, ApprovalLadder, notify_staff, paused_note
from kx.automation.models import SCHEMA, ChannelAccount, InboundMessage, Thread
from kx.automation.optout import service as optout
from kx.automation.repo import ALL_CHANNELS
from kx.core import events as ev
from kx.core.contracts import DealStage, MessageSender, OutboundKind, OutboundRequest
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import (
    ChangeRequested,
    ContactAnonymised,
    DealAssigned,
    DealNextActionSet,
    DealStageChanged,
    DealWon,
    FollowUpsStopped,
    MessageStatus,
    NegotiationPaused,
    OptedOut,
    OrderStatusChanged,
    QuoteApproved,
    QuoteResendRequested,
    QuoteSubmitted,
    RequirementSummary,
    StaffNotice,
    StopUnclear,
    parse_payload,
)
from kx.core.events import Event, inbox_once
from kx.core.identity import new_id, recipient_hash
from kx.core.logging import get_logger
from kx.core.optout import confirmation_text
from kx.core.settings import LogicalDb
from kx.core.texts import TEXTS

log = get_logger(__name__)

Handler = Callable[[AsyncSession, Event], Awaitable[None]]
_NO_FOLLOWUP_STAGES: Final = frozenset({DealStage.READY_TO_CLOSE, DealStage.WON, DealStage.LOST})

# SQL twin of kx.core.identity.recipient_hash for addresses we store normalised (E.164 / lower-case
# email). Kept next to its only use; tests/test_auto_db.py checks both agree.
_SQL_RECIPIENT_HASH: Final = (
    "encode(sha256(convert_to(CASE WHEN position('@' in {col}) > 0 THEN 'email:' "
    "ELSE 'phone:' END || {col}, 'UTF8')), 'hex')"
)


@dataclass(frozen=True, slots=True)
class EventHandlers:
    databases: Databases
    settings: AutomationSettings
    sender: MessageSender
    ladder: ApprovalLadder
    scheduler: TaskScheduler
    clock: Clock = utc_now

    def registry(self) -> dict[str, tuple[str, Handler]]:
        """event type -> (stable handler name for the inbox, handler)."""
        return {
            ev.QUOTE_SUBMITTED: ("automation.approval_ladder", self._quote_submitted),
            ev.CHANGE_REQUESTED: ("automation.change_request_ladder", self._change_requested),
            ev.QUOTE_APPROVED: ("automation.send_approved_quote", self._quote_approved),
            ev.QUOTE_RESEND_REQUESTED: ("automation.resend_quote_by_email", self._quote_resend),
            ev.DEAL_NEXT_ACTION_SET: ("automation.schedule_followup", self._next_action_set),
            ev.DEAL_STAGE_CHANGED: ("automation.lost_stops_followups", self._stage_changed),
            ev.DEAL_FOLLOWUPS_STOPPED: ("automation.stop_followups", self._followups_stopped),
            ev.NEGOTIATION_PAUSED: ("automation.negotiation_paused", self._negotiation_paused),
            ev.CONTACT_ANONYMISED: ("automation.anonymise_contact", self._contact_anonymised),
            ev.DEAL_ASSIGNED: ("automation.deal_assigned", self._deal_assigned),
            ev.DEAL_WON: ("automation.deal_won", self._deal_won),
            ev.ORDER_STATUS_CHANGED: ("automation.order_update", self._order_status_changed),
            ev.CONSENT_OPTED_OUT: ("automation.opt_out", self._opted_out),
            ev.CONSENT_STOP_UNCLEAR: ("automation.stop_unclear", self._stop_unclear),
            ev.STAFF_NOTICE: ("automation.staff_notice", self._staff_notice),
            ev.DEAL_REQUIREMENT_SUMMARY: ("automation.requirement_summary", self._requirement_summary),
        }

    async def dispatch(self, event: Event) -> bool:
        """Run the handler once; False when there is none or it already ran for this event."""
        entry = self.registry().get(event.event_type)
        if entry is None:
            return False
        name, handler = entry
        async with self.databases.transaction(LogicalDb.AUTOMATION) as s:
            if not await inbox_once(s, SCHEMA, event.event_id, name):
                return False
            await handler(s, event)
        return True

    async def _quote_submitted(self, _: AsyncSession, event: Event) -> None:
        """§16 ladder. D63: a quote waiting for approval means the buyer waits for us, so no "any update?"
        follow-up meanwhile; the approved quote starts its own sequence when it is sent."""
        p = parse_payload(event, QuoteSubmitted)
        await self.scheduler.cancel_followups(p.deal_ref, cadence_only=True)
        await self.ladder.start(LadderTicket.for_approval(p))

    async def _change_requested(self, _: AsyncSession, event: Event) -> None:
        """§13.2 immediate alert to the salesperson, then the §16 ladder with the change-request script. 28
        Dec (decision 6): the manager hears of a question and of a quantity without a price at once too
        (`notify`). D63: follow-ups stop while the request is open."""
        p = parse_payload(event, ChangeRequested)
        await self.scheduler.cancel_followups(p.deal_ref, cadence_only=True)
        ticket = LadderTicket.for_change(p)
        await notify_staff(
            self.sender,
            p.notify,
            self.settings.alerts.change_request_template,
            (ticket.title,),
            key=f"change:{ticket.ref}:notify",
            deal_ref=p.deal_ref,
            note=AlertNote.of(self.settings, p.deal_ref, ticket.headline or ticket.title, ticket.detail),
            not_before=self.settings.alert_window.next_open(self.clock()),
        )
        await self.ladder.start(ticket)

    async def _quote_approved(self, _: AsyncSession, event: Event) -> None:
        """Send the approved quote with its single-use grant. The CRM put the recipient, exact body
        and content hash in the event; automation adds nothing to the priced content."""
        p = parse_payload(event, QuoteApproved)
        if p.grant_ref is None or p.channel is None or p.to_address is None or p.content_sha256 is None:
            log.info("quote_approved.nothing_to_send", approval_ref=str(p.approval_ref), kind=p.kind)
            return
        await _send_or_skip(
            self.sender,
            OutboundRequest(
                channel=p.channel,
                to_address=p.to_address,
                kind=OutboundKind.FINAL_QUOTE if p.kind == "final" else OutboundKind.QUOTE,
                body=p.body,
                subject=p.subject,
                media_s3_key=p.pdf_s3_key,
                content_sha256=p.content_sha256,
                grant_id=p.grant_ref,
                deal_ref=p.deal_ref,
                contact_ref=p.contact_ref,
                buyer_timezone=p.buyer_timezone,
                buyer_country=p.buyer_country,
                language=p.language,
                requested_by="system:quote_approved",
                idempotency_key=f"quote-approved:{p.approval_ref}",
            ),
        )
        if p.kind == "final":  # §14.5 / §17: salesperson alerted, manager notified
            await self._final_quote_notices(event, p)

    async def _quote_resend(self, _: AsyncSession, event: Event) -> None:
        """D32: the same approved quote, by email, with the CRM's new single-use email grant; #148: also the
        copy the buyer asked for by email; 27 Dec: on Telegram, once a buyer who chose it opened our link."""
        p = parse_payload(event, QuoteResendRequested)
        why = {"also_email": "quote_also_email", "telegram_linked": "quote_telegram_linked"}.get(
            p.why, "quote_not_delivered"
        )
        await _send_or_skip(
            self.sender,
            OutboundRequest(
                channel=p.channel,
                to_address=p.to_address,
                kind=OutboundKind(p.kind),
                body=p.body,
                subject=p.subject,
                media_s3_key=p.pdf_s3_key,
                content_sha256=p.content_sha256,
                grant_id=p.grant_ref,
                deal_ref=p.deal_ref,
                contact_ref=p.contact_ref,
                buyer_timezone=p.buyer_timezone,
                language=p.language,
                requested_by=f"system:{why}",
                idempotency_key=f"quote-resend:{p.grant_ref}",
            ),
        )

    async def _final_quote_notices(self, event: Event, p: QuoteApproved) -> None:
        at = self.settings.alert_window.next_open(self.clock())
        a = self.settings.alerts
        what = f"Final quote ({p.subject})" if p.subject else "The final quote"
        if p.salesperson is not None:
            await notify_staff(
                self.sender,
                (p.salesperson,),
                a.final_quote_template,
                (TEXTS.get("staff.final_quote_salesperson", "en", what=what),),
                key=f"final:{event.event_id}:alert",
                deal_ref=p.deal_ref,
                not_before=at,
                note=self._note(p.deal_ref, TEXTS.get("staff.final_quote_salesperson", "en", what=what)),
            )
        if p.manager is not None and (p.salesperson is None or p.manager.user_ref != p.salesperson.user_ref):
            await notify_staff(
                self.sender,
                (p.manager,),
                a.notice_template,
                (TEXTS.get("staff.final_quote_manager", "en", what=what),),
                key=f"final:{event.event_id}:notice",
                deal_ref=p.deal_ref,
                not_before=at,
                note=self._note(p.deal_ref, TEXTS.get("staff.final_quote_manager", "en", what=what)),
            )

    def _note(self, deal_ref: uuid.UUID | None, headline: str, detail: str = "") -> AlertNote:
        return AlertNote.of(self.settings, deal_ref, headline, detail)

    async def _next_action_set(self, _: AsyncSession, event: Event) -> None:
        action = parse_payload(event, DealNextActionSet)
        at = max(action.due_at, self.clock())
        await self.scheduler.schedule_followup(action, at)
        log.info(
            "followup.scheduled",
            reason=action.reason,
            run_at=at.isoformat(),
            preferred_channel=action.preferred_channel,
            theme=action.theme,
        )

    async def _stage_changed(self, _: AsyncSession, event: Event) -> None:
        """D63 (#98): no AI follow-up once the deal reaches READY_TO_CLOSE (the salesperson has the buyer's
        channel), PAYMENT or WON (people talk payment), or LOST (D10). A reopened deal schedules its
        follow-ups again through the CRM."""
        p = parse_payload(event, DealStageChanged)
        if p.to_stage in _NO_FOLLOWUP_STAGES:
            cancelled = await self.scheduler.cancel_followups(p.deal_ref)
            log.info("followups.cancelled_on_stage", deal_ref=str(p.deal_ref), stage=p.to_stage, n=cancelled)

    async def _followups_stopped(self, _: AsyncSession, event: Event) -> None:
        """D63: the CRM stopped the deal's follow-ups (a manual pause, a buyer reply with no fresh sequence
        left, a deal no longer waiting for the buyer)."""
        p = parse_payload(event, FollowUpsStopped)
        if p.reminder_only:
            cancelled = await self.scheduler.cancel_reminder(p.deal_ref)
        else:
            cancelled = await self.scheduler.cancel_followups(p.deal_ref, cadence_only=p.cadence_only)
        log.info("followups.stopped", deal_ref=str(p.deal_ref), reason=p.reason, cancelled=cancelled)

    async def _negotiation_paused(self, _: AsyncSession, event: Event) -> None:
        """§12 below the minimum: an open request (D63), so the cadence stops while the manager decides. 28
        Dec: the manager is the one alerted and reminded; the salesperson and the MD are told (`notify`)."""
        paused = parse_payload(event, NegotiationPaused)
        await self.scheduler.cancel_followups(paused.deal_ref, cadence_only=True)
        if paused.request_ref is not None and paused.alert:  # D66 (#101): the reminder ladder
            await notify_staff(
                self.sender,
                paused.notify,
                self.settings.alerts.negotiation_paused_template,
                (paused.respond_by.astimezone(ZoneInfo(self.settings.alerts.timezone)).strftime("%H:%M"),),
                key=f"below:{paused.request_ref}:notify",
                deal_ref=paused.deal_ref,
                note=paused_note(self.settings, paused),
                not_before=self.settings.alert_window.next_open(self.clock()),
            )
            await self.ladder.start(LadderTicket.for_pause(paused))
            return
        await self.scheduler.schedule_pause_alert(paused, self.settings.alert_window.next_open(self.clock()))

    async def _deal_assigned(self, _: AsyncSession, event: Event) -> None:
        """§17 "New qualified deal assigned" (the salesperson: WhatsApp + CRM) and "MD takes over or deal
        reassigned" (salesperson and manager), in alert hours."""
        p = parse_payload(event, DealAssigned)
        key = {
            "takeover": "staff.deal_takeover",
            "hand_back": "staff.deal_hand_back",
            "reassigned": "staff.deal_reassigned",
        }.get(p.reason, "staff.deal_assigned")
        text = TEXTS.get(key, "en", deal=p.deal_number, name=p.assigned_to.name)
        # §17 "MD takes over": the salesperson and the manager are told; the MD did it, so not the MD
        to = p.notify if p.reason == "takeover" else (p.assigned_to, *p.notify)
        await notify_staff(
            self.sender,
            to,
            self.settings.alerts.notice_template,
            (text,),
            key=f"assigned:{event.event_id}",
            deal_ref=p.deal_ref,
            note=self._note(p.deal_ref, text),
            not_before=self.settings.alert_window.next_open(self.clock()),
        )

    async def _deal_won(self, _: AsyncSession, event: Event) -> None:
        """§17 "Payment recorded / WON": manager + MD notified, the buyer gets the thank-you message."""
        p = parse_payload(event, DealWon)
        won = (
            TEXTS.get("staff.deal_won", "en", deal=p.deal_number, name=p.salesperson_name)
            if p.salesperson_name
            else TEXTS.get("staff.deal_won_unassigned", "en", deal=p.deal_number)
        )
        await notify_staff(
            self.sender,
            p.notify,
            self.settings.alerts.notice_template,
            (won,),
            key=f"won:{event.event_id}",
            deal_ref=p.deal_ref,
            note=self._note(p.deal_ref, won),
            not_before=self.settings.alert_window.next_open(self.clock()),
        )
        if p.buyer_channel is not None and p.buyer_address is not None:
            await _send_or_skip(
                self.sender,
                OutboundRequest(
                    channel=p.buyer_channel,
                    to_address=p.buyer_address,
                    kind=OutboundKind.NOTIFICATION,
                    template_name=self.settings.alerts.thank_you_template,
                    template_params=(p.salesperson_name or "",),
                    deal_ref=p.deal_ref,
                    contact_ref=p.contact_ref,
                    buyer_timezone=p.buyer_timezone,
                    language=p.language,
                    requested_by="system:deal_won",
                    idempotency_key=f"won-thanks:{p.deal_ref}",
                ),
            )

    async def _order_status_changed(self, _: AsyncSession, event: Event) -> None:
        """§17 "Order status changed -> Buyer: optional WhatsApp" (the CRM sets `notify_buyer`)."""
        p = parse_payload(event, OrderStatusChanged)
        if not p.notify_buyer or p.buyer_address is None:
            return
        await _send_or_skip(
            self.sender,
            OutboundRequest(
                channel=p.buyer_channel,  # the buyer's chat: WhatsApp, or Telegram (#116)
                to_address=p.buyer_address,
                kind=OutboundKind.ORDER_UPDATE,
                template_name=self.settings.alerts.order_update_template,
                template_params=(p.order_number, p.status.replace("_", " ")),
                deal_ref=p.deal_ref,
                contact_ref=p.contact_ref,
                buyer_timezone=p.buyer_timezone,
                language=p.language,
                requested_by="system:order_update",
                idempotency_key=f"order:{p.order_ref}:{p.status}",
            ),
        )

    # ------------------------------------------------------------ §8.1 STOP
    async def _opted_out(self, s: AsyncSession, event: Event) -> None:
        """Step 2 at once, on the channel the stop was said on (every channel for a data-deletion request,
        3 Dec, #147); step 3 one plain confirmation within 5 minutes, on that channel. A stop the CRM decided
        (the AI's tool, a salesperson) is applied here; a rule stop was applied by the webhook already."""
        p = parse_payload(event, OptedOut)
        log_ref = p.log_ref
        if p.origin == "crm" or log_ref is None:
            log_ref = await optout.apply_stop(s, _record(p), announce=False)
        if p.deal_ref is not None:
            await self.scheduler.cancel_optout_check(p.deal_ref)
            if p.scope == "all":  # a data-deletion request: nothing more goes to the buyer anywhere
                cancelled = await self.scheduler.cancel_followups(p.deal_ref)
                await optout.note_followups_cancelled(s, log_ref, cancelled)
        # 3 Dec: a stop counts only on the channel it was said on; the buyer's other channels go on (their
        # follow-ups too: the stopped channel's are refused by its suppression)
        # the buyer just wrote: confirm on that thread (never after a link click); a stop said in the website
        # chat or on a call was confirmed there, in the visitor's language (live test 2 Dec: one confirmation)
        if p.source in ("rule", "ai") and p.channel not in WEBSITE_CHANNELS and p.scope != "phone":
            await self._confirm(s, p, log_ref)

    async def _confirm(self, s: AsyncSession, p: OptedOut, log_ref: uuid.UUID) -> None:
        found = await _buyer_thread(s, p, channel=p.channel)
        # 3 Dec: a stop counts only on the channel it was said on, so it is confirmed there and nowhere else
        if found is None or found[1] != p.channel:
            log.info("opt_out.no_thread_to_confirm", log_ref=str(log_ref))
            return
        thread, channel = found
        window = timedelta(hours=self.settings.whatsapp.session_hours)
        if channel == "whatsapp" and (
            thread.last_inbound_at is None or self.clock() - thread.last_inbound_at > window  # 24 h rule
        ):
            log.info("opt_out.confirmation_outside_window", log_ref=str(log_ref))
            return
        body = confirmation_text(p.language, self.settings.company_name or "our", everywhere=p.scope == "all")
        address = thread.external_key
        message_id = await _send_or_skip(
            self.sender,
            OutboundRequest(
                channel=channel,
                to_address=address,
                kind=OutboundKind.OPT_OUT_CONFIRMATION,
                body=body,
                subject=self.settings.company_name or None,
                deal_ref=p.deal_ref,
                contact_ref=p.contact_ref,
                language=p.language,
                requested_by="system:opt_out",
                idempotency_key=f"opt-out:{recipient_hash(channel, address)}",
            ),
        )
        await optout.record_confirmation(s, log_ref, body, message_id, self.clock())

    async def _stop_unclear(self, _: AsyncSession, event: Event) -> None:
        """Step 6: follow-ups pause at once; when the AI asked "should we stop messaging you?", no answer by
        `answer_by` is an opt-out (the timer job checks for any buyer message first)."""
        p = parse_payload(event, StopUnclear)
        await self.scheduler.cancel_followups(p.deal_ref)
        if p.live and p.answer_by is not None:
            await self.scheduler.schedule_optout_check(p, p.answer_by)

    async def _requirement_summary(self, s: AsyncSession, event: Event) -> None:
        """§6.5 / §8.2 step 2: the summary as a service, never a code, at the one address the CRM names.
        WhatsApp needs an approved template with a document header (the buyer has usually not written there
        yet); if it cannot go, a failed status hands the decision back to the CRM (email if known, else the
        salesperson is told, step 4)."""
        p = parse_payload(event, RequirementSummary)
        common = {
            "kind": OutboundKind.SUMMARY_PDF,
            "media_s3_key": p.pdf_s3_key,
            "deal_ref": p.deal_ref,
            "contact_ref": p.contact_ref,
            "buyer_country": p.buyer_country,
            "language": p.language,
            "requested_by": "system:requirement_summary",
        }
        if p.whatsapp is not None:
            try:
                await self.sender.send(
                    OutboundRequest(
                        channel="whatsapp",
                        to_address=p.whatsapp,
                        template_name=self.settings.alerts.requirement_summary_template,
                        template_params=(p.buyer_name or "", p.summary_text or p.caption),
                        idempotency_key=f"summary:{p.deal_ref}:{p.pdf_s3_key}:whatsapp",
                        **common,
                    )
                )
            except RuleViolation as exc:
                if exc.extra.get("reason") in TRANSIENT_REASONS:
                    raise
                await emit(
                    s,
                    MessageStatus(
                        message_ref=new_id(),
                        status="failed",
                        provider_message_id=None,
                        error=f"undeliverable:{exc.extra.get('reason')}",
                        at=self.clock(),
                        contact_ref=p.contact_ref,
                        deal_ref=p.deal_ref,
                        channel="whatsapp",
                        kind=OutboundKind.SUMMARY_PDF.value,
                    ),
                )
            return
        if p.telegram is not None:
            await _send_or_skip(
                self.sender,
                OutboundRequest(
                    channel="telegram",
                    to_address=p.telegram,
                    body=p.caption,
                    idempotency_key=f"summary:{p.deal_ref}:{p.pdf_s3_key}:telegram",
                    **common,
                ),
            )
        if p.email is not None:
            await _send_or_skip(
                self.sender,
                OutboundRequest(
                    channel="email",
                    to_address=p.email,
                    body=_with_continue_link(p.caption, p.continue_url, p.language),  # #299
                    subject=TEXTS.get(
                        "buyer.summary_email_subject",
                        p.language,
                        company=self.settings.company_name or "Your",
                        deal=p.deal_number,
                    ),
                    idempotency_key=f"summary:{p.deal_ref}:{p.pdf_s3_key}:email",
                    **common,
                ),
            )

    async def _staff_notice(self, _: AsyncSession, event: Event) -> None:
        p = parse_payload(event, StaffNotice)
        await notify_staff(
            self.sender,
            p.notify,
            self.settings.alerts.notice_template,
            (p.text,),
            key=f"notice:{p.key}",
            deal_ref=p.deal_ref,
            note=self._note(p.deal_ref, p.text, p.detail),
            not_before=self.settings.alert_window.next_open(self.clock()),
        )

    async def _contact_anonymised(self, s: AsyncSession, event: Event) -> None:
        await anonymise(s, parse_payload(event, ContactAnonymised), self.clock())


def _record(p: OptedOut) -> optout.StopRecord:
    return optout.StopRecord(
        scope=p.scope,
        source=p.source,
        channel=p.channel,
        address_hashes=p.address_hashes,
        contact_ref=p.contact_ref,
        deal_ref=p.deal_ref,
        thread_ref=p.thread_ref,
        words=p.exact_words,
        reason=p.reason,
        decided_by=p.decided_by,
        language=p.language,
        at=p.at,
    )


SendChannel = Literal["whatsapp", "email", "telegram"]
_SEND_CHANNELS: Final[dict[str, SendChannel]] = {
    "whatsapp": "whatsapp",
    "email": "email",
    "telegram": "telegram",
}
WEBSITE_CHANNELS: Final = frozenset({"web_chat", "web_voice"})  # the website shows its own stop confirmation


async def _buyer_thread(
    s: AsyncSession, p: OptedOut, *, channel: str | None = None
) -> tuple[Thread, SendChannel] | None:
    """The thread the buyer wrote on (or, for a stop decided in the CRM, their latest customer thread, on
    `channel` when given). A /stop sent to the Telegram bot is confirmed in that chat (#116), like a WhatsApp
    STOP."""
    stmt = select(Thread, ChannelAccount.channel).join(
        ChannelAccount, ChannelAccount.id == Thread.channel_account_id
    )
    if p.thread_ref is not None:
        stmt = stmt.where(Thread.id == p.thread_ref)
    elif p.contact_ref is not None:
        wanted = (channel,) if channel in _SEND_CHANNELS else tuple(_SEND_CHANNELS)
        stmt = stmt.where(
            Thread.contact_ref == p.contact_ref,
            ChannelAccount.purpose == "customer",
            ChannelAccount.channel.in_(wanted),
        )
    else:
        return None
    row = (await s.execute(stmt.order_by(Thread.last_inbound_at.desc().nulls_last()).limit(1))).first()
    if (
        row is None
        or row[0].external_key.startswith("anon:")
        or (channel := _SEND_CHANNELS.get(row[1])) is None
    ):
        return None
    return row[0], channel


async def answered_since(s: AsyncSession, p: StopUnclear) -> bool:
    """§8.1 step 6 / OPEN_QUESTIONS #44: any buyer message after the question counts as an answer."""
    conds = [Thread.deal_ref == p.deal_ref]
    if p.contact_ref is not None:
        conds.append(Thread.contact_ref == p.contact_ref)
    if p.thread_ref is not None:
        conds.append(Thread.id == p.thread_ref)
    found = await s.scalar(
        select(InboundMessage.id)
        .join(Thread, Thread.id == InboundMessage.thread_id)
        .where(or_(*conds), InboundMessage.received_at > p.asked_at)
        .limit(1)
    )
    return found is not None


async def stop_after_no_answer(s: AsyncSession, p: StopUnclear, now: datetime) -> uuid.UUID | None:
    """#302 (16 Dec, Hamthan): **no answer is not a stop.** The 24-hour timer used to turn no answer to
    "should we stop messaging you?" into an opt-out; it stops nothing now (only the buyer's yes stops a
    channel). A timer still queued from before only logs, with the deal, so the salesperson can look."""
    log.info(
        "optout.no_answer_is_not_a_stop",
        deal_ref=str(p.deal_ref),
        due=now.isoformat(),
        open_db=s.is_active,
    )
    return None


async def anonymise(s: AsyncSession, p: ContactAnonymised, now: datetime) -> None:
    """Retention (T20): blank our copies of the contact's addresses and message content, and keep a
    suppression so nothing is sent to that address again. S3 objects are removed by lifecycle rules."""
    hashes = list(p.recipient_hashes)
    threads = list(
        (
            await s.execute(
                text(
                    "UPDATE threads SET external_key = 'anon:' || id::text "  # noqa: S608 - constant SQL fragment
                    f"WHERE contact_ref = :c OR {_SQL_RECIPIENT_HASH.format(col='external_key')} = ANY(:h) "
                    "RETURNING id"
                ),
                {"c": p.contact_ref, "h": hashes},
            )
        ).scalars()
    )
    await s.execute(
        text(
            "UPDATE inbound_messages SET text = NULL, media_s3_key = NULL, raw = '{}'::jsonb, "
            "processed_at = COALESCE(processed_at, :now) WHERE thread_id = ANY(:t)"
        ),
        {"t": threads, "now": now},
    )
    await s.execute(
        text(
            "UPDATE outbound_messages SET to_address = 'anonymised', body = NULL, subject = NULL "  # noqa: S608
            f"WHERE thread_id = ANY(:t) OR {_SQL_RECIPIENT_HASH.format(col='to_address')} = ANY(:h)"
        ),
        {"t": threads, "h": hashes},
    )
    await s.execute(
        text(
            "UPDATE call_attempts SET to_e164 = 'anonymised' "  # noqa: S608
            f"WHERE {_SQL_RECIPIENT_HASH.format(col='to_e164')} = ANY(:h)"
        ),
        {"h": hashes},
    )
    # #378 (26 Dec): a waiting reminder may hold the contact's own address; it is dropped and never sent
    await s.execute(
        text(
            "UPDATE scheduled_jobs SET args = args #- '{action,address}', "
            "status = CASE WHEN status = 'todo' THEN 'cancelled' ELSE status END "
            "WHERE args #>> '{action,contact_ref}' = CAST(:c AS text)"
        ),
        {"c": str(p.contact_ref)},
    )
    if hashes:
        await s.execute(
            text(
                "INSERT INTO suppressions (channel, address_hash, reason) "
                "SELECT :ch, h, 'anonymised' FROM unnest(CAST(:h AS text[])) AS h ON CONFLICT DO NOTHING"
            ),
            {"ch": ALL_CHANNELS, "h": hashes},
        )


def _with_continue_link(body: str, url: str | None, language: str) -> str:
    """#299 (16 Dec): the Requirement Summary email ends with the "continue the chat" link, when there is
    one."""
    return f"{body}\n\n{TEXTS.get('buyer.continue_chat', language, url=url)}" if url else body
