"""OutboundService: the single choke point every message leaves through (`kx.core.contracts.MessageSender`).

`send()` decides *whether and when* a message may go and records it; `deliver()` (run by the
`deliver_outbound` job) talks to the provider. Order of checks in `send()`:

1. idempotency: a replayed `idempotency_key` returns the original message id, nothing else happens;
2. kill switch and per-recipient rate limit: transient refusals, nothing recorded, caller may retry;
3. suppression, WhatsApp 24 h window, send grant: permanent refusals, recorded as a `blocked` row
   (when the DDL allows), and the CRM hears that nothing left (`outbound.unsent`, #382): it sends an
   approved chat quotation by email instead, or tells the salesperson;
4. contact hours: alerts to staff wait for 08:00-22:00 Dubai, follow-ups for 09:00-18:00 buyer time
   and the weekly cap;
5. insert `queued` row, commit, enqueue delivery (ordered per thread via the job store's lock key).

Priced content hash (must match what the CRM froze when it issued the grant):
    no PDF:   sha256_hex(text.encode())
    with PDF: sha256_hex(text.encode() + b"\\n" + sha256_hex(pdf_bytes).encode())
where `text` is the body, or for a template send the template body rendered with its parameters,
so the hash covers exactly the words the buyer receives.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal, Protocol

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kx.automation._shared.channels import Attachment, ChannelError, EmailTransport
from kx.automation._shared.outbox import emit
from kx.automation._shared.ports import Clock, MediaStore, TaskScheduler, utc_now
from kx.automation._shared.settings import AutomationSettings
from kx.automation.email.mx import DomainCheck
from kx.automation.models import (
    ChannelAccount,
    InboundMessage,
    MessageTemplate,
    OutboundMessage,
    OutboundStatus,
    Thread,
)
from kx.automation.outbound.contact_hours import WEEK, next_followup_slot
from kx.automation.outbound.ratelimit import Bucket, Decision
from kx.automation.outbound.unsent import Unsent
from kx.automation.repo import ThreadRef, advisory_lock, channel_account, suppressed_since, upsert_thread
from kx.automation.telegram.channel import PROVIDER as TELEGRAM_PROVIDER
from kx.automation.whatsapp.channel import DocumentRef
from kx.core.causes import with_why
from kx.core.contracts import (
    PRICED_KINDS,
    TRANSIENT_REFUSALS,
    GrantConsumer,
    OutboundKind,
    OutboundRequest,
)
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import MessageStatus, QuoteNotDelivered
from kx.core.followups import MAX_PER_WEEK, buyer_asked
from kx.core.identity import new_id, normalise_address, priced_content_sha256, recipient_hash, sha256_hex
from kx.core.logging import bind_ids, bound_ids, content, get_logger
from kx.core.settings import LogicalDb

log = get_logger(__name__)

# D6: the error of a message the worker died while sending. "unknown:" = we cannot tell whether it arrived, so
# the CRM tells the salesperson and does not read it as a phone signal (§8.2).
STUCK_ERROR: Final = "unknown:stuck_sending"

STAFF_KINDS: Final = frozenset({OutboundKind.APPROVAL_ALERT, OutboundKind.MD_NOTICE})
# Proactive outreach the buyer did not just ask for: buyer contact hours + weekly cap apply.
PROACTIVE_KINDS: Final = frozenset({OutboundKind.FOLLOWUP, OutboundKind.REORDER})
_INACTIVE: Final = ("blocked", "cancelled", "failed")
# A conversational reply over the per-recipient limit is held, not refused, at most this long (beyond it
# the limit's loop protection refuses as before).
REPLY_HOLD_MAX: Final = timedelta(minutes=5)
_PLACEHOLDER: Final = re.compile(r"\{\{\s*(\w+)\s*\}\}")
TELEGRAM_CAPTION_LIMIT: Final = 1024  # Bot API: a document caption holds at most 1,024 characters


# ---------------------------------------------------------------- ports used only here
class KillSwitchReader(Protocol):
    async def engaged(self, channel: str) -> bool: ...


class RateLimiter(Protocol):
    async def take(self, scope: str, key: str, bucket: Bucket, cost: int = 1) -> Decision: ...


class TemplateSpend(Protocol):
    """D34 daily cap on WhatsApp templates (`kx.core.spend.SpendMeter`)."""

    async def left(self, kind: Literal["wa_templates"]) -> bool: ...
    async def add(self, kind: Literal["wa_templates"], amount: Decimal) -> Decimal: ...


class WhatsAppTransport(Protocol):
    async def send_text(self, to_e164: str, body: str, *, preview_url: bool = False) -> str: ...
    async def send_template(
        self,
        to_e164: str,
        name: str,
        language: str,
        params: tuple[str, ...] = (),
        document: DocumentRef | None = None,
    ) -> str: ...
    async def send_document(self, to_e164: str, document: DocumentRef, caption: str | None = None) -> str: ...
    async def upload_media(self, data: bytes, mime_type: str, filename: str) -> str: ...


class TelegramTransport(Protocol):
    """#116: the bot (`kx.automation.telegram.channel.TelegramClient`); addresses are private chat ids."""

    async def send_text(self, chat_id: str, text: str) -> str: ...
    async def send_document(
        self, chat_id: str, filename: str, data: bytes, caption: str | None = None
    ) -> str: ...


