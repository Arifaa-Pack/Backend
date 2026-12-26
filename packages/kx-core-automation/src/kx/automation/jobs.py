"""Automation background work over the PostgreSQL schedule table (11 Nov, D25: Celery replaces procrastinate).

    store = JobStore(databases, kicker=<the app's Celery kicker>)
    scheduler = JobScheduler(store)              # the TaskScheduler every service is built with
    ... build services, then AutomationRuntime(...)
    register_jobs(runner, runtime)               # task bodies for `kx.run_job`
    PERIODIC                                     # what Beat runs, by name (the app maps names to Celery)

Tasks hold no state; each body reads the `AutomationRuntime` it was registered with, so the API (which only
enqueues) and the worker (which runs) share one wiring.

Ordering: delivery jobs to one thread share the lock key "thread:<id>" (one at a time, in creation order;
retries keep their place). `dedup_key` de-duplicates (one pending job per message / approval / deal).
Scheduled follow-ups get no thread lock: a job waiting until tomorrow 09:00 would otherwise hold back
today's replies on the same thread.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

from sqlalchemy import func, select

from kx.automation._shared.channels import ChannelError
from kx.automation._shared.ladder import LadderTicket
from kx.automation._shared.outbox import emit, status_kind
from kx.automation._shared.ports import MediaStore, SweepCallback, TaskScheduler
from kx.automation._shared.settings import AutomationSettings
from kx.automation.alerts.service import ApprovalLadder, PauseAlerts
from kx.automation.email.channel import parse_inbound
from kx.automation.email.feedback import parse_feedback
from kx.automation.email.stalwart import MailboxPoller, raw_key
from kx.automation.followups.service import FollowUps
from kx.automation.handlers import EventHandlers, stop_after_no_answer
from kx.automation.inbound import service as inbound
from kx.automation.models import SCHEMA, ChannelAccount, OutboundMessage
from kx.automation.outbound.service import STUCK_ERROR, OutboundService, TransientDeliveryError
from kx.automation.scraping.service import PriceScraper
from kx.automation.telegram.channel import PROVIDER as TELEGRAM
from kx.core import followups
from kx.core.contracts import SpeechToText
from kx.core.db import Databases
from kx.core.event_payloads import DealNextActionSet, MessageStatus, NegotiationPaused, StopUnclear
from kx.core.events import Event, Publisher, relay_once
from kx.core.identity import sha256_hex
from kx.core.jobs import Job, JobRunner, JobSpec, JobStore
from kx.core.logging import content, get_logger
from kx.core.metrics import emit_metric
from kx.core.settings import LogicalDb

log = get_logger(__name__)

# task names (stable: they are stored in automation.scheduled_jobs)
DELIVER: Final = "automation.deliver_outbound"
LADDER: Final = "automation.run_approval_ladder"
FOLLOWUP: Final = "automation.send_followup"
PAUSE_ALERT: Final = "automation.alert_negotiation_paused"
MEDIA: Final = "automation.ingest_whatsapp_media"  # WhatsApp and Telegram files (the stored name stays)
EMAIL: Final = "automation.ingest_inbound_email"
EVENT: Final = "automation.handle_event"
OPTOUT_CHECK: Final = "automation.optout_no_answer"  # §8.1 step 6: the 24-hour timer
QUOTE_CHECK: Final = "automation.quote_delivery_check"  # D32: WhatsApp quote delivered in 10 min?

DELIVERY_ATTEMPTS: Final = 6
RELAY_BATCH: Final = 100
RELAY_MAX_ROUNDS: Final = 20
_MEDIA_EXT: Final = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "application/pdf": ".pdf",
    "video/mp4": ".mp4",
}


def ladder_key(ref: uuid.UUID, step: int, at: datetime) -> str:
    """The §16 ladder's job key: the approval (or change request), the step and the minute it runs."""
    return f"ladder:{ref}:{step}:{at.astimezone(UTC):%Y%m%d%H%M}"


class MediaDownloader(Protocol):
    """A channel client that fetches a buyer's file by the provider's id (WhatsAppClient, TelegramClient)."""

    async def download_media(self, media_id: str) -> tuple[bytes, str]: ...


