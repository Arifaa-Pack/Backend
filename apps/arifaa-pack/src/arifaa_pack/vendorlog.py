"""One log line per call to a vendor (WhatsApp, Telegram, Telnyx, Stalwart, SES, FX rates ...) on the
shared HTTP client (8 Dec, WP-G4a).

httpx's own request log stays off (it prints full URLs, and the Telegram Bot API puts the bot token in the
path, #116). These hooks write `vendor.http` instead: host, method, the path with any `/bot<token>` cut out,
no query string, the status and the time taken. DEBUG when it worked, WARNING from 400 up, so a vendor
refusal is seen next to the step that caused it; from 400 up also what the vendor said (`vendor_said=`),
`cause=` and `fix=` (10 Dec).
"""

from __future__ import annotations

import re
import time
from typing import Any, Final

import httpx

from kx.core.causes import http_status_why
from kx.core.logging import get_logger

log = get_logger(__name__)
_BOT_TOKEN: Final = re.compile(r"/bot[^/]+")
_STARTED: Final = "kx_started"


def safe_path(url: httpx.URL) -> str:
    """The URL path without credentials: Telegram's `/bot<token>/...` becomes `/bot***/...`."""
    return _BOT_TOKEN.sub("/bot***", url.path)


async def _on_request(request: httpx.Request) -> None:
    request.extensions[_STARTED] = time.perf_counter()


async def _on_response(response: httpx.Response) -> None:
    request = response.request
    started = request.extensions.get(_STARTED)
    ms = round((time.perf_counter() - started) * 1000) if isinstance(started, float) else None
    fields = {
        "host": request.url.host,
        "method": request.method,
        "path": safe_path(request.url),
        "status": response.status_code,
        "ms": ms,
    }
    if response.status_code >= 400:
        # 10 Dec: why the vendor refused (its own answer, e.g. Telegram "chat not found") and what to do
        why = http_status_why(response.status_code, request.url.host)
        log.warning("vendor.http", **fields, vendor_said=await _said(response), cause=why.cause, fix=why.fix)
    else:
        log.debug("vendor.http", **fields)


async def _said(response: httpx.Response) -> str | None:
    """The first 500 characters of a vendor's error answer (secrets are scrubbed by the log pipeline)."""
    try:
        await response.aread()
        return " ".join(response.text.split())[:500] or None
    except Exception:
        return None


def event_hooks() -> dict[str, list[Any]]:
    return {"request": [_on_request], "response": [_on_response]}
