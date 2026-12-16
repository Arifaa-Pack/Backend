"""Monitoring wiring (16 Nov, D46): OpenTelemetry → SigNoz on our server, UptimeRobot from outside.

* **Metrics, traces and logs:** `init_telemetry(component)` installs the OpenTelemetry SDK meter, tracer and
  logger providers with the OTLP/HTTP exporter (`KX_APP_OTLP_ENDPOINT`, e.g. http://signoz-otel-collector:4318).
  The platform writes metrics through the API only (`kx.core.metrics`). No-op without an endpoint.
* **Traces (17 Nov):** HTTP spans for every API route except the health checks (`instrument_api`) and Celery
  spans for publishing and running jobs (`instrument_celery`), so one trace follows a buyer's message from the
  webhook through the job to the reply.
* **Logs (17 Nov):** app logs stay PII-masked JSON on stdout (`kx.core.logging`) and are ALSO sent to SigNoz,
  after masking, with the trace id of the request or job they belong to; library warnings and errors (uvicorn,
  Celery, SQLAlchemy) go the same way. Host and container metrics and the other containers' logs are
  collected by the SigNoz collector itself (`infra/server/signoz/`).
* **AI audit trail** (Phoenix or Langfuse) has its own exporter in `kx.agents.tracing`.
* **Beat heartbeat:** every 30 s a worker writes the time and the queue lag to Redis; `GET /healthz/beat`
  answers 503 when the last beat is older than 2 minutes or the lag is too long, and UptimeRobot alerts on it.
  A fresh beat proves Beat, the broker and a worker are all alive (Fallback plan, "Background jobs").
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Final

import structlog

from arifaa_pack.config import AppSettings
from kx.core.logging import get_logger
from kx.core.metrics import emit_metric

log = get_logger(__name__)

BEAT_STALE_SECONDS: Final = 120.0  # Fallback plan: Beat heartbeat missing 2 min = alert
_installed: dict[str, bool] = {}
# #154 (16 Dec): while the collector is unreachable the exporter retries every few seconds and logs each
# try ("Transient error ... retrying", "Failed to export batch"), which buried the real lines. One line per
# kind of message every 5 minutes says the same thing.
EXPORT_LOGGERS: Final = ("opentelemetry.exporter.otlp", "opentelemetry.sdk")
EXPORT_REPEAT_SECONDS: Final = 300.0


class OncePerWindow(logging.Filter):
    """Lets a message through once per window per (logger, first 60 characters): an outage shows as one line
    at its start and one every few minutes while it lasts, never hundreds."""

    def __init__(self, window_s: float = EXPORT_REPEAT_SECONDS, clock: Any = time.monotonic) -> None:
        super().__init__()
        self._window = window_s
        self._clock = clock
        self._last: dict[tuple[str, str], float] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        key = (record.name, str(record.msg)[:60])
        now = self._clock()
        last = self._last.get(key)
        if last is not None and now - last < self._window:
            return False
        self._last[key] = now
        return True


def quiet_export_retries() -> None:
    """Install `OncePerWindow` on the exporter's own loggers (idempotent)."""
    for name in EXPORT_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(f, OncePerWindow) for f in logger.filters):
            logger.addFilter(OncePerWindow())


def init_telemetry(s: AppSettings, *, component: str, company: str, environment: str) -> bool:
    """Install the OTel SDK providers once per process. Returns False (and does nothing) without an
    endpoint."""
    if not s.otlp_endpoint or _installed.get("done"):
        return False
    from opentelemetry import metrics, trace  # noqa: PLC0415
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter  # noqa: PLC0415
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter  # noqa: PLC0415
    from opentelemetry.sdk.metrics import MeterProvider  # noqa: PLC0415
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader  # noqa: PLC0415
    from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
    from opentelemetry.sdk.trace import TracerProvider  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: PLC0415

    base = s.otlp_endpoint.rstrip("/")
    resource = Resource.create(
        {
            "service.name": f"kx-{component}",
            "service.namespace": company,  # one SigNoz, many projects later (docs/MULTI_PROJECT.md)
            "deployment.environment": environment,
        }
    )
    reader = PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics"), 30_000)
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
    tracer = TracerProvider(resource=resource)
    tracer.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces")))
    trace.set_tracer_provider(tracer)
    _install_logs(base, resource, s.otlp_library_log_level)
    quiet_export_retries()
    _installed["done"] = True
    log.info("telemetry.installed", component=component, endpoint=base)
    return True


def installed() -> bool:
    return bool(_installed.get("done"))


_SEVERITY: Final = {
    "debug": 5,
    "info": 9,
    "warning": 13,
    "warn": 13,
    "error": 17,
    "critical": 21,
    "exception": 17,
}
_SKIP_KEYS: Final = frozenset({"event", "level", "timestamp"})
_EXC_KEYS: Final = frozenset({"exc_info", "exception"})
_MAX_STACK: Final = 8000
# not repeated in the readable body: SigNoz shows them in their own columns and links the trace with them
_NOT_IN_BODY: Final = frozenset({"trace_id", "span_id"})
_MAX_BODY: Final = 8000