@dataclass(frozen=True, slots=True)
class AutomationRuntime:
    """Everything the tasks need, built once per process by the app."""

    databases: Databases
    settings: AutomationSettings
    outbound: OutboundService
    ladder: ApprovalLadder
    pause_alerts: PauseAlerts
    followups: FollowUps
    handlers: EventHandlers
    scraper: PriceScraper
    whatsapp_media: MediaDownloader
    media: MediaStore  # platform bucket (quote PDFs, inbound media)
    inbound_mail: MediaStore  # raw inbound MIME (file store `inbound-mail/`, written by the mail poller)
    publish: Publisher  # where relayed automation events go (app bus -> other packages)
    approval_sweep: SweepCallback | None = None
    scraping_enabled: Callable[[], Awaitable[bool]] | None = None  # CRM `features.scraping` (D14)
    mail_poller: MailboxPoller | None = None  # D44 Stalwart inbox; None = email receiving not configured
    scheduler: TaskScheduler | None = None  # the poller enqueues one ingest job per message
    speech: SpeechToText | None = None  # #106: voice notes become text (the app's stt adapter)
    telegram_media: MediaDownloader | None = None  # #116 TelegramClient; None = Telegram not configured


def register_jobs(runner: JobRunner, rt: AutomationRuntime) -> None:
    """The automation task set for `kx.run_job` (procrastinate's retries kept: delivery 6 attempts on a
    transient provider error only, everything else 5 attempts on any error)."""

    async def deliver(job: Job) -> None:
        await rt.outbound.deliver(
            uuid.UUID(job.args["message_id"]),
            tuple(job.args.get("template_params") or ()),
            final_attempt=job.final_attempt,
        )

    async def ladder(job: Job) -> None:
        await rt.ladder.step(LadderTicket.model_validate(job.args["ticket"]), int(job.args["step"]))

    async def followup(job: Job) -> None:
        await rt.followups.send(DealNextActionSet.model_validate(job.args["action"]))

    async def pause_alert(job: Job) -> None:
        await rt.pause_alerts.alert(NegotiationPaused.model_validate(job.args["paused"]))

    async def media(job: Job) -> None:
        await _ingest_media(rt, uuid.UUID(job.args["inbound_id"]))

    async def email(job: Job) -> None:
        await _ingest_email(rt, job.args["key"], junk=bool(job.args.get("junk", False)))

    async def event(job: Job) -> None:
        await rt.handlers.dispatch(Event.model_validate(job.args["event"]))

    async def optout_check(job: Job) -> None:
        async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
            unclear = StopUnclear.model_validate(job.args["unclear"])
            await stop_after_no_answer(s, unclear, rt.handlers.clock())

    async def quote_check(job: Job) -> None:
        await rt.outbound.check_quote_delivery(uuid.UUID(job.args["message_id"]))

    runner.register(
        DELIVER,
        JobSpec(
            deliver, max_attempts=DELIVERY_ATTEMPTS, backoff_seconds=4, retry_on=(TransientDeliveryError,)
        ),
    )
    for name, fn in (
        (LADDER, ladder),
        (FOLLOWUP, followup),
        (PAUSE_ALERT, pause_alert),
        (MEDIA, media),
        (EMAIL, email),
        (EVENT, event),
        (OPTOUT_CHECK, optout_check),
        (QUOTE_CHECK, quote_check),
    ):
        runner.register(name, JobSpec(fn))


Periodic = Callable[[datetime], Awaitable[Any]]


def periodic_jobs(rt: AutomationRuntime) -> dict[str, Periodic]:
    """Beat entries by name (schedules live in the app: `arifaa_pack.schedule`)."""

    async def relay(_: datetime) -> int:
        return await relay_all(rt)

    async def requeue(now: datetime) -> int:
        """Every 5 min: re-enqueue queued rows that lost their job, and settle rows stuck in sending (D6)."""
        return await requeue_lost(rt, now) + await expire_stuck_sending(rt, now)

    async def scrapes(_: datetime) -> Any:
        """v2 (D14): raw-material price scraping. v1 keeps the code but `features.scraping` is off, so
        the job returns without fetching anything."""
        if rt.scraping_enabled is None or not await rt.scraping_enabled():
            log.info("scrape.skipped", reason="features.scraping off")
            return None
        results = await rt.scraper.run_all()
        log.info("scrape.done", results=results)
        return results

    async def mail_poll(_: datetime) -> int:
        return await poll_mailbox(rt)

    return {
        "relay.automation": relay,
        "automation.requeue_outbound": requeue,
        "automation.price_scrapes": scrapes,
        "automation.mail_poll": mail_poll,
    }


