"""WP-G1 (8 Dec): local debug logging. Every line carries the ids of its story; texts only with the content switch,
masked and cut; before / after state through an allow-list; production refuses the local-only switches."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import pytest
import structlog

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


@pytest.mark.parametrize("switch", ["log_content", "log_sql"])
def test_production_refuses_the_local_only_switches(switch: str) -> None:
    check_debug_logging(CoreSettings(env=Environment.LOCAL, **{switch: True}))
    check_debug_logging(CoreSettings(env=Environment.PRODUCTION, log_level="DEBUG"))  # DEBUG alone is fine
    with pytest.raises(RuntimeError, match="local testing only"):
        check_debug_logging(CoreSettings(env=Environment.PRODUCTION, **{switch: True}))


def test_library_records_reach_signoz_from_the_configured_level() -> None:
    """WP-G2: KX_APP_OTLP_LIBRARY_LOG_LEVEL (WARNING on the server, INFO in local debug runs), and the forwarder
    goes into the SAME processor list, so loggers cached before telemetry starts still reach SigNoz."""
    import logging

    from opentelemetry.sdk._logs import LoggingHandler
    from opentelemetry.sdk.resources import Resource

    from arifaa_pack.telemetry import _install_logs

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
