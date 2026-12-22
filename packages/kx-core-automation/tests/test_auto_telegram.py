"""#116 Telegram bot: update parsing with realistic payloads, the webhook secret, the Bot API client over
httpx.MockTransport, the webhook's refusals (no database touched), and the bot token never leaking."""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import Awaitable, Callable
from datetime import UTC
from typing import Any

import httpx
import pytest
import structlog
from automation_fakes import FakeScheduler
from fastapi import FastAPI
from structlog.testing import capture_logs
from tenacity import wait_none

from kx.automation._shared.channels import ChannelError, HttpRetry
from kx.automation._shared.settings import AutomationSettings, TelegramSettings
from kx.automation.alerts.service import VoiceAlerts
from kx.automation.telegram.channel import (
    MAX_DOWNLOAD_BYTES,
    SECRET_HEADER,
    TelegramClient,
    TgMedia,
    message_ref,
    parse_update,
    raw_media,
    raw_profile_name,
    verify_secret,
)
from kx.automation.webhooks.router import WebhookDeps, build_router
from kx.core.errors import install_problem_handlers
from kx.core.optout import match, where_said

TOKEN = "123456789:AAFakeSecretPartForTestsOnly-0123456789"
SECRET_PART = TOKEN.partition(":")[2]
HOOK_SECRET = "hook-secret"
TG = TelegramSettings.model_validate(
    {"bot_token": TOKEN, "webhook_secret": HOOK_SECRET, "bot_username": "ArifaPackBot"}
)
FAST = HttpRetry(attempts=3, wait=wait_none())
CHAT = 7012345678
Handler = Callable[[httpx.Request], httpx.Response]


def tg_message(
    *, chat_id: int = CHAT, chat_type: str = "private", message_id: int = 11, **content: Any
) -> dict[str, Any]:
    """A message as Telegram sends it in a private chat (chat id = the buyer's user id)."""
    return {
        "message_id": message_id,
        "date": 1793600000,
        "chat": {"id": chat_id, "type": chat_type, "first_name": "Ahmed", "last_name": "Khan"},
        "from": {
            "id": chat_id,
            "is_bot": False,
            "first_name": "Ahmed",
            "last_name": "Khan",
            "username": "ahmedk",
            "language_code": "en",
        },
        **content,
    }


def tg_update(message: dict[str, Any] | None = None, *, update_id: int = 1, **other: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"update_id": update_id, **other}
    if message is not None:
        payload["message"] = message
    return payload


def ok(result: Any) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def refused(status: int, description: str) -> httpx.Response:
    return httpx.Response(status, json={"ok": False, "error_code": status, "description": description})


# ---------------------------------------------------------------- parsing
def test_parse_a_text_message() -> None:
    m = parse_update(tg_update(tg_message(text="Need 50,000 pouches")))
    assert m is not None
    assert (m.chat_id, m.message_id, m.provider_message_id, m.kind, m.text, m.media) == (
        "7012345678",
        11,
        "7012345678:11",
        "text",
        "Need 50,000 pouches",
        None,
    )
    assert m.profile_name == "Ahmed Khan" and m.reply_to is None
    assert m.received_at.tzinfo is UTC and m.received_at.year == 2026
    assert m.raw["text"] == "Need 50,000 pouches" and m.raw["from"]["id"] == CHAT
    assert raw_media(m.raw) is None


@pytest.mark.parametrize(
    "command", ["/start", "/start abc123", "/start web-deal-42", "/start@ArifaPackBot", "  /START  "]
)
def test_start_with_or_without_a_payload_is_a_greeting(command: str) -> None:
    """Every chat opens with /start (a deep link adds a payload): the AI reads "Hello". 4 Dec: a website link
    payload (8-64 characters) is passed on as `start_payload` and never stored in the raw message."""
    m = parse_update(tg_update(tg_message(text=command)))
    assert m is not None and (m.kind, m.text) == ("text", "Hello")
    if command == "/start web-deal-42":
        assert (m.start_payload, m.raw["text"]) == ("web-deal-42", "/start")
    else:
        assert m.start_payload is None and m.raw["text"] == command


