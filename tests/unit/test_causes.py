"""10 Dec (Hamthan): every refusal and every error says WHY (`cause=`) and WHAT TO DO (`fix=`) in the log, on
every endpoint and every background step; the caller still gets the same answer as before."""

from __future__ import annotations

import asyncio
import sys
from typing import Any

import httpx
import jwt
import pytest
from pydantic import BaseModel

from kx.core.causes import FIXES, explain, fix_for, http_status_why, with_why
from kx.core.errors import Conflict, Forbidden, NotFound, RuleViolation, Unauthorized


class Body(BaseModel):  # module level: FastAPI cannot resolve a model defined inside the test
    quantity: int


# ---------------------------------------------------------------- refusals
def test_a_named_cause_and_fix_win_and_never_reach_the_caller() -> None:
    exc = Unauthorized("email or password is not correct", cause="unknown_email")
    why = explain(exc)
    assert why.cause == "unknown_email" and why.fix == FIXES["unknown_email"]
    assert "cause" not in exc.extra and "fix" not in exc.extra  # the problem+json body is built from extra
    own = RuleViolation("x", cause="c", fix="do y")
    assert (explain(own).cause, explain(own).fix) == ("c", "do y")


def test_a_reason_code_gives_its_catalogue_fix_and_the_detail_says_the_rule() -> None:
    why = explain(RuleViolation("outbound whatsapp is switched off", reason="kill_switch"))
    assert why.cause == "kill_switch: outbound whatsapp is switched off"
    assert "PUT /v1/admin/kill-switch" in why.fix


def test_a_refusal_with_no_code_uses_its_own_words_and_the_status_fix() -> None:
    why = explain(Forbidden("this deal is assigned to another salesperson"))
    assert why.cause == "this deal is assigned to another salesperson"
    assert "user_role" in why.fix
    assert "check the id" in explain(NotFound("deal not found")).fix
    assert explain(Conflict("busy")).fix.startswith("the record is not in a state")


def test_fix_for_looks_up_the_first_word_then_the_status() -> None:
    assert fix_for("role_not_allowed (signed in as sales, needs md)") == FIXES["role_not_allowed"]
    assert fix_for("nothing_known", 429) is not None
    assert fix_for(None) is None and fix_for("nothing_known") is None


def test_every_sign_in_cause_has_a_fix() -> None:
    causes = {
        "unknown_email", "user_inactive", "user_deleted", "no_password_set", "wrong_password", "account_locked", "ip_locked",
        "rate_limited", "challenge_expired", "wrong_code", "too_many_codes", "wrong_current_password",
        "reset_code_wrong", "session_not_found", "session_revoked", "refresh_reused", "session_expired", "refresh_locked",
        "no_bearer_token", "token_expired", "token_bad_signature", "token_wrong_audience", "token_malformed",
        "token_missing_claim", "token_no_user", "session_ended", "must_change_password", "role_not_allowed",
        "mfa_required", "service_token", "wrong_origin", "no_refresh_token", "token_user_gone", "role_changed",
    }  # fmt: skip
    assert causes <= FIXES.keys()


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (jwt.ExpiredSignatureError("x"), "token_expired"),
        (jwt.InvalidSignatureError("x"), "token_bad_signature"),
        (jwt.InvalidAudienceError("x"), "token_wrong_audience"),
        (jwt.MissingRequiredClaimError("exp"), "token_missing_claim"),
        (jwt.DecodeError("x"), "token_malformed"),
    ],
)
def test_an_invalid_token_says_which_kind(error: jwt.PyJWTError, cause: str) -> None:
    from kx.core.auth import _token_cause

    assert _token_cause(error) == cause


def test_a_wrong_role_says_who_is_signed_in_and_what_is_needed() -> None:
    from kx.core.auth import Principal, Role, _role_refused

    p = Principal(subject="u", user_id=None, role=Role.SALES, mfa=True, is_human=True)
    exc = _role_refused(p, (Role.MD, Role.ADMIN))
    assert exc.cause == "role_not_allowed (signed in as sales, needs md or admin)"
    assert exc.detail == "Only an administrator or the MD can do this. You are signed in as salesperson."
    assert exc.fix == "ask an administrator or the MD to do it, or sign in with such an account"


# ---------------------------------------------------------------- crashes, by the exception chain
class _Orig(Exception):
    pass


