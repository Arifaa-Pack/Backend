"""§20.11 channel set-up (2 Dec e2e finding API-01, WP-E7): the company's channel accounts and templates.

A fresh install has no channel account: every inbound WhatsApp message is then dropped
(`whatsapp.unknown_phone_number_id`) and nothing can be sent. The admin creates them here, from the CRM
(`POST /v1/admin/channel-accounts`) or on launch day from the CLI (`kx channels add`, `kx templates import`),
so go-live never needs hand-written SQL.

* A channel account is a sending identity: a WhatsApp number (Meta's phone_number_id), the sales e-mail
  address (Stalwart relaying through SES, server plan v2 §2), or the Telegram bot (#116). Its `secret_ref`
  only names where the token lives (an env var or a secrets entry), never the secret itself.
* Templates follow the router's version rules (automation_0009): an edit of the live version is a new version;
  a WhatsApp template is `submitted` until Meta approves it. The launch-day import may record templates Meta
  has already approved as `approved`, and running it again changes nothing that is already the same.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kx.automation.models import ChannelAccount, MessageTemplate
from kx.core.errors import Conflict
from kx.core.identity import normalise_email, normalise_phone

LIVE: Final = "approved"
NOT_YET_LIVE: Final = frozenset({"draft", "submitted", "rejected"})
# server plan v2 §2: WhatsApp through Meta's Cloud API, e-mail through Stalwart (SES the relay behind it;
# older accounts carry `ses`), Telegram through the Bot API (#116). Calls (Telnyx) need no channel account
# row.
CHANNEL_PROVIDERS: Final[dict[str, frozenset[str]]] = {
    "whatsapp": frozenset({"meta_cloud"}),
    "email": frozenset({"stalwart", "ses"}),
    "telegram": frozenset({"telegram_bot"}),
}
_DIGITS: Final = re.compile(r"[0-9]{1,32}")
_TELEGRAM_ADDRESS: Final = re.compile(r"@[A-Za-z][A-Za-z0-9_]{3,31}|[0-9]{1,20}")

Country = Annotated[str, Field(pattern=r"^[A-Z]{2}$")]


class ChannelAccountOut(BaseModel):
    """A company sending identity as the admin sees it (never the secret, never where it is kept)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: str
    provider: str
    external_account_id: str  # Meta's phone_number_id, the e-mail identity, the bot id
    display_name: str
    address: str  # the company number / address buyers see
    purpose: str  # customer | internal_alerts
    status: str
    region: str | None
    countries: list[str]  # ISO-2 countries this number serves (§11.4)
    is_default: bool
    created_at: datetime


class ChannelAccountIn(BaseModel):
    """A new channel account. The CHECK lists of automation.channel_accounts are checked here first, so a bad
    value is a 422 with the field named rather than a database error."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    channel: Literal["whatsapp", "email", "telegram"]
    provider: Literal["meta_cloud", "stalwart", "ses", "telegram_bot"]
    external_account_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    address: str = Field(min_length=1, max_length=320)
    purpose: Literal["customer", "internal_alerts"] = "customer"
    secret_ref: str = Field(min_length=1, max_length=500)
    status: Literal["active", "disabled", "pending_verification"] = "active"
    region: str | None = Field(default=None, max_length=64)
    countries: list[Country] = Field(default_factory=list, max_length=250)
    is_default: bool = False

    @field_validator("countries", mode="before")
    @classmethod
    def _upper(cls, v: Any) -> Any:
        """Country codes are stored upper case (repo.channel_account matches them that way)."""
        if isinstance(v, list):
            return list(dict.fromkeys(c.strip().upper() if isinstance(c, str) else c for c in v))
        return v

    @model_validator(mode="after")
    def _consistent(self) -> ChannelAccountIn:
        if self.provider not in CHANNEL_PROVIDERS[self.channel]:
            allowed = ", ".join(sorted(CHANNEL_PROVIDERS[self.channel]))
            raise ValueError(f"provider {self.provider!r} does not send {self.channel}: use {allowed}")
        if self.countries and self.channel != "whatsapp":
            raise ValueError("countries are for WhatsApp numbers only (§11.4 regional numbers)")
        if self.channel == "whatsapp":
            if not _DIGITS.fullmatch(self.external_account_id):
                raise ValueError("external_account_id of a WhatsApp number is Meta's phone_number_id")
            self.address = _address(normalise_phone, self.address)
        elif self.channel == "email":
            self.address = _address(normalise_email, self.address)
        else:
            if not _DIGITS.fullmatch(self.external_account_id):
                raise ValueError("external_account_id of the Telegram bot is its bot id (digits)")
            if not _TELEGRAM_ADDRESS.fullmatch(self.address):
                raise ValueError("address of the Telegram bot is its @username (or its bot id)")
        return self


def _address(normalise: Callable[[str], str], raw: str) -> str:
    """The normalised address; a bad one is a 422 that names the field (the model check has no field)."""
    try:
        return normalise(raw)
    except ValueError as exc:
        raise ValueError(f"address: {exc}") from None


class TemplateIn(BaseModel):
    """A message template as the admin writes it (§20.11)."""

    channel: Literal["whatsapp", "email"]
    name: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    language: str = Field(min_length=2, max_length=16)
    category: Literal["utility", "marketing", "authentication", "internal"] = "utility"
    subject: str | None = Field(default=None, max_length=300)
    body: str = Field(min_length=1, max_length=4000)
    variables: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _subject_is_email_only(self) -> TemplateIn:
        """A WhatsApp template has no subject line; an empty one counts as none."""
        if self.subject is not None and not self.subject.strip():
            self.subject = None
        if self.subject is not None and self.channel != "email":
            raise ValueError("subject is for e-mail templates only")
        return self


class TemplateFileEntry(TemplateIn):
    """One template in the launch-day file (`kx templates import`). Unknown keys are refused so a typo never
    loads a template with a missing body or the wrong status."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(default="en", min_length=2, max_length=16)
    # Meta's decision already known at launch: `approved` makes it the version that is sent
    provider_status: Literal["draft", "submitted", "approved"] | None = None
    provider_name: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,64}$")

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.channel, self.name, self.language)