@pytest.mark.parametrize("text", ["/started", "/startup now", "please /start"])
def test_only_the_start_command_is_rewritten(text: str) -> None:
    m = parse_update(tg_update(tg_message(text=text)))
    assert m is not None and m.text == text


@pytest.mark.parametrize("command", ["/stop", "/STOP", "/stop@ArifaPackBot", " /stop "])
def test_the_stop_command_is_the_stop_word(command: str) -> None:
    """§8.1: /stop is recorded as STOP, so the stop word's rule applies to it: Telegram stops (3 Dec: a stop
    counts only on the channel it is said on)."""
    m = parse_update(tg_update(tg_message(text=command)))
    assert m is not None and m.text == "STOP"
    stop = where_said(match(m.text), "telegram")
    assert stop.kind == "opt_out" and stop.scope == "telegram"


@pytest.mark.parametrize("phone", ["971501234567", "+971501234567", " 971501234567 "])
def test_the_buyers_own_contact_is_their_phone_number(phone: str) -> None:
    contact = {"phone_number": phone, "first_name": "Ahmed", "user_id": CHAT}
    m = parse_update(tg_update(tg_message(contact=contact)))
    assert m is not None
    assert (m.kind, m.text, m.media) == ("text", "My phone number is +971501234567", None)


@pytest.mark.parametrize(
    "contact",
    [
        {"phone_number": "+971509999999", "first_name": "Omar", "user_id": 555},
        {"phone_number": "+971509999999", "first_name": "Omar"},  # not a Telegram user at all
    ],
)
def test_someone_elses_contact_is_not_the_buyers_number(contact: dict[str, Any]) -> None:
    m = parse_update(tg_update(tg_message(contact=contact)))
    assert m is not None and (m.kind, m.text, m.media) == ("other", "", None)


def test_a_voice_note_is_audio_to_fetch() -> None:
    voice = {
        "file_id": "VOICE1",
        "file_unique_id": "u1",
        "duration": 4,
        "mime_type": "audio/ogg",
        "file_size": 9000,
    }
    m = parse_update(tg_update(tg_message(voice=voice)))
    assert m is not None and (m.kind, m.text) == ("audio", "")
    assert m.media == TgMedia("VOICE1", "audio/ogg", None, 9000)
    assert raw_media(m.raw) == ("VOICE1", "audio/ogg")
    unsaid = parse_update(tg_update(tg_message(voice={"file_id": "VOICE2", "duration": 2})))
    assert unsaid is not None and unsaid.media is not None and unsaid.media.mime_type == "audio/ogg"


def test_a_photo_takes_its_largest_size_and_the_caption_is_text() -> None:
    sizes = [
        {"file_id": "S", "file_unique_id": "s", "width": 90, "height": 60, "file_size": 1200},
        {"file_id": "L", "file_unique_id": "l", "width": 1280, "height": 853, "file_size": 98000},
        {"file_id": "M", "file_unique_id": "m", "width": 320, "height": 213, "file_size": 9000},
    ]
    m = parse_update(tg_update(tg_message(photo=sizes, caption="our current jar")))
    assert m is not None and (m.kind, m.text) == ("image", "our current jar")
    assert m.media == TgMedia("L", "image/jpeg", None, 98000)
    assert raw_media(m.raw) == ("L", "image/jpeg")


def test_a_document_keeps_its_name_and_type() -> None:
    document = {
        "file_id": "DOC1",
        "file_unique_id": "d1",
        "file_name": "artwork.pdf",
        "mime_type": "application/pdf",
        "file_size": 250000,
    }
    m = parse_update(tg_update(tg_message(document=document, caption="artwork for the lid")))
    assert m is not None and (m.kind, m.text) == ("document", "artwork for the lid")
    assert m.media == TgMedia("DOC1", "application/pdf", "artwork.pdf", 250000)
    assert m.raw["kx_media"] == {
        "file_id": "DOC1",
        "mime_type": "application/pdf",
        "file_name": "artwork.pdf",
        "file_size": 250000,
    }


