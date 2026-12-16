"""WP-G1 (8 Dec): local debug logging. Every line carries the ids of its story; texts only with the content switch,
masked and cut; before / after state through an allow-list; production refuses the local-only switches."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import pytest
import structlog
from fastapi import Request  # #279 test: route annotations resolve at module level
from pydantic import BaseModel

from kx.core.logging import (
    CONTENT_MAX_CHARS,
    bind_ids,
    bound_ids,
    check_debug_logging,
    clear_ids,
    configure_logging,
    content,
    safe_fields,
)
from kx.core.settings import CoreSettings, Environment


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    clear_ids()
    yield
    clear_ids()
    configure_logging("INFO", json=True)  # content off again for the next test


def _last_line(capsys: pytest.CaptureFixture[str]) -> dict[str, object]:
    line: dict[str, object] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return line


def test_bound_ids_appear_on_every_line_and_go_away_after_the_block(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("DEBUG", json=True)
    deal = uuid.uuid4()
    bind_ids(job_id="j1", task="agents.event")
    with bound_ids(deal_ref=deal, message_ref=None):
        structlog.get_logger("t").debug("turn.routed", role="negotiation")
        line = _last_line(capsys)
    assert line["deal_ref"] == str(deal) and line["job_id"] == "j1" and line["task"] == "agents.event"
    assert "message_ref" not in line  # None is skipped, not written as null
    assert line["level"] == "debug"  # DEBUG lines of our own code are written at DEBUG
    structlog.get_logger("t").info("after")
    line = _last_line(capsys)
    assert "deal_ref" not in line and line["job_id"] == "j1"


def test_binding_none_removes_an_id(capsys: pytest.CaptureFixture[str]) -> None:
    """One mail poll job, two e-mails: the second (unknown sender, no deal) must not carry the first one's."""
    configure_logging("INFO", json=True)
    bind_ids(message_ref="m1", deal_ref="d1")
    bind_ids(message_ref="m2", deal_ref=None)
    structlog.get_logger("t").info("message.received")
    line = _last_line(capsys)
    assert line["message_ref"] == "m2" and "deal_ref" not in line


def test_an_unknown_id_name_is_refused() -> None:
    """A typo (deal_id vs deal_ref) would silently split one deal's story in two."""
    with pytest.raises(ValueError, match="deal_id"):
        bind_ids(deal_id="x")


def test_content_is_off_by_default_and_masked_and_cut_when_on() -> None:
    configure_logging("INFO", json=True)
    assert content(text="call me on +971501234567") == {}
    configure_logging("INFO", json=True, log_content=True)
    assert content(text="call me on +971501234567", reply=None) == {"text": "call me on +971*****67"}
    long = content(reply="a" * (CONTENT_MAX_CHARS + 50))["reply"]
    assert len(long) == CONTENT_MAX_CHARS + 1 and long.endswith("…")


def test_safe_fields_keep_state_and_drop_every_price_or_cost() -> None:
    before = {
        "stage": "negotiation",
        "ai_paused_reason": None,
        "unit_price": "12.50",
        "cost": 3,
        "markup_pct": 20,
        "min_price": "10",
        "ladder": [1, 2],
        "lines": [{"price": 1}],
        "status": "approved",
    }
    assert safe_fields(before) == {"stage": "negotiation", "ai_paused_reason": None, "status": "approved"}
    assert safe_fields(None) == {}


def test_libraries_stay_at_info_when_our_code_logs_at_debug() -> None:
    import logging

    configure_logging("debug", json=True)  # lower-case from an env file works too
    assert logging.getLogger().level == logging.INFO
    assert logging.getLogger("httpx").level == logging.WARNING  # the Telegram token sits in its URLs
    assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING
    configure_logging("DEBUG", json=True, log_sql=True)
    assert logging.getLogger("sqlalchemy.engine").level == logging.INFO
    with pytest.raises(ValueError, match="log level"):
        configure_logging("LOUD")


@pytest.mark.parametrize(
    ("switch", "value"), [("log_content", True), ("log_mask", False), ("log_locals", True)]
)
def test_production_allows_full_detail_once_secrets_are_registered(switch: str, value: bool) -> None:
    """WP-G10 (Hamthan, 9 Dec): the server shows what a local run shows, only secrets hidden. A broken secrets
    scan (nothing registered) must not leak: then production refuses the detail switches."""
    from kx.core.logging import forget_secrets, mark_secrets_scanned, register_secrets

    forget_secrets()
    try:
        check_debug_logging(CoreSettings(env=Environment.LOCAL, **{switch: value}))
        check_debug_logging(
            CoreSettings(env=Environment.PRODUCTION, log_level="DEBUG")
        )  # DEBUG alone is fine
        with pytest.raises(RuntimeError, match="no secret value was registered"):
            check_debug_logging(CoreSettings(env=Environment.PRODUCTION, **{switch: value}))
        register_secrets(["a-registered-secret"])  # a count is not enough: the full app scan must have run
        with pytest.raises(RuntimeError, match="no secret value was registered"):
            check_debug_logging(CoreSettings(env=Environment.PRODUCTION, **{switch: value}))
        mark_secrets_scanned()
        check_debug_logging(CoreSettings(env=Environment.PRODUCTION, **{switch: value}))
    finally:
        forget_secrets()


