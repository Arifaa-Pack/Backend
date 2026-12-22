"""Telegram Bot API (#116, 1 Dec): Arifa Pack's bot is a buyer channel like WhatsApp. The webhook's secret
check, update parsing and the client.

Only a buyer's private chat with the bot counts; groups, channels, edits and button presses are ignored. The
buyer's address is the private chat id (`kx.core.identity.normalise_telegram`); a message id is unique only
per chat, so the provider message id is "<chat id>:<message id>". Telegram has no templates, no 24-hour window
and no delivery receipts.

Security: the bot token is part of every Bot API URL (`{api_base_url}/bot<token>/<method>`). No URL is ever
logged or kept in a variable, and every httpx error becomes a `ChannelError` raised `from None`, outside the
`except` block: the httpx error (its message holds the URL) is neither its cause nor its context. The token
never reaches a log line, an exception, the database or an event.
"""

from __future__ import annotations

import mimetypes
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from tenacity import AsyncRetrying, retry_if_exception, stop_after_attempt

from kx.automation._shared.channels import ChannelError, HttpRetry, is_transient
from kx.automation._shared.settings import TelegramSettings
from kx.core.identity import constant_time_equals, normalise_telegram, try_normalise_phone
from kx.core.logging import get_logger

log = get_logger(__name__)

PROVIDER: Final = "telegram_bot"
CHANNEL: Final = "telegram"
SECRET_HEADER: Final = "X-Telegram-Bot-Api-Secret-Token"  # noqa: S105 - the header's name, not a secret
MAX_DOWNLOAD_BYTES: Final = 20 * 1024 * 1024  # the Bot API serves files up to 20 MB (getFile)
START_TEXT: Final = "Hello"  # /start opens every chat: a greeting, whatever deep-link payload it carries
STOP_TEXT: Final = "STOP"  # /stop is the §8.1 stop word, so the same rules apply as to a typed STOP
_MEDIA_KEY: Final = "kx_media"  # where parse_update keeps the file to fetch in the stored raw (`raw_media`)
_START: Final = re.compile(r"/start(?:@\w+)?(?:\s.*)?", re.IGNORECASE | re.DOTALL)
_START_PAYLOAD: Final = re.compile(r"/start(?:@\w+)?\s+([A-Za-z0-9_-]{8,64})\s*")
_STOP: Final = re.compile(r"/stop(?:@\w+)?(?:\s.*)?", re.IGNORECASE | re.DOTALL)


# ---------------------------------------------------------------- webhook secret
def verify_secret(configured: str, header: str | None) -> bool:
    """Telegram echoes the secret given to setWebhook in `X-Telegram-Bot-Api-Secret-Token`.

    An empty configured secret refuses everything: without it anyone who finds the URL could post fake buyer
    messages."""
    if not configured or not header:
        return False
    return constant_time_equals(configured, header)


