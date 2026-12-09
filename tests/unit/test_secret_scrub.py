"""WP-G9 (9 Dec): the server shows everything a local debug run shows, "only secrets hidden" (Hamthan). Every
layer of the scrubber, in every place a secret could leave the process: a log line (JSON and readable), a stack
trace with its variables, a library record, the SigNoz forwarder, a span URL and a Phoenix span."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import structlog
import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, SecretStr

from kx.core.logging import (
    SECRET,
    configure_logging,
    forget_secrets,
    is_secret_name,
    redact,
    register_secrets,
    scrub,
    scrub_value,
    secret_count,
    secrets_of,
)

BOT_TOKEN = "7712345678:AAHx9fakeTokenValueForTests_abcdefghij"
ANTHROPIC = "sk-ant-api03-FAKEfakeFAKEfakeFAKE-xyz"


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    forget_secrets()
    yield
    forget_secrets()
    configure_logging("INFO", json=True)


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (f"POST https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", "https://api.telegram.org/bot"),
        (f"key {ANTHROPIC} refused", "key "),
        ("gemini AIzaSyFAKEfakeFAKEfakeFAKEfakeFAKE123 quota", "gemini "),
        ("groq gsk_FAKEfakeFAKEfakeFAKEfake12 down", "groq "),
        ("telnyx KEY0123456789ABCDEF0123456789_AbCdEfGhIjKl x", "telnyx "),
        ("ses AKIAIOSFODNN7EXAMPLE y", "ses "),
        ("jwt eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.c2lnbmF0dXJlLXZhbHVl z", "jwt "),
        ("Authorization: Bearer eyJabc123.def-ghi_jkl", "Authorization: Bearer"),
        ("postgresql+asyncpg://crm_app:Sup3rS3cret@pgbouncer:6432/crm", "postgresql+asyncpg://crm_app:"),
        ("redis://:R3disPass@redis:6379/0", "redis://:"),
        (
            "https://pack.example/u/unsubscribe?t=abc123.sigsigsig&x=1",
            "https://pack.example/u/unsubscribe?t=",
        ),
        ("GET /webhooks/whatsapp?hub.verify_token=letmein123&hub.challenge=42", "hub.challenge=42"),
        ("-----BEGIN PRIVATE KEY-----\nMIIEvQ...\n-----END PRIVATE KEY----- tail", " tail"),
        ("cut -----BEGIN RSA PRIVATE KEY-----\nMIIEvQ", "cut "),
    ],
)
def test_each_credential_format_is_hidden_wherever_it_appears(text: str, kept: str) -> None:
    out = scrub(text)
    assert SECRET in out and kept in out
    for secret in ("AAHx9fake", "FAKEfake", "Sup3rS3cret", "R3disPass", "abc123.sig", "letmein123", "MIIEvQ"):
        assert secret not in out


def test_registered_values_are_hidden_also_inside_urls_and_short_ones_are_not_registered() -> None:
    added = register_secrets(["a-very-private-value/x", SecretStr("another-secret-1"), "dev", "12345678", ""])
    assert added == 2 and secret_count() == 3  # plus the URL-quoted form of the first
    out = scrub(
        "failed with a-very-private-value/x and a-very-private-value%2Fx and another-secret-1; dev ok"
    )
    assert out == "failed with [secret] and [secret] and [secret]; dev ok"


@pytest.mark.parametrize(
    "name",
    [
        "password",
        "api_key",
        "x-api-key",
        "bot_token",
        "webhook_secret",
        "Authorization",
        "otp",
        "mfa_code",
        "refresh_token",
        "private_key",
        "session",
        "cookie",
        "secret_access_key",
        "client_secret",
    ],
)
def test_secret_names(name: str) -> None:
    assert is_secret_name(name)


@pytest.mark.parametrize(
    "name",
    ["tokens_in", "token_count", "thread_key", "code", "deal_ref", "keys", "public", "session_id", "reason"],
)
def test_ordinary_names_stay_visible(name: str) -> None:
    assert not is_secret_name(name)


def test_values_under_secret_names_are_hidden_in_nested_data_but_flags_and_counts_stay() -> None:
    data = {
        "user": "sara",
        "password": "hunter22",
        "otp": 123456,
        "nested": [{"api_key": "x" * 9}],
        "ok": True,
        "tokens_in": 5120,
        "secret_set": True,
        "token": None,
    }
    assert scrub_value(data) == {
        "user": "sara",
        "password": SECRET,
        "otp": SECRET,
        "nested": [{"api_key": SECRET}],
        "ok": True,
        "tokens_in": 5120,
        "secret_set": True,
        "token": None,
    }


@pytest.mark.parametrize("as_json", [True, False])
def test_a_log_line_never_carries_a_secret(as_json: bool, capsys: pytest.CaptureFixture[str]) -> None:
    register_secrets(["registered-secret-value"])
    configure_logging("INFO", json=as_json, log_content=True, mask=False)
    structlog.get_logger("t").warning(
        "vendor.http",
        url=f"https://api.telegram.org/bot{BOT_TOKEN}/getMe",
        password="hunter22",
        detail="refused registered-secret-value",
        phone="+971501234567",
        tokens_in=12,
    )
    out = capsys.readouterr().out
    assert BOT_TOKEN not in out and "hunter22" not in out and "registered-secret-value" not in out
    assert "+971501234567" in out and "12" in out  # 9 Dec: the buyer's details stay; only secrets go


@pytest.mark.parametrize("as_json", [True, False])
def test_stack_trace_variables_hide_secrets_and_keep_the_rest(
    as_json: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    register_secrets(["registered-secret-value"])

    def send() -> None:
        api_key = "plain-key-value-123"  # noqa: F841 - a local the trace shows
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"  # noqa: F841
        held = "registered-secret-value"  # noqa: F841
        chat_id = "558812934"  # noqa: F841
        raise RuntimeError("401 Unauthorized")

    configure_logging("INFO", json=as_json, locals_in_traces=True)
    try:
        send()
    except RuntimeError:
        structlog.get_logger("t").exception("job.failed_final")
    out = capsys.readouterr().out
    assert "plain-key-value-123" not in out and BOT_TOKEN not in out and "registered-secret-value" not in out
    assert "558812934" in out and "401 Unauthorized" in out and "api_key" in out


def test_library_records_are_scrubbed_too(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    logging.getLogger("httpx").warning("HTTP Request: POST https://api.telegram.org/bot%s/x 401", BOT_TOKEN)
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert BOT_TOKEN not in line["event"] and SECRET in line["event"]


def test_signoz_forwarder_and_exception_attributes_are_scrubbed(monkeypatch: pytest.MonkeyPatch) -> None:
    from arifaa_pack.telemetry import _exception_attrs, log_forwarder

    sent: list[dict[str, Any]] = []

    class Otel:
        def emit(self, **kw: Any) -> None:
            sent.append(kw)

    configure_logging("INFO", json=False, locals_in_traces=True)
    try:
        token = BOT_TOKEN  # noqa: F841 - a local the stack trace shows
        raise ValueError(f"bad {ANTHROPIC}")  # noqa: TRY301
    except ValueError as exc:
        attrs = _exception_attrs({"exc_info": exc})
    assert ANTHROPIC not in attrs["exception.message"] and BOT_TOKEN not in attrs["exception.stacktrace"]
    assert "token = [secret]" in attrs["exception.stacktrace"]
    log_forwarder(Otel())(None, "info", {"event": "x", "level": "info", "obj": {"api_key": "x" * 12}, "n": 1})
    assert "xxxxxxxxxxxx" not in str(sent[0]["attributes"]["obj"])


def test_span_urls_lose_their_tokens() -> None:
    from arifaa_pack.telemetry import _scrub_span_urls

    class Span:
        def __init__(self) -> None:
            self.attributes = {"http.url": "https://x/u/unsubscribe?t=abc.def", "http.target": "/healthz"}

        def is_recording(self) -> bool:
            return True

        def set_attribute(self, key: str, value: str) -> None:
            self.attributes[key] = value

    span = Span()
    _scrub_span_urls(span, None)
    assert span.attributes == {"http.url": "https://x/u/unsubscribe?t=[secret]", "http.target": "/healthz"}


def test_phoenix_text_follows_the_mask_switch_and_is_always_scrubbed() -> None:
    configure_logging("INFO", json=True)
    assert redact(f"+971501234567 {ANTHROPIC}") == "+971*****67 [secret]"
    configure_logging("INFO", json=True, mask=False)
    assert redact(f"+971501234567 {ANTHROPIC}") == "+971501234567 [secret]"


def test_settings_secrets_are_found_in_nested_groups_dsns_and_env() -> None:
    from arifaa_pack.secrets_scan import env_secrets

    class Group(BaseModel):
        bot_token: SecretStr = SecretStr("group-token-value")
        name: str = "visible"

    class Settings(BaseModel):
        dsn: str = "postgresql://u:dsn-password@h/db"
        api_key: str = "plain-api-key-value"
        group: Group = Group()
        empty: SecretStr = SecretStr("")

    assert sorted(secrets_of(Settings())) == ["dsn-password", "group-token-value", "plain-api-key-value"]
    env = {
        "KX_APP_ANTHROPIC_API_KEY": "k1-value-xx",
        "KX_JWT_KEY_ID": "kx-dev-1",
        "KX_CRM_DSN": "postgresql://a:pw-in-dsn@h/d",
        "KX_LOG_LEVEL": "INFO",
        "KX_AUTO_TELEGRAM__BOT_TOKEN": BOT_TOKEN,
    }
    assert sorted(env_secrets(env)) == sorted(["k1-value-xx", "pw-in-dsn", BOT_TOKEN])


# ---------------------------------------------------------------- WP-G13: the SigNoz collector's second layer

_COLLECTOR = Path(__file__).parents[2] / "infra/server/signoz/otel-collector-config.yaml"
_OTTL = re.compile(r'replace_(?:all_)?patterns?\((?:attributes, "value"|body), "(.*)", "(.*)"\)')


def _collector() -> dict[str, Any]:
    config: dict[str, Any] = yaml.safe_load(_COLLECTOR.read_text(encoding="utf-8"))
    return config


def _collector_rules() -> list[tuple[str, str]]:
    """The collector's OTTL rules as (regex, replacement), unescaped the way the collector reads them."""
    rules = []
    for group in _collector()["processors"]["transform/kx_secrets"]["log_statements"]:
        for statement in group["statements"]:
            m = _OTTL.fullmatch(statement)
            assert m, statement
            pattern = m.group(1).replace("\\\\", "\\")
            replacement = m.group(2).replace("$" + "${1}", r"\1")
            rules.append((pattern, replacement))
    return rules