class TemplateFileError(ValueError):
    """The template file is not usable; the message names each bad entry."""


def default_status(channel: str) -> str:
    """WhatsApp waits for Meta's approval; e-mail has no provider approval and is usable at once."""
    return "submitted" if channel == "whatsapp" else LIVE


def parse_templates(data: object) -> list[TemplateFileEntry]:
    """Validate a decoded template file: a list of templates, or `{"templates": [...]}`. Every problem is
    reported at once (entry number and name), and a template listed twice is refused."""
    items = data.get("templates") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise TemplateFileError("expected a list of templates, or an object with a 'templates' list")
    entries: list[TemplateFileEntry] = []
    problems: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for n, item in enumerate(items, start=1):
        label = f"template {n}" + (f" ({item.get('name')})" if isinstance(item, dict) else "")
        try:
            entry = TemplateFileEntry.model_validate(item)
        except ValidationError as exc:
            for err in exc.errors():
                where = ".".join(str(p) for p in err["loc"]) or "entry"
                problems.append(f"{label}: {where}: {err['msg']}")
            continue
        if entry.key in seen:
            problems.append(f"{label}: listed twice ({'/'.join(entry.key)})")
            continue
        seen.add(entry.key)
        entries.append(entry)
    if problems:
        raise TemplateFileError("; ".join(problems))
    if not entries:
        raise TemplateFileError("the file has no templates")
    return entries


# ------------------------------------------------------------------ channel accounts
async def list_channel_accounts(s: AsyncSession) -> list[ChannelAccountOut]:
    rows = (
        await s.execute(select(ChannelAccount).order_by(ChannelAccount.channel, ChannelAccount.region))
    ).scalars()
    return [ChannelAccountOut.model_validate(a) for a in rows]


async def create_channel_account(s: AsyncSession, body: ChannelAccountIn) -> ChannelAccountOut:
    """Add a sending identity. The same provider account twice, or a second default for a channel and purpose
    (the fallback number, automation_0002), is a conflict the admin resolves; nothing is overwritten."""
    existing = await s.scalar(
        select(ChannelAccount.id).where(
            ChannelAccount.provider == body.provider,
            ChannelAccount.external_account_id == body.external_account_id,
        )
    )
    if existing is not None:
        raise Conflict("this channel account already exists", account_id=str(existing))
    if body.is_default:
        default = await s.scalar(
            select(ChannelAccount.id).where(
                ChannelAccount.channel == body.channel,
                ChannelAccount.purpose == body.purpose,
                ChannelAccount.is_default,
            )
        )
        if default is not None:
            raise Conflict(
                f"another {body.channel} account is already the default for {body.purpose}: "
                "unset its default first",
                account_id=str(default),
            )
    account = ChannelAccount(**body.model_dump())
    s.add(account)
    await flush_or_conflict(s)
    await s.refresh(account)
    return ChannelAccountOut.model_validate(account)