# ---------------------------------------------------------------- update models (the fields we use)
class _M(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class _User(_M):
    id: int
    is_bot: bool = False
    first_name: str = ""
    last_name: str | None = None
    username: str | None = None
    language_code: str | None = None


class _Chat(_M):
    id: int
    type: str  # private | group | supergroup | channel


class _File(_M):
    """A voice note, audio file, document, video or sticker."""

    file_id: str
    file_unique_id: str | None = None
    file_size: int | None = None
    mime_type: str | None = None
    file_name: str | None = None


class _PhotoSize(_M):
    file_id: str
    file_unique_id: str | None = None
    width: int = 0
    height: int = 0
    file_size: int | None = None


class _Contact(_M):
    phone_number: str
    first_name: str = ""
    last_name: str | None = None
    user_id: int | None = None


class _Replied(_M):
    message_id: int


class _Message(_M):
    message_id: int
    date: int
    chat: _Chat
    from_: _User | None = Field(default=None, alias="from")
    text: str | None = None
    caption: str | None = None
    voice: _File | None = None
    audio: _File | None = None
    document: _File | None = None
    video: _File | None = None
    sticker: _File | None = None
    photo: tuple[_PhotoSize, ...] = ()
    contact: _Contact | None = None
    reply_to_message: _Replied | None = None


class Update(_M):
    """One webhook delivery. Only `message` is read: edits, channel posts, button presses and membership
    changes are other fields and are ignored."""

    update_id: int
    message: _Message | None = None


# ---------------------------------------------------------------- flattened, typed result
InboundKind = Literal["text", "audio", "image", "document", "other"]
# Telegram file fields and the inbound_messages.kind each is stored as (the DDL has no video / sticker kind);
# a voice note is OGG / Opus when Telegram does not say
_FILE_KINDS: Final[tuple[tuple[str, InboundKind, str | None], ...]] = (
    ("voice", "audio", "audio/ogg"),
    ("audio", "audio", None),
    ("document", "document", None),
    ("video", "other", None),
    ("sticker", "other", None),
)


@dataclass(frozen=True, slots=True)
class TgMedia:
    file_id: str
    mime_type: str | None
    file_name: str | None
    file_size: int | None


@dataclass(frozen=True, slots=True)
class TgInbound:
    chat_id: str  # the buyer's address: their private chat id, digits
    message_id: int
    provider_message_id: str  # "<chat id>:<message id>"
    received_at: datetime
    kind: InboundKind
    text: str
    media: TgMedia | None
    profile_name: str | None  # the name the buyer shows on Telegram (§8.2, like the WhatsApp profile name)
    reply_to: str | None
    raw: dict[str, Any]
    start_payload: str | None = None  # 4 Dec: "/start <payload>" from the website's t.me link


def message_ref(chat_id: str, message_id: int) -> str:
    """The provider message id of a Telegram message, received or sent (ids repeat across chats)."""
    return f"{chat_id}:{message_id}"


def parse_update(payload: dict[str, Any]) -> TgInbound | None:
    """The buyer's message in one update, or None for anything else (a group, a channel, an edit ...).

    Raises ValueError (pydantic's ValidationError) for a body that is not an update at all."""
    update = Update.model_validate(payload)
    m = update.message
    if m is None or m.chat.type != "private":
        return None
    try:
        chat_id = normalise_telegram(str(m.chat.id))
    except ValueError:
        log.warning("telegram.unparseable_chat", update_id=update.update_id)
        return None
    kind, text, media = _content(m)
    raw = m.model_dump(mode="json", by_alias=True, exclude_none=True)
    link = start_payload(m.text)
    if link is not None:  # never stored: it joins a chat to a buyer while it is valid
        raw["text"] = "/start"
    if media is not None:
        raw[_MEDIA_KEY] = _media_raw(media)
    return TgInbound(
        chat_id=chat_id,
        message_id=m.message_id,
        provider_message_id=message_ref(chat_id, m.message_id),
        received_at=datetime.fromtimestamp(m.date, UTC),
        kind=kind,
        text=text,
        media=media,
        profile_name=_display_name(m.from_),
        reply_to=message_ref(chat_id, m.reply_to_message.message_id) if m.reply_to_message else None,
        raw=raw,
        start_payload=link,
    )


def start_payload(text: str | None) -> str | None:
    """4 Dec: the deep-link payload of "/start <payload>" (t.me/<bot>?start=<payload>), else None."""
    if text is None or (m := _START_PAYLOAD.fullmatch(text.strip())) is None:
        return None
    return m.group(1)


def _content(m: _Message) -> tuple[InboundKind, str, TgMedia | None]:
    """Kind, the text the AI should read, and the file to fetch. Captions count as text."""
    if m.text is not None:
        return "text", _command_text(m.text), None
    if m.contact is not None:
        return _contact(m, m.contact)
    caption = m.caption or ""
    if m.photo:
        best = max(m.photo, key=lambda p: (p.width * p.height, p.file_size or 0))
        return "image", caption, TgMedia(best.file_id, "image/jpeg", None, best.file_size)  # always JPEG
    for field, kind, default_mime in _FILE_KINDS:
        if isinstance(file := getattr(m, field), _File):
            return (
                kind,
                caption,
                TgMedia(file.file_id, file.mime_type or default_mime, file.file_name, file.file_size),
            )
    return "other", caption, None


def _command_text(text: str) -> str:
    stripped = text.strip()
    if _START.fullmatch(stripped):
        return START_TEXT
    if _STOP.fullmatch(stripped):
        return STOP_TEXT
    return text


def _contact(m: _Message, contact: _Contact) -> tuple[InboundKind, str, None]:
    """The buyer's own number, shared with Telegram's contact button, is something they told us (a Telegram
    buyer gives a phone or an email to be quoted, #116); someone else's card is not."""
    if m.from_ is not None and contact.user_id == m.from_.id:
        return "text", f"My phone number is {_phone(contact.phone_number)}", None
    return "other", "", None


def _phone(raw: str) -> str:
    """Telegram usually sends the number without '+' ("971501234567"): E.164 when it is a valid number."""
    value = raw.strip()
    return try_normalise_phone(value if value.startswith("+") else f"+{value}") or value


def _display_name(user: _User | None) -> str | None:
    if user is None:
        return None
    name = " ".join(part for part in (user.first_name, user.last_name) if part).strip()
    return name or (f"@{user.username}" if user.username else None)


def _media_raw(media: TgMedia) -> dict[str, Any]:
    values = {
        "file_id": media.file_id,
        "mime_type": media.mime_type,
        "file_name": media.file_name,
        "file_size": media.file_size,
    }
    return {k: v for k, v in values.items() if v is not None}


def raw_media(raw: dict[str, Any]) -> tuple[str, str | None] | None:
    """The file id and mime type parse_update kept in a stored message's raw: what the media job fetches."""
    media = raw.get(_MEDIA_KEY)
    if not isinstance(media, dict) or not isinstance(file_id := media.get("file_id"), str):
        return None
    mime = media.get("mime_type")
    return file_id, mime if isinstance(mime, str) else None


def raw_profile_name(raw: dict[str, Any]) -> str | None:
    """The sender's display name from a stored message's raw (a buyer whose first message is a voice note)."""
    try:
        return _display_name(_User.model_validate(raw.get("from")))
    except ValidationError:
        return None


# ---------------------------------------------------------------- client
class TelegramClient:
    """Bot API client over the process-wide httpx.AsyncClient. A buyer channel only: staff alerts never go to
    Telegram. Retries (429, 5xx, transport errors) follow `HttpRetry`; a 4xx fails at once."""

    def __init__(
        self, http: httpx.AsyncClient, settings: TelegramSettings, retry: HttpRetry | None = None
    ) -> None:
        self._http = http
        self._settings = settings
        self._retry = retry or HttpRetry()

    async def send_text(self, chat_id: str, text: str) -> str:
        """Plain text: no parse_mode, so a `*` or `_` in a reply is never read as formatting."""
        result = await self._call("sendMessage", json={"chat_id": chat_id, "text": text})
        return message_ref(chat_id, _message_id(result))

    async def send_document(
        self, chat_id: str, filename: str, data: bytes, caption: str | None = None
    ) -> str:
        """The file goes up with the request (the quote PDF): Telegram never needs to reach our bucket."""
        form = {"chat_id": chat_id} | ({"caption": caption} if caption else {})
        mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        result = await self._call("sendDocument", data=form, files={"document": (filename, data, mime)})
        return message_ref(chat_id, _message_id(result))

    async def download_media(self, file_id: str) -> tuple[bytes, str]:
        """getFile, then the file itself. The Bot API serves at most 20 MB: a bigger file is a refusal that a
        retry cannot fix."""
        info = await self._call("getFile", json={"file_id": file_id})
        info = info if isinstance(info, dict) else {}
        size, path = info.get("file_size"), info.get("file_path")
        if isinstance(size, int) and size > MAX_DOWNLOAD_BYTES:
            too_big = f"file of {size} bytes is over the Bot API's 20 MB"
            raise ChannelError(PROVIDER, too_big, retryable=False) from None
        if not isinstance(path, str) or not path:
            raise ChannelError(PROVIDER, "getFile gave no file path", retryable=False) from None
        response = await self._fetch("GET", "file/bot", path, {})
        declared = response.headers.get("content-type", "").split(";")[0].strip()
        if not declared or declared == "application/octet-stream":
            declared = _file_type(path)
        return response.content, declared

    async def get_me(self) -> dict[str, Any]:
        """The bot itself (id, username): lets the app check the token without printing it."""
        result = await self._call("getMe")
        return result if isinstance(result, dict) else {}

    async def get_webhook_info(self) -> dict[str, Any]:
        """Where Telegram delivers updates, how many wait and the last delivery error."""
        result = await self._call("getWebhookInfo")
        return result if isinstance(result, dict) else {}

    async def set_webhook(self, url: str, secret: str) -> bool:
        """Point Telegram at POST /webhooks/telegram with our secret. Only `message` updates are asked for:
        the webhook ignores everything else anyway."""
        if not secret:
            raise ValueError("a webhook secret is required: the webhook refuses every request without one")
        body = {"url": url, "secret_token": secret, "allowed_updates": ["message"]}
        return await self._call("setWebhook", json=body) is True

    # -- transport: the token is used only inside `_url`, never logged, never in an exception
    async def _call(self, method: str, **request: Any) -> Any:
        """POST one Bot API method and return its `result`."""
        response = await self._fetch("POST", "bot", method, request)
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            unreadable = f"{method}: unreadable answer"
            raise ChannelError(PROVIDER, unreadable, retryable=False, status=response.status_code) from None
        if body.get("ok") is not True:  # Telegram's refusal in a 200 (it normally uses the HTTP status)
            code = body.get("error_code")
            raise self._refusal(code if isinstance(code, int) else 400, body) from None
        return body.get("result")

    async def _fetch(self, verb: str, prefix: str, path: str, request: dict[str, Any]) -> httpx.Response:
        """One request with retries. Raised outside the `except` block and `from None`: the httpx error, whose
        message holds the URL and so the token, is neither the cause nor the context of the ChannelError."""
        try:
            response = await self._attempts(verb, prefix, path, request)
        except httpx.HTTPStatusError as exc:
            failure = self._refusal(exc.response.status_code, _json_or_none(exc.response))
        except httpx.TransportError as exc:  # timeouts, connection and protocol errors
            failure = ChannelError(PROVIDER, type(exc).__name__, retryable=True)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            failure = ChannelError(PROVIDER, type(exc).__name__, retryable=False)
        else:
            return response
        raise failure from None

    async def _attempts(self, verb: str, prefix: str, path: str, request: dict[str, Any]) -> httpx.Response:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._retry.attempts),
            wait=self._retry.wait,
            retry=retry_if_exception(is_transient),
            reraise=True,
        ):
            with attempt:
                response = await self._http.request(verb, self._url(prefix, path), **request)
                response.raise_for_status()
                return response
        raise AssertionError("unreachable")  # pragma: no cover - AsyncRetrying always returns or raises

    def _url(self, prefix: str, path: str) -> str:
        """`{base}/bot<token>/<method>` or `{base}/file/bot<token>/<file path>`, built where it is sent."""
        base = self._settings.api_base_url.rstrip("/")
        return f"{base}/{prefix}{self._settings.bot_token.get_secret_value()}/{path}"

    def _refusal(self, status: int, body: Any) -> ChannelError:
        """Telegram's own words: {"ok": false, "error_code": 400, "description": "Bad Request: chat not
        found"}. 429 and 5xx may be tried again, any other 4xx would only fail again."""
        description = body.get("description") if isinstance(body, dict) else None
        text = description[:300] if isinstance(description, str) else ""
        token = self._settings.bot_token.get_secret_value()
        for secret in (token, token.partition(":")[2]):  # never echo the token, even if Telegram did
            if secret:
                text = text.replace(secret, "***")
        return ChannelError(
            PROVIDER,
            f"HTTP {status} {text}".strip(),
            retryable=status == 429 or status >= 500,
            status=status,
        )


# Telegram's file server answers application/octet-stream; the file path's extension tells the type. Known
# here, not from `mimetypes`: its table depends on the host (2 Dec: Linux images do not know .oga, so a voice
# note came back as octet-stream there and as audio/ogg on Windows)
_FILE_TYPES: Final[dict[str, str]] = {
    ".oga": "audio/ogg",
    ".ogg": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
}


def _file_type(path: str) -> str:
    ext = "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    return _FILE_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def _json_or_none(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _message_id(result: Any) -> int:
    if isinstance(result, dict) and isinstance(message_id := result.get("message_id"), int):
        return message_id
    raise ChannelError(PROVIDER, "response without message id", retryable=False) from None