def test_database_failures_are_told_apart() -> None:
    import sqlalchemy.exc as sa

    down = sa.OperationalError("SELECT 1", {}, ConnectionRefusedError(111, "Connect call failed"))
    assert explain(down).cause.startswith("the database cannot be reached")
    assert "docker @dc ps postgres" in explain(down).fix

    class UndefinedTableError(Exception):
        pass

    try:
        try:
            raise UndefinedTableError('relation "crm.deals" does not exist')  # noqa: TRY301
        except UndefinedTableError as inner:
            raise sa.ProgrammingError("SELECT", {}, inner) from inner
    except sa.ProgrammingError as exc:
        assert "migrations" in explain(exc).fix

    class UniqueViolationError(Exception):
        constraint_name = "contacts_phone_key"

    dup = sa.IntegrityError("INSERT", {}, UniqueViolationError("duplicate key"))
    assert "contacts_phone_key" in explain(dup).cause


def test_outside_services_say_what_they_answered() -> None:
    request = httpx.Request("POST", "https://api.telegram.org/bot123:abc/sendMessage")
    refused = httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))
    why = explain(refused)
    assert "api.telegram.org refused our credentials" in why.cause and ".env" in why.fix
    down = httpx.ConnectError("all connection attempts failed", request=request)
    assert explain(down).cause.startswith("api.telegram.org cannot be reached")
    assert "too long" in explain(httpx.ReadTimeout("timed out", request=request)).cause
    assert "rate-limiting" in http_status_why(429, "graph.facebook.com").cause
    assert "failing on its side" in http_status_why(503, "x").cause


def test_the_ai_vendor_refusals_are_named() -> None:
    class AuthenticationError(Exception):
        pass

    class RateLimitError(Exception):
        pass

    class BadRequestError(Exception):
        pass

    assert "KX_APP_ANTHROPIC_API_KEY" in explain(AuthenticationError("invalid x-api-key")).fix
    assert "rate-limiting" in explain(RateLimitError("429")).cause
    no_credit = explain(BadRequestError("Your credit balance is too low to access the Anthropic API"))
    assert "no credit" in no_credit.cause


def test_redis_down_and_a_plain_bug() -> None:
    import redis.exceptions

    assert "Redis cannot be reached" in explain(redis.exceptions.ConnectionError("refused")).cause
    bug = explain(KeyError("deal_id"))
    assert bug.cause.startswith("a bug in our code (KeyError") and "raised_at=" in bug.fix
    other = explain(RuntimeError("odd"))
    assert other.cause == "RuntimeError: odd" and "raised_at=" in other.fix


def test_with_why_keeps_what_the_caller_set() -> None:
    assert with_why({"cause": "mine"}, KeyError("x"))["cause"] == "mine"
    assert "fix" in with_why({}, KeyError("x"))


# ---------------------------------------------------------------- wired in: every endpoint, every error line
async def test_every_refused_endpoint_logs_cause_and_fix_and_answers_as_before() -> None:
    from fastapi import FastAPI
    from structlog.contextvars import merge_contextvars
    from structlog.testing import capture_logs

    from kx.core.errors import install_problem_handlers

    app = FastAPI()
    install_problem_handlers(app)

    @app.post("/v1/auth/login")
    async def login() -> None:
        raise Unauthorized("email or password is not correct", cause="wrong_password")

    @app.post("/v1/deals/{deal_id}/lines")
    async def lines(deal_id: str, body: Body) -> None:
        raise NotFound(f"deal {deal_id} not found")

    with capture_logs(processors=[merge_contextvars]) as logs:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            r = await c.post("/v1/auth/login")
            await c.post("/v1/deals/d-1/lines", json={"quantity": 3})
            await c.post("/v1/deals/d-1/lines", json={"quantity": "many"})
    assert r.json()["detail"] == "email or password is not correct" and "cause" not in r.json()
    refused = [e for e in logs if e["event"] == "http.refused"]
    assert [e["cause"] for e in refused] == ["wrong_password", "deal d-1 not found"]
    assert refused[0]["fix"] == FIXES["wrong_password"] and "check the id" in refused[1]["fix"]
    (invalid,) = [e for e in logs if e["event"] == "http.invalid"]
    assert invalid["cause"].startswith("quantity: Input should be a valid integer") and invalid["fix"]


