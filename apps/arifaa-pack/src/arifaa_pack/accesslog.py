"""One log line per API request, with a request id on every line the request writes (8 Dec, WP-G3).

Before this SigNoz showed requests only as trace spans and `docker logs` nothing at all, so a tester could
not see which call a refusal or a crash belonged to. This middleware gives each request an id (the caller's
`X-Request-Id` when it sends a sane one, else a new one), binds it for every log line written while the
request runs, answers it in `X-Request-Id`, and writes `http.request` with the method, the route template
(never the raw path when a route matched: ids and tokens stay out), the status and the time taken: INFO,
WARNING for a 4xx, ERROR for a 5xx (10 Dec). Health
checks are skipped (UptimeRobot calls them every minute); CORS preflights are DEBUG.
"""

from __future__ import annotations

import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kx.core.logging import bound_ids, get_logger, route_of

log = get_logger(__name__)
_SANE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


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

        async def tagged(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                message["headers"] = [*message.get("headers", []), (b"x-request-id", rid.encode())]
            await send(message)

        # WP-G15: the endpoint too (method and path), so an AI turn's Phoenix trace says which call started it
        endpoint = f"{scope.get('method', '')} {scope.get('path', '')}"
        with bound_ids(request_id=rid, endpoint=endpoint):
            try:
                await self._app(scope, receive, tagged)
            finally:
                self._log(scope, status, round((time.perf_counter() - started) * 1000))

    @staticmethod
    def _log(scope: Scope, status: int, ms: int) -> None:
        method = str(scope.get("method", ""))
        fields = {"method": method, "route": _route(scope), "status": status, "ms": ms}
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
