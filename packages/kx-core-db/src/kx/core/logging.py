"""Structured JSON logging with trace ids and PII masking (phones, emails) before logs leave the process.

8 Dec (WP-G1, local debug logging): every line carries the ids of the request, job, deal and message it
belongs to (`bind_ids` / `bound_ids`, merged by `merge_contextvars`), so a tester filters one deal in
`docker logs` or SigNoz and reads its whole story. Message texts and AI answers appear only when
`KX_LOG_CONTENT=true` (local testing; production refuses to start with it), masked and cut short (`content`).
Business state before / after a change is logged through an allow-list (`safe_fields`): cost, markup, the
minimum price and ladder steps never reach a server log line.

9 Dec (Hamthan: "no restriction in local tests; on the server only secrets are hidden"): the switches
KX_LOG_CONTENT (texts, every state field), KX_LOG_MASK=false (phones / e-mails as written) and KX_LOG_LOCALS
(each frame's variables in stack traces). Library records (Celery, uvicorn, SQLAlchemy) print in the same
shape as ours, so every error and warning shows its level, time and ids.

9 Dec, server plan (WP-G9 … G12): a secret scrubber on every line in every environment (`scrub`); the server
may use the three switches above (KX_LOG_SQL stays local); a DEBUG window opened at runtime for everything or
one deal (`set_debug_window`); `where=` (module:function:line) on every line of ours, and Python warnings as
WARNING lines.
"""

from __future__ import annotations

import logging
import re
import sys
import warnings
from collections.abc import Generator, Iterable, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import quote

import structlog
from opentelemetry import trace

from kx.core.causes import explain

if TYPE_CHECKING:
    from kx.core.settings import CoreSettings

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)

CONTENT_MAX_CHARS: Final = 2000
_STATE: dict[str, bool] = {"content": False, "mask": True, "locals": False}
# the ids a log line can carry; any other name passed to bind_ids is refused (a typo would split a story)
ID_KEYS: Final = frozenset(
    {
        "request_id",
        "endpoint",  # WP-G15: "POST /v1/public/chat" - the API call a line (and an AI turn) came from
        "user_id",  # WP-G12: the staff member a request runs for, and their role
        "user_role",
        "job_id",
        "task",
        "event_type",
        "event_id",
        "deal_ref",
        "contact_ref",
        "message_ref",
        "conversation_id",
        "run_id",
        "channel",
    }
)
# business state that may appear in a log line (journal before / after); every other key is dropped, so a
# price, cost, markup, minimum price or ladder step can never leak into the logs, whatever the caller passes
SAFE_STATE_KEYS: Final = frozenset(
    {
        "stage",
        "status",
        "state",
        "reason",
        "kind",
        "channel",
        "channels",
        "level",
        "outcome",
        "decision",
        "round_no",
        "version_no",
        "ai_enabled",
        "ai_paused",
        "ai_paused_reason",
        "taken_over_by",
        "owner_id",
        "assigned_to",
        "lost_reason",
        "priority",
        "language",
        "deleted",
        "active",
        "role",
        "source",
        "product_ref",
        "quantity",
        "unit",
    }
)

_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_PHONE = re.compile(r"(\+?\d{1,3})[\d\s\-]{6,}(\d{2})")
# never phone numbers, but digit runs the phone pattern took for one (found 17 Nov in SigNoz: deal ids and
# dates were half-masked, so a deal could not be looked up from its log lines)
_NOT_PII = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"  # UUID
    # ISO date / time with a real year, month and day, so a phone typed 0501-23-4567 is still masked
    r"|(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
)


def _mask(part: str) -> str:
    return _PHONE.sub(r"\1*****\2", _EMAIL.sub(r"\1***@\2", part))


def mask_pii(value: str) -> str:
    out: list[str] = []
    pos = 0
    for m in _NOT_PII.finditer(value):
        out += [_mask(value[pos : m.start()]), m.group()]
        pos = m.end()
    out.append(_mask(value[pos:]))
    return "".join(out)


