"""OutboundService against Postgres: every refusal path, idempotency, scheduling, delivery."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from automation_fakes import (
    Clock,
    FakeEmail,
    FakeGrants,
    FakeKill,
    FakeLimiter,
    FakeMedia,
    FakeScheduler,
    FakeWhatsApp,
)
from sqlalchemy import select, text

from kx.automation._shared.channels import ChannelError
from kx.automation._shared.settings import AutomationSettings
from kx.automation.email.channel import parse_inbound
from kx.automation.inbound.service import record_email
from kx.automation.models import OutboundMessage
from kx.automation.outbound.service import (
    OutboundService,
    TransientDeliveryError,
    content_sha256,
    reply_subject,
)
from kx.core.contracts import OutboundKind, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.followups import message_key
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
BUYER = "+971501234567"


@dataclass
class Env:
    service: OutboundService
    db: Any
    grants: FakeGrants
    kill: FakeKill
    limiter: FakeLimiter
    scheduler: FakeScheduler
    media: FakeMedia
    whatsapp: FakeWhatsApp
    email: FakeEmail
    clock: Clock

    async def rows(self) -> list[OutboundMessage]:
        async with self.db.transaction(LogicalDb.AUTOMATION) as s:
            return list(
                (await s.execute(select(OutboundMessage).order_by(OutboundMessage.created_at))).scalars()
            )

    async def sql(self, statement: str, **params: Any) -> list[Any]:
        async with self.db.transaction(LogicalDb.AUTOMATION) as s:
            result = await s.execute(text(statement), params)
            return list(result.all()) if result.returns_rows else []


@pytest.fixture
async def env(auto_db: Any, clock: Clock) -> Env:
    parts = dict(
        grants=FakeGrants(),
        kill=FakeKill(),
        limiter=FakeLimiter(),
        scheduler=FakeScheduler(),
        media=FakeMedia(),
        whatsapp=FakeWhatsApp(),
        email=FakeEmail(),
    )
    service = OutboundService(
        databases=auto_db,
        settings=AutomationSettings(),
        grants=parts["grants"],
        kill_switch=parts["kill"],
        limiter=parts["limiter"],
        scheduler=parts["scheduler"],
        media=parts["media"],
        whatsapp=parts["whatsapp"],
        email=parts["email"],
        clock=clock,
    )
    return Env(service=service, db=auto_db, clock=clock, **parts)  # type: ignore[arg-type]


async def open_session(env: Env, address: str = BUYER) -> None:
    """The buyer messaged us 1 h ago: the WhatsApp 24 h window is open."""
    await env.sql(
        "INSERT INTO threads (channel_account_id, external_key, last_inbound_at) "
        "SELECT id, :a, :t FROM channel_accounts WHERE external_account_id = 'PNID1'",
        a=address,
        t=env.clock.now - timedelta(hours=1),
    )


def req(kind: OutboundKind = OutboundKind.REPLY, key: str | None = None, **kw: Any) -> OutboundRequest:
    base: dict[str, Any] = {
        "channel": "whatsapp",
        "to_address": "050 123 4567",
        "kind": kind,
        "body": "Hello",
        "requested_by": "ai:communication",
        "idempotency_key": key or str(uuid.uuid4()),
    }
    return OutboundRequest(**(base | kw))


def priced(
    env: Env, body: str = "Quote Q-1045 total AED 11,390.20", pdf: bytes | None = None, **kw: Any
) -> OutboundRequest:
    if pdf is not None:
        env.media.objects["quotes/Q-1045.pdf"] = pdf
        kw["media_s3_key"] = "quotes/Q-1045.pdf"
    return req(
        OutboundKind.FINAL_QUOTE,
        body=body,
        grant_id=uuid.uuid4(),
        content_sha256=content_sha256(body, pdf),
        **kw,
    )


# ---------------------------------------------------------------- refusals
async def test_priced_without_grant_is_refused_and_audited(env: Env) -> None:
    await open_session(env)
    with pytest.raises(RuleViolation) as info:
        await env.service.send(req(OutboundKind.QUOTE, body="AED 100"))
    assert info.value.extra["reason"] == "no_grant"
    assert await env.rows() == [] and env.scheduler.calls == [] and env.grants.calls == []


async def test_priced_sha_mismatch_refused_without_consuming(env: Env) -> None:
    await open_session(env)
    request = priced(env).model_copy(update={"body": "Quote Q-1045 total AED 9,000.00"})
    with pytest.raises(RuleViolation) as info:
        await env.service.send(request)
    assert info.value.extra["reason"] == "content_mismatch" and env.grants.calls == []
    (row,) = await env.rows()
    assert (row.status, row.block_reason) == ("blocked", "content_mismatch")
    events = await env.sql("SELECT payload->>'status', payload->>'error' FROM outbox_events")
    assert events == [("failed", "blocked:content_mismatch")]


async def test_grant_consumer_false_refuses(env: Env) -> None:
    await open_session(env)
    env.grants.result = False
    with pytest.raises(RuleViolation) as info:
        await env.service.send(priced(env))
    assert info.value.extra["reason"] == "grant_refused"
    (row,) = await env.rows()
    assert row.status == "blocked" and env.scheduler.calls == []


async def test_grant_consumed_with_hash_message_id_and_recipient(env: Env) -> None:
    await open_session(env)
    pdf = b"%PDF-1.7 final quote"
    request = priced(env, pdf=pdf)
    message_id = await env.service.send(request)
    ((grant, sha, mid, rhash),) = env.grants.calls
    assert (grant, sha, mid) == (request.grant_id, content_sha256(request.body or "", pdf), message_id)
    assert rhash == recipient_hash("whatsapp", BUYER)
    (row,) = await env.rows()
    assert (row.status, row.grant_ref, row.to_address) == ("queued", request.grant_id, BUYER)


async def test_reused_grant_refused_even_when_row_cannot_be_stored(env: Env) -> None:
    await open_session(env)
    first = priced(env)
    await env.service.send(first)
    env.grants.result = False  # the CRM says: already consumed by the first message
    with pytest.raises(RuleViolation):
        await env.service.send(first.model_copy(update={"idempotency_key": "another"}))
    assert len(await env.rows()) == 1
    assert (
        len(await env.sql("SELECT 1 FROM outbox_events WHERE payload->>'error' = 'blocked:grant_refused'"))
        == 1
    )


async def test_idempotent_replay_returns_same_id(env: Env) -> None:
    await open_session(env)
    first = await env.service.send(req(key="reply:abc"))
    again = await env.service.send(req(key="reply:abc", body="different"))
    assert first == again and len(await env.rows()) == 1 and len(env.scheduler.named("delivery")) == 1


async def test_kill_switch_refuses_without_recording(env: Env) -> None:
    from structlog.testing import capture_logs

    env.kill.off.add("all")
    with capture_logs() as logs, pytest.raises(RuleViolation) as info:
        await env.service.send(req())
    assert info.value.extra["reason"] == "kill_switch" and await env.rows() == []
    # WP-G4a (8 Dec): a refusal that stores nothing still leaves a line saying why
    refused = [e for e in logs if e["event"] == "outbound.refused"]
    assert [e["reason"] for e in refused] == ["kill_switch"]


async def test_rate_limited_refusal_is_transient(env: Env) -> None:
    env.limiter.allow = False
    with pytest.raises(RuleViolation) as info:
        await env.service.send(req(OutboundKind.NOTIFICATION))
    assert info.value.extra["reason"] == "rate_limited" and info.value.extra["retry_after_seconds"] == 30.0
    assert env.limiter.taken == [("recipient", recipient_hash("whatsapp", BUYER))]


async def test_a_reply_over_the_recipient_limit_is_held_then_refused_past_five_minutes(env: Env) -> None:
    """Load test 18 Nov: refused replies made the AI turn retry five times and the buyer got nothing. A reply
    is now queued for when the limit allows, spaced 30 s apart (refill 2 a minute); past 5 minutes the limit
    refuses as before, so a loop still stops."""
    await open_session(env)
    env.limiter.allow = False
    refused = 0
    for _ in range(12):
        try:
            await env.service.send(req())
        except RuleViolation as exc:
            assert exc.extra["reason"] == "rate_limited"
            refused += 1
    rows = await env.rows()
    waits = sorted((r.not_before - env.clock.now).total_seconds() for r in rows)
    assert all(r.status == "queued" for r in rows)
    assert waits == [30.0 * i for i in range(1, 11)]  # 30 s ... 300 s, one per refill
    assert refused == 2  # 330 s and beyond: refused as before


async def test_the_time_a_held_reply_leaves(env: Env) -> None:
    """30 Dec: the buyer reads our offer when it leaves, not when it was written; the turn asks for that time."""
    await open_session(env)
    at_once = await env.service.send(req())
    assert await env.service.leaves_at(at_once) is None
    env.limiter.allow = False
    held = await env.service.send(req(body="We can do ..."))
    assert await env.service.leaves_at(held) == env.clock.now + timedelta(seconds=30)
    env.clock.now += timedelta(seconds=31)
    assert await env.service.leaves_at(held) is None  # on its way
    assert await env.service.leaves_at(uuid.uuid4()) is None


async def test_suppressed_recipient_blocked(env: Env) -> None:
    await open_session(env)
    await env.sql(
        "INSERT INTO suppressions VALUES ('whatsapp', :h, 'stop_keyword', now())",
        h=recipient_hash("whatsapp", BUYER),
    )
    with pytest.raises(RuleViolation) as info:
        await env.service.send(req())
    assert info.value.extra["reason"] == "opt_out"


async def test_whatsapp_free_text_needs_open_window_but_template_does_not(env: Env) -> None:
    with pytest.raises(RuleViolation) as info:
        await env.service.send(req())
    assert info.value.extra["reason"] == "window_closed"
    await env.service.send(req(OutboundKind.NOTIFICATION, body=None, template_name="followup_1"))
    with pytest.raises(RuleViolation):
        await env.service.send(req(OutboundKind.NOTIFICATION, body=None, template_name="draft_one"))


async def test_priced_template_hash_covers_rendered_params(env: Env) -> None:
    rendered = "Your quote Q-1045 total AED 11,390.20"
    request = req(
        OutboundKind.QUOTE,
        body=None,
        template_name="quote_ready",
        template_params=("Q-1045", "AED 11,390.20"),
        grant_id=uuid.uuid4(),
        content_sha256=content_sha256(rendered, None),
    )
    await env.service.send(request)
    (row,) = await env.rows()
    assert row.body == rendered
    assert env.scheduler.named("delivery")[0]["template_params"] == ("Q-1045", "AED 11,390.20")
    with pytest.raises(RuleViolation):  # same hash, different amount in the params
        await env.service.send(
            request.model_copy(
                update={
                    "template_params": ("Q-1045", "AED 9,000.00"),
                    "idempotency_key": "k2",
                    "grant_id": uuid.uuid4(),
                }
            )
        )


# ---------------------------------------------------------------- scheduling
async def test_followup_weekly_cap_and_window(env: Env) -> None:
    env.clock.now = env.clock.now.replace(hour=16)  # 20:00 Dubai: outside 09-18
    followup = {"body": None, "template_name": "followup_1", "buyer_timezone": "Asia/Dubai"}
    ids = [await env.service.send(req(OutboundKind.FOLLOWUP, **followup)) for _ in range(3)]
    rows = {r.id: r for r in await env.rows()}
    slots = [rows[i].not_before for i in ids]
    assert all(s is not None for s in slots)
    local = [s.astimezone(env.clock.now.tzinfo).isoformat() for s in slots if s]
    assert local[0] == local[1] == "2026-11-04T05:00:00+00:00"  # next 09:00 Dubai
    assert local[2] == "2026-11-11T05:00:00+00:00"  # third waits a week
    assert all(
        c["lock"] is None for c in env.scheduler.named("delivery")
    )  # future jobs never hold the thread


async def test_a_reminder_the_buyer_asked_for_is_not_moved_by_the_weekly_cap(env: Env) -> None:
    """#383 (27 Dec): "remind me next Monday" went out on Wednesday, because two of our own follow-ups were
    sent that week. The day the buyer named holds; it waits only for their contact hours, and it still counts
    for our next follow-up."""
    env.clock.now = env.clock.now.replace(hour=16)  # 20:00 Dubai: outside 09-18
    common = {"body": None, "template_name": "followup_1", "buyer_timezone": "Asia/Dubai"}
    ours = [await env.service.send(req(OutboundKind.FOLLOWUP, **common)) for _ in range(2)]
    asked_key = message_key(uuid.uuid4(), "custom", env.clock.now)
    asked = await env.service.send(req(OutboundKind.FOLLOWUP, idempotency_key=asked_key, **common))
    next_one = await env.service.send(req(OutboundKind.FOLLOWUP, **common))
    slots = {r.id: r.not_before for r in await env.rows()}
    morning = "2026-11-04T05:00:00+00:00"  # the next 09:00 in Dubai
    assert [slots[i].isoformat() for i in (*ours, asked)] == [morning] * 3
    assert slots[next_one].isoformat() == "2026-11-11T05:00:00+00:00"


async def test_a_refused_buyer_reminder_says_so_and_our_own_follow_up_does_not(env: Env) -> None:
    """#378: the CRM hands a reminder that did not go out to the salesperson, so its status names it."""
    await env.sql(
        "INSERT INTO suppressions VALUES ('whatsapp', :h, 'stop_keyword', now())",
        h=recipient_hash("whatsapp", BUYER),
    )
    common = {"body": None, "template_name": "followup_1", "buyer_timezone": "Asia/Dubai"}
    for key in (message_key(uuid.uuid4(), "custom", env.clock.now), "ours"):
        with pytest.raises(RuleViolation):
            await env.service.send(req(OutboundKind.FOLLOWUP, idempotency_key=key, **common))
    rows = await env.sql("SELECT payload->>'kind' FROM outbox_events WHERE event_type = 'message.status.v1'")
    assert sorted(kind for (kind,) in rows) == ["buyer_reminder", "followup"]