async def flush_or_conflict(s: AsyncSession) -> None:
    """The unique keys are the last word when two admins save at the same moment: 409, not 500."""
    try:
        await s.flush()
    except IntegrityError as exc:
        raise Conflict(
            "conflicts with an existing channel account (same provider account, or a second default)"
        ) from exc


# ------------------------------------------------------------------ message templates
async def supersede_live(s: AsyncSession, channel: str, name: str, language: str) -> None:
    """The live version steps down (kept as history) before another one becomes live."""
    stmt = select(MessageTemplate).where(
        MessageTemplate.channel == channel,
        MessageTemplate.name == name,
        MessageTemplate.language == language,
        MessageTemplate.provider_status == LIVE,
    )
    for t in (await s.execute(stmt.with_for_update())).scalars().all():
        t.provider_status = "superseded"
    await s.flush()


async def latest_template(s: AsyncSession, channel: str, name: str, language: str) -> MessageTemplate | None:
    stmt = (
        select(MessageTemplate)
        .where(
            MessageTemplate.channel == channel,
            MessageTemplate.name == name,
            MessageTemplate.language == language,
        )
        .order_by(MessageTemplate.version.desc())
        .with_for_update()
    )
    return (await s.execute(stmt)).scalars().first()


async def save_template(
    s: AsyncSession,
    body: TemplateIn,
    *,
    status: str,
    by: str,
    latest: MessageTemplate | None,
    provider_name: str | None = None,
) -> MessageTemplate:
    """Write a template under the version rules: a version not yet live (draft, submitted, rejected) is
    changed in place; otherwise a new version is added (a WhatsApp one under its own name, `quote_ready_v2`,
    for Meta). A version that becomes live first retires the one sent so far (one live version at a time)."""
    fields = body.model_dump(include={"category", "subject", "body", "variables"})
    if status == LIVE:
        await supersede_live(s, body.channel, body.name, body.language)
    if latest is not None and latest.provider_status in NOT_YET_LIVE:
        row = latest
        for k, v in fields.items():
            setattr(row, k, v)
        row.provider_status, row.created_by = status, by
        if provider_name is not None:
            row.provider_name = provider_name
    else:
        version = latest.version + 1 if latest is not None else 1
        if provider_name is None and body.channel == "whatsapp" and version > 1:
            provider_name = f"{body.name}_v{version}"
        row = MessageTemplate(
            channel=body.channel,
            name=body.name,
            language=body.language,
            version=version,
            provider_name=provider_name,
            provider_status=status,
            created_by=by,
            **fields,
        )
        s.add(row)
    await s.flush()
    await s.refresh(row)
    return row


def _same_content(row: MessageTemplate, entry: TemplateIn) -> bool:
    return (
        row.category == entry.category
        and (row.subject or None) == entry.subject
        and row.body == entry.body
        and list(row.variables) == entry.variables
    )


@dataclass(slots=True)
class TemplateImportReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    approved: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)


async def import_templates(
    s: AsyncSession, entries: list[TemplateFileEntry], *, by: str
) -> TemplateImportReport:
    """Launch-day load of the approved templates (GO_LIVE_CHECKLIST D). Idempotent: a template whose newest
    version already has the same text is left alone (only Meta's approval, if the file now records it, is
    applied); a changed text follows the version rules of `save_template`. Nothing is ever deleted."""
    report = TemplateImportReport()
    for e in entries:
        label = f"{e.channel}/{e.name}/{e.language}"
        status = e.provider_status or default_status(e.channel)
        latest = await latest_template(s, e.channel, e.name, e.language)
        if latest is not None and _same_content(latest, e):
            if status == LIVE and latest.provider_status in NOT_YET_LIVE:
                await supersede_live(s, e.channel, e.name, e.language)
                latest.provider_status = LIVE
                await s.flush()
                report.approved.append(f"{label} v{latest.version}")
            else:
                report.unchanged.append(f"{label} v{latest.version}")
            continue
        row = await save_template(s, e, status=status, by=by, latest=latest, provider_name=e.provider_name)
        (report.created if latest is None else report.updated).append(f"{label} v{row.version} {status}")
    return report