@pytest.mark.parametrize(
    ("content", "kind", "file_id"),
    [
        ({"audio": {"file_id": "A1", "mime_type": "audio/mpeg", "file_name": "brief.mp3"}}, "audio", "A1"),
        ({"video": {"file_id": "V1", "mime_type": "video/mp4", "duration": 3}}, "other", "V1"),
        (
            {
                "sticker": {
                    "file_id": "ST1",
                    "file_unique_id": "x",
                    "type": "regular",
                    "width": 512,
                    "height": 512,
                }
            },
            "other",
            "ST1",
        ),
        ({"location": {"latitude": 25.4, "longitude": 55.5}}, "other", None),
        ({"poll": {"id": "p", "question": "?", "options": []}}, "other", None),
    ],
)
def test_other_kinds(content: dict[str, Any], kind: str, file_id: str | None) -> None:
    m = parse_update(tg_update(tg_message(**content)))
    assert m is not None and m.kind == kind
    assert (m.media.file_id if m.media else None) == file_id


def test_groups_channels_edits_and_buttons_are_ignored() -> None:
    """Only a buyer's new message in their private chat with the bot counts."""
    group = tg_message(text="hi all", chat_id=-1001234567890, chat_type="supergroup")
    assert parse_update(tg_update(group)) is None
    assert parse_update(tg_update(tg_message(text="hi", chat_id=-42, chat_type="group"))) is None
    assert parse_update(tg_update(edited_message=tg_message(text="Need 60,000 instead"))) is None
    post = tg_message(text="news", chat_id=-1009876543210, chat_type="channel")
    assert parse_update(tg_update(channel_post=post)) is None
    button = {"id": "q1", "from": {"id": CHAT, "is_bot": False, "first_name": "Ahmed"}, "data": "yes"}
    assert parse_update(tg_update(callback_query=button)) is None
    assert parse_update(tg_update(my_chat_member={"chat": {"id": CHAT, "type": "private"}})) is None
    weird = tg_message(text="hi", chat_id=-5)  # "private" with a negative id: never a buyer
    assert parse_update(tg_update(weird)) is None