async def test_staff_alert_waits_for_alert_window(env: Env) -> None:
    env.clock.now = env.clock.now.replace(hour=19)  # 23:00 Dubai
    await env.service.send(
        req(
            OutboundKind.APPROVAL_ALERT,
            body=None,
            template_name="approval_escalation",
            template_params=("Q-1", "AED 1", "Sara"),
        )
    )
    (row,) = await env.rows()
    assert row.not_before is not None and row.not_before.isoformat() == "2026-11-04T04:00:00+00:00"
    account = await env.sql("SELECT purpose FROM channel_accounts WHERE id = :i", i=row.channel_account_id)
    assert account == [("internal_alerts",)]


class FakeSpend:
    """D34 WhatsApp-template budget: `left` gates buyer templates, `add` counts each one sent."""

    def __init__(self, has_budget: bool = True) -> None:
        self.has_budget = has_budget
        self.added: list[Decimal] = []

    async def left(self, kind: str) -> bool:
        assert kind == "wa_templates"
        return self.has_budget

    async def add(self, kind: str, amount: Decimal) -> Decimal:
        assert kind == "wa_templates"
        self.added.append(amount)
        return Decimal(len(self.added))


def _service_with_spend(env: Env, spend: FakeSpend) -> OutboundService:
    return OutboundService(
        databases=env.db,
        settings=AutomationSettings(),
        grants=env.grants,
        kill_switch=env.kill,
        limiter=env.limiter,
        scheduler=env.scheduler,
        media=env.media,
        whatsapp=env.whatsapp,
        email=env.email,
        clock=env.clock,
        template_spend=spend,
    )