def test_production_still_refuses_sql_logging() -> None:
    """SQL parameters hold password hashes, session and refresh-token values the scrubber cannot know."""
    from kx.core.logging import register_secrets

    register_secrets(["a-registered-secret"])
    check_debug_logging(CoreSettings(env=Environment.LOCAL, log_sql=True))
    with pytest.raises(RuntimeError, match="KX_LOG_SQL"):
        check_debug_logging(CoreSettings(env=Environment.PRODUCTION, log_sql=True))


def test_configure_from_settings_registers_the_core_secrets_before_checking() -> None:
    from kx.core.logging import configure_from_settings, forget_secrets, mark_secrets_scanned, scrub

    forget_secrets()
    core = CoreSettings(
        env=Environment.PRODUCTION,
        log_content=True,
        log_mask=False,
        log_locals=True,
        crm_dsn="postgresql+asyncpg://crm_app:the-db-password@h:5432/crm",
    )
    with pytest.raises(RuntimeError, match="no secret value"):  # the app's scan did not run
        configure_from_settings(core)
    mark_secrets_scanned()
    configure_from_settings(core)  # the service token secret and the DSN password are registered first
    assert scrub("dsn the-db-password and dev-only-change-me") == "dsn [secret] and [secret]"
    forget_secrets()


def test_library_records_reach_signoz_from_the_configured_level(monkeypatch: pytest.MonkeyPatch) -> None:
    """WP-G2: KX_APP_OTLP_LIBRARY_LOG_LEVEL (WARNING on the server, INFO in local debug runs), and the forwarder
    goes into the SAME processor list, so loggers cached before telemetry starts still reach SigNoz."""
    import logging

    from opentelemetry.exporter.otlp.proto.http import _log_exporter
    from opentelemetry.sdk._logs import LoggingHandler
    from opentelemetry.sdk._logs.export import InMemoryLogExporter
    from opentelemetry.sdk.resources import Resource

    from arifaa_pack.telemetry import _install_logs

    monkeypatch.setattr(_log_exporter, "OTLPLogExporter", lambda **_: InMemoryLogExporter())
    configure_logging("INFO", json=True)
    processors = structlog.get_config()["processors"]
    count = len(processors)
    root = logging.getLogger()
    _install_logs("http://127.0.0.1:9", Resource.create({}), "INFO")
    try:
        (handler,) = [h for h in root.handlers if isinstance(h, LoggingHandler)]
        assert handler.level == logging.INFO
        assert structlog.get_config()["processors"] is processors and len(processors) == count + 1
    finally:
        for h in [h for h in root.handlers if isinstance(h, LoggingHandler)]:
            root.removeHandler(h)


