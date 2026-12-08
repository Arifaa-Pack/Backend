"""Structured JSON logging with trace ids and PII masking (phones, emails) before logs leave the process.

8 Dec (WP-G1, local debug logging): every line carries the ids of the request, job, deal and message it
belongs to (`bind_ids` / `bound_ids`, merged by `merge_contextvars`), so a tester filters one deal in
`docker logs` or SigNoz and reads its whole story. Message texts and AI answers appear only when
`KX_LOG_CONTENT=true` (local testing; production refuses to start with it), masked and cut short (`content`).
Business state before / after a change is logged through an allow-list (`safe_fields`): cost, markup, the
minimum price and ladder steps never reach a log line.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Generator, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Final

import structlog
from opentelemetry import trace

if TYPE_CHECKING:
    from kx.core.settings import CoreSettings

trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)

CONTENT_MAX_CHARS: Final = 2000
_STATE: dict[str, bool] = {"content": False}
# the ids a log line can carry; any other name passed to bind_ids is refused (a typo would split a story)
ID_KEYS: Final = frozenset(
    {
        "request_id",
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


def _mask_processor(_: Any, __: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    for key, value in list(event_dict.items()):
        if isinstance(value, str):
            event_dict[key] = mask_pii(value)
    return event_dict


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


def content_enabled() -> bool:
    return _STATE["content"]


def content(**texts: object) -> dict[str, str]:
    """Message texts and AI answers for a log line, only when content logging is on (local testing): masked
    (phones, emails), cut at CONTENT_MAX_CHARS. Off (the default, and always in production) it returns {}, so
    `log.info("x", **content(text=t))` writes no text field at all."""
    if not _STATE["content"]:
        return {}
    out: dict[str, str] = {}
    for key, value in texts.items():
        if value is None:
            continue
        text = mask_pii(value if isinstance(value, str) else str(value))
        out[key] = text if len(text) <= CONTENT_MAX_CHARS else text[:CONTENT_MAX_CHARS] + "…"
    return out


def safe_fields(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """The allow-listed plain values of a before / after state (SAFE_STATE_KEYS), for `state.changed`."""
    if not state:
        return {}
    return {
        k: v if isinstance(v, str | int | float | bool) or v is None else str(v)
        for k, v in state.items()
        if k in SAFE_STATE_KEYS and not isinstance(v, Mapping | list | tuple | set)
    }


def _level_no(level: str) -> int:
    number = logging.getLevelNamesMapping().get(level.upper())
    if number is None:
        raise ValueError(f"unknown log level {level!r} (DEBUG, INFO, WARNING, ERROR)")
    return number


def check_debug_logging(core: CoreSettings) -> None:
    """Message texts (KX_LOG_CONTENT) and SQL with its parameters (KX_LOG_SQL) are for local testing only:
    they hold buyer data. Production refuses to start with either, like a placeholder letterhead."""
    from kx.core.settings import Environment  # noqa: PLC0415 - kx.core.settings is imported by most of kx.core

    if core.env is Environment.PRODUCTION and (core.log_content or core.log_sql):
        raise RuntimeError("KX_LOG_CONTENT / KX_LOG_SQL are for local testing only; unset them in production")


def configure_from_settings(core: CoreSettings) -> None:
    """Every process (api, worker, beat, voice) sets its logging up here, from KX_LOG_* settings."""
    check_debug_logging(core)
    configure_logging(core.log_level, core.log_json, log_content=core.log_content, log_sql=core.log_sql)


def configure_logging(
    level: str = "INFO", json: bool = True, *, log_content: bool = False, log_sql: bool = False
) -> None:
    number = _level_no(level)
    _STATE["content"] = log_content
    # our own lines go through structlog at `level`; libraries (stdlib logging) never go below INFO, so DEBUG
    # means "every step of OUR code", not every socket read of every library
    logging.basicConfig(stream=sys.stdout, level=max(logging.INFO, number), format="%(message)s")
    logging.getLogger().setLevel(max(logging.INFO, number))
    # httpx logs every request's full URL at INFO, and some vendor URLs carry the credential itself (the
    # Telegram Bot API puts the bot token in the path, #116): only its warnings and errors reach the logs
    for chatty in ("httpx", "httpcore"):
        logging.getLogger(chatty).setLevel(max(logging.WARNING, number))
    # SQL statements with their parameters (buyer data): only when asked for (KX_LOG_SQL, local only)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO if log_sql else max(logging.WARNING, number))
    # the SAME list object, filled in place: a logger cached on first use (cache_logger_on_first_use) keeps a
    # reference to the list it was built with, so a new list would leave it on the old processors
    processors = structlog.get_config()["processors"]
    processors[:] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        _trace_processor,
        _mask_processor,
        # after the mask: an ISO time ("2026-11-17T13:19") looks like a phone number to it (found 17 Nov)
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        # tracebacks as data for JSON only: the console renderer formats them itself and crashed on the
        # list (every log.exception killed the request when KX_LOG_JSON=false; found 17 Nov). Never the local
        # variables of each frame (structlog's default, found 8 Dec): they held job args, buyer texts and the
        # quote figures being computed, unmasked
        *(
            (_TRACEBACKS, structlog.processors.JSONRenderer())
            if json
            else (structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback),)
        ),
    ]
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(number),
        cache_logger_on_first_use=True,
    )


_TRACEBACKS: Final = structlog.processors.ExceptionRenderer(
    structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
)


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(name)
    return logger