@pytest.mark.parametrize(
    "payload",
    [
        {"message": {"text": "no update id"}},
        {"update_id": "not-a-number"},
        {"update_id": 1, "message": {"message_id": 1, "text": "no chat, no date"}},
    ],
)
def test_a_bad_payload_raises_value_error(payload: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        parse_update(payload)


def test_reply_to_and_the_senders_name_from_the_stored_raw() -> None:
    replied = {"message_id": 7, "date": 1793599000, "chat": {"id": CHAT, "type": "private"}, "text": "Q-1045"}
    m = parse_update(tg_update(tg_message(text="this one", reply_to_message=replied)))
    assert m is not None and m.reply_to == f"{CHAT}:7" == message_ref(str(CHAT), 7)
    assert raw_profile_name(m.raw) == "Ahmed Khan"
    username_only = tg_message(text="hi")
    username_only["from"] = {"id": CHAT, "is_bot": False, "first_name": "", "username": "ahmedk"}
    m2 = parse_update(tg_update(username_only))
    assert m2 is not None and m2.profile_name == "@ahmedk" and raw_profile_name(m2.raw) == "@ahmedk"
    assert raw_profile_name({}) is None


# ---------------------------------------------------------------- webhook secret
def test_the_webhook_secret() -> None:
    assert verify_secret(HOOK_SECRET, HOOK_SECRET)
    assert not verify_secret(HOOK_SECRET, "wrong")
    assert not verify_secret(HOOK_SECRET, HOOK_SECRET + "x")
    assert not verify_secret(HOOK_SECRET, None)
    assert not verify_secret(HOOK_SECRET, "")


def test_an_empty_configured_secret_refuses_everything() -> None:
    assert not verify_secret("", "")
    assert not verify_secret("", None)
    assert not verify_secret("", "anything")


# ---------------------------------------------------------------- client
async def _with_client(handler: Handler, call: Callable[[TelegramClient], Awaitable[Any]]) -> Any:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        return await call(TelegramClient(http, TG, FAST))


async def _failure(handler: Handler, call: Callable[[TelegramClient], Awaitable[Any]]) -> ChannelError:
    with pytest.raises(ChannelError) as info:
        await _with_client(handler, call)
    return info.value


async def test_send_text_is_plain_text_and_returns_a_chat_scoped_id() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok({"message_id": 42, "chat": {"id": CHAT, "type": "private"}, "date": 1, "text": "x"})

    ref = await _with_client(handler, lambda c: c.send_text("7012345678", "Your *quote* is_ready"))
    assert ref == "7012345678:42"
    (request,) = seen
    assert request.method == "POST" and request.url.path == f"/bot{TOKEN}/sendMessage"
    assert json.loads(request.content) == {"chat_id": "7012345678", "text": "Your *quote* is_ready"}


async def test_send_document_uploads_the_file_with_its_name_and_caption() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return ok({"message_id": 43, "chat": {"id": CHAT, "type": "private"}, "date": 1})

    pdf = b"%PDF-1.7 quote"
    ref = await _with_client(
        handler, lambda c: c.send_document("7012345678", "Q-1045.pdf", pdf, "Your quote")
    )
    assert ref == "7012345678:43"
    (request,) = seen
    assert request.url.path == f"/bot{TOKEN}/sendDocument"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content
    assert b'name="chat_id"' in body and b"7012345678" in body
    assert b'name="caption"' in body and b"Your quote" in body
    assert b'name="document"; filename="Q-1045.pdf"' in body and b"application/pdf" in body and pdf in body


async def test_a_4xx_fails_at_once_with_telegrams_description() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return refused(400, "Bad Request: chat not found")

    err = await _failure(handler, lambda c: c.send_text("7012345678", "hi"))
    assert len(calls) == 1
    assert (err.provider, err.detail, err.retryable, err.status) == (
        "telegram_bot",
        "HTTP 400 Bad Request: chat not found",
        False,
        400,
    )
    blocked = await _failure(
        lambda r: refused(403, "Forbidden: bot was blocked by the user"), lambda c: c.get_me()
    )
    assert not blocked.retryable and blocked.detail == "HTTP 403 Forbidden: bot was blocked by the user"


@pytest.mark.parametrize(
    ("response", "detail"),
    [
        (refused(429, "Too Many Requests: retry after 5"), "HTTP 429 Too Many Requests: retry after 5"),
        (refused(500, "Internal Server Error"), "HTTP 500 Internal Server Error"),
        (httpx.Response(502, text="<html>Bad Gateway</html>"), "HTTP 502"),
    ],
)
async def test_429_and_5xx_are_retried_and_stay_retryable(response: httpx.Response, detail: str) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return response

    err = await _failure(handler, lambda c: c.send_text("7012345678", "hi"))
    assert len(calls) == FAST.attempts
    assert err.retryable and err.status == response.status_code and err.detail == detail


async def test_a_transport_error_is_retryable() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise httpx.ConnectTimeout("timed out", request=request)

    err = await _failure(handler, lambda c: c.send_text("7012345678", "hi"))
    assert len(calls) == FAST.attempts
    assert (err.detail, err.retryable, err.status) == ("ConnectTimeout", True, None)


async def test_a_transient_failure_then_success() -> None:
    answers = iter([refused(429, "Too Many Requests: retry after 1"), ok({"message_id": 5})])
    ref = await _with_client(lambda r: next(answers), lambda c: c.send_text("7012345678", "hi"))
    assert ref == "7012345678:5"


async def test_a_refusal_inside_a_200_and_an_answer_without_message_id() -> None:
    err = await _failure(
        lambda r: httpx.Response(200, json={"ok": False, "error_code": 400, "description": "Bad Request: x"}),
        lambda c: c.send_text("7012345678", "hi"),
    )
    assert (err.detail, err.retryable, err.status) == ("HTTP 400 Bad Request: x", False, 400)
    odd = await _failure(lambda r: ok({"chat": {"id": CHAT}}), lambda c: c.send_text("7012345678", "hi"))
    assert not odd.retryable and odd.detail == "response without message id"
    garbage = await _failure(lambda r: httpx.Response(200, text="not json"), lambda c: c.get_me())
    assert not garbage.retryable and garbage.detail == "getMe: unreadable answer"


async def test_download_media_gets_the_file_through_get_file() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == f"/bot{TOKEN}/getFile":
            assert json.loads(request.content) == {"file_id": "VOICE1"}
            return ok(
                {"file_id": "VOICE1", "file_unique_id": "u1", "file_size": 3, "file_path": "voice/file_7.oga"}
            )
        return httpx.Response(200, content=b"OGG", headers={"content-type": "application/octet-stream"})

    assert await _with_client(handler, lambda c: c.download_media("VOICE1")) == (b"OGG", "audio/ogg")
    assert seen == [f"/bot{TOKEN}/getFile", f"/file/bot{TOKEN}/voice/file_7.oga"]

    def typed(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getFile"):
            return ok({"file_id": "P1", "file_path": "photos/file_2"})
        return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})

    assert await _with_client(typed, lambda c: c.download_media("P1")) == (b"JPEG", "image/jpeg")


