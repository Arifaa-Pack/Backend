"""Domain errors and RFC 9457 problem+json responses."""

from __future__ import annotations

from typing import Any, ClassVar, Final

import orjson
from fastapi import FastAPI, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from kx.core.causes import explain
from kx.core.logging import get_logger, raised_at, route_of

log = get_logger(__name__)


class DomainError(Exception):
    status: ClassVar[int] = 400
    code: ClassVar[str] = "domain_error"
    title: ClassVar[str] = "Request cannot be completed"

    def __init__(
        self, detail: str, *, cause: str | None = None, fix: str | None = None, **extra: object
    ) -> None:
        """`cause` and `fix` (10 Dec) are the real reason (which a vague answer such as "session expired; sign
        in again" hides on purpose) and what to do about it. They go to the log line, and (27 Dec, Hamthan)
        into the answer of a signed-in staff user; never to a visitor or a failed sign-in."""
        super().__init__(detail)
        self.detail = detail
        self.cause = cause
        self.fix = fix
        self.extra = extra


class NotFound(DomainError):
    status, code, title = 404, "not_found", "Not found"


class Conflict(DomainError):
    status, code, title = 409, "conflict", "Conflict with current state"


class Forbidden(DomainError):
    status, code, title = 403, "forbidden", "Not allowed"


class Unauthorized(DomainError):
    status, code, title = 401, "unauthorized", "Authentication required"


class TooManyRequests(DomainError):
    """Rate limit or lock-out (staff login after repeated failures; public website endpoints)."""

    status, code, title = 429, "too_many_requests", "Too many requests"


class Unavailable(DomainError):
    """A dependency the request needs is switched off or down (e.g. email codes without a mailer)."""

    status, code, title = 503, "unavailable", "Temporarily unavailable"


class RuleViolation(DomainError):
    """A business rule refused the action (e.g. prices stale, grant invalid, stage move not allowed)."""

    status, code, title = 422, "rule_violation", "Business rule violated"


# API-04 (2 Dec end-to-end test, WP-E12): the OpenAPI document showed only FastAPI's request-shape 422,
# while a refused business rule answers 422 problem+json with a `reason`, and 401 / 403 / 404 / 409 / 429
# were not documented at all. Every operation now names both.
PROBLEM_SCHEMA: Final[dict[str, Any]] = {
    "title": "Problem",
    "type": "object",
    "description": "RFC 9457 problem details. A refused business rule (422) also carries `reason` (a stable "
    "code the screen can switch on) and sometimes `fields` / `errors`. A signed-in staff user also reads "
    "`cause` (why), `fix` (what to do) and `signed_in_as`.",
    "properties": {
        "type": {"type": "string", "example": "https://errors.kairox.ai/rule_violation"},
        "title": {"type": "string", "example": "Business rule violated"},
        "status": {"type": "integer", "example": 422},
        "detail": {"type": "string"},
        "instance": {"type": "string", "example": "/v1/deals/0192.../final-quote"},
        "reason": {"type": "string", "example": "quote_not_sent"},
        # 27 Dec: only for a signed-in staff user
        "cause": {"type": "string", "example": "role_not_allowed (signed in as sales, needs manager)"},
        "fix": {"type": "string", "example": "ask a manager or the MD to do it"},
        "signed_in_as": {"type": "string", "example": "Rizwan (salesperson)"},
    },
    "required": ["type", "title", "status", "detail"],
    "additionalProperties": True,
}
_PROBLEM_REF: Final = {"$ref": "#/components/schemas/Problem"}
_ERRORS_TEXT: Final = (
    "Problem details: 401 not signed in, 403 not allowed (role, MFA, another salesperson's deal), 404 not "
    "found, 409 conflict, 429 too many requests, 503 a dependency is off or down."
)


def document_problems(spec: dict[str, Any]) -> dict[str, Any]:
    """Add the problem+json answers to every operation of an OpenAPI document (idempotent)."""
    spec.setdefault("components", {}).setdefault("schemas", {})["Problem"] = PROBLEM_SCHEMA
    for item in spec.get("paths", {}).values():
        for op in item.values():
            if not isinstance(op, dict) or "responses" not in op:
                continue
            responses = op["responses"]
            if "422" in responses:
                answer = responses["422"]
                answer["description"] = (
                    "The request's shape is wrong (application/json, `detail` lists the fields) or a "
                    "business rule refused it (application/problem+json with `reason`)"
                )
                answer.setdefault("content", {})["application/problem+json"] = {"schema": _PROBLEM_REF}
            responses.setdefault(
                "4XX",
                {
                    "description": _ERRORS_TEXT,
                    "content": {"application/problem+json": {"schema": _PROBLEM_REF}},
                },
            )
    return spec