@pytest.mark.parametrize(("level", "celery"), [("DEBUG", "INFO"), ("info", "INFO"), ("WARNING", "WARNING")])
def test_celery_follows_the_log_level_but_never_below_info(
    level: str, celery: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from arifaa_pack.cli import _celery_loglevel
    from kx.core.settings import get_settings

    monkeypatch.setenv("KX_LOG_LEVEL", level)
    get_settings.cache_clear()
    try:
        assert _celery_loglevel() == celery
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------- WP-G3: entry points and plumbing


class _QuoteBody(BaseModel):
    quantity: int


class _Store:
    """The three JobStore calls JobRunner makes, in memory."""

    def __init__(self, job: object) -> None:
        self.job = job
        self.status = "running"

    async def claim(self, _: object) -> object:
        return self.job

    async def fail(self, job: object, error: str, *, retry: bool, backoff_seconds: int = 6) -> str:
        self.status = "todo" if retry and not job.final_attempt else "failed"  # type: ignore[attr-defined]
        return self.status

    async def finish(self, _: object) -> None:
        self.status = "done"


def _job(attempts: int = 1, max_attempts: int = 5, **args: object) -> object:
    from datetime import UTC, datetime

    from kx.core.jobs import Job

    return Job(
        uuid.uuid4(), "agents.event", dict(args), None, None, datetime.now(UTC), attempts, max_attempts
    )


def test_ids_of_reads_the_deal_and_message_from_args_or_the_event() -> None:
    from kx.core.jobs import ids_of

    deal, message = str(uuid.uuid4()), str(uuid.uuid4())
    event = {
        "event_id": "e1",
        "event_type": "message.received.v1",
        "aggregate_type": "thread",
        "aggregate_id": "t1",
        "payload": {"deal_ref": deal, "message_ref": message, "text": "hi"},
    }
    assert ids_of({"event": event}) == {
        "event_type": "message.received.v1",
        "event_id": "e1",
        "deal_ref": deal,
        "message_ref": message,
    }
    assert ids_of({"inbound_id": message, "deal_id": deal}) == {"message_ref": message, "deal_ref": deal}
    staged = {**event, "aggregate_type": "deal", "aggregate_id": deal, "payload": {}}
    assert ids_of({"event": staged})["deal_ref"] == deal
    assert ids_of({"key": "mailbox"}) == {}


@pytest.mark.parametrize(
    ("attempts", "boom", "status", "event", "level"),
    [
        (1, None, "done", None, None),
        (1, "retry", "todo", "job.retry_later", "info"),
        (1, "crash", "todo", "job.retry", "warning"),
        (5, "crash", "failed", "job.failed_final", "error"),
    ],
)
async def test_every_job_line_carries_its_job_and_deal(
    attempts: int, boom: str | None, status: str, event: str | None, level: str | None
) -> None:
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from kx.core.jobs import JobRunner, JobSpec, RetryLater

    deal = str(uuid.uuid4())
    job = _job(attempts, deal_ref=deal)

    async def handler(_: object) -> None:
        structlog.get_logger("h").info("inside.handler")
        if boom == "retry":
            raise RetryLater("buyer not matched yet")
        if boom == "crash":
            raise ValueError("bad row")

    store = _Store(job)
    runner = JobRunner(store)  # type: ignore[arg-type]
    runner.register("agents.event", JobSpec(handler))
    configure_logging("DEBUG", json=True)
    with capture_logs(processors=[merge_contextvars]) as logs:
        assert await runner.run(job.id) == status  # type: ignore[attr-defined]
    inside = next(e for e in logs if e["event"] == "inside.handler")
    assert inside["deal_ref"] == deal and inside["task"] == "agents.event"
    outcome = [e for e in logs if e["event"].startswith("job.") and e["log_level"] != "debug"]
    if event is None:
        assert outcome == []  # a job that worked writes nothing above DEBUG
    else:
        (line,) = outcome
        assert (line["event"], line["log_level"], line["deal_ref"]) == (event, level, deal)
        assert line["error"] in ("buyer not matched yet", "bad row")  # 9 Dec: always the message
        assert line.get("exc_info") is (None if event == "job.retry_later" else True)  # and where it broke
    with capture_logs(processors=[merge_contextvars]) as after:
        structlog.get_logger("t").info("after")
    assert "deal_ref" not in after[0]  # nothing leaks past the job


@pytest.mark.parametrize("as_json", [True, False])
def test_stack_trace_variables_only_with_the_local_switch(
    as_json: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    """Found 8 Dec: structlog's JSON tracebacks listed every frame's locals (job args, buyer texts, quote
    figures) on the server too. Now only with KX_LOG_LOCALS (local tests), in both formats."""

    def price() -> None:
        unit_cost = "4.20"  # noqa: F841 - a local the trace may show
        raise ValueError("boom")

    for show in (False, True):
        configure_logging("INFO", json=as_json, locals_in_traces=show)
        try:
            price()
        except ValueError:
            structlog.get_logger("t").exception("job.failed_final")
        out = capsys.readouterr().out
        assert "boom" in out and ("unit_cost" in out) is show and ("4.20" in out) is show


def test_library_errors_print_like_ours_with_level_source_ids_and_trace(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Found 9 Dec: Celery's "Task ... raised unexpected" printed as a bare sentence (no level, no time), so
    a crash did not look like one. Celery's copy of our own lines (celery.redirected) passes unchanged."""
    import logging

    configure_logging("DEBUG", json=False)
    with bound_ids(deal_ref="d-1"):
        try:
            raise KeyError("unit_price")  # noqa: TRY301
        except KeyError:
            logging.getLogger("celery.app.trace").error("Task kx.run_job raised unexpected", exc_info=True)
    logging.getLogger("celery.redirected").warning("2026-12-09T10:00:00Z [info     ] our.line  x=1")
    out = capsys.readouterr().out
    crash, rest = out.split("Traceback", 1)
    assert "[error" in crash and "[celery.app.trace]" in crash and "deal_ref=d-1" in crash
    assert "KeyError: 'unit_price'" in rest
    assert out.rstrip().endswith("2026-12-09T10:00:00Z [info     ] our.line  x=1")
    assert "\x1b[" not in out  # no colour codes when the output is not a terminal (docker logs, files)


def test_the_detail_switches_show_everything_and_the_defaults_keep_the_mask(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Hamthan, 9 Dec: no restriction in local tests, and the server the same (WP-G10). Phones / e-mails as
    written (KX_LOG_MASK=false) and every state field (KX_LOG_CONTENT); without the switches the mask and the
    allow-list stay."""
    configure_logging("INFO", json=True)
    structlog.get_logger("t").info("x", phone="+971501234567")
    assert _last_line(capsys)["phone"] == "+971*****67"
    assert safe_fields({"stage": "a", "unit_price": "0.25"}) == {"stage": "a"}
    configure_logging("INFO", json=True, log_content=True, mask=False)
    structlog.get_logger("t").info("x", phone="+971501234567")
    assert _last_line(capsys)["phone"] == "+971501234567"
    assert content(text="mail a.b@x.ae") == {"text": "mail a.b@x.ae"}
    assert safe_fields({"stage": "a", "unit_price": "0.25"}) == {"stage": "a", "unit_price": "0.25"}


async def test_api_requests_get_an_id_and_one_line_and_refusals_say_why() -> None:
    import httpx
    from fastapi import FastAPI
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from arifaa_pack.accesslog import AccessLog
    from kx.core.errors import Conflict, install_problem_handlers

    app = FastAPI()
    install_problem_handlers(app)
    app.add_middleware(AccessLog)

    @app.post("/v1/deals/{deal_id}/quote")
    async def quote(deal_id: str, body: _QuoteBody) -> None:
        structlog.get_logger("h").info("inside.route")
        raise Conflict("needs approval 1 first", reason="approval_pending")

    configure_logging("INFO", json=True, log_content=True)
    transport = httpx.ASGITransport(app=app)
    with capture_logs(processors=[merge_contextvars]) as logs:
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            r = await c.post("/v1/deals/d-1/quote", json={"quantity": 5})
            bad = await c.post("/v1/deals/d-1/quote", json={"quantity": "many"})
            await c.get("/healthz")
    rid = r.headers["x-request-id"]
    by_event = {(e["event"], e.get("request_id")): e for e in logs}
    refused = by_event[("http.refused", rid)]
    assert (refused["status"], refused["reason"], refused["log_level"]) == (
        409,
        "approval_pending",
        "warning",
    )
    assert refused["route"] == "/v1/deals/{deal_id}/quote" and refused["detail"] == "needs approval 1 first"
    assert ("inside.route", rid) in by_event
    line = by_event[("http.request", rid)]
    assert (line["status"], line["route"], line["method"]) == (409, "/v1/deals/{deal_id}/quote", "POST")
    assert line["log_level"] == "warning"  # 10 Dec: every 4xx is a WARNING
    invalid = by_event[("http.invalid", bad.headers["x-request-id"])]
    assert invalid["fields"] == "quantity" and bad.status_code == 422 and invalid["log_level"] == "warning"
    assert not [e for e in logs if e.get("route") == "/healthz"]  # health checks are not logged


async def test_a_wrong_password_is_a_warning_and_the_route_keeps_its_v1_prefix() -> None:
    """10 Dec (Hamthan): `POST /v1/auth/login` with a wrong password logged INFO, and `route=/auth/login`
    because FastAPI drops the prefix a router is included under. Now WARNING, with the whole route."""
    import httpx
    from fastapi import APIRouter, FastAPI
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from arifaa_pack.accesslog import AccessLog
    from kx.core.errors import Unauthorized, install_problem_handlers

    auth = APIRouter(prefix="/auth")

    @auth.post("/login")
    async def login() -> None:
        raise Unauthorized("email or password is not correct")

    @auth.get("/ok/{user_id}")
    async def ok(user_id: str) -> dict[str, str]:
        return {"id": user_id}

    outer = APIRouter()
    outer.include_router(auth)
    app = FastAPI()
    install_problem_handlers(app)
    app.include_router(outer, prefix="/v1")
    app.add_middleware(AccessLog)
    configure_logging("INFO", json=True)
    with capture_logs(processors=[merge_contextvars]) as logs:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            assert (await c.post("/v1/auth/login")).status_code == 401
            assert (await c.get("/v1/auth/ok/u-42")).status_code == 200
    levels = {(e["event"], e["route"]): e["log_level"] for e in logs if "route" in e}
    assert levels == {
        ("http.refused", "/v1/auth/login"): "warning",
        ("http.request", "/v1/auth/login"): "warning",
        ("http.request", "/v1/auth/ok/{user_id}"): "info",  # the template, never the id
    }


def test_route_of_puts_the_prefix_back_and_never_the_raw_ids() -> None:
    from kx.core.logging import route_of

    class R:
        def __init__(self, path: str) -> None:
            self.path = path

    assert route_of({"path": "/v1/auth/login", "route": R("/auth/login")}) == "/v1/auth/login"
    assert route_of({"path": "/v1/deals/d-9/quote", "route": R("/deals/{deal_id}/quote")}) == (
        "/v1/deals/{deal_id}/quote"
    )
    assert route_of({"path": "/v1/x", "route": R("/v1/x")}) == "/v1/x"  # already whole
    assert route_of({"path": "/v1/", "route": R("/")}) == "/v1"
    assert route_of({"path": "/v1/files/a/b", "route": R("/files/{p:path}")}) == "/files/{p:path}"
    assert route_of({"path": "/nowhere"}) == "/nowhere"  # no route matched (404)


def test_the_phone_mask_never_cuts_an_id() -> None:
    """10 Dec: `trace_id 93642a42151f07*****16bc3fca83c7` - the mask took the digit run for a phone number,
    and SigNoz could no longer open the line's trace. Ids stay whole; a phone in the text is still masked."""
    configure_logging("INFO", json=True, mask=True)
    from kx.core.logging import _mask_processor

    ids = {
        "trace_id": "93642a42151f0712345616bc3fca83c7",
        "span_id": "83d3ec71234567890c",
        "request_id": "6dd1917654321073b708ffadf691",
        "job_id": "01931234567890ab",
    }
    out = _mask_processor(None, "info", {"event": "x", "to": "+971501234567", **ids})
    assert {k: out[k] for k in ids} == ids
    assert out["to"] != "+971501234567"


# ---------------------------------------------------------------- WP-G4a: automation


async def test_vendor_calls_are_logged_without_the_telegram_token_or_the_query() -> None:
    import httpx
    from structlog.testing import capture_logs

    from arifaa_pack.vendorlog import event_hooks

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if "sendMessage" in request.url.path else 403)

    configure_logging("DEBUG", json=True)
    transport = httpx.MockTransport(answer)
    with capture_logs() as logs:
        async with httpx.AsyncClient(transport=transport, event_hooks=event_hooks()) as c:
            await c.post("https://api.telegram.org/bot123456:SECRET-token/sendMessage?chat_id=9")
            await c.get("https://graph.facebook.com/v20.0/100/messages?access_token=SECRET")
    lines = [e for e in logs if e["event"] == "vendor.http"]
    assert [(e["log_level"], e["status"], e["path"]) for e in lines] == [
        ("debug", 200, "/bot***/sendMessage"),
        ("warning", 403, "/v20.0/100/messages"),
    ]
    assert "SECRET" not in str(logs)


# ---------------------------------------------------------------- WP-G4b: agents


async def test_every_model_call_writes_llm_done_with_tokens_and_the_answer_only_locally() -> None:
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    from structlog.testing import capture_logs

    from kx.agents.llm.service import LogCalls
    from kx.agents.roles.registry import ModelTier

    calls = LogCalls(ModelTier.SMART, "claude")
    run = uuid.uuid4()
    answer = AIMessage(
        "Our price is AED 0.25 per piece.",
        usage_metadata={"input_tokens": 1200, "output_tokens": 40, "total_tokens": 1240},
        response_metadata={"model_name": "claude-x", "stop_reason": "end_turn"},
    )
    for log_content in (False, True):
        configure_logging("DEBUG", json=True, log_content=log_content)
        with capture_logs() as logs:
            await calls.on_chat_model_start({}, [[HumanMessage("price for 5,000 pcs?")]], run_id=run)
            await calls.on_llm_end(LLMResult(generations=[[ChatGeneration(message=answer)]]), run_id=run)
        done = next(e for e in logs if e["event"] == "llm.done")
        assert (done["model"], done["tokens_in"], done["tokens_out"]) == ("claude-x", 1200, 40)
        assert ("answer" in done) is log_content


# ---------------------------------------------------------------- WP-G4c: CRM


async def test_every_crm_state_change_logs_its_deal_and_never_a_price() -> None:
    """A staff approval in the API has no deal bound: the line names the deal itself (from the timeline)."""
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from kx.crm._shared.journal import Actor, Timeline, record

    class Session:
        def __init__(self) -> None:
            self.rows: list[object] = []

        def add(self, row: object) -> None:
            self.rows.append(row)

    deal = uuid.uuid4()
    session = Session()
    configure_logging("INFO", json=True)
    with capture_logs(processors=[merge_contextvars]) as logs:
        await record(
            session,  # type: ignore[arg-type]
            Actor.system("approvals"),
            "quote.approved",
            "quote_version",
            uuid.uuid4(),
            before={"status": "pending_approval", "unit_price": "0.25", "min_price": "0.19"},
            after={"status": "approved", "unit_price": "0.25", "cost": "0.11"},
            timeline=Timeline(kind="approval", summary="Approval 1 given", deal_id=deal),
        )
    (line,) = logs
    assert line["event"] == "state.changed" and line["deal_ref"] == str(deal)
    assert line["changes"] == "status: pending_approval -> approved"
    assert "0.25" not in str(line) and "0.19" not in str(line) and "0.11" not in str(line)
    assert len(session.rows) == 2  # the audit row and the timeline row are still written


# ---------------------------------------------------------------- WP-G5: kx debug deal


def _facts(**kw: object) -> object:
    from datetime import UTC, datetime

    from arifaa_pack.debugstory import Facts

    return Facts(now=datetime(2026, 12, 8, 12, 0, tzinfo=UTC), **kw)  # type: ignore[arg-type]


def test_a_deal_with_nothing_open_waits_for_nothing() -> None:
    from arifaa_pack.debugstory import verdict

    assert verdict(_facts()) == []  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("facts", "says"),
    [
        ({"ai_paused_reason": "below_range"}, "The AI is paused (below_range)"),
        ({"takeovers": [{"channel": "email", "taken_at": None}]}, "email is taken over by a person"),
        (
            {
                "approvals": [
                    {"kind": "initial", "required_role": "sales", "submitted_at": None, "deadline_at": None}
                ]
            },
            "Approval 'initial' waits for the sales",
        ),
        ({"tasks": [{"kind": "below_range_review", "created_at": None}]}, "Open task 'below_range_review'"),
        ({"ai_enabled": False}, "switched off"),
        ({"opted_out_at": "set"}, "The buyer stopped all messages"),
    ],
)
def test_each_person_rule(facts: dict[str, object], says: str) -> None:
    from datetime import UTC, datetime

    from arifaa_pack.debugstory import verdict

    if facts.get("opted_out_at") == "set":
        facts = {"opted_out_at": datetime(2026, 12, 8, 9, 0, tzinfo=UTC)}
    (line,) = verdict(_facts(**facts))  # type: ignore[arg-type]
    assert says in line


def test_each_system_rule() -> None:
    from datetime import UTC, datetime, timedelta

    from arifaa_pack.debugstory import verdict

    now = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
    out = {"kind": "reply", "status": "queued", "not_before": now + timedelta(hours=9), "block_reason": None}
    blocked = {
        "kind": "quote",
        "status": "blocked",
        "not_before": None,
        "block_reason": "no_grant",
        "error": None,
    }
    jobs = [
        {"task": "agents.event", "status": "failed", "attempts": 5, "last_error": "ValueError: bad", "run_at": now},
        {"task": "automation.deliver", "status": "todo", "attempts": 0, "last_error": None,
         "run_at": now - timedelta(minutes=5)},
    ]  # fmt: skip
    lines = verdict(
        _facts(  # type: ignore[arg-type]
            outbound=[blocked, out],
            jobs=jobs,
            last_buyer_at=now - timedelta(minutes=3),
            runs=[{"started_at": now - timedelta(hours=1), "status": "ok", "error": None}],
        )
    )
    text = "\n".join(lines)
    assert "held until" in text and "not sent: blocked (no_grant)" in text
    assert "agents.event failed after 5 tries: ValueError: bad" in text
    assert "automation.deliver was due" in text and "has no AI run yet" in text
    handoff = verdict(_facts(runs=[{"started_at": now, "status": "handoff", "error": None}]))  # type: ignore[arg-type]
    assert handoff == ["The last AI run ended 'handoff': see turn.finished."]


def test_texts_follow_the_content_switch_in_production() -> None:
    from arifaa_pack.debugstory import check_texts_allowed

    check_texts_allowed(CoreSettings(env=Environment.LOCAL), texts=True)
    check_texts_allowed(CoreSettings(env=Environment.PRODUCTION), texts=False)
    check_texts_allowed(CoreSettings(env=Environment.PRODUCTION, log_content=True), texts=True)  # WP-G10
    with pytest.raises(SystemExit, match="refused in production"):
        check_texts_allowed(CoreSettings(env=Environment.PRODUCTION), texts=True)


# ---------------------------------------------------------------- WP-G11: the runtime DEBUG window


def test_the_debug_window_opens_debug_for_everything_or_one_deal_until_it_expires(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import UTC, datetime, timedelta

    from kx.core.logging import set_debug_window

    configure_logging("INFO", json=True)
    log = structlog.get_logger("t")
    try:
        with bound_ids(deal_ref="deal-a"):
            log.debug("turn.context")
        assert capsys.readouterr().out == ""  # INFO server: no DEBUG line
        soon = datetime.now(UTC) + timedelta(minutes=5)
        set_debug_window(None, {"deal-a": soon})
        for deal in ("deal-a", "deal-b"):
            with bound_ids(deal_ref=deal):
                log.debug("turn.context")
                log.info("turn.routed")
        lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
        assert [(x["event"], x["deal_ref"]) for x in lines] == [
            ("turn.context", "deal-a"),
            ("turn.routed", "deal-a"),
            ("turn.routed", "deal-b"),  # other deals stay at INFO
        ]
        set_debug_window(soon, {})
        log.debug("job.started")
        assert "job.started" in capsys.readouterr().out
        set_debug_window(datetime.now(UTC) - timedelta(seconds=1), {"deal-a": datetime.now(UTC)})
        with bound_ids(deal_ref="deal-a"):
            log.debug("turn.context")
        assert capsys.readouterr().out == ""  # expired: closed on its own
    finally:
        set_debug_window(None, {})


def test_window_rules_merge_cap_and_survive_a_broken_value() -> None:
    import uuid
    from datetime import UTC, datetime, timedelta

    from arifaa_pack.logswitch import MAX_MINUTES, Window, closed, opened

    now = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    deal = uuid.uuid4()
    w = opened(Window(), deal=deal, minutes=120, who="hamthan (admin)", now=now)
    w = opened(w, deal=None, minutes=30, who="hamthan (admin)", now=now)
    assert w.all_until == now + timedelta(minutes=30) and w.deals == {str(deal): now + timedelta(minutes=120)}
    assert Window.from_json(w.to_json()) == w
    assert "everything until" in w.describe() and str(deal) in w.describe()
    with pytest.raises(ValueError, match="4 hours"):
        opened(w, deal=None, minutes=MAX_MINUTES + 1, who="x", now=now)
    assert closed(w, deal=deal, who="x", now=now).deals == {}
    assert closed(w, deal=None, who="x", now=now).empty
    later = now + timedelta(minutes=60)
    assert w.live(later).all_until is None and str(deal) in w.live(later).deals
    assert Window.from_json(b"{not json").empty and Window.from_json(None).empty


def test_writing_the_window_stores_it_with_its_expiry_and_says_who(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import UTC, datetime

    from arifaa_pack.logswitch import Window, opened, read, redis_key, write
    from kx.core.logging import debug_window, set_debug_window

    class FakeRedis:
        def __init__(self) -> None:
            self.data: dict[str, tuple[str, int | None]] = {}

        def set(self, key: str, value: str, ex: int | None = None) -> None:
            self.data[key] = (value, ex)

        def get(self, key: str) -> str | None:
            return self.data.get(key, (None, None))[0]

        def delete(self, key: str) -> None:
            self.data.pop(key, None)

    configure_logging("INFO", json=True)
    r = FakeRedis()
    try:
        w = write(
            r, "pack", opened(Window(), deal=None, minutes=60, who="sara (md)"), scope="everything for 60 min"
        )
        _value, ttl = r.data[redis_key("pack")]
        assert ttl is not None and 3500 < ttl <= 3601 and read(r, "pack") == w
        assert debug_window()[0] is not None and debug_window()[0] > datetime.now(UTC)  # this process at once
        line = _last_line(capsys)
        assert (line["event"], line["level"], line["who"]) == ("logging.debug_window", "warning", "sara (md)")
        write(r, "pack", Window(set_by="sara (md)"), scope="closed everything")
        assert redis_key("pack") not in r.data and debug_window() == (None, {})
    finally:
        set_debug_window(None, {})


def test_kx_log_debug_needs_a_scope() -> None:
    from arifaa_pack.cli import main

    with pytest.raises(SystemExit, match="say what to open"):
        main(["log", "debug"])
    with pytest.raises(SystemExit, match="4 hours"):
        main(["log", "debug", "--all", "--minutes", "999"])


# ---------------------------------------------------------------- WP-G12 (#153): where and who on every line


def test_every_line_of_ours_says_where_it_was_written(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    structlog.get_logger("t").info("x")
    where = str(_last_line(capsys)["where"])
    assert where.startswith("test_logging_debug:test_every_line_of_ours_says_where_it_was_written:")


def test_module_names_and_raised_at_point_at_the_raise_and_our_last_line() -> None:
    from kx.core.logging import module_of, raised_at

    assert (
        module_of("/app/packages/kx-agent-framework/src/kx/agents/runtime/service.py")
        == "kx.agents.runtime.service"
    )
    assert module_of(r"C:\x\apps\arifaa-pack\src\arifaa_pack\cli.py") == "arifaa_pack.cli"

    def deep() -> None:
        raise KeyError("unit_price")

    try:
        deep()
    except KeyError as exc:
        at = raised_at(exc)
    assert at is not None and at.startswith("test_logging_debug:deep:")


def test_an_error_line_carries_raised_at(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)

    def handler() -> None:
        raise ValueError("bad row")

    try:
        handler()
    except ValueError:
        structlog.get_logger("t").exception("job.failed_final")
    line = _last_line(capsys)
    assert str(line["raised_at"]).startswith("test_logging_debug:handler:")


async def test_a_refusal_names_the_raise_and_a_staff_request_names_who() -> None:
    import httpx
    from fastapi import Depends, FastAPI
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from kx.core.auth import Principal, Role, _who
    from kx.core.errors import RuleViolation, install_problem_handlers

    app = FastAPI()
    install_problem_handlers(app)

    async def staff() -> Principal:
        return _who(Principal("u-sara", uuid.UUID(int=7), Role.SALES, mfa=True, is_human=True))

    def refuse() -> None:
        raise RuleViolation("no accepted quote")

    @app.post("/move")
    async def move(_: Principal = Depends(staff)) -> None:
        refuse()

    with capture_logs(processors=[merge_contextvars]) as logs:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            assert (await c.post("/move")).status_code == 422
    (line,) = [x for x in logs if x["event"] == "http.refused"]
    assert str(line["raised_at"]).startswith("test_logging_debug:refuse:")
    assert line["user_id"] == str(uuid.UUID(int=7)) and line["user_role"] == "sales"


def test_python_warnings_become_warning_lines(capsys: pytest.CaptureFixture[str]) -> None:
    import logging
    import warnings

    # pytest puts its own warning hook back after every test; start from a clean state so ours is installed
    logging.captureWarnings(False)
    configure_logging("INFO", json=True)
    try:  # the hook Python calls for a shown warning
        warnings.showwarning("datetime.utcnow() is deprecated", DeprecationWarning, "app.py", 12)
        line = _last_line(capsys)
        # WP-H5 (15 Dec): a named event with its kind and place, never an anonymous "<sys>:0: ..." line
        assert line["level"] == "warning" and line["event"] == "python.warning"
        assert "utcnow" in str(line["message"])
        assert line["category"] == "DeprecationWarning" and line["raised_at"] == "app.py:12"
    finally:
        logging.captureWarnings(False)


async def test_bodies_are_in_the_request_line_with_secrets_hidden_files_sized_and_big_ones_cut() -> None:
    """#279 (16 Dec, Hamthan): the request and the response body are on the `http.request` line; a password and
    a sign-in code never are; an uploaded file is its type and size; a body over 64 KB is cut with a note."""
    import httpx
    from fastapi import FastAPI
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from arifaa_pack.accesslog import BODY_MAX, AccessLog

    app = FastAPI()
    app.add_middleware(AccessLog)

    @app.post("/v1/auth/login/verify")
    async def verify(request: Request) -> dict[str, str]:
        await request.body()
        return {"access_token": "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJlLXZhbHVl", "role": "sales"}

    @app.post("/v1/price-list/import")
    async def upload(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    @app.post("/v1/notes")
    async def notes(request: Request) -> dict[str, int]:
        return {"bytes": len(await request.body())}

    configure_logging("INFO", json=True, log_content=True)
    transport = httpx.ASGITransport(app=app)
    with capture_logs(processors=[merge_contextvars]) as logs:
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            await c.post("/v1/auth/login/verify", json={"challenge_token": "abc12345xyz", "code": "123456"})
            await c.post(
                "/v1/price-list/import", content=b"PK\x03\x04" + b"x" * 5000, headers={"content-type": XLSX}
            )
            await c.post("/v1/notes", content="y" * (BODY_MAX + 10), headers={"content-type": "text/plain"})
    lines = {e["route"]: e for e in logs if e["event"] == "http.request"}
    login = lines["/v1/auth/login/verify"]
    assert login["request_body"]["code"] == "[secret]" and "123456" not in str(login)
    assert login["response_body"]["role"] == "sales"
    assert lines["/v1/price-list/import"]["request_body"] == {"file": XLSX, "bytes": 5004}
    assert lines["/v1/notes"]["request_body"].endswith(f"[cut: {BODY_MAX + 10:,} bytes in all]")


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