async def poll_mailbox(rt: AutomationRuntime) -> int:
    """D44: every new inbox message is stored raw in the file store and gets one ingest job (retried by the
    job store); the poller marks it handled only after the job is queued (dedup by object key)."""
    if rt.mail_poller is None or rt.scheduler is None:
        return 0
    scheduler = rt.scheduler

    async def handle(_email_id: str, raw: bytes) -> None:
        key = raw_key(raw)
        await rt.inbound_mail.put(key, raw, "message/rfc822")
        await scheduler.enqueue_email_ingest(key)

    async def handle_junk(_email_id: str, raw: bytes) -> None:  # #145 (16 Dec)
        key = raw_key(raw)
        await rt.inbound_mail.put(key, raw, "message/rfc822")
        await scheduler.enqueue_email_ingest(key, junk=True)

    return await rt.mail_poller.poll(handle) + await rt.mail_poller.poll(handle_junk, folder="junk")


# ---------------------------------------------------------------- task bodies (plain functions: testable)
async def relay_all(rt: AutomationRuntime) -> int:
    total = 0
    for _ in range(RELAY_MAX_ROUNDS):
        async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
            n = await relay_once(s, SCHEMA, rt.publish, limit=RELAY_BATCH)
        total += n
        if n < RELAY_BATCH:
            break
    return total


async def requeue_lost(rt: AutomationRuntime, now: datetime) -> int:
    """`send()` commits the row, then enqueues; a crash in between leaves a queued row with no job.
    Re-enqueue those (the de-duplication key makes it a no-op when a job exists). Template messages are
    skipped: their parameters live only in the job and are logged instead."""
    async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
        rows = (
            await s.execute(
                select(OutboundMessage.id, OutboundMessage.thread_id, OutboundMessage.template_id)
                .where(
                    OutboundMessage.status == "queued",
                    OutboundMessage.created_at < now - timedelta(minutes=2),
                    OutboundMessage.created_at > now - timedelta(hours=24),
                    (OutboundMessage.not_before.is_(None)) | (OutboundMessage.not_before <= now),
                )
                .limit(500)
            )
        ).all()
    count = 0
    for message_id, thread_id, template_id in rows:
        if template_id is not None:
            log.warning("outbound.requeue_needs_params", message_id=str(message_id))
            continue
        await rt.outbound.requeue(message_id, f"thread:{thread_id}" if thread_id else None)
        count += 1
    return count


STUCK_SENDING_MINUTES: Final = 15  # a provider call takes seconds (HTTP timeouts 15-30 s); 15 min = it died


async def expire_stuck_sending(rt: AutomationRuntime, now: datetime) -> int:
    """D6 (architecture guide): a worker that died between "sending" and the provider's answer left the row
    in `sending` for ever. Such rows become `failed` with error `unknown:stuck_sending`, the CRM is told (it
    tells the salesperson to check the conversation and leaves the buyer's phone status alone, §8.2) and
    the `OutboundStuck` metric counts them. Never resent automatically: the provider may have delivered it,
    and a
    second copy of a quote or reply is worse than a person checking."""
    cutoff = now - timedelta(minutes=STUCK_SENDING_MINUTES)
    async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
        rows = (
            await s.execute(
                select(OutboundMessage, ChannelAccount.channel)
                .join(ChannelAccount, ChannelAccount.id == OutboundMessage.channel_account_id)
                .where(
                    OutboundMessage.status == "sending",
                    func.coalesce(OutboundMessage.sending_at, OutboundMessage.created_at) < cutoff,
                )
                .with_for_update(of=OutboundMessage, skip_locked=True)
                .limit(200)
            )
        ).all()
        for row, channel in rows:
            row.status, row.error = "failed", STUCK_ERROR
            await emit(
                s,
                MessageStatus(
                    message_ref=row.id,
                    status="failed",
                    provider_message_id=None,
                    error=STUCK_ERROR,
                    at=now,
                    contact_ref=row.contact_ref,
                    deal_ref=row.deal_ref,
                    channel=channel,
                    kind=status_kind(row.kind, row.idempotency_key),
                ),
            )
            log.error("outbound.stuck_sending", message_id=str(row.id), kind=row.kind, channel=channel)
            emit_metric("OutboundStuck", 1, company=rt.settings.company_name or "unknown", channel=channel)
    return len(rows)