async def test_buyer_template_held_when_the_daily_budget_is_used_up(env: Env) -> None:
    service = _service_with_spend(env, FakeSpend(has_budget=False))
    followup = {"body": None, "template_name": "followup_1", "buyer_timezone": "Asia/Dubai"}
    with pytest.raises(RuleViolation) as info:
        await service.send(req(OutboundKind.FOLLOWUP, **followup))
    assert info.value.extra["reason"] == "spend_cap"
    assert await env.rows() == []  # held, not stored: the caller retries when the cap resets


async def test_staff_alert_template_bypasses_the_budget_and_a_sent_template_is_counted(env: Env) -> None:
    spend = FakeSpend(has_budget=False)
    service = _service_with_spend(env, spend)
    env.clock.now = env.clock.now.replace(hour=10)  # inside alert hours: the alert goes now
    await service.send(
        req(
            OutboundKind.APPROVAL_ALERT,
            body=None,
            template_name="approval_escalation",
            template_params=("Q-1", "AED 1", "Sara"),
        )
    )
    (row,) = await env.rows()
    await service.deliver(row.id)
    assert spend.added == [Decimal(1)]  # the template that actually went out was counted (D34)


async def test_immediate_reply_locks_thread(env: Env) -> None:
    await open_session(env)
    await env.service.send(req())
    (call,) = env.scheduler.named("delivery")
    assert call["lock"].startswith("thread:") and call["at"] is None


