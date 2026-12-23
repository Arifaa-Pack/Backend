"""HTTP API (Coolify `api` service): CRM routes under /v1, channel webhooks, health checks."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import orjson
from fastapi import Depends, FastAPI, Request, Response

from arifaa_pack.accesslog import AccessLog
from arifaa_pack.bodylimit import BodyLimit
from arifaa_pack.config import app_settings
from arifaa_pack.container import build
from arifaa_pack.cors import SplitCors
from arifaa_pack.errorlog import LogUnhandled
from arifaa_pack.inputguard import RejectNul, SecurityHeaders
from arifaa_pack.logswitch import start_refresher
from arifaa_pack.logswitch_api import build_router as logging_admin_router
from arifaa_pack.secrets_scan import register_app_secrets
from arifaa_pack.telemetry import beat_health, init_telemetry, instrument_api
from kx.agents import website_router
from kx.automation import admin_router as channels_admin_router
from kx.automation import unsubscribe_router, webhook_router
from kx.cms import build_admin_router as cms_admin_router
from kx.cms import build_media_router as cms_media_router
from kx.cms import build_public_router as content_router
from kx.core.errors import Unavailable, install_problem_handlers
from kx.core.logging import configure_from_settings
from kx.core.settings import Environment, get_settings
from kx.crm import SessionGuard
from kx.crm import build_router as crm_router


def create_app() -> FastAPI:
    core = get_settings()
    register_app_secrets(core)  # WP-G9: before the first log line
    configure_from_settings(core)
    start_refresher(core)  # WP-G11: the runtime DEBUG window, read from Redis every 15 s
    init_telemetry(app_settings(), component="api", company=core.company_code, environment=core.env.value)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with build() as c:
            app.include_router(crm_router(c.databases, c.crm_deps), prefix="/v1")
            app.include_router(webhook_router(c.webhook_deps))
            app.include_router(unsubscribe_router(c.unsubscribe_deps))  # §8.1 step 10
            app.include_router(website_router(c.website_deps))  # §6 website chat and voice
            app.include_router(content_router(c.cms_deps, c.site_manifest))  # D54 the website reads content
            for cms_staff in (cms_admin_router(c.cms_deps), cms_media_router(c.cms_deps)):  # D54 editors
                app.include_router(
                    cms_staff, dependencies=[Depends(SessionGuard(c.databases, c.crm_deps.now).dependency())]
                )
            app.include_router(  # §20.11 numbers and templates; staff only, so the L1 live-session guard too
                channels_admin_router(c.databases),
                dependencies=[Depends(SessionGuard(c.databases, c.crm_deps.now).dependency())],
            )
            app.include_router(  # WP-G11: the runtime DEBUG log window (admin / MD, two-step login)
                logging_admin_router(),
                dependencies=[Depends(SessionGuard(c.databases, c.crm_deps.now).dependency())],
            )
            app.state.container = c
            yield

    # 19 Nov re-test: the API description is public only where people test against it (not in production)
    public_docs = core.env is not Environment.PRODUCTION
    app = FastAPI(
        title="Kairox CRM API",
        version="1.0.0",
        lifespan=lifespan,
        docs_url="/docs" if public_docs else None,
        redoc_url="/redoc" if public_docs else None,
        openapi_url="/openapi.json" if public_docs else None,
    )
    instrument_api(app)  # HTTP + Celery producer spans to SigNoz (no-op without KX_APP_OTLP_ENDPOINT)
    install_problem_handlers(app)  # also turns bad webhook signatures into 401s
    # L2: 1 MB bodies (10 MB for the spreadsheet imports), before any route reads. Added first so it sits
    # inside CORS (the last one added is the outermost): a browser then sees the 413, not a CORS error.
    app.add_middleware(
        LogUnhandled
    )  # innermost: logs a crash inside the request's trace (log <-> trace link)
    app.add_middleware(BodyLimit)
    app.add_middleware(RejectNul)  # 19 Nov re-test: a NUL in a search reached PostgreSQL (500); now a 400
    app.add_middleware(SecurityHeaders)  # nosniff, no framing, no referrer, CSP (outside the 400 / 413 above)
    app.add_middleware(  # M2: credentials only for the CRM; the website only reaches /v1/public/*
        SplitCors,
        crm_origins=app_settings().cors_origins,
        public_origins=app_settings().cors_public_origins,
    )
    # WP-G3 (8 Dec): outermost, so every answer is logged (also CORS refusals, 413s and 400s), with a
    # request id that every log line of the request carries
    app.add_middleware(AccessLog)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/healthz/beat", include_in_schema=False)
    async def healthz_beat(request: Request) -> Response:
        """D46: UptimeRobot checks this from outside; 503 = Beat, the broker or the workers stopped (or the
        oldest due job is waiting too long)."""
        c = request.app.state.container
        ok, detail = await beat_health(c.redis, c.core.company_code, c.app.beat_max_lag_seconds)
        body = {"status": "ok" if ok else "stale", **detail}
        return Response(orjson.dumps(body), status_code=200 if ok else 503, media_type="application/json")

    @app.get("/.well-known/jwks.json", tags=["auth"])
    async def jwks(request: Request) -> dict[str, Any]:
        """The public key that verifies staff access tokens (RS256, D26)."""
        tokens = request.app.state.container.crm_deps.tokens
        if tokens is None:
            raise Unavailable("token signing is not configured")
        result: dict[str, Any] = tokens.jwks()
        return result

    return app