def _body_value(value: Any) -> str:
    text = str(value)
    if text == "" or any(c in text for c in ' "=\n\t'):
        return json.dumps(text, ensure_ascii=False)
    return text


def body_line(event: str, attrs: dict[str, Any]) -> str:
    """The line SigNoz lists (10 Dec, Hamthan: "like docker logs"): the event name, then every field as
    key=value in the order it was logged, then the error type and message when there is one. Each field is
    also an attribute, so filters (`event = 'http.refused'`, `status = 401`) still work."""
    parts = [event]
    parts += [f"{k}={_body_value(v)}" for k, v in attrs.items() if k not in _NOT_IN_BODY and "." not in k]
    if (kind := attrs.get("exception.type")) is not None:
        parts.append(f"| {kind}: {attrs.get('exception.message', '')}")
    return " ".join(parts)[:_MAX_BODY]


def _frame_lines(frame: dict[str, Any]) -> list[str]:
    lines = [f'File "{frame.get("filename")}", line {frame.get("lineno")}, in {frame.get("name")}']
    variables = frame.get("locals")
    if isinstance(variables, dict):
        lines.extend(f"    {name} = {value}" for name, value in variables.items())
    return lines


def _exception_attrs(event: Any) -> dict[str, str]:
    """`log.exception(...)` / `exc_info=True` as the OpenTelemetry exception.* attributes, so SigNoz shows the
    error type and stack trace (found 17 Nov: only `exc_info=True` arrived). Masked like the rest of the line
    (KX_LOG_MASK), with each frame's variables when KX_LOG_LOCALS is on (WP-G10), and always scrubbed of
    secrets (WP-G9). Console logs carry `exc_info`; JSON logs carry the `exception` list of
    `dict_tracebacks`."""
    import sys  # noqa: PLC0415
    import traceback  # noqa: PLC0415

    from kx.core.logging import locals_enabled, redact  # noqa: PLC0415

    exc = event.get("exc_info")
    if exc is True:
        exc = sys.exc_info()[1]
    elif isinstance(exc, tuple):
        exc = exc[1]
    if isinstance(exc, BaseException):
        trace = traceback.TracebackException.from_exception(exc, capture_locals=locals_enabled())
        stack = "".join(trace.format())
        kind, message = type(exc).__qualname__, str(exc)
    elif isinstance(dicts := event.get("exception"), list) and dicts and isinstance(dicts[-1], dict):
        last = dicts[-1]
        kind, message = str(last.get("exc_type", "")), str(last.get("exc_value", ""))
        stack = "\n".join(line for d in dicts for f in d.get("frames", ()) for line in _frame_lines(f))
    else:
        return {}
    return {
        "exception.type": kind,
        "exception.message": redact(message)[:_MAX_STACK],
        "exception.stacktrace": redact(stack)[-_MAX_STACK:],
    }


class _LibraryBody(logging.Formatter):
    """A library record's message for SigNoz: masked like ours (KX_LOG_MASK) and scrubbed of secrets (WP-G9);
    the stack trace goes into the exception.* attributes, not the body."""

    def format(self, record: logging.LogRecord) -> str:
        from kx.core.logging import redact  # noqa: PLC0415

        return redact(record.getMessage())


def _clean_attr(value: Any, redact: Any) -> Any:
    """One attribute of a library record: text redacted; a nested value (Celery's `data` dict holds the
    exception, the traceback and the task's args) scrubbed field by field, then sent as redacted text, since
    the collector's second layer only rewrites top-level text (review 9 Dec)."""
    from kx.core.logging import scrub_value  # noqa: PLC0415

    if isinstance(value, str):
        return redact(value)
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact(str(scrub_value(value)))


def _scrubbed_handler(base: type[Any]) -> type[Any]:
    """The OpenTelemetry logging handler with every attribute of a library record (its stack trace too)
    scrubbed of secrets before it leaves the process (WP-G9)."""
    from kx.core.causes import with_why  # noqa: PLC0415
    from kx.core.logging import redact  # noqa: PLC0415

    class Scrubbed(base):  # type: ignore[misc]
        @staticmethod
        def _get_attributes(record: logging.LogRecord) -> Any:
            attrs = dict(base._get_attributes(record) or {})
            if record.exc_info and isinstance(record.exc_info[1], BaseException):  # 10 Dec: why, and the fix
                attrs.update(with_why({}, record.exc_info[1]))
            return {k: _clean_attr(v, redact) for k, v in attrs.items()}

    return Scrubbed