async def _ingest_media(rt: AutomationRuntime, inbound_id: uuid.UUID) -> None:
    """A buyer's file from WhatsApp or Telegram (#116): fetched, kept in the bucket (a voice note becomes
    text) and only then announced, so the AI reads the voice note or sees the photo, not "a file arrived"."""
    async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
        found = await inbound.media_id_of(s, inbound_id)
    if found is None:
        return
    chat = "telegram" if found.provider == TELEGRAM else "whatsapp"
    data, mime = await _download(rt, found)
    if mime.startswith("audio/") and rt.speech is not None:
        # #106 (1 Dec): a voice note becomes text and its audio is not kept; if no speech vendor can
        # transcribe it, the audio is stored as before so a person can listen (the vendor switch is alerted by
        # the chain)
        try:
            transcript = await rt.speech.transcribe(data, mime.split(";")[0].strip())
        except Exception:
            log.warning(f"{chat}.voice_note_not_transcribed", inbound_id=str(inbound_id), exc_info=True)
        else:
            async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
                await inbound.attach_transcript(s, inbound_id, transcript)
            return
    key = f"{chat}/{inbound_id}{_MEDIA_EXT.get(mime.split(';')[0], '')}"
    await rt.media.put(key, data, mime)
    async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
        await inbound.attach_media(s, inbound_id, key)


async def _download(rt: AutomationRuntime, found: inbound.MediaRef) -> tuple[bytes, str]:
    """WhatsApp files come from Meta's media endpoint, Telegram files through the bot (getFile, 20 MB at
    most). Telegram's file server may answer application/octet-stream: the type the message declared wins."""
    if found.provider != TELEGRAM:
        return await rt.whatsapp_media.download_media(found.media_id)
    if rt.telegram_media is None:
        raise ChannelError(
            TELEGRAM, "Telegram is not configured: the file cannot be fetched", retryable=False
        )
    data, mime = await rt.telegram_media.download_media(found.media_id)
    return data, found.mime_type or mime


async def _ingest_email(rt: AutomationRuntime, key: str, *, junk: bool = False) -> None:
    """One stored inbox message: a bounce / complaint report (D44) updates suppression and the outbound row;
    anything else is a buyer email for the deal. `junk` (#145): it came from the Junk folder: kept and shown
    to staff, never answered by the AI."""
    raw = await rt.inbound_mail.get(key)
    if (feedback := parse_feedback(raw)) is not None:
        log.info("email.feedback", kind=feedback.kind, permanent=feedback.permanent)  # bounce / complaint
        async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
            await inbound.record_mail_event(s, feedback)
        return
    mail = parse_inbound(raw, fallback_id=key, authserv_id=rt.settings.stalwart.authserv_id)  # M8
    # WP-G4a: an unverified sender (no DMARC / SPF+DKIM pass in Authentication-Results) gets no AI reply
    log.info(
        "email.parsed",
        sender_verified=mail.sender_verified,
        attachments=len(mail.attachments),
        is_reply=mail.in_reply_to is not None,
        **content(subject=mail.subject),
    )
    folder = f"email/{sha256_hex(mail.message_id.encode())[:24]}"  # deterministic: retries overwrite
    keys: list[str] = []
    for i, attachment in enumerate(mail.attachments):
        name = "".join(c if c.isalnum() or c in "._-" else "_" for c in attachment.filename)[:80]
        keys.append(f"{folder}/{i}-{name}")
        await rt.media.put(keys[-1], attachment.data, attachment.content_type)
    async with rt.databases.transaction(LogicalDb.AUTOMATION) as s:
        await inbound.record_email(s, mail, s3_key=key, attachment_keys=tuple(keys), junk=junk)