class TransientDeliveryError(Exception):
    """Raised by `deliver()` so the job store retries later (the same job keeps per-thread order)."""


# ---------------------------------------------------------------- pure helpers
def content_sha256(text: str, pdf: bytes | None) -> str:
    """Hash of what is about to leave, in the one canonical form shared with the CRM."""
    return priced_content_sha256(text, None if pdf is None else sha256_hex(pdf))


def render_template(body: str, variables: list[str], params: tuple[str, ...]) -> str:
    """Fill `{{1}}`-style (Meta) or `{{name}}`-style placeholders; a missing value is a refusal."""

    def value(match: re.Match[str]) -> str:
        name = match.group(1)
        index = int(name) - 1 if name.isdigit() else (variables.index(name) if name in variables else -1)
        if not 0 <= index < len(params):
            raise RuleViolation(f"template parameter {name!r} missing", reason="template_params")
        return params[index]

    return _PLACEHOLDER.sub(value, body)


def template_values(body: str, params: tuple[str, ...]) -> tuple[str, ...]:
    """The values Meta gets for an approved template: as many as its text has placeholders (Meta refuses
    more), each on one line (Meta refuses a line break or a tab in a value). #330: a day-10 template
    registered before its reason variable still goes, without the AI's line."""
    wanted = len(set(_PLACEHOLDER.findall(body)))
    return tuple(" ".join(p.split()) for p in params[:wanted])


@dataclass(frozen=True, slots=True)
class _Prepared:
    """Everything `send()` needs that comes from outside the database transaction."""

    address: str
    rhash: str
    text: str | None
    subject: str | None
    pdf: bytes | None