def test_the_collector_hides_the_same_formats_as_the_app() -> None:
    rules = _collector_rules()
    assert len(rules) == 26  # 13 formats, on the attributes and on the body
    for pipeline in ("traces", "logs", "logs/containers"):
        assert "transform/kx_secrets" in _collector()["service"]["pipelines"][pipeline]["processors"]
    samples = [
        f"POST https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        f"key {ANTHROPIC}",
        "AIzaSyFAKEfakeFAKEfakeFAKEfakeFAKE123",
        "Authorization: Bearer eyJabc123.def-ghi_jkl",
        "postgresql+asyncpg://crm_app:Sup3rS3cret@pgbouncer:6432/crm",
        "https://pack.example/u/unsubscribe?t=abc123.sigsigsig&x=1",
        "/webhooks/whatsapp?hub.verify_token=letmein123&hub.challenge=42",
        "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyIn0.c2lnbmF0dXJlLXZhbHVl",
    ]
    for text in samples:
        for rule_set in (rules[:13], rules[13:]):  # the attribute rules and the body rules alike
            out = text
            for pattern, replacement in rule_set:
                out = re.sub(pattern, replacement, out)
            assert "[secret]" in out, text
            for secret in ("AAHx9fake", "FAKEfake", "Sup3rS3cret", "abc123.sig", "letmein123", "c2lnbmF0"):
                assert secret not in out, out
    assert re.sub(rules[12][0], rules[12][1], samples[6]).endswith("&hub.challenge=42")
    for plain in ("We need basic packaging for 5000 cartons", "Basic information about the coil"):
        out = plain
        for pattern, replacement in rules:
            out = re.sub(pattern, replacement, out)
        assert out == plain  # review 9 Dec: ordinary words after "basic" stay
    signed = "GET /v1/content/site?locale=en&preview=eyJwIjoiZHJhZnQifQ." + "c1" * 32
    out = signed
    for pattern, replacement in rules[:13]:
        out = re.sub(pattern, replacement, out)
    assert "eyJwIjoi" not in out and "locale=en" in out


