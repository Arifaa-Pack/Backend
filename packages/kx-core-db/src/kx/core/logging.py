"""Structured JSON logging with trace ids and PII masking (phones, emails) before logs leave the process.

8 Dec (WP-G1, local debug logging): every line carries the ids of the request, job, deal and message it
belongs to (`bind_ids` / `bound_ids`, merged by `merge_contextvars`), so a tester filters one deal in
`docker logs` or SigNoz and reads its whole story. Message texts and AI answers appear only when
`KX_LOG_CONTENT=true` (local testing; production refuses to start with it), masked and cut short (`content`).
Business state before / after a change is logged through an allow-list (`safe_fields`): cost, markup, the
minimum price and ladder steps never reach a server log line.

9 Dec (Hamthan: "no restriction in local tests; on the server only secrets are hidden"): the local switches
KX_LOG_CONTENT (texts, every state field), KX_LOG_MASK=false (phones / e-mails as written) and KX_LOG_LOCALS
(each frame's variables in stack traces); production refuses all of them. Library records (Celery, uvicorn,
SQLAlchemy) print in the same shape as ours, so every error and warning shows its level, time and ids.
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
_STATE: dict[str, bool] = {"content": False, "mask": True}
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
    if not _STATE["mask"]:  # KX_LOG_MASK=false: local tests only (production refuses it)
        return event_dict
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
        text = value if isinstance(value, str) else str(value)
        text = mask_pii(text) if _STATE["mask"] else text
        out[key] = text if len(text) <= CONTENT_MAX_CHARS else text[:CONTENT_MAX_CHARS] + "…"
    return out


def safe_fields(state: Mapping[str, Any] | None) -> dict[str, Any]:
    """The plain values of a before / after state, for `state.changed`. On the server only the allow-listed
    keys (SAFE_STATE_KEYS); in a local debug run (KX_LOG_CONTENT) every field, figures included, because the
    tester must see exactly what changed (Hamthan, 9 Dec: no restriction in local tests)."""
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
    """The local-test switches show buyer data in the logs: message texts (KX_LOG_CONTENT), SQL with its
    parameters (KX_LOG_SQL), unmasked phones and e-mails (KX_LOG_MASK=false), the variables of each frame
    of a stack trace (KX_LOG_LOCALS). Production refuses to start with any of them (like a placeholder
    letterhead)."""
    from kx.core.settings import Environment  # noqa: PLC0415 - kx.core.settings is imported by most of kx.core

    local_only = {
        "KX_LOG_CONTENT": core.log_content,
        "KX_LOG_SQL": core.log_sql,
        "KX_LOG_MASK=false": not core.log_mask,
        "KX_LOG_LOCALS": core.log_locals,
    }
    if core.env is Environment.PRODUCTION and (on := [k for k, v in local_only.items() if v]):
        raise RuntimeError(f"{', '.join(on)}: for local testing only; unset them in production")


def configure_from_settings(core: CoreSettings) -> None:
    """Every process (api, worker, beat, voice) sets its logging up here, from KX_LOG_* settings."""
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
    (`celery.redirected`) is already a finished line: it passes unchanged."""

    def format(self, record: logging.LogRecord) -> str:
        if record.name == "celery.redirected":
            return record.getMessage()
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
        tracebacks = structlog.processors.ExceptionRenderer(
            structlog.tracebacks.ExceptionDictTransformer(show_locals=locals_in_traces)
        )
        return [tracebacks, structlog.processors.JSONRenderer()]
    formatter: Any = _traceback_with_locals if locals_in_traces else structlog.dev.plain_traceback
    return [structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty(), exception_formatter=formatter)]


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
                _trace_processor,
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
    _STATE["content"] = log_content
    _STATE["mask"] = mask
    # our own lines go through structlog at `level`; libraries (stdlib logging) never go below INFO, so DEBUG
    # means "every step of OUR code", not every socket read of every library
    _stdout_handler(json, locals_in_traces, number)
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
        structlog.processors.add_log_level,
        _trace_processor,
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
        wrapper_class=structlog.make_filtering_bound_logger(number),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.typing.FilteringBoundLogger:
    logger: structlog.typing.FilteringBoundLogger = structlog.get_logger(name)
    return logger