# ---------------------------------------------------------------- WP-G9 (9 Dec): secrets never in a log line
# Hamthan, 9 Dec: the server shows everything a local debug run shows, "only secrets hidden". Three layers, on
# every line in every environment (stdout, SigNoz, Phoenix): (1) the configured secret values themselves,
# registered at start (`register_secrets`); (2) the formats of the credentials the platform uses, wherever
# they appear; (3) values under a secret-sounding name (a log field, a dict key, a stack-trace variable).
SECRET: Final = "[secret]"  # noqa: S105 - the placeholder, not a password
SECRET_MIN_CHARS: Final = 8  # shorter values ("dev", "true") would hide ordinary words
_SECRETS: set[str] = set()
_KNOWN: list[re.Pattern[str] | None] = [None]
_PEM: Final = r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
_FORMATS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # a PEM private key (the JWT signing key, VAPID), also when cut short by a length limit
    (re.compile(_PEM, re.S), SECRET),
    # Telegram bot token "<bot id>:<secret>", also glued to "bot" in the Bot API's URLs
    (re.compile(r"(?<![0-9])\d{6,12}:[A-Za-z0-9_-]{30,}"), SECRET),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"), SECRET),  # Anthropic
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), SECRET),  # other "sk-" API keys
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}"), SECRET),  # Groq
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"), SECRET),  # Google (Gemini, embeddings)
    (re.compile(r"\bKEY[0-9A-Fa-f]{20,}_[A-Za-z0-9]{10,}"), SECRET),  # Telnyx API v2
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), SECRET),  # AWS access key id (SES)
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"), SECRET),  # a JWT
    # the platform's own signed tokens (kx.core.signed: website sessions, CMS previews): eyJ<b64>.<64 hex>
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[0-9a-f]{64}\b"), SECRET),
    # an Authorization header value: capitalised as in a header, 12+ characters with a digit, so a buyer's
    # "basic packaging" stays readable (review 9 Dec)
    (
        re.compile(r"\b(Bearer|Basic)\s+(?=[A-Za-z0-9._~+/=-]{12,})(?=[^\s]*\d)[A-Za-z0-9._~+/=-]+"),
        r"\1 [secret]",
    ),
    # the password of a DSN or URL: postgresql://user:PASS@host, redis://:PASS@host
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^:/@\s'\"]*:)(?!\[secret\]@)[^@\s/'\"]+@"), r"\1[secret]@"),
    # the signed tokens of our own links: unsubscribe and webhook callbacks (`?t=`), and short-named
    # signatures and codes in a query string (a URL in an e-mail body, a span's http.url)
    (re.compile(r"([?&](?:t|sig|code|key|preview)=)(?!\[secret\])[^&#\s'\"<>]+"), r"\1[secret]"),
)
# names whose value is a secret: the whole name, or its last word (`bot_token`, `x-api-key`); not a bare "key"
# or "code" (thread_key, error code) and not a count ("tokens_in")
_SECRET_NAMES: Final = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "apikey",
        "authorization",
        "cookie",
        "cookies",
        "otp",
        "totp",
        "signature",
        "credential",
        "credentials",
        "session",
        "refresh",
    }
)
_SECRET_SUFFIXES: Final = (
    "api_key",
    "private_key",
    "secret_key",
    "access_key",
    "encryption_key",
    "signing_key",
    "mfa_code",
    "otp_code",
    "totp_code",
    "email_code",
    "login_code",
    "verification_code",
    "set_cookie",
)
_NAME_SPLIT: Final = re.compile(r"[^a-z0-9]+")
# `name=value` inside a text (a query string, a URL in an error message) and `    name = value` lines of a
# stack trace with variables
_KV: Final = re.compile(r"([A-Za-z_][A-Za-z0-9_.-]*)=(?!\[secret\])([^&\s'\",;)]+)")
_LOCAL_LINE: Final = re.compile(r"(?m)^(\s+)([A-Za-z_][A-Za-z0-9_]*)( = )(.*)$")
# a quoted value in a repr: `password='x'` (a pydantic model, a dataclass), `'refresh_token': 'x'` (a dict),
# `"api_key": "x"` (JSON text inside a value) - review 9 Dec: a login body in a stack trace kept its password
_QUOTED_KV: Final = re.compile(
    r"""(['"]?)([A-Za-z_][A-Za-z0-9_.-]*)\1(\s*[:=]\s*)(['"])((?:\\.|(?!\4).)*)\4"""
)
# values never worth hiding: test / dev defaults that are also ordinary words (a local "postgres" password
# would erase every "postgresql://" and host name from the logs)
_NOT_SECRETS: Final = frozenset({"postgres", "password", "changeme", "localhost", "development"})


