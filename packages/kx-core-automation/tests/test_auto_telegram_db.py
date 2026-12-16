"""#116 Telegram on Postgres: a buyer's message is recorded once on the bot's own channel account and announced
with the chat id hashed; the §8.1 stop rules apply on Telegram ("/stop" stops everything, "use email instead"
stops Telegram only); files are fetched through the bot, a voice note becomes text like a WhatsApp one; the
webhook writes nothing without the right secret; automation_0011 upgrades, downgrades and upgrades again."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
from automation_fakes import FakeMedia, FakeScheduler
from fastapi import FastAPI
from sqlalchemy import text
from test_auto_db import Speech, runtime
from test_auto_telegram import CHAT, CONFIGURED, HOOK_SECRET, TG, tg_message, tg_update

from kx.automation import jobs
from kx.automation._shared.channels import ChannelError
from kx.automation._shared.settings import AutomationSettings
from kx.automation.alerts.service import VoiceAlerts
from kx.automation.inbound.service import record_telegram
from kx.automation.optout import service as optout
from kx.automation.telegram.channel import SECRET_HEADER, parse_update
from kx.automation.webhooks.router import WebhookDeps, build_router
from kx.core.errors import install_problem_handlers
from kx.core.events import Event
from kx.core.identity import recipient_hash
from kx.core.settings import LogicalDb

pytestmark = pytest.mark.db
BUYER = str(CHAT)
BUYER_HASH = recipient_hash("telegram", BUYER)
SETTINGS = AutomationSettings.model_validate(
    {"telegram": CONFIGURED, "public_base_url": "https://api.arifapack.com"}
)


async def sql(db: Any, statement: str, **params: Any) -> list[Any]:
    async with db.transaction(LogicalDb.AUTOMATION) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def record(db: Any, update: dict[str, Any]) -> list[uuid.UUID]:
    message = parse_update(update)
    assert message is not None
    async with db.transaction(LogicalDb.AUTOMATION) as s:
        return await record_telegram(s, message, TG)


# ---------------------------------------------------------------- recording
async def test_a_message_is_recorded_once_on_the_bots_account_and_announced_hashed(auto_db: Any) -> None:
    update = tg_update(tg_message(text="Need 50,000 pouches"))
    assert await record(auto_db, update) == []
    assert await record(auto_db, update) == []  # Telegram redelivers: stored and announced once
    accounts = await sql(
        auto_db,
        "SELECT channel, provider, external_account_id, address, purpose, status FROM channel_accounts "
        "WHERE channel = 'telegram'",
    )
    assert accounts == [("telegram", "telegram_bot", "123456789", "@ArifaPackBot", "customer", "active")]
    rows = await sql(auto_db, "SELECT kind, text, provider, provider_message_id FROM inbound_messages")
    assert rows == [("text", "Need 50,000 pouches", "telegram_bot", f"{BUYER}:11")]
    assert await sql(auto_db, "SELECT external_key, last_inbound_at IS NOT NULL FROM threads") == [
        (BUYER, True)
    ]
    (event,) = await sql(auto_db, "SELECT event_type, payload FROM outbox_events")
    assert event[0] == "message.received.v1"
    payload = event[1]
    assert (payload["channel"], payload["from_address_hash"], payload["profile_name"]) == (
        "telegram",
        BUYER_HASH,
        "Ahmed Khan",
    )
    assert payload["text"] == "Need 50,000 pouches" and payload["opted_out"] is False

    # a second message reuses the account and the thread
    await record(auto_db, tg_update(tg_message(message_id=12, text="Clear PET, 500 ml")))
    assert await sql(auto_db, "SELECT count(*) FROM channel_accounts WHERE channel = 'telegram'") == [(1,)]
    assert await sql(auto_db, "SELECT count(*) FROM threads") == [(1,)]


async def test_the_account_follows_a_renamed_bot(auto_db: Any) -> None:
    await record(auto_db, tg_update(tg_message(text="hi")))
    renamed = TG.model_copy(update={"bot_username": "@ArifaPackSalesBot"})
    message = parse_update(tg_update(tg_message(message_id=12, text="hello again")))
    assert message is not None
    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        await record_telegram(s, message, renamed)
    assert await sql(auto_db, "SELECT address FROM channel_accounts WHERE channel = 'telegram'") == [
        ("@ArifaPackSalesBot",)
    ]


async def test_the_stop_command_is_passed_on_as_a_stop_word(auto_db: Any) -> None:
    """§8.1: /stop is the whole-message stop word. #302 (16 Dec): nothing stops at the webhook; the AI asks
    the buyer once on Telegram and only their yes stops Telegram (3 Dec: only the channel it is said on)."""
    await record(auto_db, tg_update(tg_message(text="/stop")))
    assert await sql(auto_db, "SELECT count(*) FROM suppressions") == [(0,)]
    events = await sql(
        auto_db,
        "SELECT event_type, payload->>'stop_word', payload->>'channel' FROM outbox_events ORDER BY sequence",
    )
    assert events == [("message.received.v1", "true", "telegram")]


async def test_a_confirmed_telegram_stop_is_kept_on_the_address_and_the_person(auto_db: Any) -> None:
    """§8.1 step 2 on the chat the buyer is in: a stop the buyer confirmed on Telegram (#302) has scope
    telegram on the address and on the person (the automation_0011 CHECK lists accept it). "Please use email
    instead" itself is a channel preference the AI reads, never a rule."""
    contact = uuid.uuid4()
    await record(auto_db, tg_update(tg_message(text="hi")))
    await sql(auto_db, "UPDATE threads SET contact_ref = :c", c=contact)
    await record(auto_db, tg_update(tg_message(message_id=12, text="Please use email instead")))
    assert await sql(auto_db, "SELECT count(*) FROM suppressions") == [(0,)]
    async with auto_db.transaction(LogicalDb.AUTOMATION) as s:
        await optout.apply_stop(
            s,
            optout.StopRecord(
                scope="telegram",
                source="ai",
                channel="telegram",
                address_hashes=(BUYER_HASH,),
                contact_ref=contact,
                deal_ref=None,
                thread_ref=None,
                words="yes",
                reason=None,
                decided_by="buyer_confirmed:stop",
                language="en",
                at=datetime.now(UTC),
            ),
        )
    assert await sql(auto_db, "SELECT channel, address_hash FROM suppressions") == [("telegram", BUYER_HASH)]
    assert await sql(auto_db, "SELECT contact_ref, scope FROM contact_suppressions") == [
        (contact, "telegram")
    ]


# ---------------------------------------------------------------- files through the bot
@dataclass
class BotFiles:
    """The TelegramClient as the media job sees it (its file server says octet-stream)."""

    data: bytes = b"JPEG"
    asked: list[str] | None = None

    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        (self.asked if self.asked is not None else []).append(media_id)
        return self.data, "application/octet-stream"


class NoWhatsApp:
    async def download_media(self, media_id: str) -> tuple[bytes, str]:
        raise AssertionError("a Telegram file is never fetched from Meta")


def tg_runtime(
    db: Any, published: list[Event], media: FakeMedia, files: BotFiles | None
) -> jobs.AutomationRuntime:
    return replace(
        runtime(db, published, media, FakeMedia()), whatsapp_media=NoWhatsApp(), telegram_media=files
    )


async def test_a_photo_is_fetched_through_the_bot_then_announced_once(auto_db: Any) -> None:
    sizes = [{"file_id": "S", "width": 90, "height": 60}, {"file_id": "L", "width": 1280, "height": 853}]
    (inbound,) = await record(auto_db, tg_update(tg_message(photo=sizes, caption="our current jar")))
    assert await sql(auto_db, "SELECT count(*) FROM outbox_events") == [(0,)]  # announced only once fetched
    published: list[Event] = []
    media, files = FakeMedia(), BotFiles(asked=[])
    rt = tg_runtime(auto_db, published, media, files)
    await jobs._ingest_media(rt, inbound)
    await jobs._ingest_media(rt, inbound)  # a retried job: announced once
    assert files.asked and files.asked[0] == "L"
    assert media.objects == {f"telegram/{inbound}.jpg": b"JPEG"}  # the type the message declared wins
    await jobs.relay_all(rt)
    (event,) = published
    assert event.payload["channel"] == "telegram" and event.payload["from_address_hash"] == BUYER_HASH
    assert event.payload["media_s3_keys"] == [f"telegram/{inbound}.jpg"]
    assert event.payload["text"] == "our current jar" and event.payload["profile_name"] == "Ahmed Khan"


async def test_a_telegram_voice_note_becomes_text_and_a_spoken_channel_stop_stops_telegram(
    auto_db: Any,
) -> None:
    """#106 like WhatsApp: no audio is kept; the transcript goes through the §8.1 rules on Telegram."""
    voice = {"file_id": "VOICE1", "duration": 4, "mime_type": "audio/ogg"}
    (note,) = await record(auto_db, tg_update(tg_message(voice=voice)))
    published: list[Event] = []
    media = FakeMedia()
    rt = replace(
        tg_runtime(auto_db, published, media, BotFiles(data=b"OGG")), speech=Speech("I need 50,000 jars")
    )
    await jobs._ingest_media(rt, note)
    assert media.objects == {} and rt.speech is not None
    assert await sql(auto_db, "SELECT text, media_s3_key FROM inbound_messages WHERE id = :i", i=note) == [
        ("I need 50,000 jars", None)
    ]
    (said,) = await record(auto_db, tg_update(tg_message(message_id=12, voice=voice | {"file_id": "VOICE2"})))
    await jobs._ingest_media(replace(rt, speech=Speech("please use email instead")), said)
    assert await sql(auto_db, "SELECT count(*) FROM suppressions") == [(0,)]  # #302: the AI reads it
    await jobs.relay_all(rt)
    received = [e for e in published if e.event_type == "message.received.v1"]
    assert [e.payload["text"] for e in received] == ["I need 50,000 jars", "please use email instead"]
    assert all(e.payload["channel"] == "telegram" and e.payload["voice_note"] is True for e in received)
    assert all(e.payload["from_address_hash"] == BUYER_HASH for e in received)


async def test_without_a_bot_a_telegram_file_fails_clearly(auto_db: Any) -> None:
    (inbound,) = await record(
        auto_db, tg_update(tg_message(document={"file_id": "DOC1", "file_name": "a.pdf"}))
    )
    rt = tg_runtime(auto_db, [], FakeMedia(), None)
    with pytest.raises(ChannelError) as info:
        await jobs._ingest_media(rt, inbound)
    assert not info.value.retryable and info.value.provider == "telegram_bot"


# ---------------------------------------------------------------- the webhook end to end
@dataclass
class Hook:
    http: httpx.AsyncClient
    db: Any
    scheduler: FakeScheduler

    async def post(self, update: dict[str, Any], *, secret: str | None = HOOK_SECRET) -> httpx.Response:
        headers = {SECRET_HEADER: secret} if secret is not None else {}
        return await self.http.post("/webhooks/telegram", json=update, headers=headers)


class _NoCaller:
    async def place_call(self, to_e164: str, texml: str, status_callback_url: str) -> str:
        raise AssertionError("no call")


@pytest.fixture
async def hook(auto_db: Any) -> AsyncIterator[Hook]:
    scheduler = FakeScheduler()
    app = FastAPI()
    install_problem_handlers(app)
    voice = VoiceAlerts(auto_db, SETTINGS, _NoCaller())
    app.include_router(build_router(WebhookDeps(auto_db, SETTINGS, scheduler, voice)))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://api.arifapack.com") as http:
        yield Hook(http, auto_db, scheduler)


async def test_the_webhook_records_only_with_the_right_secret(hook: Hook) -> None:
    update = tg_update(tg_message(text="Need 50,000 pouches"))
    for secret in ("wrong", None):
        assert (await hook.post(update, secret=secret)).status_code == 401
    counts = "SELECT (SELECT count(*) FROM webhook_receipts), (SELECT count(*) FROM inbound_messages), " + (
        "(SELECT count(*) FROM channel_accounts WHERE channel = 'telegram')"
    )
    assert await sql(hook.db, counts) == [(0, 0, 0)]
    assert (await hook.post(update)).status_code == 200
    assert (await hook.post(update)).status_code == 200  # redelivered
    assert await sql(hook.db, counts) == [(1, 1, 1)]
    group = tg_update(
        tg_message(message_id=20, text="hi all", chat_id=-1001234567890, chat_type="supergroup")
    )
    assert (await hook.post(group)).status_code == 200
    assert await sql(hook.db, "SELECT count(*) FROM inbound_messages") == [(1,)]


async def test_a_file_is_queued_for_fetching_after_commit(hook: Hook) -> None:
    voice = {"file_id": "VOICE1", "duration": 4, "mime_type": "audio/ogg"}
    assert (await hook.post(tg_update(tg_message(voice=voice)))).status_code == 200
    (queued,) = hook.scheduler.named("media")
    assert await sql(
        hook.db, "SELECT kind, provider FROM inbound_messages WHERE id = :i", i=queued["inbound_id"]
    ) == [("audio", "telegram_bot")]
    assert await sql(hook.db, "SELECT count(*) FROM outbox_events") == [(0,)]


# ---------------------------------------------------------------- automation_0011
def _dsn(admin: str, name: str) -> str:
    base, _, query = admin.partition("?")
    return f"{base.rsplit('/', 1)[0]}/{name}" + (f"?{query}" if query else "")


def _run(dsn: str, *statements: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as c:
        for statement in statements:
            c.execute(statement)


def test_automation_0011_upgrades_downgrades_and_upgrades_again(pg_databases: dict[str, str]) -> None:
    """The downgrade restores the earlier CHECK lists NOT VALID: Telegram rows already written stay (the
    opt-out log is permanent), a new one is refused; upgrading again accepts them."""
    from alembic import command

    from arifaa_pack.migrations import config

    admin = os.environ["KX_TEST_PG_DSN"]
    name = "mig_tg_automation"
    dsn = _dsn(admin, name)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    account = (
        "INSERT INTO automation.channel_accounts (channel, provider, external_account_id, display_name, address, "
        "purpose, secret_ref) VALUES ('telegram', 'telegram_bot', '{bot}', 'Telegram @ArifaPackBot', "
        "'@ArifaPackBot', 'customer', 'env:KX_AUTO_TELEGRAM__BOT_TOKEN')"
    )
    stop = (
        "INSERT INTO automation.opt_out_log (id, channel, scope, source, decided_by) "
        "VALUES (gen_random_uuid(), 'telegram', 'telegram', 'rule', 'channel:use email instead')"
    )
    person = "INSERT INTO automation.contact_suppressions (contact_ref, scope, reason) VALUES ({c}, 'telegram', 'x')"
    cfg = config(LogicalDb.AUTOMATION, dsn.replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        command.upgrade(cfg, "automation_0011")
        _run(dsn, account.format(bot="1"), stop, person.format(c="gen_random_uuid()"))
        command.downgrade(cfg, "automation_0010")
        with psycopg.connect(dsn) as c:
            kept = c.execute(
                "SELECT count(*) FROM automation.channel_accounts WHERE channel = 'telegram'"
            ).fetchone()
        assert kept == (1,)
        for refused in (account.format(bot="2"), stop, person.format(c="gen_random_uuid()")):
            with pytest.raises(psycopg.errors.CheckViolation):
                _run(dsn, refused)
        command.upgrade(cfg, "head")
        _run(dsn, account.format(bot="2"), stop, person.format(c="gen_random_uuid()"))
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


async def test_a_staff_members_start_link_goes_to_the_crm_and_never_becomes_a_buyer(auto_db: Any) -> None:
    """#149 (16 Dec): "/start st_<token>" from the CRM's staff link is passed to the CRM (which checks it): no
    buyer thread, no inbound message, no AI turn."""
    update = tg_update(tg_message(text="/start st_" + "A" * 43))
    assert await record(auto_db, update) == []
    assert await sql(auto_db, "SELECT count(*) FROM threads") == [(0,)]
    assert await sql(auto_db, "SELECT count(*) FROM inbound_messages") == [(0,)]
    (event,) = await sql(auto_db, "SELECT event_type, payload FROM outbox_events")
    assert event[0] == "staff.telegram_linked.v1"
    assert (event[1]["payload"], event[1]["chat_id"]) == ("st_" + "A" * 43, BUYER)