# ---------------------------------------------------------------- service
class OutboundService:
    def __init__(
        self,
        *,
        databases: Databases,
        settings: AutomationSettings,
        grants: GrantConsumer,
        kill_switch: KillSwitchReader,
        limiter: RateLimiter,
        scheduler: TaskScheduler,
        media: MediaStore,
        whatsapp: WhatsAppTransport,
        email: EmailTransport,
        clock: Clock = utc_now,
        unsubscribe_link: Callable[[str], str] | None = None,
        template_spend: TemplateSpend | None = None,
        telegram: TelegramTransport | None = None,  # #116; None = Telegram not configured
        mail_domains: DomainCheck | None = None,  # #144: the MX check of an email's domain
    ) -> None:
        self._db = databases
        self._telegram = telegram
        self._mail_domains = mail_domains
        self._settings = settings
        self._grants = grants
        self._kill = kill_switch
        self._limiter = limiter
        self._scheduler = scheduler
        self._media = media
        self._whatsapp = whatsapp
        self._email = email
        self._now = clock
        self._unsubscribe_link = unsubscribe_link  # §8.1 step 10: on every buyer email
        self._spend = template_spend
        rl = settings.rate_limit
        self._recipient_bucket = Bucket(rl.recipient_capacity, rl.recipient_refill_per_minute)
        self._channel_bucket = Bucket(rl.channel_capacity, rl.channel_refill_per_minute)

    @staticmethod
    def _opt_out_confirmation(request: OutboundRequest) -> bool:
        """§8.1 step 3 / §17 "Buyer opts out -> Confirmation": the single message allowed after a stop. Its
        idempotency key is per address, so a second STOP never sends a second confirmation."""
        return request.kind is OutboundKind.OPT_OUT_CONFIRMATION and request.idempotency_key.startswith(
            "opt-out:"
        )

    # ============================================================ send
    async def send(self, request: OutboundRequest) -> uuid.UUID:
        """WP-G4a (8 Dec): one line when a message is asked for, one when it is queued or refused (several
        refusals were raised without any log line, so a reply that never went out left no trace)."""
        with bound_ids(deal_ref=request.deal_ref, contact_ref=request.contact_ref, channel=request.channel):
            log.info(
                "outbound.requested",
                kind=request.kind.value,
                requested_by=request.requested_by,
                template=request.template_name,
                priced=request.grant_id is not None,
                **content(body=request.body),
            )
            try:
                return await self._send(request)
            except RuleViolation as exc:
                if "message_id" not in exc.extra:  # a stored block is already logged as outbound.blocked
                    log.warning(
                        "outbound.refused",
                        kind=request.kind.value,
                        reason=exc.extra.get("reason"),
                        **with_why({}, exc),
                    )
                    await self._announce_refusal(request, str(exc.extra.get("reason")))
                raise

    async def _announce_refusal(self, request: OutboundRequest, reason: str) -> None:
        """#382 (27 Dec): a message to a buyer refused before it was stored (no account for the channel, a
        template that is not approved ...) is final too, and was only a log line: the CRM hears it like a
        stored block. Not a refusal the caller tries again. The reference comes from the idempotency key, so
        a caller that runs twice reports the same message."""
        if reason in TRANSIENT_REFUSALS or _refusal_seen(request):
            return
        message_ref = uuid.uuid5(uuid.NAMESPACE_OID, request.idempotency_key)
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await emit(s, Unsent.of_request(request, message_ref).event("blocked", reason, self._now()))

    async def _send(self, request: OutboundRequest) -> uuid.UUID:
        if (existing := await self._existing(request.idempotency_key)) is not None:
            log.debug("outbound.duplicate", outbound_id=str(existing))
            return existing
        address, rhash = _recipient(request)
        # #149 (16 Dec): a staff notice may go to Telegram: only to the chat a staff member linked from the
        # CRM (the CRM puts it in the notice), through the company's one bot; an approval alert stays WhatsApp
        if request.channel == "telegram" and request.kind is OutboundKind.APPROVAL_ALERT:
            raise RuleViolation("approval alerts never go to Telegram", reason="channel")
        held = await self._transient_checks(request.channel, rhash, request.kind)
        if request.kind in PROACTIVE_KINDS and await self._kill.engaged("marketing"):  # D35 step 1
            raise RuleViolation("marketing sends are switched off", reason="kill_switch")
        takes_mail = await self._takes_mail(request.channel, address)  # #144: before the transaction

        message_id = new_id()
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            account = await channel_account(
                s,
                request.channel,
                "internal_alerts"
                if request.kind in STAFF_KINDS and request.channel != "telegram"
                else "customer",
                address=address,
                country=request.buyer_country,
            )
            # #382 (27 Dec): a notice to our own staff puts no deal on the staff member's thread. It did, so
            # an answer the AI started for that deal went to the salesperson instead of the buyer, and a staff
            # member's reply to the notice was read as the buyer's message on that deal
            to_staff = request.kind in STAFF_KINDS
            thread = await upsert_thread(
                s,
                account,
                address,
                contact_ref=None if to_staff else request.contact_ref,
                deal_ref=None if to_staff else request.deal_ref,
            )
            template = await self._template(s, request)
            await self._template_cap(request, template)
            prepared = await self._prepare(request, address, rhash, template)
            reason = "email_domain" if takes_mail is False else None  # #144: a mistyped domain
            reason = reason or await self._block_reason(
                s, request=request, p=prepared, thread=thread, template=template, message_id=message_id
            )
            not_before = None if reason else await self._not_before(s, request, prepared)
            if held is not None and not reason:
                not_before = max(not_before or held, held)
            stored = await self._insert(
                s,
                message_id=message_id,
                request=request,
                p=prepared,
                account=account,
                thread=thread,
                template=template,
                reason=reason,
                not_before=not_before,
            )
            if stored is not None and stored != message_id:
                return stored  # lost an idempotency race: the winner's id
            if reason and not _refusal_seen(request):
                await emit(s, Unsent.of_request(request, message_id).event("blocked", reason, self._now()))
        if reason:
            log.warning(
                "outbound.blocked", message_id=str(message_id), reason=reason, kind=request.kind.value
            )
            raise RuleViolation(f"message refused: {reason}", reason=reason, message_id=str(message_id))
        in_future = not_before is not None and not_before > self._now()
        await self._scheduler.enqueue_delivery(
            message_id,
            lock=None if in_future else f"thread:{thread.id}",
            at=not_before,
            template_params=request.template_params,
        )
        log.info(
            "outbound.queued",
            outbound_id=str(message_id),
            kind=request.kind.value,
            # a future time = held: contact hours, the weekly follow-up cap or the per-buyer rate limit
            send_at=not_before.isoformat() if in_future and not_before else "now",
            held_by_rate_limit=held is not None,
        )
        return message_id

    async def leaves_at(self, message_id: uuid.UUID) -> datetime | None:
        """`HoldsReplies`: when a message still kept back goes out; None: it is on its way or gone."""
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            waiting = select(OutboundMessage.not_before).where(
                OutboundMessage.id == message_id,
                OutboundMessage.status == "queued",
                OutboundMessage.not_before > self._now(),
            )
            return (await s.execute(waiting)).scalar_one_or_none()

    async def _existing(self, idempotency_key: str) -> uuid.UUID | None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            return (
                await s.execute(
                    select(OutboundMessage.id).where(OutboundMessage.idempotency_key == idempotency_key)
                )
            ).scalar_one_or_none()

    async def _transient_checks(self, channel: str, rhash: str, kind: OutboundKind) -> datetime | None:
        """Kill switch and the per-recipient limit. Returns when a held reply may go (None: send now)."""
        if await self._kill.engaged(channel):
            raise RuleViolation(f"outbound {channel} is switched off", reason="kill_switch")
        decision = await self._limiter.take("recipient", rhash, self._recipient_bucket)
        if decision.allowed:
            return None
        if kind is OutboundKind.REPLY and (slot := await self._reply_slot(rhash, decision)) is not None:
            log.info("outbound.reply_held", wait_s=round((slot - self._now()).total_seconds()))
            return slot
        raise RuleViolation(
            "too many messages to this recipient",
            reason="rate_limited",
            retry_after_seconds=decision.retry_after_seconds,
        )

    async def _reply_slot(self, rhash: str, decision: Decision) -> datetime | None:
        """Load test after D-6 (18 Nov): a buyer writing faster than the limit refills got replies refused, so
        the whole AI turn was retried five times (model calls spent each time) and the buyer got nothing.
        A conversational reply is now held instead: queued for when a token is due, spaced at the refill rate
        after the replies already held for this recipient. Further than REPLY_HOLD_MAX out it is refused
        (a loop is still stopped)."""
        now = self._now()
        spacing = timedelta(minutes=1) / self._recipient_bucket.refill_per_minute
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            last = await s.scalar(
                select(func.max(OutboundMessage.not_before)).where(
                    OutboundMessage.recipient_hash == rhash,
                    OutboundMessage.status == "queued",
                    OutboundMessage.not_before > now,
                )
            )
        slot = max(now + timedelta(seconds=decision.retry_after_seconds), last + spacing if last else now)
        return slot if slot - now <= REPLY_HOLD_MAX else None

    async def _template_cap(self, request: OutboundRequest, template: MessageTemplate | None) -> None:
        """D34: at 100 % of the day's WhatsApp-template budget, buyer templates are held (the caller retries
        later; staff see the alert). Staff alerts are never held: the approval ladder depends on them."""
        if (
            template is None
            or request.channel != "whatsapp"
            or request.kind in STAFF_KINDS
            or self._spend is None
        ):
            return
        if not await self._spend.left("wa_templates"):
            raise RuleViolation("the daily WhatsApp template budget is used up", reason="spend_cap")

    async def _template(self, s: AsyncSession, request: OutboundRequest) -> MessageTemplate | None:
        if request.template_name is None:
            return None
        # #139 (interim): Telegram has no templates and no 24-hour window: it sends the approved WhatsApp
        # wording as plain text (rendered by _prepare, sent by _send_telegram)
        channel = "whatsapp" if request.channel == "telegram" else request.channel
        template = (
            await s.execute(
                select(MessageTemplate).where(
                    MessageTemplate.channel == channel,
                    MessageTemplate.name == request.template_name,
                    MessageTemplate.language == self._settings.whatsapp.template_language,
                    MessageTemplate.provider_status == "approved",
                )
            )
        ).scalar_one_or_none()
        if template is None:
            raise RuleViolation(f"template {request.template_name!r} is not approved", reason="template")
        return template

    async def _prepare(
        self, request: OutboundRequest, address: str, rhash: str, template: MessageTemplate | None
    ) -> _Prepared:
        text = (
            render_template(template.body, template.variables, request.template_params)
            if template is not None
            else request.body
        )
        subject = request.subject or (template.subject if template is not None else None)
        needs_pdf = request.kind in PRICED_KINDS and request.media_s3_key is not None
        pdf = await self._media.get(request.media_s3_key) if needs_pdf and request.media_s3_key else None
        return _Prepared(address, rhash, text, subject, pdf)

    async def _block_reason(
        self,
        s: AsyncSession,
        *,
        request: OutboundRequest,
        p: _Prepared,
        thread: ThreadRef,
        template: MessageTemplate | None,
        message_id: uuid.UUID,
    ) -> str | None:
        if p.text is None and request.media_s3_key is None:
            raise RuleViolation("message has no content", reason="empty")
        since = await suppressed_since(s, request.channel, p.rhash, request.contact_ref)
        if (
            since is not None
            and not self._opt_out_confirmation(request)
            and not _buyer_restarted(request.kind, thread, since)
        ):
            return "opt_out"
        if request.channel == "whatsapp" and template is None and not self._session_open(thread):
            return "window_closed"
        if request.kind in PRICED_KINDS:
            return await self._grant_refusal(request, p, message_id)
        return None

    async def _takes_mail(self, channel: str, address: str) -> bool | None:
        """#144 (16 Dec): an email's domain takes mail (MX); None when not an email, not checked, or DNS did
        not answer (never a block)."""
        if channel != "email" or self._mail_domains is None or "@" not in address:
            return None
        return await self._mail_domains.takes_mail(address.rsplit("@", 1)[1])

    def _session_open(self, thread: ThreadRef) -> bool:
        """Meta allows free-form messages only within 24 h of the buyer's last message."""
        hours = timedelta(hours=self._settings.whatsapp.session_hours)
        return thread.last_inbound_at is not None and self._now() - thread.last_inbound_at < hours

    async def _grant_refusal(
        self, request: OutboundRequest, p: _Prepared, message_id: uuid.UUID
    ) -> str | None:
        """Priced content leaves only with a CRM grant for exactly these bytes and this recipient."""
        if request.grant_id is None or request.content_sha256 is None:
            raise RuleViolation("priced message without a send grant", reason="no_grant")
        if content_sha256(p.text or "", p.pdf) != request.content_sha256:
            return "content_mismatch"
        consumed = await self._grants.consume_grant(
            request.grant_id, request.content_sha256, message_id, p.rhash
        )
        return None if consumed else "grant_refused"

    async def _not_before(self, s: AsyncSession, request: OutboundRequest, p: _Prepared) -> datetime | None:
        now = self._now()
        if request.kind in STAFF_KINDS:
            opens = self._settings.alert_window.next_open(now)
            return opens if opens > now else None
        if request.kind not in PROACTIVE_KINDS:
            return None
        window = self._settings.followup_window(request.buyer_timezone)
        if buyer_asked(request.idempotency_key):
            # #383 (27 Dec): the buyer named this day, so the "2 in 7 days" cap of our own follow-ups (§16)
            # never moves it; it still counts for the next ones, and still waits for the contact hours
            opens = window.next_open(now)
            return opens if opens > now else None
        await advisory_lock(s, f"followup:{p.rhash}")  # two schedulers must not both take the last slot
        slot = next_followup_slot(
            now,
            await self._proactive_times(s, p.address, now),
            window,
            MAX_PER_WEEK,
        )
        return slot if slot > now else None

    async def _proactive_times(self, s: AsyncSession, address: str, now: datetime) -> list[datetime]:
        at = func.coalesce(OutboundMessage.not_before, OutboundMessage.created_at)
        rows = await s.execute(
            select(at).where(
                OutboundMessage.to_address == address,
                OutboundMessage.kind.in_([k.value for k in PROACTIVE_KINDS]),
                OutboundMessage.status.not_in(_INACTIVE),
                at > now - WEEK,
            )
        )
        return list(rows.scalars())

    async def _insert(
        self,
        s: AsyncSession,
        *,
        message_id: uuid.UUID,
        request: OutboundRequest,
        p: _Prepared,
        account: uuid.UUID,
        thread: ThreadRef,
        template: MessageTemplate | None,
        reason: str | None,
        not_before: datetime | None,
    ) -> uuid.UUID | None:
        """Insert the row; on an idempotency race return the winner's id. A refused priced message
        that reuses an already-consumed grant cannot be stored (grant_ref is UNIQUE): None."""
        status: OutboundStatus = "blocked" if reason else "queued"
        stmt = (
            pg_insert(OutboundMessage)
            .values(
                id=message_id,
                thread_id=thread.id,
                channel_account_id=account,
                to_address=p.address,
                kind=request.kind.value,
                template_id=template.id if template else None,
                subject=p.subject,
                body=p.text,
                media_s3_key=request.media_s3_key,
                content_sha256=request.content_sha256,
                grant_ref=request.grant_id,
                deal_ref=request.deal_ref,
                contact_ref=request.contact_ref,
                recipient_hash=p.rhash,
                sender_name=request.sender_name,
                requested_by=request.requested_by,
                idempotency_key=request.idempotency_key,
                status=status,
                block_reason=reason,
                not_before=not_before,
            )
            .on_conflict_do_nothing()
            .returning(OutboundMessage.id)
        )
        if (inserted := (await s.execute(stmt)).scalar_one_or_none()) is not None:
            return inserted
        return (
            await s.execute(
                select(OutboundMessage.id).where(OutboundMessage.idempotency_key == request.idempotency_key)
            )
        ).scalar_one_or_none()

    async def requeue(self, message_id: uuid.UUID, lock: str | None) -> None:
        """Re-enqueue a queued row whose job was lost (see jobs.requeue_lost); de-duplicated by the queue."""
        await self._scheduler.enqueue_delivery(message_id, lock=lock, at=None)

    # ============================================================ deliver
    async def deliver(
        self, message_id: uuid.UUID, template_params: tuple[str, ...] = (), *, final_attempt: bool = False
    ) -> None:
        """Hand one queued message to its provider. Safe to run twice: only a `queued` row is sent."""
        claimed = await self._claim(message_id)
        if claimed is None:
            return
        row, channel, template, in_reply_to = claimed
        bind_ids(
            deal_ref=row.deal_ref, contact_ref=row.contact_ref, channel=channel
        )  # the job knows the id only
        started = time.perf_counter()
        try:
            provider_id = await self._transmit(row, channel, template, template_params, in_reply_to)
        except ChannelError as exc:
            if exc.retryable and not final_attempt:
                log.warning(
                    "outbound.retry",
                    outbound_id=str(message_id),
                    kind=row.kind,
                    error=exc.detail,
                    **with_why({}, exc),
                )
                await self._set_status(message_id, "queued", error=exc.detail)
                raise TransientDeliveryError(exc.detail) from exc
            log.warning(
                "outbound.failed",
                outbound_id=str(message_id),
                kind=row.kind,
                error=exc.detail,
                **with_why({}, exc),
            )
            await self._failed(row, channel, exc.detail)
            return
        except Exception as exc:
            log.exception("outbound.failed", outbound_id=str(message_id), kind=row.kind)
            await self._failed(row, channel, type(exc).__name__)
            raise
        log.info(
            "outbound.sent",
            outbound_id=str(message_id),
            kind=row.kind,
            provider_id=provider_id,
            template=template.name if template is not None else None,
            ms=round((time.perf_counter() - started) * 1000),
        )
        log.debug("outbound.body", **content(subject=row.subject, body=row.body))
        await self._sent(message_id, provider_id)
        if template is not None and channel == "whatsapp" and self._spend is not None:
            await self._spend.add("wa_templates", Decimal(1))  # D34: every template sent costs money
        if channel == "whatsapp" and row.kind in {k.value for k in PRICED_KINDS} and row.grant_ref:
            wait = timedelta(minutes=self._settings.whatsapp.quote_delivery_minutes)
            await self._scheduler.schedule_quote_delivery_check(message_id, self._now() + wait)

    async def _claim(
        self, message_id: uuid.UUID
    ) -> tuple[OutboundMessage, str, MessageTemplate | None, str | None] | None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            found = (
                await s.execute(
                    select(OutboundMessage, ChannelAccount.channel)
                    .join(ChannelAccount, ChannelAccount.id == OutboundMessage.channel_account_id)
                    .where(OutboundMessage.id == message_id)
                    .with_for_update(of=OutboundMessage)
                )
            ).one_or_none()
            if found is None or found[0].status != "queued":
                log.debug(
                    "outbound.not_queued",
                    outbound_id=str(message_id),
                    status=found[0].status if found else None,
                )
                return None
            row, channel = found
            if await self._kill.engaged(channel):  # the switch also stops what was already queued
                log.warning("outbound.cancelled", outbound_id=str(message_id), reason="kill_switch")
                await self._mark(s, row, channel, "cancelled", block_reason="kill_switch")
                return None
            if not (await self._limiter.take("channel", channel, self._channel_bucket)).allowed:
                raise TransientDeliveryError("channel rate limit")
            template = await s.get(MessageTemplate, row.template_id) if row.template_id else None
            if channel == "whatsapp" and template is None and not await self._thread_open(s, row):
                log.warning("outbound.blocked", outbound_id=str(message_id), reason="window_closed")
                await self._mark(s, row, channel, "blocked", block_reason="window_closed")
                return None
            row.status, row.sending_at = "sending", self._now()  # D6: the stuck-send sweep reads sending_at
            in_reply_to = None
            # 19 Nov (client): a quote answers in the buyer's email thread too, like an AI reply
            threaded = not row.subject or row.kind in PRICED_KINDS
            if channel == "email" and threaded and row.thread_id is not None:
                subject, in_reply_to = await _email_reply_to(s, row.thread_id)
                row.subject = subject or row.subject  # stored too: the outbox shows what went out
            return row, channel, template, in_reply_to

    async def _thread_open(self, s: AsyncSession, row: OutboundMessage) -> bool:
        """Scheduled messages can outlive the 24 h window they were accepted in: check again."""
        thread = await s.get(Thread, row.thread_id) if row.thread_id else None
        return thread is not None and self._session_open(
            ThreadRef(thread.id, thread.contact_ref, thread.deal_ref, thread.last_inbound_at)
        )

    async def _transmit(
        self,
        row: OutboundMessage,
        channel: str,
        template: MessageTemplate | None,
        params: tuple[str, ...],
        in_reply_to: str | None = None,
    ) -> str:
        pdf = await self._media.get(row.media_s3_key) if row.media_s3_key else None
        filename = (row.media_s3_key or "document.pdf").rsplit("/", 1)[-1]
        if channel == "telegram":
            return await self._send_telegram(row, pdf, filename)
        if channel == "email":
            attachment = Attachment(filename, "application/pdf", pdf) if pdf is not None else None
            link = self._unsubscribe_link
            unsubscribe = (
                link(row.to_address) if link and row.kind not in {k.value for k in STAFF_KINDS} else None
            )
            return await self._email.send(
                to_address=row.to_address,
                subject=row.subject or self._settings.company_name or "Message",
                body=row.body or "",
                attachment=attachment,
                list_unsubscribe=unsubscribe,
                from_name=row.sender_name,
                in_reply_to=in_reply_to,  # the buyer's mail program keeps the reply in its thread
            )
        if template is not None:
            document = None
            if pdf is not None:  # a template with a DOCUMENT header (§8.2 Requirement Summary)
                media_id = await self._whatsapp.upload_media(pdf, "application/pdf", filename)
                document = DocumentRef(filename, media_id=media_id)
            return await self._whatsapp.send_template(
                row.to_address,
                template.sent_as,
                template.language,
                template_values(template.body, params),
                document,
            )
        if pdf is not None:
            media_id = await self._whatsapp.upload_media(pdf, "application/pdf", filename)
            return await self._whatsapp.send_document(
                row.to_address, DocumentRef(filename, media_id=media_id), caption=row.body
            )
        return await self._whatsapp.send_text(row.to_address, row.body or "")

    async def _send_telegram(self, row: OutboundMessage, pdf: bytes | None, filename: str) -> str:
        """#116: plain text, or the PDF as a document with the text as its caption. A template row already
        holds its WhatsApp wording, rendered (#139). Telegram has no delivery receipts: "sent" is final."""
        if self._telegram is None:
            raise ChannelError(TELEGRAM_PROVIDER, "Telegram is not configured", retryable=False)
        body = row.body or ""
        if pdf is None:
            return await self._telegram.send_text(row.to_address, body)
        if len(body) > TELEGRAM_CAPTION_LIMIT:  # a caption holds 1,024 characters: the text goes first
            await self._telegram.send_text(row.to_address, body)
            body = ""
        return await self._telegram.send_document(row.to_address, filename, pdf, caption=body or None)

    async def check_quote_delivery(self, message_id: uuid.UUID) -> bool:
        """D32: the priced WhatsApp message has had its wait. Delivered or read: nothing to do. Otherwise
        the CRM is told (with the exact content) so it can grant the same quote on email. True when told."""
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            row = await s.get(OutboundMessage, message_id)
            if row is None or row.grant_ref is None or row.content_sha256 is None:
                return False
            if row.status in ("delivered", "read") or row.delivered_at is not None or row.read_at is not None:
                return False
            await emit(
                s,
                QuoteNotDelivered(
                    message_ref=row.id,
                    grant_ref=row.grant_ref,
                    deal_ref=row.deal_ref,
                    contact_ref=row.contact_ref,
                    kind=row.kind,
                    status=row.status,
                    body=row.body,
                    subject=row.subject,
                    pdf_s3_key=row.media_s3_key,
                    content_sha256=row.content_sha256,
                ),
            )
        log.warning("outbound.quote_not_delivered", message_id=str(message_id))
        return True

    async def _set_status(self, message_id: uuid.UUID, status: OutboundStatus, *, error: str | None) -> None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(
                update(OutboundMessage)
                .where(OutboundMessage.id == message_id)
                .values(status=status, error=error)
            )

    async def _sent(self, message_id: uuid.UUID, provider_id: str) -> None:
        now = self._now()
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(
                update(OutboundMessage)
                .where(OutboundMessage.id == message_id)
                .values(status="sent", provider_message_id=provider_id, error=None, sent_at=now)
            )
            await emit(
                s,
                MessageStatus(message_ref=message_id, status="sent", provider_message_id=provider_id, at=now),
            )

    async def _failed(self, row: OutboundMessage, channel: str, error: str) -> None:
        """The provider refused it for good: the CRM hears it with the deal and the buyer (#382: it was a
        status nobody could place, so nobody heard that the buyer got nothing)."""
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(
                update(OutboundMessage)
                .where(OutboundMessage.id == row.id)
                .values(status="failed", provider_message_id=None, error=error)
            )
            if row.kind not in {k.value for k in STAFF_KINDS}:
                await emit(s, Unsent.of_row(row, channel).event("not_sent", error, self._now()))

    async def _mark(
        self,
        s: AsyncSession,
        row: OutboundMessage,
        channel: str,
        status: Literal["blocked", "cancelled"],
        *,
        block_reason: str,
    ) -> None:
        """A queued message stopped at the last moment (the kill switch, a window that closed meanwhile)."""
        row.status, row.block_reason = status, block_reason
        if row.kind not in {k.value for k in STAFF_KINDS}:
            await emit(s, Unsent.of_row(row, channel).event(status, block_reason, self._now()))