async def test_a_file_over_20_mb_is_a_refusal_no_retry_can_fix() -> None:
    seen: list[str] = []

    def big(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return ok(
            {"file_id": "BIG", "file_size": MAX_DOWNLOAD_BYTES + 1, "file_path": "documents/file_9.pdf"}
        )

    err = await _failure(big, lambda c: c.download_media("BIG"))
    assert (
        not err.retryable and "20 MB" in err.detail and len(seen) == 1
    )  # the file itself is never asked for
    too_big = await _failure(
        lambda r: refused(400, "Bad Request: file is too big"), lambda c: c.download_media("BIG")
    )
    assert not too_big.retryable and too_big.detail == "HTTP 400 Bad Request: file is too big"
    no_path = await _failure(lambda r: ok({"file_id": "X"}), lambda c: c.download_media("X"))
    assert not no_path.retryable


async def test_bot_helpers_for_the_app() -> None:
    bodies: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        bodies[method] = json.loads(request.content) if request.content else None
        results: dict[str, Any] = {
            "getMe": {
                "id": 123456789,
                "is_bot": True,
                "first_name": "Arifa Pack",
                "username": "ArifaPackBot",
            },
            "getWebhookInfo": {
                "url": "https://api.arifapack.com/webhooks/telegram",
                "pending_update_count": 0,
            },
            "setWebhook": True,
        }
        return ok(results[method])

    async def run(c: TelegramClient) -> tuple[Any, ...]:
        return (
            await c.get_me(),
            await c.get_webhook_info(),
            await c.set_webhook("https://api.arifapack.com/webhooks/telegram", HOOK_SECRET),
        )

    me, info, done = await _with_client(handler, run)
    assert me["username"] == "ArifaPackBot" and info["pending_update_count"] == 0 and done is True
    assert bodies["setWebhook"] == {
        "url": "https://api.arifapack.com/webhooks/telegram",
        "secret_token": HOOK_SECRET,
        "allowed_updates": ["message"],
    }


async def test_set_webhook_needs_a_secret() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request without a secret")

    with pytest.raises(ValueError, match="secret"):
        await _with_client(
            handler, lambda c: c.set_webhook("https://api.arifapack.com/webhooks/telegram", "")
        )


# ---------------------------------------------------------------- the token never leaks
def _chain(exc: BaseException) -> list[BaseException]:
    links: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and current not in links:
        links.append(current)
        current = current.__cause__ or current.__context__
    return links


async def test_the_bot_token_never_leaks(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every failure the client can meet (a refusal echoing the token, an HTML error page, transport errors
    whose message holds the URL, an unreadable answer, a too-big file): the token is in no exception text,
    repr or chain, in no rendered traceback (structlog's JSON one shows frame locals), and in no log line."""
    caplog.set_level(logging.DEBUG)
    # production holds httpx / httpcore at WARNING (kx.core.logging.configure_logging): httpx's INFO line is the
    # request URL. Captured here as production writes them.
    caplog.set_level(logging.WARNING, logger="httpx")
    caplog.set_level(logging.WARNING, logger="httpcore")

    def echo(request: httpx.Request) -> httpx.Response:
        return refused(401, f"Unauthorized: {TOKEN} {SECRET_PART}")

    def page(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text=f"<html>{request.url}</html>")

    def connect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}", request=request)

    def read(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timed out reading {request.url}", request=request)

    def unreadable(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=f"{request.url}")

    def big(request: httpx.Request) -> httpx.Response:
        return ok({"file_id": "BIG", "file_size": MAX_DOWNLOAD_BYTES * 2, "file_path": "documents/f.pdf"})

    calls: list[Callable[[TelegramClient], Awaitable[Any]]] = [
        lambda c: c.send_text("7012345678", "hi"),
        lambda c: c.send_document("7012345678", "Q-1045.pdf", b"%PDF", "Your quote"),
        lambda c: c.download_media("FILE1"),
        lambda c: c.get_me(),
        lambda c: c.get_webhook_info(),
        lambda c: c.set_webhook("https://api.arifapack.com/webhooks/telegram", HOOK_SECRET),
    ]
    errors: list[ChannelError] = []
    with capture_logs() as structured:
        for handler in (echo, page, connect, read, unreadable):
            errors += [await _failure(handler, call) for call in calls]
        errors.append(await _failure(big, lambda c: c.download_media("BIG")))
    for err in errors:
        assert err.__cause__ is None and err.__suppress_context__ is True
        for link in _chain(err):
            for text in (str(link), repr(link), link.args.__repr__()):
                assert SECRET_PART not in text and TOKEN not in text
        rendered = "".join(traceback.format_exception(err))
        as_json = structlog.processors.dict_tracebacks(None, "error", {"event": "x", "exc_info": err})
        for text in (rendered, json.dumps(as_json, default=str)):
            assert SECRET_PART not in text
    out, err_out = capsys.readouterr()
    assert SECRET_PART not in caplog.text + out + err_out + json.dumps(structured, default=str)


# ---------------------------------------------------------------- webhook refusals (no database touched)
class _NoDatabase:
    def transaction(self, *_: Any) -> Any:
        raise AssertionError("the database must not be touched")


class _NoCaller:
    async def place_call(self, to_e164: str, texml: str, status_callback_url: str) -> str:
        raise AssertionError("no call")


def _app(telegram: dict[str, Any]) -> tuple[httpx.AsyncClient, FakeScheduler]:
    settings = AutomationSettings.model_validate(
        {"telegram": telegram, "public_base_url": "https://api.arifapack.com"}
    )
    scheduler = FakeScheduler()
    app = FastAPI()
    install_problem_handlers(app)
    voice = VoiceAlerts(_NoDatabase(), settings, _NoCaller())  # type: ignore[arg-type]
    app.include_router(build_router(WebhookDeps(_NoDatabase(), settings, scheduler, voice)))  # type: ignore[arg-type]
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="https://api.arifapack.com"), scheduler


CONFIGURED = {"bot_token": TOKEN, "webhook_secret": HOOK_SECRET, "bot_username": "ArifaPackBot"}
TEXT_UPDATE = json.dumps(tg_update(tg_message(text="Need 50,000 pouches"))).encode()


@pytest.mark.parametrize(
    ("telegram", "header"),
    [
        ({}, HOOK_SECRET),  # Telegram not configured
        ({"webhook_secret": HOOK_SECRET}, HOOK_SECRET),  # a secret but no bot token
        ({"bot_token": TOKEN}, ""),  # a token but no secret: every request refused
        ({"bot_token": TOKEN}, "anything"),
        (CONFIGURED, "wrong"),
        (CONFIGURED, None),
    ],
)
async def test_the_webhook_refuses_without_the_right_secret(
    telegram: dict[str, Any], header: str | None
) -> None:
    http, scheduler = _app(telegram)
    headers = {SECRET_HEADER: header} if header is not None else {}
    async with http:
        response = await http.post("/webhooks/telegram", content=TEXT_UPDATE, headers=headers)
    assert response.status_code == 401 and scheduler.calls == []


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[1, 2]",
        b'{"update_id": "x"}',
        json.dumps(tg_update(tg_message(text="hi all", chat_id=-1001, chat_type="supergroup"))).encode(),
        json.dumps(tg_update(edited_message=tg_message(text="edited"))).encode(),
        json.dumps(tg_update(callback_query={"id": "1", "data": "x"})).encode(),
    ],
)
async def test_unparseable_or_ignored_updates_get_200_and_write_nothing(body: bytes) -> None:
    """Telegram retries anything but a 2xx: a body we cannot read is logged (its size only), never a 500."""
    http, scheduler = _app(CONFIGURED)
    async with http:
        response = await http.post("/webhooks/telegram", content=body, headers={SECRET_HEADER: HOOK_SECRET})
    assert response.status_code == 200 and scheduler.calls == []
