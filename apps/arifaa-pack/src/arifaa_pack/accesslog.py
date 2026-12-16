"""One log line per API request, with a request id on every line the request writes (8 Dec, WP-G3).

Before this SigNoz showed requests only as trace spans and `docker logs` nothing at all, so a tester could
not see which call a refusal or a crash belonged to. This middleware gives each request an id (the caller's
`X-Request-Id` when it sends a sane one, else a new one), binds it for every log line written while the
request runs, answers it in `X-Request-Id`, and writes `http.request` with the method, the route template
(never the raw path when a route matched: ids and tokens stay out), the status and the time taken: INFO,
WARNING for a 4xx, ERROR for a 5xx (10 Dec). Health
checks are skipped (UptimeRobot calls them every minute); CORS preflights are DEBUG.

#279 (16 Dec, Hamthan): the line also carries the request and the response body (`request_body`,
`response_body`), so a tester sees what was sent and answered. Secrets are always hidden (the log pipeline's
`[secret]` by name and pattern; on the sign-in routes also the 6-digit `code`). An uploaded file (Excel, an
image, a PDF) is logged by its type and size only, a streamed answer (the website chat) by its type only, and
a body over 64 KB is cut with a note. Kept 30 days, administrators only (#174).
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Final

import orjson
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kx.core.logging import bound_ids, get_logger, route_of

log = get_logger(__name__)
_SANE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
BODY_MAX: Final = 64 * 1024  # #279: a longer body is cut with a note
# #279: bodies logged by type and size only (files), or not read at all (a stream)
_FILES: Final = (
    "multipart/form-data",
    "application/octet-stream",
    "application/pdf",
    "application/vnd.",
    "application/zip",
    "text/csv",
    "image/",
    "audio/",
    "video/",
)
_STREAMS: Final = ("text/event-stream",)
_AUTH_SECRETS: Final = frozenset({"code", "new_code"})  # a sign-in code is no secret name elsewhere (codes)


def _header(headers: Any, name: bytes) -> str:
    for key, value in headers or ():
        if key.lower() == name:
            return bytes(value).decode("latin-1")
    return ""


class _Body:
    """#279: one body as the log shows it: up to BODY_MAX bytes kept, the full size counted."""

    def __init__(self) -> None:
        self.kept = bytearray()
        self.size = 0
        self.content_type = ""

    def add(self, chunk: bytes) -> None:
        self.size += len(chunk)
        if len(self.kept) < BODY_MAX:
            self.kept.extend(chunk[: BODY_MAX - len(self.kept)])

    def shown(self, auth: bool) -> Any:
        """What the log line carries: parsed JSON (the pipeline hides secrets by name), text, or a note."""
        kind = self.content_type.split(";", 1)[0].strip().lower()
        if any(kind.startswith(t) for t in _STREAMS):
            return {"stream": kind}
        if any(kind.startswith(t) for t in _FILES):
            return {"file": kind, "bytes": self.size}
        if not self.size:
            return None
        cut = self.size > len(self.kept)
        if "json" in kind and not cut:
            try:
                value = orjson.loads(bytes(self.kept))
            except orjson.JSONDecodeError:
                value = None
            if value is not None:
                return _hide_codes(value) if auth else value
        text = bytes(self.kept).decode("utf-8", "replace")
        return f"{text}... [cut: {self.size:,} bytes in all]" if cut else text


def _hide_codes(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: "[secret]" if k in _AUTH_SECRETS else _hide_codes(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_codes(v) for v in value]
    return value


def _request_id(scope: Scope) -> str:
    for name, value in scope.get("headers") or ():
        if name == b"x-request-id":
            text = bytes(value).decode("latin-1")
            if _SANE_ID.match(text):
                return text
    return uuid.uuid4().hex


def _route(scope: Scope) -> str:
    return route_of(scope)


class AccessLog:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or str(scope.get("path", "")).startswith("/healthz"):
            await self._app(scope, receive, send)
            return
        rid = _request_id(scope)
        status = 500  # stays 500 when the app raises before answering
        started = time.perf_counter()
        request, response = _Body(), _Body()  # #279
        request.content_type = _header(scope.get("headers"), b"content-type")

        async def reading() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                request.add(message.get("body", b""))
            return message

        async def tagged(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                response.content_type = _header(message.get("headers"), b"content-type")
                message["headers"] = [*message.get("headers", []), (b"x-request-id", rid.encode())]
            elif message["type"] == "http.response.body" and not response.content_type.startswith(_STREAMS):
                response.add(message.get("body", b""))
            await send(message)

        # WP-G15: the endpoint too (method and path), so an AI turn's Phoenix trace says which call started it
        endpoint = f"{scope.get('method', '')} {scope.get('path', '')}"
        with bound_ids(request_id=rid, endpoint=endpoint):
            try:
                await self._app(scope, reading, tagged)
            finally:
                self._log(scope, status, round((time.perf_counter() - started) * 1000), request, response)

    @staticmethod
    def _log(
        scope: Scope, status: int, ms: int, request: _Body | None = None, response: _Body | None = None
    ) -> None:
        method = str(scope.get("method", ""))
        fields: dict[str, Any] = {"method": method, "route": _route(scope), "status": status, "ms": ms}
        auth = str(scope.get("path", "")).startswith("/v1/auth")
        if request is not None and (shown := request.shown(auth)) is not None:
            fields["request_body"] = shown
        if response is not None and (shown := response.shown(auth)) is not None:
            fields["response_body"] = shown
        if status >= 500:
            log.error("http.request", **fields)
        elif status >= 400:  # 10 Dec, Hamthan: a refused call (401, 404, 409, 422 ...) is a WARNING
            log.warning("http.request", **fields)
        elif method == "OPTIONS":
            log.debug("http.request", **fields)
        else:
            log.info("http.request", **fields)
        query = scope.get("query_string") or b""
        if query:
            keys = sorted({part.split(b"=", 1)[0].decode("latin-1") for part in query.split(b"&") if part})
            log.debug("http.query", keys=",".join(keys))
