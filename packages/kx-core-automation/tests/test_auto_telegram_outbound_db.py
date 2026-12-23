"""#116 (Telegram Piece 3): OutboundService sends on the Telegram bot, against Postgres.

Plain text with no 24-hour window; the quote PDF as a document; a template is its approved WhatsApp wording sent
as plain text (interim decision #139); a "telegram" or "all" stop blocks it, a WhatsApp-only stop does not;
an approval alert never goes there, a staff notice to a staff member's own linked chat does (#149); and no
delivery-receipt check (D32 is WhatsApp's: Telegram has no receipts).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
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
    FakeTelegram,
    FakeWhatsApp,
)
from sqlalchemy import select, text

from kx.automation._shared.settings import AutomationSettings
from kx.automation.models import ChannelAccount, OutboundMessage
from kx.automation.outbound.service import TELEGRAM_CAPTION_LIMIT, OutboundService, content_sha256
from kx.core.contracts import OutboundKind, OutboundRequest
from kx.core.errors import RuleViolation
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db

CHAT = "123456789"  # the buyer's private chat id with the bot


@dataclass
class TgEnv:
    service: OutboundService
    db: Any
    telegram: FakeTelegram
    whatsapp: FakeWhatsApp
    media: FakeMedia
    scheduler: FakeScheduler

    async def rows(self) -> list[OutboundMessage]:
        async with self.db.transaction(LogicalDb.AUTOMATION) as s:
            return list(
                (await s.execute(select(OutboundMessage).order_by(OutboundMessage.created_at))).scalars()
            )

    async def sql(self, statement: str, **params: Any) -> None:
        async with self.db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(text(statement), params)


def _service(db: Any, clock: Clock, telegram: FakeTelegram | None, **parts: Any) -> OutboundService:
    return OutboundService(
        databases=db,
        settings=AutomationSettings(),
        grants=FakeGrants(),
        kill_switch=FakeKill(),
        limiter=FakeLimiter(),
        scheduler=parts["scheduler"],
        media=parts["media"],
        whatsapp=parts["whatsapp"],
        email=FakeEmail(),
        clock=clock,
        telegram=telegram,
    )


async def _bot_account(db: Any) -> None:
    """The bot's channel account, as its first inbound update creates it (inbound.record_telegram)."""
    async with db.transaction(LogicalDb.AUTOMATION) as s:
        await s.execute(
            text(
                "INSERT INTO channel_accounts (channel, provider, external_account_id, display_name, address, "
                "purpose, secret_ref) VALUES ('telegram', 'telegram_bot', '7000001', 'Telegram @arifa_bot', "
                "'@arifa_bot', 'customer', 'env:KX_AUTO_TELEGRAM__BOT_TOKEN')"
            )
        )


@pytest.fixture
async def tg(auto_db: Any, clock: Clock) -> TgEnv:
    await _bot_account(auto_db)
    parts: dict[str, Any] = {"scheduler": FakeScheduler(), "media": FakeMedia(), "whatsapp": FakeWhatsApp()}
    telegram = FakeTelegram()
    service = _service(auto_db, clock, telegram, **parts)
    return TgEnv(service=service, db=auto_db, telegram=telegram, **parts)


def tg_req(kind: OutboundKind = OutboundKind.REPLY, **kw: Any) -> OutboundRequest:
    base: dict[str, Any] = {
        "channel": "telegram",
        "to_address": CHAT,
        "kind": kind,
        "body": "Hello",
        "requested_by": "ai:communication",
        "idempotency_key": str(uuid.uuid4()),
    }
    return OutboundRequest(**(base | kw))


async def test_a_reply_goes_as_plain_text_with_no_24_hour_window(tg: TgEnv) -> None:
    """No buyer message on record at all: WhatsApp would refuse ("window_closed"); Telegram has no window."""
    message_id = await tg.service.send(tg_req())
    await tg.service.deliver(message_id)
    assert tg.telegram.sent == [("text", CHAT, "Hello")] and tg.whatsapp.sent == []
    (row,) = await tg.rows()
    assert (row.status, row.to_address, row.provider_message_id) == ("sent", CHAT, f"{CHAT}:1")
    async with tg.db.transaction(LogicalDb.AUTOMATION) as s:
        account = await s.get(ChannelAccount, row.channel_account_id)
    assert account is not None and (account.channel, account.provider) == ("telegram", "telegram_bot")


