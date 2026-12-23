"""#154 (16 Dec): the OTLP exporter's retry messages show once per window, not every few seconds."""

from __future__ import annotations

import logging

from arifaa_pack.telemetry import OncePerWindow


def _record(msg: str, name: str = "opentelemetry.exporter.otlp.proto.http") -> logging.LogRecord:
    return logging.LogRecord(name, logging.WARNING, __file__, 1, msg, None, None)


def test_a_repeated_export_error_shows_once_per_window() -> None:
    now = [0.0]
    f = OncePerWindow(window_s=300, clock=lambda: now[0])
    msg = "Transient error StatusCode.UNAVAILABLE encountered while exporting traces, retrying in 1s."
    assert f.filter(_record(msg)) is True
    now[0] = 10.0
    assert f.filter(_record(msg)) is False  # the same outage, seconds later: hidden
    now[0] = 301.0
    assert f.filter(_record(msg)) is True  # still down five minutes later: one more line


def test_a_different_message_is_not_hidden() -> None:
    f = OncePerWindow(window_s=300, clock=lambda: 0.0)
    assert f.filter(_record("Transient error while exporting traces")) is True
    assert f.filter(_record("Failed to export batch code: 503")) is True