# ---------------------------------------------------------------- TaskScheduler over the schedule table
class JobScheduler:
    """`kx.automation._shared.ports.TaskScheduler` over `kx.core.jobs.JobStore` (API and worker alike)."""

    def __init__(self, store: JobStore) -> None:
        self.store = store

    async def enqueue_delivery(
        self,
        message_id: uuid.UUID,
        *,
        lock: str | None,
        at: datetime | None,
        template_params: tuple[str, ...] = (),
    ) -> None:
        await self.store.enqueue(
            DELIVER,
            {"message_id": str(message_id), "template_params": list(template_params)},
            dedup_key=f"deliver:{message_id}",
            lock_key=lock,
            run_at=at,
            max_attempts=DELIVERY_ATTEMPTS,
        )

    async def schedule_ladder_step(self, ticket: LadderTicket, step: int, at: datetime) -> None:
        """§16: one row per step and time. A step schedules the next one (or itself, waiting for the alert
        hours) while its own row is still `running`, and the store keeps one live job per key: with one key
        per approval every step after the first was dropped, so no reminder, call or escalation ever came
        (live test 17 Dec). A redelivered step still finds its own row (same step, same minute)."""
        await self.store.enqueue(
            LADDER,
            {"ticket": ticket.model_dump(mode="json"), "step": step},
            dedup_key=ladder_key(ticket.ref, step, at),
            run_at=at,
        )

    async def pull_ladder_forward(self, ref: uuid.UUID) -> None:
        """Approver pressed 2: run the waiting ladder step now (it escalates to the manager)."""
        await self.store.pull_forward(dedup_prefix=f"ladder:{ref}:")

    async def schedule_followup(self, action: DealNextActionSet, at: datetime) -> None:
        """D62 / #97: one pending job per deal AND reason, so day 2 never cancels day 5 (before 1 Dec one
        shared key let only one follow-up survive). A re-sent quote replaces the same day of the old one."""
        await self.store.replace(
            FOLLOWUP,
            {"action": action.model_dump(mode="json")},
            dedup_key=followups.job_key(action.deal_ref, action.reason),
            run_at=at,
        )

    async def cancel_followups(self, deal_ref: uuid.UUID, *, cadence_only: bool = False) -> int:
        """Every queued follow-up of the deal (§8.1 step 2 opt-out, LOST, the D63 stops). `cadence_only` keeps
        a follow-up the buyer asked for (`custom`, `reorder`) and cancels the day 2/5/10/17/24 sequence."""
        if not cadence_only:
            return await self.store.cancel(dedup_prefix=followups.job_prefix(deal_ref))
        n = await self.store.cancel(dedup_key=followups.job_prefix(deal_ref))  # a job from before 1 Dec
        for reason in followups.CADENCE_REASONS:
            n += await self.store.cancel(dedup_key=followups.job_key(deal_ref, reason))
        return n

    async def cancel_reminder(self, deal_ref: uuid.UUID) -> int:
        """#378: only the reminder the buyer asked for: they moved it to a call or a far day, which a person
        does. The day 2/5/10/17/24 sequence and a re-order message stay."""
        return await self.store.cancel(dedup_key=followups.job_key(deal_ref, "custom"))

    async def schedule_pause_alert(self, paused: NegotiationPaused, at: datetime) -> None:
        await self.store.enqueue(
            PAUSE_ALERT,
            {"paused": paused.model_dump(mode="json")},
            dedup_key=f"paused:{paused.deal_ref}:{paused.respond_by:%Y%m%d%H%M}",
            run_at=at,
        )

    async def enqueue_media_ingest(self, inbound_id: uuid.UUID) -> None:
        await self.store.enqueue(MEDIA, {"inbound_id": str(inbound_id)}, dedup_key=f"media:{inbound_id}")

    async def enqueue_email_ingest(self, key: str, *, junk: bool = False) -> None:
        await self.store.enqueue(
            EMAIL, {"key": key, "junk": junk}, dedup_key=f"email:{sha256_hex(key.encode())}"
        )

    async def schedule_optout_check(self, unclear: StopUnclear, at: datetime) -> None:
        """§8.1 step 6: the "should we stop messaging you?" timer (any buyer message answers it)."""
        await self.store.replace(
            OPTOUT_CHECK,
            {"unclear": unclear.model_dump(mode="json")},
            dedup_key=f"optout-q:{unclear.deal_ref}",
            run_at=at,
        )

    async def schedule_quote_delivery_check(self, message_id: uuid.UUID, at: datetime) -> None:
        await self.store.enqueue(
            QUOTE_CHECK, {"message_id": str(message_id)}, dedup_key=f"quote-check:{message_id}", run_at=at
        )

    async def cancel_optout_check(self, deal_ref: uuid.UUID) -> int:
        return await self.store.cancel(dedup_key=f"optout-q:{deal_ref}")