def is_secret_name(name: str) -> bool:
    """True when a field, key or variable of this name holds a secret (password, bot_token, x-api-key ...)."""
    n = _NAME_SPLIT.sub("_", name.lower()).strip("_")
    if not n:
        return False
    return n in _SECRET_NAMES or n.rsplit("_", 1)[-1] in _SECRET_NAMES or n.endswith(_SECRET_SUFFIXES)


def _plain(value: object) -> str | None:
    getter = getattr(value, "get_secret_value", None)  # pydantic SecretStr / SecretBytes
    raw = getter() if callable(getter) else value
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    return raw.strip() if isinstance(raw, str) else None


def register_secrets(values: Iterable[object]) -> int:
    """Remember the configured secret values (API keys, tokens, passwords, signing keys), so any line that
    contains one prints `[secret]` instead. Values shorter than 8 characters, and plain numbers, are skipped:
    they would hide ordinary words. Returns how many new values were added. Every process calls this at start
    (`configure_from_settings` for the core settings, the app's `secrets_scan` for the rest)."""
    added = 0
    for value in values:
        text = _plain(value)
        if not text or len(text) < SECRET_MIN_CHARS or text.isdigit() or text in _SECRETS:
            continue
        if text.lower() in _NOT_SECRETS:
            continue
        _SECRETS.add(text)
        added += 1
        if (quoted := quote(text, safe="")) != text:  # the same value inside a URL
            _SECRETS.add(quoted)
    if added:
        alternatives = sorted(_SECRETS, key=len, reverse=True)
        _KNOWN[0] = re.compile("|".join(re.escape(v) for v in alternatives))
    return added


def secret_count() -> int:
    return len(_SECRETS)


def forget_secrets() -> None:
    """Tests only: start again with no registered values."""
    _SECRETS.clear()
    _KNOWN[0] = None
    _SCANNED[0] = False


_SCANNED: list[bool] = [False]


def mark_secrets_scanned() -> None:
    """The app's full secrets scan ran (arifaa_pack.secrets_scan). Production allows the detail switches only
    after it: the core settings alone always hold a value, so a count would never fail closed."""
    _SCANNED[0] = True


_DSN_PASSWORD: Final = re.compile(r"://[^:/@\s]*:([^@\s/]+)@")


def secrets_of(model: object) -> list[str]:
    """Every secret a settings object holds: SecretStr values (in nested groups too), values under a secret
    name, and the passwords inside DSNs and URLs. The app calls it for each settings class it builds."""
    found: list[str] = []
    fields = getattr(type(model), "model_fields", None)
    if not isinstance(fields, Mapping):
        return found
    for name in fields:
        value = getattr(model, name, None)
        if hasattr(value, "get_secret_value"):
            if text := _plain(value):
                found.append(text)
        elif isinstance(value, str | bytes) or hasattr(value, "unicode_string"):  # pydantic URL types too
            text = str(value)
            if is_secret_name(name):
                found.append(text)
            found.extend(_DSN_PASSWORD.findall(text))
        elif hasattr(type(value), "model_fields"):
            found.extend(secrets_of(value))
    return found


def _kv(m: re.Match[str]) -> str:
    return f"{m.group(1)}={SECRET}" if is_secret_name(m.group(1).rsplit(".", 1)[-1]) else m.group(0)


def _local(m: re.Match[str]) -> str:
    return f"{m.group(1)}{m.group(2)}{m.group(3)}{SECRET}" if is_secret_name(m.group(2)) else m.group(0)


def _quoted(m: re.Match[str]) -> str:
    if not is_secret_name(m.group(2)) or m.group(5) in ("", SECRET, "**********"):
        return m.group(0)
    return f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}{m.group(4)}{SECRET}{m.group(4)}"


def scrub(text: str) -> str:
    """The text with every secret replaced by `[secret]` (the three layers above). Cheap enough for every
    line: one alternation of the known values, a handful of formats."""
    if not text:
        return text
    if (known := _KNOWN[0]) is not None:
        text = known.sub(SECRET, text)
    for pattern, replacement in _FORMATS:
        text = pattern.sub(replacement, text)
    if "'" in text or '"' in text:
        text = _QUOTED_KV.sub(_quoted, text)
    if "=" in text:
        text = _KV.sub(_kv, text)
        if "\n" in text:
            text = _LOCAL_LINE.sub(_local, text)
    return text