def _document_problems_on(app: FastAPI) -> None:
    build = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = document_problems(build())
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]


def _route(request: Request) -> str:
    """The route template (`/v1/deals/{deal_id}`), not the raw path: ids and tokens stay out of the line."""
    return route_of(request.scope)


def _field(error: Any) -> str:
    return ".".join(str(p) for p in error.get("loc", ())[1:]) or "body"


def _log_refusal(request: Request, exc: DomainError) -> None:
    """WP-G3 (8 Dec): every business refusal was silent, so a tester saw a 409 in Postman and nothing in
    the logs. Every refusal is a WARNING (10 Dec, Hamthan: a 401 for a wrong password is a problem to see,
    not an INFO line), a 5xx an ERROR; with the detail text the caller was told, and (WP-G12, #153)
    `raised_at`: the line of the `raise` that refused, not of this handler; and (10 Dec) `cause` / `fix`."""
    fields: dict[str, object] = {"status": exc.status, "code": exc.code, "route": _route(request)}
    if (at := raised_at(exc)) is not None:
        fields["raised_at"] = at
    if (reason := exc.extra.get("reason")) is not None:
        fields["reason"] = str(reason)
    why = explain(exc)  # 10 Dec: the real cause and what to do
    fields["cause"], fields["fix"] = why.cause, why.fix
    if exc.status >= 500:
        log.error("http.refused", **fields, detail=exc.detail)
    else:
        log.warning("http.refused", **fields, detail=exc.detail)


_INVALID_FIX: Final = (
    "send the fields as the API documents them (the OpenAPI schema, docs/handoff/CRM_API.md); a missing or "
    "mistyped field, or Content-Type not application/json"
)


def _staff(request: Request) -> str | None:
    """Who is signed in ("Rizwan (salesperson)"), set by `kx.core.auth.current_principal`; None for a visitor,
    a failed sign-in or a service."""
    return getattr(request.state, "staff", None)


def install_problem_handlers(app: FastAPI) -> None:
    _document_problems_on(app)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> Response:
        """FastAPI's own 422, unchanged; a WARNING with the bad fields and what is wrong with each (10 Dec:
        `quantity: Input should be a valid integer`), never the values sent."""
        errors = exc.errors()
        names = sorted({_field(e) for e in errors})
        problems = "; ".join(f"{_field(e)}: {e.get('msg', '')}" for e in errors[:10])
        log.warning(
            "http.invalid",
            route=_route(request),
            fields=",".join(names)[:500],
            cause=problems[:1000] or "the request body is not valid",
            fix=_INVALID_FIX,
        )
        if _staff(request) is None:
            return await request_validation_exception_handler(request, exc)
        why = {"cause": problems[:1000] or "the request body is not valid", "fix": _INVALID_FIX}
        return JSONResponse({"detail": jsonable_encoder(errors), **why}, status_code=422)

    @app.exception_handler(DomainError)
    async def _domain(request: Request, exc: DomainError) -> Response:
        return problem_response(request, exc)


def problem_response(request: Request, exc: DomainError) -> Response:
    """The problem+json answer to a refusal, logged like every other (`http.refused` with cause and fix). A
    route that must keep what it wrote before refusing (#206, 16 Dec: the manager's catalogue warning when a
    quote cannot be made) returns this instead of raising, so its transaction still commits."""
    _log_refusal(request, exc)
    body = {
        "type": f"https://errors.kairox.ai/{exc.code}",
        "title": exc.title,
        "status": exc.status,
        "detail": exc.detail,
        "instance": str(request.url.path),
        **exc.extra,
    }
    if (staff := _staff(request)) is not None:
        why = explain(exc)
        body |= {"cause": why.cause, "fix": why.fix, "signed_in_as": staff}
    # #274 (16 Dec): a lock-out or rate limit that knows its wait says it the standard way too
    wait = exc.extra.get("retry_after")
    headers = {"Retry-After": str(wait)} if isinstance(wait, int) and wait > 0 else None
    return Response(
        orjson.dumps(body, default=str),
        status_code=exc.status,
        media_type="application/problem+json",
        headers=headers,
    )