def _install_logs(base: str, resource: Any, library_level: str = "WARNING") -> None:
    """App logs (structlog) and library records from `library_level` up (stdlib logging; WARNING on the
    server, INFO in local debug runs, KX_APP_OTLP_LIBRARY_LOG_LEVEL) to SigNoz over OTLP/HTTP."""
    from opentelemetry import _logs  # noqa: PLC0415
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter  # noqa: PLC0415
    from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler  # noqa: PLC0415
    from opentelemetry.sdk._logs.export import BatchLogRecordProcessor  # noqa: PLC0415

    provider = LoggerProvider(resource=resource)
    provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{base}/v1/logs")))
    _logs.set_logger_provider(provider)
    level = logging.getLevelNamesMapping()[library_level.upper()]
    handler = _scrubbed_handler(LoggingHandler)(level=level, logger_provider=provider)
    handler.setFormatter(_LibraryBody())
    handler.addFilter(_library_record)
    logging.getLogger().addHandler(handler)
    # the same list object, changed in place: a logger cached before this point (cache_logger_on_first_use)
    # holds a reference to it, and with a copy its lines would never reach SigNoz
    processors = structlog.get_config()["processors"]
    # just before the JSON / console renderer, i.e. after the PII mask: stdout is unchanged
    processors.insert(len(processors) - 1, log_forwarder(provider.get_logger("kx")))
    structlog.configure(processors=processors)


def _library_record(record: logging.LogRecord) -> bool:
    """Forward library records, but not the exporter's own complaints (a loop when the collector is down) and
    not Celery's copy of stdout (`celery.redirected`: our structlog lines again, already forwarded)."""
    return not (record.name.startswith("opentelemetry") or record.name == "celery.redirected")


def log_forwarder(otel: Any) -> Any:
    """A structlog processor that also emits each (already masked and scrubbed) event as an OpenTelemetry log
    record. The current span's trace id is attached by the SDK, so SigNoz links the line to its request or
    job. A value that is not plain text (an object, a list) is scrubbed again once turned into text."""
    from opentelemetry import _logs  # noqa: PLC0415

    from kx.core.logging import scrub, scrub_value  # noqa: PLC0415

    def forward(_: Any, __: str, event: Any) -> Any:
        try:
            level = str(event.get("level", "info")).lower()
            attrs = {
                k: v if isinstance(v, str | int | float | bool) else scrub(str(scrub_value(v)))
                for k, v in event.items()
                if k not in _SKIP_KEYS and k not in _EXC_KEYS and v is not None
            }
            attrs.update(_exception_attrs(event))
            name = str(event.get("event", ""))
            otel.emit(
                severity_number=_logs.SeverityNumber(_SEVERITY.get(level, 9)),
                severity_text=level.upper(),
                body=body_line(name, attrs),
                attributes={"event": name, **attrs},
            )
        except Exception:  # noqa: S110 - never let telemetry break a log line (and never log from here: a loop)
            pass
        return event

    return forward


_URL_ATTRS: Final = ("http.url", "http.target", "url.full", "url.query", "url.path")


def _scrub_span_urls(span: Any, _scope: Any) -> None:
    """WP-G9: the request's URL on its SigNoz span without the signed tokens of unsubscribe links and webhook
    callbacks (`?t=`) or any other secret (the collector removes them a second time, WP-G13)."""
    from kx.core.logging import scrub  # noqa: PLC0415

    if span is None or not span.is_recording():
        return
    attrs = getattr(span, "attributes", None) or {}
    for key in _URL_ATTRS:
        value = attrs.get(key)
        if isinstance(value, str) and (clean := scrub(value)) != value:
            span.set_attribute(key, clean)


def instrument_api(app: Any) -> None:
    """HTTP server spans for the API (health checks excluded: UptimeRobot calls them every minute) and Celery
    producer spans, so a request and the job it starts share one trace."""
    if not installed():
        return
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor  # noqa: PLC0415

    FastAPIInstrumentor.instrument_app(app, excluded_urls="healthz", server_request_hook=_scrub_span_urls)
    instrument_celery()


def instrument_celery() -> None:
    """Celery spans: publishing (api, beat) and running (worker) `kx.run_job` / `kx.periodic`."""
    if not installed() or _installed.get("celery"):
        return
    from opentelemetry.instrumentation.celery import CeleryInstrumentor  # noqa: PLC0415

    CeleryInstrumentor().instrument()  # type: ignore[no-untyped-call]  # the package ships no annotations
    _installed["celery"] = True


def _beat_key(company: str) -> str:
    return f"kx:{company}:beat:last"


async def heartbeat(redis: Any, company: str, lag_seconds: float) -> None:
    """Beat's 30-second heartbeat, run on a worker: record it in Redis and publish `QueueLagSeconds`."""
    emit_metric("QueueLagSeconds", lag_seconds, company=company, unit="Seconds")
    try:
        await redis.hset(
            _beat_key(company), mapping={"at": f"{time.time():.3f}", "lag": f"{lag_seconds:.3f}"}
        )
    except Exception:
        log.warning(
            "heartbeat.redis_unavailable", exc_info=True
        )  # /healthz/beat goes stale: UptimeRobot alerts


async def beat_health(redis: Any, company: str, max_lag_seconds: float) -> tuple[bool, dict[str, float]]:
    """(healthy, detail) for `/healthz/beat`."""
    try:
        raw = await redis.hgetall(_beat_key(company))
    except Exception:
        return False, {}
    values = {(k.decode() if isinstance(k, bytes) else k): float(v) for k, v in raw.items()}
    age = time.time() - values.get("at", 0.0)
    lag = values.get("lag", 0.0)
    detail = {"age_seconds": round(age, 1), "lag_seconds": round(lag, 1)}
    return age <= BEAT_STALE_SECONDS and lag <= max_lag_seconds, detail