def _refusal_seen(request: OutboundRequest) -> bool:
    """#382: refused at the gate, these need no word to the CRM: a notice to our own staff is not a message to
    a buyer, a staff member who writes to a buyer reads the refusal on the screen, and the handler of a
    WhatsApp Requirement Summary reports it itself (the CRM then sends the summary by email)."""
    return (
        request.kind in STAFF_KINDS
        or request.kind is OutboundKind.STAFF_REPLY
        or (request.kind is OutboundKind.SUMMARY_PDF and request.channel == "whatsapp")
    )


def _recipient(request: OutboundRequest) -> tuple[str, str]:
    try:
        return normalise_address(request.channel, request.to_address), recipient_hash(
            request.channel, request.to_address
        )
    except ValueError as exc:
        raise RuleViolation("invalid recipient address", reason="invalid_recipient") from exc


# Re / AW (German) / Fw / Fwd / Arabic "rd" / Chinese "huifu" (written with a full-width colon)
_REPLY_PREFIX: Final = re.compile(
    r"^\s*((re|aw|fw|fwd|رد|回复)\s*(\[\d+\])?\s*[:：]\s*)+",  # noqa: RUF001 - the full-width colon is the point
    re.IGNORECASE,
)


def reply_subject(original: str | None) -> str | None:
    """ "Re: <the buyer's subject>" once, whatever prefixes the thread already has (Re: RE: Fwd: AW:)."""
    base = _REPLY_PREFIX.sub("", original or "").strip()
    return f"Re: {base}" if base else None