async def test_a_template_is_its_whatsapp_wording_sent_as_plain_text(tg: TgEnv) -> None:
    """#139 (interim): no templates on Telegram; the approved WhatsApp wording goes as a normal message."""
    message_id = await tg.service.send(
        tg_req(OutboundKind.NOTIFICATION, body=None, template_name="followup_1")
    )
    await tg.service.deliver(message_id)
    assert tg.telegram.sent == [("text", CHAT, "Hello, any update on your packaging enquiry?")]
    assert tg.whatsapp.sent == []  # no Meta template was sent (and none is counted against the D34 budget)


async def test_the_quote_pdf_goes_as_a_document_and_no_receipt_check_is_scheduled(tg: TgEnv) -> None:
    pdf, body = b"%PDF-1.7 quote", "Quote Q-1045 total AED 11,390.20"
    tg.media.objects["quotes/Q-1045.pdf"] = pdf
    request = tg_req(
        OutboundKind.QUOTE,
        body=body,
        media_s3_key="quotes/Q-1045.pdf",
        grant_id=uuid.uuid4(),
        content_sha256=content_sha256(body, pdf),
    )
    message_id = await tg.service.send(request)
    await tg.service.deliver(message_id)
    assert tg.telegram.sent == [("document", CHAT, "Q-1045.pdf", pdf, body)]
    assert tg.scheduler.named("quote_check") == []  # D32 waits for a WhatsApp receipt; Telegram has none


async def test_a_text_too_long_for_a_caption_goes_first_then_the_document(tg: TgEnv) -> None:
    pdf, body = b"%PDF-1.7 summary", "x" * (TELEGRAM_CAPTION_LIMIT + 1)
    tg.media.objects["quotes/Q-2.pdf"] = pdf
    request = tg_req(
        OutboundKind.QUOTE,
        body=body,
        media_s3_key="quotes/Q-2.pdf",
        grant_id=uuid.uuid4(),
        content_sha256=content_sha256(body, pdf),
    )
    await tg.service.deliver(await tg.service.send(request))
    assert tg.telegram.sent == [("text", CHAT, body), ("document", CHAT, "Q-2.pdf", pdf, None)]


@pytest.mark.parametrize("scope", ["telegram", "all"])
async def test_a_telegram_or_all_stop_blocks_the_message(tg: TgEnv, scope: str) -> None:
    await tg.sql(
        "INSERT INTO suppressions VALUES (:c, :h, 'stop_keyword', now())",
        c=scope,
        h=recipient_hash("telegram", CHAT),
    )
    with pytest.raises(RuleViolation) as info:
        await tg.service.send(tg_req())
    assert info.value.extra["reason"] == "opt_out" and tg.telegram.sent == []


async def test_a_whatsapp_only_stop_does_not_block_telegram(tg: TgEnv) -> None:
    """§8.1 channel stops: "no more WhatsApp" keeps the buyer's other channels open."""
    await tg.sql(
        "INSERT INTO suppressions VALUES ('whatsapp', :h, 'stop_keyword', now())",
        h=recipient_hash("telegram", CHAT),
    )
    await tg.service.deliver(await tg.service.send(tg_req()))
    assert tg.telegram.sent == [("text", CHAT, "Hello")]


async def test_an_approval_alert_never_goes_to_telegram(tg: TgEnv) -> None:
    with pytest.raises(RuleViolation) as info:
        await tg.service.send(tg_req(OutboundKind.APPROVAL_ALERT))
    assert info.value.extra["reason"] == "channel" and await tg.rows() == []


async def test_a_staff_notice_goes_to_the_staff_members_own_chat_through_the_bot(tg: TgEnv) -> None:
    """#149 (16 Dec): a notice to the chat a staff member linked from the CRM, through the company's bot (the
    bot's account, not an alerts number), waiting for the alert hours like every staff notice."""
    message_id = await tg.service.send(tg_req(OutboundKind.MD_NOTICE, body="CRM alert: approval waiting"))
    (row,) = await tg.rows()
    assert row.kind == OutboundKind.MD_NOTICE.value
    async with tg.db.transaction(LogicalDb.AUTOMATION) as s:
        account = await s.get(ChannelAccount, row.channel_account_id)
    assert account is not None and (account.channel, account.purpose) == ("telegram", "customer")
    assert message_id == row.id


async def test_telegram_not_configured_fails_the_message_without_retrying(auto_db: Any, clock: Clock) -> None:
    await _bot_account(auto_db)
    parts: dict[str, Any] = {"scheduler": FakeScheduler(), "media": FakeMedia(), "whatsapp": FakeWhatsApp()}
    service = _service(auto_db, clock, None, **parts)
    await service.deliver(await service.send(tg_req()))
    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        (row,) = (await s.execute(select(OutboundMessage))).scalars().all()
    assert (row.status, row.error) == ("failed", "Telegram is not configured")