# ---------------------------------------------------------------- review 9 Dec: the gaps three reviewers found


@pytest.mark.parametrize(
    "text",
    [
        "LoginIn(email='a@b.c', password='hunter2xyz!')",
        "Pair(refresh_token='opaqueRefreshTok_abcdef123', expires=3600)",
        "{'x-api-key': 'whatsappEAAGabcdef', 'name': 'sara'}",
        '{"client_secret": "s3cr3t-value-x", "ok": true}',
    ],
)
def test_quoted_values_in_reprs_and_dicts_are_hidden(text: str) -> None:
    out = scrub(text)
    for secret in ("hunter2xyz", "opaqueRefreshTok", "whatsappEAAG", "s3cr3t-value"):
        assert secret not in out
    assert SECRET in out


def test_a_login_body_in_a_stack_trace_keeps_the_email_and_hides_the_password(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class LoginIn(BaseModel):
        email: str
        password: str

    def login() -> None:
        body = LoginIn(email="a@b.c", password="hunter2xyz!")  # noqa: F841 - a local the trace shows
        raise TimeoutError("db timeout")

    configure_logging("INFO", json=True, mask=False, locals_in_traces=True)
    try:
        login()
    except TimeoutError:
        structlog.get_logger("t").exception("api.unhandled")
    out = capsys.readouterr().out
    assert "hunter2xyz" not in out and "a@b.c" in out


def test_ordinary_words_and_dev_defaults_stay_readable() -> None:
    assert scrub("We need basic packaging for 5000 cartons") == "We need basic packaging for 5000 cartons"
    assert register_secrets(["postgres", "password"]) == 0
    assert (
        scrub("postgresql+asyncpg://crm_app@postgres:5432/crm")
        == "postgresql+asyncpg://crm_app@postgres:5432/crm"
    )
    signed = "eyJwIjoiZHJhZnQiLCJ4IjoxfQ." + "ab" * 32
    assert scrub(f"preview {signed}") == "preview [secret]"


def test_library_attributes_nested_in_dicts_are_scrubbed() -> None:
    from arifaa_pack.telemetry import _scrubbed_handler

    register_secrets(["StalwartPassw0rd!xyz"])

    class Base:
        @staticmethod
        def _get_attributes(record: logging.LogRecord) -> dict[str, Any]:
            return dict(record.__dict__.get("extra_attrs", {}))

    record = logging.LogRecord("celery.app.trace", logging.ERROR, "x.py", 1, "Task failed", None, None)
    record.extra_attrs = {
        "data": {"exc": "SMTPAuthError('auth failed for StalwartPassw0rd!xyz')", "args": [1]}
    }
    attrs = _scrubbed_handler(Base)._get_attributes(record)
    assert "StalwartPassw0rd" not in str(attrs["data"]) and SECRET in str(attrs["data"])


def test_celery_redirected_output_is_scrubbed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=False)
    logging.getLogger("celery.redirected").warning(f"print from a library: bot{BOT_TOKEN}")
    out = capsys.readouterr().out
    assert BOT_TOKEN not in out and SECRET in out


def test_the_full_scan_marks_production_ready_only_when_every_settings_class_was_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arifaa_pack import secrets_scan
    from kx.core import logging as kxlog
    from kx.core.settings import CoreSettings

    secrets_scan.register_app_secrets(CoreSettings(), environ={})
    assert kxlog._SCANNED[0]
    forget_secrets()

    class Broken:
        def __init__(self) -> None:
            raise ValueError("bad env")

    monkeypatch.setattr("arifaa_pack.config.AppSettings", Broken)
    secrets_scan.register_app_secrets(CoreSettings(), environ={})
    assert not kxlog._SCANNED[0]