def _hidden(name: str, value: object) -> bool:
    """A value to hide for its name: any text or number (a numeric one-time code too); not None, an empty
    text or a yes / no flag, which say nothing about the secret itself."""
    return is_secret_name(name) and value not in (None, "") and not isinstance(value, bool)


def scrub_value(value: Any) -> Any:
    """`scrub` through dicts, lists and tuples; a value under a secret name becomes `[secret]` whatever it is
    (the frames of a JSON stack trace keep each variable in a dict under its name)."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, Mapping):
        return {
            k: SECRET if isinstance(k, str) and _hidden(k, v) else scrub_value(v) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [scrub_value(v) for v in value]
    return value


def redact(text: str) -> str:
    """Text for a place outside the log lines (a Phoenix span, an OpenTelemetry attribute): masked like the
    log lines (KX_LOG_MASK) and always scrubbed of secrets."""
    text = scrub(text)  # first: the mask would cut a token in two
    return mask_pii(text) if _STATE["mask"] else text


def mask_enabled() -> bool:
    return _STATE["mask"]


def _secret_processor(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key, value in list(event_dict.items()):
        if key == "exc_info":  # an exception object: its text is scrubbed once rendered (`_Scrubbed`)
            continue
        if _hidden(key, value):
            event_dict[key] = SECRET
        else:
            event_dict[key] = scrub_value(value)
    return event_dict


class _Scrubbed:
    """The final renderer, then `scrub` over the finished line: covers what no field-level step can see (a
    stack trace with its variables, the message of a library record, an exception's text)."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __call__(self, logger: Any, name: str, event_dict: MutableMapping[str, Any]) -> Any:
        out = self._inner(logger, name, event_dict)
        return scrub(out) if isinstance(out, str) else out


# never masked: hex and uuid ids hold digit runs the phone mask took for numbers (10 Dec: `trace_id
# 93642a42151f07*****16bc3fca83c7` no longer opened its trace in SigNoz); they are ids, not a buyer's details
_UNMASKED: Final = frozenset({"trace_id", "span_id", "request_id", "job_id", "run_id", "event_id", "user_id"})


def _mask_processor(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    if not _STATE["mask"]:  # KX_LOG_MASK=false: local tests only (production refuses it)
        return event_dict
    for key, value in list(event_dict.items()):
        if isinstance(value, str) and key not in _UNMASKED:
            event_dict[key] = mask_pii(value)
    return event_dict


def route_of(scope: Mapping[str, Any]) -> str:
    """The route template of a request (`/v1/deals/{deal_id}`), never the raw path, so ids and tokens stay out
    of the line. FastAPI keeps the template of the router a route was declared in (`/auth/login`) and drops
    the prefix it was included under (`/v1`, 10 Dec): the prefix is taken back from the raw path, whose
    segments line up one for one with the template's."""
    path = str(scope.get("path", ""))
    template = getattr(scope.get("route"), "path", None)
    if not isinstance(template, str):
        return path
    raw, tpl = path.rstrip("/").split("/"), template.rstrip("/").split("/")
    extra = len(raw) - len(tpl)
    if extra <= 0 or ":path}" in template:
        return template
    return "/" + "/".join(raw[1 : 1 + extra]) + (template if template != "/" else "")


def _trace_processor(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """The trace (and span) a log line belongs to, so SigNoz links logs and traces (live test 18 Nov: ERROR
    lines had an empty trace_id). The explicit context variable wins, else the current OpenTelemetry span."""
    if (tid := trace_id_var.get()) is not None:
        event_dict.setdefault("trace_id", tid)
        return event_dict
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event_dict.setdefault("trace_id", format(ctx.trace_id, "032x"))
        event_dict.setdefault("span_id", format(ctx.span_id, "016x"))
    return event_dict


def current_trace_id() -> str | None:
    """The trace the current code runs in (the explicit variable, else the OpenTelemetry span), for rows that
    should point at SigNoz (audit_events.trace_id)."""
    if (tid := trace_id_var.get()) is not None:
        return tid
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def _ids(ids: Mapping[str, object]) -> dict[str, str]:
    unknown = set(ids) - ID_KEYS
    if unknown:
        raise ValueError(f"unknown log id(s) {sorted(unknown)}; known: {sorted(ID_KEYS)}")
    return {k: str(v) for k, v in ids.items() if v is not None and v != ""}


def bind_ids(**ids: object) -> None:
    """Attach ids to every later log line of this task / request. A None value REMOVES that id (a mail poll
    handles several messages in one job: the second, from an unknown sender, must not keep the first one's
    deal). Use at an entry point; `bound_ids` when the ids must be removed again afterwards."""
    structlog.contextvars.bind_contextvars(**_ids(ids))
    if gone := [k for k, v in ids.items() if v is None or v == ""]:
        structlog.contextvars.unbind_contextvars(*gone)


@contextmanager
def bound_ids(**ids: object) -> Generator[None]:
    """`bind_ids` for a block: the earlier values come back on exit (a job inside a job keeps its own ids)."""
    with structlog.contextvars.bound_contextvars(**_ids(ids)):
        yield


def clear_ids() -> None:
    """Start a fresh story (a worker process runs many jobs one after another)."""
    structlog.contextvars.clear_contextvars()


def locals_enabled() -> bool:
    """KX_LOG_LOCALS: stack traces carry each frame's variables (the SigNoz forwarder follows it too)."""
    return _STATE["locals"]


def content_enabled() -> bool:
    return _STATE["content"]


def content(**texts: object) -> dict[str, str]:
    """Message texts and AI answers for a log line, only when content logging is on (KX_LOG_CONTENT: local
    debug runs and, since WP-G10, the server): masked when KX_LOG_MASK is on, cut at CONTENT_MAX_CHARS. Off
    (the default) it returns {}, so `log.info("x", **content(text=t))` writes no text field at all."""
    if not _STATE["content"]:
        return {}
    out: dict[str, str] = {}
    for key, value in texts.items():
        if value is None:
            continue
        text = value if isinstance(value, str) else str(value)
        text = mask_pii(text) if _STATE["mask"] else text
        out[key] = text if len(text) <= CONTENT_MAX_CHARS else text[:CONTENT_MAX_CHARS] + "…"
    return out


def safe_fields(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """The plain values of a before / after state, for `state.changed`. Without KX_LOG_CONTENT only the
    allow-listed keys (SAFE_STATE_KEYS); with it every field, figures included, because the reader must see
    exactly what changed (Hamthan, 9 Dec: no restriction in local tests, and the server shows the same,
    WP-G10). Logs are never AI input: the AI still never sees cost or the minimum price."""
    if not state:
        return {}
    return {
        k: v if isinstance(v, str | int | float | bool) or v is None else str(v)
        for k, v in state.items()
        if (_STATE["content"] or k in SAFE_STATE_KEYS) and not isinstance(v, Mapping | list | tuple | set)
    }


def _level_no(level: str) -> int:
    number = logging.getLevelNamesMapping().get(level.upper())
    if number is None:
        raise ValueError(f"unknown log level {level!r} (DEBUG, INFO, WARNING, ERROR)")
    return number


def check_debug_logging(core: CoreSettings) -> None:
    """WP-G10 (Hamthan, 9 Dec, SRS §22 changed, Arifa to approve): the server shows what a local debug run
    shows: message texts and every state field (KX_LOG_CONTENT), phones and e-mails as written
    (KX_LOG_MASK=false), each frame's variables in stack traces (KX_LOG_LOCALS); only secrets are hidden,
    by the scrubber that is always on. Production still refuses KX_LOG_SQL (SQL parameters hold password
    hashes, session and refresh-token values the scrubber cannot recognise), and refuses the detail switches
    when no secret value was registered: a broken secrets scan must not leak keys into the logs."""
    from kx.core.settings import Environment  # noqa: PLC0415 - kx.core.settings is imported by most of kx.core

    if core.env is not Environment.PRODUCTION:
        return
    if core.log_sql:
        raise RuntimeError(
            "KX_LOG_SQL: for local testing only (SQL parameters hold session values); unset it"
        )
    detail = {
        "KX_LOG_CONTENT": core.log_content,
        "KX_LOG_MASK=false": not core.log_mask,
        "KX_LOG_LOCALS": core.log_locals,
    }
    if (on := [k for k, v in detail.items() if v]) and not _SCANNED[0]:
        raise RuntimeError(
            f"{', '.join(on)}: no secret value was registered, so the logs could carry keys; "
            "register the settings' secrets first (arifaa_pack.secrets_scan)"
        )


def configure_from_settings(core: CoreSettings) -> None:
    """Every process (api, worker, beat, voice) sets its logging up here, from KX_LOG_* settings. The core
    settings' own secrets (DSN passwords, signing keys) are registered first (WP-G9); the app registers the
    rest (`arifaa_pack.secrets_scan`) before calling this."""
    register_secrets(secrets_of(core))
    check_debug_logging(core)
    configure_logging(
        core.log_level,
        core.log_json,
        log_content=core.log_content,
        log_sql=core.log_sql,
        mask=core.log_mask,
        locals_in_traces=core.log_locals,
    )


class _StdlibFormatter(structlog.stdlib.ProcessorFormatter):
    """Library records (Celery, uvicorn, SQLAlchemy, httpx ...) in the same shape as our own lines: time,
    level, logger name, ids, stack trace (found 8 Dec: "Task kx.run_job raised unexpected" printed as a bare
    sentence, without a level, so a crash did not look like one). Celery's copy of our own stdout
    (`celery.redirected`) is already a finished line: it passes unchanged, but scrubbed (anything else a
    worker prints to stdout / stderr comes this way too: a library's print, a thread's traceback)."""

    def format(self, record: logging.LogRecord) -> str:
        if record.name == "celery.redirected":
            return scrub(record.getMessage())
        return super().format(record)


def _traceback_with_locals(sio: Any, exc_info: Any) -> None:
    """A plain-text stack trace with each frame's variables under it (KX_LOG_LOCALS, local tests). Python's
    own format: no box-drawing characters, so a Windows terminal run (cp1252) can print it too."""
    import traceback  # noqa: PLC0415

    exc = exc_info[1]
    trace_text = "".join(traceback.TracebackException.from_exception(exc, capture_locals=True).format())
    sio.write("\n" + trace_text)


def _renderer(json: bool, locals_in_traces: bool) -> list[Any]:
    """The last processors: JSON (server) or readable lines (local debug). Colours only on a real terminal,
    so `docker logs` and saved files stay plain text; the level stays readable in brackets either way."""
    if json:
        # each variable cut at 200 characters, 20 per frame: one stack trace stays within SigNoz's attribute
        # size, and the value that broke it is still readable
        tracebacks = structlog.processors.ExceptionRenderer(
            structlog.tracebacks.ExceptionDictTransformer(
                show_locals=locals_in_traces, locals_max_string=200, locals_max_length=20
            )
        )
        # the frames' variables are a dict per frame: hidden by name, then the finished line once more
        return [tracebacks, _secret_processor, _Scrubbed(structlog.processors.JSONRenderer())]
    formatter: Any = _traceback_with_locals if locals_in_traces else structlog.dev.plain_traceback
    console = structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty(), exception_formatter=formatter)
    return [_Scrubbed(console)]


def _stdout_handler(json: bool, locals_in_traces: bool, number: int) -> None:
    """One handler on the root logger for library records (replaced, never stacked, on a second call)."""
    root = logging.getLogger()
    for old in [h for h in root.handlers if getattr(h, "_kx", False)]:
        root.removeHandler(old)
    handler = logging.StreamHandler(sys.stdout)
    handler._kx = True  # type: ignore[attr-defined]
    handler.setFormatter(
        _StdlibFormatter(
            foreign_pre_chain=[
                structlog.contextvars.merge_contextvars,
                structlog.stdlib.add_log_level,
                structlog.stdlib.add_logger_name,
                _why_processor,  # a library's crash says its cause and the fix too (10 Dec)
                _trace_processor,
                _secret_processor,  # before the mask, which would cut a token in two
                _mask_processor,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
            ],
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                *_renderer(json, locals_in_traces),
            ],
        )
    )
    root.addHandler(handler)
    root.setLevel(max(logging.INFO, number))


# ------------------------------------------------------------- WP-G11 (9 Dec): DEBUG at runtime, no restart
# The server writes INFO (one line per business step). To see every step of one deal, or of everything, an
# admin opens a DEBUG window for a limited time (`kx log debug`, or the admin API); the app keeps this copy in
# step with Redis every 15 s (arifaa_pack.logswitch). Our structlog loggers always pass DEBUG on to the first
# processors, and `_debug_gate` drops a line below the configured level unless the window covers it.
_LEVEL: list[int] = [logging.INFO]
_WINDOW: dict[str, Any] = {"all_until": None, "deals": {}}
_METHOD_LEVEL: Final = {"exception": logging.ERROR, "warn": logging.WARNING, "fatal": logging.CRITICAL}


def set_debug_window(all_until: datetime | None, deals: Mapping[str, datetime] | None = None) -> None:
    """Open (or close, with None and no deals) the DEBUG window: for every line until `all_until`, and for the
    lines of each deal (`deal_ref`) until its own time. Times are aware (UTC)."""
    _WINDOW["all_until"] = all_until
    _WINDOW["deals"] = dict(deals or {})


def debug_window() -> tuple[datetime | None, dict[str, datetime]]:
    return _WINDOW["all_until"], dict(_WINDOW["deals"])


def _window_covers(event_dict: Mapping[str, Any]) -> bool:
    all_until: datetime | None = _WINDOW["all_until"]
    deals: dict[str, datetime] = _WINDOW["deals"]
    if all_until is None and not deals:
        return False
    now = datetime.now(UTC)
    if all_until is not None and now < all_until:
        return True
    until = deals.get(str(event_dict.get("deal_ref", "")))
    return until is not None and now < until


def _debug_gate(_: Any, method: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """Lines at or above the configured level pass; a DEBUG line passes only inside the DEBUG window (after
    `merge_contextvars`, so a line knows its deal)."""
    number = _METHOD_LEVEL.get(method) or logging.getLevelNamesMapping().get(method.upper(), logging.INFO)
    if number >= _LEVEL[0] or (number >= logging.DEBUG and _window_covers(event_dict)):
        return event_dict
    raise structlog.DropEvent


# ------------------------------------------------------- WP-G12 (9 Dec, #153): where and who on every line
_MODULE_ROOTS: Final = ("kx", "arifaa_pack")
_CALLSITE: Final = structlog.processors.CallsiteParameterAdder(
    {
        structlog.processors.CallsiteParameter.PATHNAME,
        structlog.processors.CallsiteParameter.FUNC_NAME,
        structlog.processors.CallsiteParameter.LINENO,
    },
    additional_ignores=["kx.core.logging"],
)


def module_of(path: str) -> str:
    """A source file as its dotted module (".../src/kx/agents/runtime/service.py" becomes
    kx.agents.runtime.service); a file outside our packages keeps its own name."""
    parts = path.replace("\\", "/").split("/")
    for i, part in enumerate(parts):
        if part in _MODULE_ROOTS:
            return ".".join([*parts[i:-1], parts[-1].removesuffix(".py")])
    return parts[-1].removesuffix(".py")


def _ours(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return any(p in _MODULE_ROOTS for p in parts) and "site-packages" not in parts


def raised_at(exc: BaseException) -> str | None:
    """Where an exception was raised: module:function:line of the `raise` (not of the handler that caught
    it). When that line is inside a library (httpx, SQLAlchemy ...), the last line of our own code on the way
    is added ("httpx._models:raise_for_status:829 via kx.automation.telegram.client:send:77")."""
    import traceback  # noqa: PLC0415

    frames = traceback.extract_tb(exc.__traceback__) if exc.__traceback__ else []
    if not frames:
        return None
    last = frames[-1]
    where = f"{module_of(last.filename)}:{last.name}:{last.lineno}"
    if not _ours(last.filename) and (mine := [f for f in frames if _ours(f.filename)]):
        where += f" via {module_of(mine[-1].filename)}:{mine[-1].name}:{mine[-1].lineno}"
    return where


def _where(logger: Any, method: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """`where=module:function:line` of the log call (our own lines; a library line has its logger name), and
    on a line that carries an exception `raised_at=`, `cause=` and `fix=` (kx.core.causes)."""
    _CALLSITE(logger, method, event_dict)
    path = event_dict.pop("pathname", None)
    func = event_dict.pop("func_name", None)
    line = event_dict.pop("lineno", None)
    if path:
        event_dict.setdefault("where", f"{module_of(str(path))}:{func}:{line}")
    return _why_processor(logger, method, event_dict)


def _why_processor(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """On a line that carries an exception (ours, or a library's such as uvicorn / Celery): `raised_at=`,
    and (10 Dec) `cause=` / `fix=` (kx.core.causes), unless the line set them itself."""
    exc = event_dict.get("exc_info")
    if exc is True:
        exc = sys.exc_info()[1]
    elif isinstance(exc, tuple):
        exc = exc[1]
    if isinstance(exc, BaseException):
        if at := raised_at(exc):
            event_dict.setdefault("raised_at", at)
        why = explain(exc)
        event_dict.setdefault("cause", why.cause)
        event_dict.setdefault("fix", why.fix)
    return event_dict


def _show_warning(  # noqa: PLR0917 - the signature of warnings.showwarning
    message: Warning | str,
    category: type[Warning],
    filename: str,
    lineno: int,
    file: Any = None,
    line: str | None = None,
) -> None:
    """A Python warning as one `python.warning` line: its kind, its text and where it was raised."""
    del file, line
    get_logger("py.warnings").warning(
        "python.warning",
        category=category.__name__,
        message=str(message)[:1000],
        raised_at=f"{filename}:{lineno}",
    )


def configure_logging(
    level: str = "INFO",
    json: bool = True,
    *,
    log_content: bool = False,
    log_sql: bool = False,
    mask: bool = True,
    locals_in_traces: bool = False,
) -> None:
    number = _level_no(level)
    _LEVEL[0] = number
    _STATE["content"] = log_content
    _STATE["mask"] = mask
    _STATE["locals"] = locals_in_traces
    # our own lines go through structlog at `level`; libraries (stdlib logging) never go below INFO, so DEBUG
    # means "every step of OUR code", not every socket read of every library
    _stdout_handler(json, locals_in_traces, number)
    # WP-G12: Python warnings (deprecations, runtime warnings) as WARNING lines from `py.warnings`
    logging.captureWarnings(True)
    # WP-H5 (15 Dec): as a named event, never an anonymous "<sys>:0: SAWarning: ..." line in SigNoz
    warnings.showwarning = _show_warning
    # httpx logs every request's full URL at INFO, and some vendor URLs carry the credential itself (the
    # Telegram Bot API puts the bot token in the path, #116): only its warnings and errors reach the logs
    for chatty in ("httpx", "httpcore"):
        logging.getLogger(chatty).setLevel(max(logging.WARNING, number))
    # our own http.request line replaces uvicorn's access line (same request, without ids or route)
    logging.getLogger("uvicorn.access").setLevel(max(logging.WARNING, number))
    # SQL statements with their parameters (buyer data): only when asked for (KX_LOG_SQL, local only)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if log_sql else max(logging.WARNING, number))
    # the SAME list object, filled in place: a logger cached on first use (cache_logger_on_first_use) keeps a
    # reference to the list it was built with, so a new list would leave it on the old processors
    processors = structlog.get_config()["processors"]
    processors[:] = [
        structlog.contextvars.merge_contextvars,
        _debug_gate,  # WP-G11: the configured level, or DEBUG inside the runtime window
        structlog.processors.add_log_level,
        _where,  # WP-G12: module:function:line, and where an exception was raised
        _trace_processor,
        # WP-G9: every environment, whatever the other switches say; before the mask, which would cut a token
        # in two (the digits of a Telegram bot id look like a phone number to it)
        _secret_processor,
        _mask_processor,
        # after the mask: an ISO time ("2026-11-17T13:19") looks like a phone number to it (found 17 Nov)
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        # tracebacks as data for JSON only: the console renderer formats them itself and crashed on the
        # list (every log.exception killed the request when KX_LOG_JSON=false; found 17 Nov). The local
        # variables of each frame only with KX_LOG_LOCALS (local tests): they hold job args, buyer texts and
        # the quote figures being computed (found 8 Dec: structlog shows them by default)
        *_renderer(json, locals_in_traces),
    ]
    structlog.configure(
        processors=processors,
        # DEBUG always reaches `_debug_gate`, which applies the level (a cached logger keeps this wrapper)
        wrapper_class=structlog.make_filtering_bound_logger(min(number, logging.DEBUG)),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(name)
    return logger