async def _email_reply_to(s: AsyncSession, thread_id: uuid.UUID) -> tuple[str | None, str | None]:
    """(subject, Message-ID) of the buyer's newest email on the thread, for a reply that has no subject of its
    own (live test 18 Nov: AI replies went out titled with the company name, which can break Gmail threading)
    and for a quote (client, 19 Nov: the quote continues the buyer's thread). (None, None) when the buyer has
    not emailed on this thread: the message keeps its own subject ("Quotation Q-... from ...")."""
    found = (
        await s.execute(
            select(InboundMessage.raw["subject"].astext, InboundMessage.provider_message_id)
            .where(InboundMessage.thread_id == thread_id, InboundMessage.raw.has_key("subject"))
            .order_by(InboundMessage.received_at.desc())
            .limit(1)
        )
    ).one_or_none()
    if found is None:
        return None, None
    subject, message_id = found
    return reply_subject(subject), (message_id or None)


# §8.1 step 7: "The buyer writes again later -> a normal conversation restarts, because the buyer started it.
# Follow-ups resume only after the buyer agrees again." The conversation's own messages may answer a buyer who
# wrote on this thread after their stop; follow-ups, re-order reminders, order updates (step 5: a fresh
# consent) and notifications stay blocked. Before (4 Dec audit), every reply was refused for ever, so a buyer
# who wrote again after STOP heard nothing, although the confirmation said "To restart, message us any time".
RESTART_KINDS: Final = frozenset(
    {
        OutboundKind.REPLY,
        OutboundKind.QUOTE,
        OutboundKind.FINAL_QUOTE,
        OutboundKind.COUNTER_OFFER,
        OutboundKind.SUMMARY_PDF,
        OutboundKind.STAFF_REPLY,
    }
)


def _buyer_restarted(kind: OutboundKind, thread: ThreadRef, stopped_at: datetime) -> bool:
    return (
        kind in RESTART_KINDS and thread.last_inbound_at is not None and thread.last_inbound_at > stopped_at
    )