def test_any_line_with_an_exception_gets_cause_and_fix_libraries_too() -> None:
    from kx.core.logging import _why_processor

    try:
        raise KeyError("deal_id")  # noqa: TRY301
    except KeyError:
        ed = _why_processor(None, "error", {"event": "job.failed_final", "exc_info": True})
        lib = _why_processor(None, "error", {"event": "Task failed", "exc_info": sys.exc_info()})
    assert ed["cause"].startswith("a bug in our code") and ed["raised_at"] and ed["fix"]
    assert lib["cause"] == ed["cause"]
    kept = _why_processor(None, "error", {"event": "x", "exc_info": KeyError("y"), "cause": "mine"})
    assert kept["cause"] == "mine"


def test_a_vendor_error_line_carries_what_the_vendor_said() -> None:
    from structlog.testing import capture_logs

    from arifaa_pack.vendorlog import event_hooks

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

    async def call() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer), event_hooks=event_hooks()) as c:
            await c.post("https://api.telegram.org/bot1:x/sendMessage")

    with capture_logs() as logs:
        asyncio.run(call())
    (line,) = [e for e in logs if e["event"] == "vendor.http"]
    assert "chat not found" in line["vendor_said"]
    assert "rejected what we sent" in line["cause"] and "vendor_said=" in line["fix"]


def test_a_failed_job_keeps_the_fix_in_its_stored_error() -> None:
    """`kx debug deal` shows scheduled_jobs.last_error: it now ends with what to do."""
    import uuid
    from datetime import UTC, datetime

    from kx.core.jobs import Job, JobRunner, JobSpec

    stored: list[str] = []

    class Store:
        async def fail(self, job: Any, error: str, *, retry: bool, backoff_seconds: int = 6) -> str:
            stored.append(error)
            return "failed"

    async def boom(_: Any) -> None:
        raise KeyError("deal_id")

    runner = JobRunner(store=Store())  # type: ignore[arg-type]
    runner.register("t", JobSpec(handler=boom, max_attempts=1))
    job = Job(uuid.uuid4(), "t", {}, None, None, datetime.now(UTC), 1, 1)
    assert asyncio.run(runner._run(job)) == "failed"
    assert stored and "KeyError" in stored[0] and "| fix: " in stored[0]


async def test_signed_in_staff_read_who_they_are_why_and_what_to_do() -> None:
    """27 Dec (Hamthan): "requires role manager" explained nothing. A visitor or a failed sign-in still gets the
    simple answer."""
    from fastapi import Depends, FastAPI

    from kx.core.auth import Principal, Role, _get_verifier, require_role
    from kx.core.errors import RuleViolation, install_problem_handlers

    class Verifier:
        def verify(self, token: str) -> Principal:
            human = token != "service"
            role = Role.SALES if human else Role.SERVICE
            return Principal("u", None, role, mfa=True, is_human=human, name="Rizwan" if human else None)

    app = FastAPI()
    install_problem_handlers(app)
    app.dependency_overrides[_get_verifier] = Verifier

    @app.get("/v1/approvals", dependencies=[Depends(require_role(Role.MANAGER))])
    async def approvals() -> None: ...

    @app.post("/v1/quotes", dependencies=[Depends(require_role(Role.SALES, Role.SERVICE))])
    async def quote(body: Body) -> None:
        raise RuleViolation("no price covers this quantity", reason="outside_tiers")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        c.headers["Authorization"] = "Bearer staff"
        refused = (await c.get("/v1/approvals?status=open&limit=100")).json()
        rule = (await c.post("/v1/quotes", json={"quantity": 3})).json()
        bad = (await c.post("/v1/quotes", json={"quantity": "many"})).json()
        c.headers["Authorization"] = "Bearer service"
        service = (await c.post("/v1/quotes", json={"quantity": 3})).json()
    assert refused["detail"] == (
        "Only a manager or the MD can do this. You are signed in as Rizwan (salesperson)."
    )
    assert refused["fix"] == "ask a manager or the MD to do it, or sign in with such an account"
    assert (refused["reason"], refused["signed_in_as"]) == ("role_not_allowed", "Rizwan (salesperson)")
    assert rule["cause"] == "outside_tiers: no price covers this quantity" and rule["fix"].startswith(
        "no price"
    )
    assert bad["detail"][0]["loc"] == ["body", "quantity"] and bad["cause"].startswith("quantity: ")
    assert "cause" not in service and "fix" not in service