# ---------------------------------------------------------------- delivery
async def test_deliver_sends_once_and_emits_status(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req(body="Your summary"))
    await env.service.deliver(message_id)
    await env.service.deliver(message_id)  # duplicate job: no second send
    assert env.whatsapp.sent == [("text", (BUYER, "Your summary"))]
    (row,) = await env.rows()
    assert (row.status, row.provider_message_id) == ("sent", "wamid.1") and row.sent_at is not None
    statuses = await env.sql(
        "SELECT payload->>'status' FROM outbox_events WHERE event_type = 'message.status.v1'"
    )
    assert statuses == [("sent",)]


async def test_deliver_pdf_quote_by_whatsapp_document(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(priced(env, pdf=b"%PDF"))
    await env.service.deliver(message_id)
    kind, (to, doc, caption) = env.whatsapp.sent[0]
    assert (kind, to, doc.media_id, doc.filename) == ("document", BUYER, "media-1", "Q-1045.pdf")
    assert caption == "Quote Q-1045 total AED 11,390.20"


async def test_deliver_email_with_attachment(env: Env) -> None:
    body = "Please find your quote."
    env.media.objects["q.pdf"] = b"%PDF"
    message_id = await env.service.send(
        req(
            OutboundKind.FINAL_QUOTE,
            channel="email",
            to_address="Buyer@Example.com",
            body=body,
            subject="Quote Q-1",
            media_s3_key="q.pdf",
            grant_id=uuid.uuid4(),
            content_sha256=content_sha256(body, b"%PDF"),
        )
    )
    await env.service.deliver(message_id)
    (mail,) = env.email.sent
    assert mail["to"] == "buyer@example.com" and mail["attachment"].data == b"%PDF"


async def test_transient_failure_requeues_then_final_attempt_fails(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req())
    env.whatsapp.error = ChannelError("meta_cloud", "HTTP 503", retryable=True, status=503)
    with pytest.raises(TransientDeliveryError):
        await env.service.deliver(message_id)
    assert (await env.rows())[0].status == "queued"
    await env.service.deliver(message_id, final_attempt=True)
    assert (await env.rows())[0].status == "failed"


async def test_kill_switch_at_delivery_cancels(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req())
    env.kill.off.add("whatsapp")
    await env.service.deliver(message_id)
    (row,) = await env.rows()
    assert (row.status, row.block_reason) == ("cancelled", "kill_switch") and env.whatsapp.sent == []


async def test_window_rechecked_at_delivery(env: Env) -> None:
    await open_session(env)
    message_id = await env.service.send(req())
    env.clock.now += timedelta(hours=30)
    await env.service.deliver(message_id)
    assert (await env.rows())[0].block_reason == "window_closed"


async def test_opt_out_confirmation_is_the_one_message_after_stop(env: Env) -> None:
    """§17 "Buyer opts out -> Confirmation": everything else stays blocked by the suppression."""
    await open_session(env)
    await env.sql(
        "INSERT INTO suppressions VALUES ('all', :h, 'rule:all', now())",
        h=recipient_hash("whatsapp", BUYER),
    )
    with pytest.raises(RuleViolation) as info:
        await env.service.send(req())
    assert info.value.extra["reason"] == "opt_out"
    confirm = req(OutboundKind.OPT_OUT_CONFIRMATION, key="opt-out:abc", body="You're unsubscribed.")
    assert await env.service.send(confirm)
    with pytest.raises(RuleViolation):  # the kind alone does not open the door: the key does too
        await env.service.send(req(OutboundKind.OPT_OUT_CONFIRMATION, body="again"))


async def test_staff_reply_email_carries_the_salespersons_name(env: Env) -> None:
    """§14: "Email: from the same company address, with the salesperson's name as sender"."""
    message_id = await env.service.send(
        req(
            OutboundKind.STAFF_REPLY,
            channel="email",
            to_address="buyer@example.com",
            subject="Arifaa Pack - D-1",
            sender_name="Sara, Arifaa Pack",
        )
    )
    await env.service.deliver(message_id)
    (mail,) = env.email.sent
    assert mail["from_name"] == "Sara, Arifaa Pack" and mail["body"] == "Hello"
    assert (await env.rows())[0].sender_name == "Sara, Arifaa Pack"


async def test_whatsapp_quote_not_delivered_in_time_is_reported_with_its_content(env: Env) -> None:
    """D32: 10 minutes after a priced WhatsApp message is sent, undelivered -> quote.not_delivered.v1."""
    await open_session(env)
    message_id = await env.service.send(priced(env, deal_ref=uuid.uuid4()))
    await env.service.deliver(message_id)
    (check,) = [c for c in env.scheduler.calls if c[0] == "quote_check"]
    assert check[1]["message_id"] == message_id and check[1]["at"] == env.clock.now + timedelta(minutes=10)
    assert await env.service.check_quote_delivery(message_id)
    (row,) = await env.sql(
        "SELECT event_type, payload FROM outbox_events WHERE event_type = 'quote.not_delivered.v1'"
    )
    assert row[1]["message_ref"] == str(message_id) and row[1]["body"] == "Quote Q-1045 total AED 11,390.20"
    await env.sql("UPDATE outbound_messages SET status = 'delivered' WHERE id = :i", i=message_id)
    assert not await env.service.check_quote_delivery(message_id)  # delivered: nothing more to do


BUYER_MAIL = (
    b"From: Buyer <buyer@example.com>\r\nTo: sales@arifapack.com\r\nSubject: RE: Packaging enquiry\r\n"
    b"Message-ID: <abc123@mail.example.com>\r\nDate: Wed, 18 Nov 2026 10:00:00 +0000\r\n"
    b"Authentication-Results: mail.arifapack.com; dmarc=pass\r\n\r\nWe need 20,000 pcs.\r\n"
)


async def test_an_email_reply_without_a_subject_answers_in_the_buyers_thread(env: Env) -> None:
    """Live test 18 Nov: AI email replies went out titled with the company name and no In-Reply-To, which can
    break Gmail threading. Now: "Re: <the buyer's subject>" once, and In-Reply-To the buyer's Message-ID."""
    async with env.db.transaction(LogicalDb.AUTOMATION) as s:
        await record_email(s, parse_inbound(BUYER_MAIL, fallback_id="k1"), s3_key=None, attachment_keys=())
    message_id = await env.service.send(req(channel="email", to_address="buyer@example.com", body="Thanks!"))
    await env.service.deliver(message_id)
    (mail,) = env.email.sent
    assert mail["subject"] == "Re: Packaging enquiry" and mail["in_reply_to"] == "<abc123@mail.example.com>"
    assert (await env.rows())[0].subject == "Re: Packaging enquiry"  # stored: the outbox shows what went out


async def test_a_quote_email_continues_the_buyers_thread_when_the_buyer_emailed(env: Env) -> None:
    """Client decision 19 Nov: a quote no longer starts a new Gmail thread ("Quotation ... from ...") when the
    buyer wrote by email; it answers in the buyer's thread like an AI reply. Without a buyer email on the
    thread (a WhatsApp buyer quoted by email) it keeps its own subject."""
    body = "Please find your quote."
    env.media.objects["q.pdf"] = b"%PDF"

    def quote(subject: str) -> OutboundRequest:
        return req(
            OutboundKind.QUOTE,
            channel="email",
            to_address="buyer@example.com",
            body=body,
            subject=subject,
            media_s3_key="q.pdf",
            grant_id=uuid.uuid4(),
            content_sha256=content_sha256(body, b"%PDF"),
        )

    first = await env.service.send(quote("Quotation Q-1 from Arifa"))
    await env.service.deliver(first)  # no buyer email yet: its own subject, no In-Reply-To
    async with env.db.transaction(LogicalDb.AUTOMATION) as s:
        await record_email(s, parse_inbound(BUYER_MAIL, fallback_id="k1"), s3_key=None, attachment_keys=())
    second = await env.service.send(quote("Quotation Q-1 v2 from Arifa"))
    await env.service.deliver(second)
    alone, threaded = env.email.sent
    assert alone["subject"] == "Quotation Q-1 from Arifa" and alone["in_reply_to"] is None
    assert threaded["subject"] == "Re: Packaging enquiry"
    assert threaded["in_reply_to"] == "<abc123@mail.example.com>" and threaded["attachment"].data == b"%PDF"


def test_reply_subject_says_re_once() -> None:
    assert reply_subject("RE: Fwd: AW: Packaging enquiry") == "Re: Packaging enquiry"
    assert reply_subject("Packaging enquiry") == "Re: Packaging enquiry"
    assert reply_subject("Re: ") is None and reply_subject(None) is None


class _Domains:
    """#144: a mail-server check that knows one mistyped domain."""

    async def takes_mail(self, domain: str) -> bool | None:
        return domain != "gmial.co"


async def test_an_email_to_a_domain_without_mail_servers_is_blocked_and_kept(env: Env) -> None:
    """#144 (16 Dec): a mistyped domain is caught before the email bounces: the message is kept as blocked
    with its reason `email_domain` (the CRM is told "failed, blocked:email_domain") and nothing is delivered."""
    service = OutboundService(
        databases=env.db,
        settings=AutomationSettings(),
        grants=env.grants,
        kill_switch=env.kill,
        limiter=env.limiter,
        scheduler=env.scheduler,
        media=env.media,
        whatsapp=env.whatsapp,
        email=env.email,
        clock=env.clock,
        mail_domains=_Domains(),
    )
    with pytest.raises(RuleViolation) as info:
        await service.send(req(channel="email", to_address="ahmed@gmial.co", subject="Your enquiry"))
    assert info.value.extra["reason"] == "email_domain"
    (row,) = await env.rows()
    assert (row.status, row.block_reason) == ("blocked", "email_domain") and env.email.sent == []
    ok = await service.send(req(channel="email", to_address="ahmed@gmail.com", subject="Your enquiry"))
    assert ok is not None  # a real domain goes on as before
