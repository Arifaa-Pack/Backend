"""§20.11 settings that live in automation: "WhatsApp numbers per region" and "message templates" (admin).

* Channel accounts: which company number serves which countries (§11.4 / D11 regional numbers). Secrets are
  never shown here: `secret_ref` only names where the token is kept (an env var or a secrets entry).
* Templates: WhatsApp templates must be approved by Meta before they can open a chat (§14 practical notes,
  §17), so a new or edited WhatsApp template is `submitted` until the admin records Meta's approval; email
  templates are usable at once. Every change is logged.
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from kx.automation.admin.service import (
    LIVE,
    ChannelAccountIn,
    ChannelAccountOut,
    TemplateIn,
    default_status,
    flush_or_conflict,
    latest_template,
    list_channel_accounts,
    save_template,
    supersede_live,
)
from kx.automation.admin.service import create_channel_account as _create_account
from kx.automation.models import ChannelAccount, MessageTemplate
from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.db import Databases, get_or_404
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb

log = get_logger(__name__)
Reader = Annotated[Principal, Depends(require_role(Role.ADMIN, Role.MANAGER, Role.MD))]
Admin = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN))]
# #168 (16 Dec): the manager also manages the channel accounts (WhatsApp numbers, email, Telegram); the MD
# passes every role check
AccountWriter = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN, Role.MANAGER))]
# client decision 18 Nov: manager, MD and admin edit message templates (a person with MFA)
TemplateEditor = Annotated[Principal, Depends(require_human_mfa(Role.MANAGER, Role.MD, Role.ADMIN))]


class ChannelAccountPatch(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=64)
    countries: list[Annotated[str, Field(pattern=r"^[A-Z]{2}$")]] | None = None
    is_default: bool | None = None
    status: Literal["active", "disabled"] | None = None


class TemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: str
    name: str
    language: str
    category: str
    provider_status: (
        str  # draft | submitted | approved | rejected | paused | superseded (Meta's decision for WhatsApp)
    )
    subject: str | None
    body: str  # placeholders {{1}}, {{2}} ... in Meta's style
    variables: list[str]
    version: int
    provider_name: str | None  # the name submitted to Meta for this version (quote_ready_v2)
    live: bool = False  # this version is the one being sent now
    created_by: str | None
    created_at: datetime
    updated_at: datetime


class TemplateStatusIn(BaseModel):
    provider_status: Literal["draft", "submitted", "approved", "rejected", "paused", "superseded"]


def _out(t: MessageTemplate) -> TemplateOut:
    return TemplateOut.model_validate(t).model_copy(update={"live": t.provider_status == LIVE})


def build_router(databases: Databases) -> APIRouter:
    r = APIRouter(prefix="/v1/admin", tags=["admin: channels"])

    @r.get("/channel-accounts", response_model=list[ChannelAccountOut])
    async def accounts(_: Reader) -> list[ChannelAccountOut]:
        """§20.11 company WhatsApp numbers and email addresses, with the countries each number serves."""
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            return await list_channel_accounts(s)

    @r.post("/channel-accounts", response_model=ChannelAccountOut, status_code=201)
    async def add_account(body: ChannelAccountIn, p: AccountWriter) -> ChannelAccountOut:
        """WP-E7 (API-01): add a company sending identity on a fresh install: a WhatsApp number (Meta's
        phone_number_id), the sales e-mail address or the Telegram bot. `secret_ref` names where its token is
        kept, never the token. The same provider account twice, or a second default for the same channel and
        purpose, is a 409."""
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            out = await _create_account(s, body)
        log.info("admin.channel_account_added", account=str(out.id), channel=out.channel, by=p.subject)
        return out

    @r.patch("/channel-accounts/{account_id}", response_model=ChannelAccountOut)
    async def edit_account(
        account_id: uuid.UUID, body: ChannelAccountPatch, p: AccountWriter
    ) -> ChannelAccountOut:
        """Regional routing for WhatsApp numbers: which countries a number serves, the default number. A
        second default for the same channel and purpose is a 409 (unset the other one first)."""
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            account = await get_or_404(s, ChannelAccount, account_id, "channel account not found", lock=True)
            changes = body.model_dump(exclude_unset=True)
            for k, v in changes.items():
                setattr(account, k, v)
            await flush_or_conflict(s)
            log.info("admin.channel_account", account=str(account_id), by=p.subject, changes=changes)
            return ChannelAccountOut.model_validate(account)

    @r.get("/message-templates", response_model=list[TemplateOut])
    async def templates(_: Reader, current_only: bool = False) -> list[TemplateOut]:
        """§20.11 message templates and Meta's approval state, every version (the history), newest first;
        `live` marks the version being sent. `current_only=true`: the newest version of each template."""
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            stmt = select(MessageTemplate).order_by(
                MessageTemplate.name, MessageTemplate.language, MessageTemplate.version.desc()
            )
            rows = list((await s.execute(stmt)).scalars())
        if current_only:
            newest: dict[tuple[str, str, str], MessageTemplate] = {}
            for t in rows:
                newest.setdefault((t.channel, t.name, t.language), t)
            rows = list(newest.values())
        return [_out(t) for t in rows]

    @r.put("/message-templates", response_model=TemplateOut)
    async def upsert_template(body: TemplateIn, p: TemplateEditor) -> TemplateOut:
        """Add or change a template. Editing the live (approved) WhatsApp version creates a NEW version that
        waits for Meta under its own name; the approved one keeps sending until Meta approves the new one.
        A version not yet approved (draft, submitted, rejected) is changed in place. Email templates go live
        at once (no provider approval); the previous email version is kept as history."""
        status = default_status(body.channel)
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            latest = await latest_template(s, body.channel, body.name, body.language)
            row = await save_template(s, body, status=status, by=p.subject, latest=latest)
            log.info(
                "admin.template",
                name=body.name,
                language=body.language,
                version=row.version,
                by=p.subject,
                status=status,
            )
            return _out(row)

    @r.post("/message-templates/{template_id}/status", response_model=TemplateOut)
    async def template_status(
        template_id: uuid.UUID, body: TemplateStatusIn, p: TemplateEditor
    ) -> TemplateOut:
        """Record Meta's decision on a WhatsApp template version. Approving it makes it the one that is sent;
        the version sent before becomes `superseded` (kept as history)."""
        async with databases.transaction(LogicalDb.AUTOMATION) as s:
            row = await get_or_404(s, MessageTemplate, template_id, "template not found", lock=True)
            if body.provider_status == LIVE and row.provider_status != LIVE:
                await supersede_live(s, row.channel, row.name, row.language)
            row.provider_status = body.provider_status
            await s.flush()
            log.info(
                "admin.template_status",
                template=str(template_id),
                version=row.version,
                by=p.subject,
                status=body.provider_status,
            )
            return _out(row)

    return r
