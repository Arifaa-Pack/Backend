"""Single-use send grants: the cross-database quote gate.

The CRM issues a grant whenever a human approval releases a buyer-facing quote: approval 1
(commercial quote) and approval 2 (MD, final agreed quote). It binds ONE content hash
(kx.core.identity.priced_content_sha256 over body + PDF hash) to ONE recipient (taken from the
contact record, never from the AI) on ONE channel, for `grant.ttl_hours`. Automation must consume it
(crm.consume_send_grant, atomic and idempotent per message id) immediately before sending; a False
answer means the message must not leave.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import DealStage
from kx.core.errors import RuleViolation
from kx.core.identity import new_id, recipient_hash
from kx.crm._shared.buyer_channels import WrittenChannel, address_on
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import api as deal_svc
from kx.crm.models import Contact, Deal, Quote, QuoteSendGrant, QuoteVersion

SendChannel = WrittenChannel  # whatsapp | email | telegram (#116: a Telegram buyer is quoted on Telegram)
# without a usable preference (none, or "phone": calls are not a written channel): the chat channels first,
# Telegram before WhatsApp, then email. A Telegram chat exists only when the buyer wrote to the bot, so it is
# their channel (#116, #127 Telegram first). Live Telegram test, 3 Dec: a Telegram buyer who wrote "my mobile
# +971..." got preferred_channel "phone"; WhatsApp came first (its address falls back to the phone) and the
# quote went to a WhatsApp the buyer never used, blocked (window closed): the buyer got no quotation.
_DEFAULT_ORDER: Final[tuple[SendChannel, ...]] = ("telegram", "whatsapp", "email")
_CONSUME = text("SELECT crm.consume_send_grant(:g, :s, :m, :r)")


def recipient(contact: Contact) -> tuple[SendChannel, str]:
    """Channel + address from the contact record: the buyer's preference (WhatsApp, Telegram or email) when
    the record has an address for it, else WhatsApp, else Telegram, else email."""
    preferred = next((c for c in _DEFAULT_ORDER if c == contact.preferred_channel), None)
    for channel in ((preferred,) if preferred else ()) + _DEFAULT_ORDER:
        if address := address_on(contact, channel):
            return channel, address
    raise RuleViolation("contact has no WhatsApp number, Telegram chat or email to send the quote to")


def recipient_on(contact: Contact, channel: SendChannel) -> tuple[SendChannel, str]:
    """The contact's own address on one given channel (fallback sends, D32; a staff reply on a chosen
    channel)."""
    if not (address := address_on(contact, channel)):
        raise RuleViolation(f"contact has no {channel} address", reason="no_address")
    return channel, address


GrantPolicy = Literal["sales", "manager", "md", "within_range"]  # who released it (D1)


async def issue_grant(
    session: AsyncSession,
    *,
    version: QuoteVersion,
    approval_id: uuid.UUID | None,
    policy: GrantPolicy,
    contact: Contact,
    sha: str,
    s: BusinessSettings,
    actor: Actor,
    channel_override: SendChannel | None = None,
) -> tuple[QuoteSendGrant, SendChannel, str]:
    """Issue one grant. Its lifetime runs on the **database** clock, the same clock
    `crm.consume_send_grant` checks, so the security boundary never depends on an app server's clock.
    `channel_override` serves the D32 fallback (a WhatsApp quote not delivered goes by email): the
    address still comes from the contact record, never from the caller."""
    channel, address = recipient_on(contact, channel_override) if channel_override else recipient(contact)
    grant = QuoteSendGrant(
        id=new_id(),
        quote_version_id=version.id,
        approval_id=approval_id,
        policy=policy,
        content_sha256=sha,
        channel=channel,
        recipient_hash=recipient_hash(channel, address),
        issued_at=func.now(),
        expires_at=func.now() + timedelta(hours=s.grant_ttl_hours),
    )
    session.add(grant)
    await session.flush()
    await session.refresh(grant, ["issued_at", "expires_at"])
    await record(
        session,
        actor,
        "grant.issued",
        "quote_send_grant",
        grant.id,
        after={
            "quote_version_id": version.id,
            "channel": channel,
            "policy": policy,
            "expires_at": grant.expires_at,
        },
    )
    return grant, channel, address


async def revoke_open(
    session: AsyncSession, version_ids: Iterable[uuid.UUID], reason: str, now: datetime
) -> None:
    """Superseded or cancelled versions must never be sendable again."""
    ids = list(version_ids)
    if ids:
        await session.execute(
            update(QuoteSendGrant)
            .where(
                QuoteSendGrant.quote_version_id.in_(ids),
                QuoteSendGrant.consumed_at.is_(None),
                QuoteSendGrant.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason)
        )


async def consume_grant(
    session: AsyncSession,
    s: BusinessSettings,
    *,
    grant_id: uuid.UUID,
    sha: str,
    message_id: uuid.UUID,
    rcpt_hash: str,
    now: datetime,
) -> bool:
    """Atomic consume in SQL. The first successful consume marks the version 'sent' and schedules the
    day 2/5/10 follow-ups; a retry of the same message returns True without repeating side effects."""
    ok = bool(await session.scalar(_CONSUME, {"g": grant_id, "s": sha, "m": message_id, "r": rcpt_hash}))
    actor = Actor.system("grant_consumer")
    if not ok:
        await record(
            session, actor, "grant.refused", "quote_send_grant", grant_id, after={"message_id": message_id}
        )
        return False
    row = (
        await session.execute(
            select(QuoteVersion, Deal)
            .join(QuoteSendGrant, QuoteSendGrant.quote_version_id == QuoteVersion.id)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .join(Deal, Deal.id == Quote.deal_id)
            .where(QuoteSendGrant.id == grant_id)
            .with_for_update(of=QuoteVersion)
        )
    ).one()
    version, deal = row.tuple()
    if version.status != "approved":
        return True  # idempotent retry: already sent
    version.status = "sent"
    await record(
        session,
        actor,
        "grant.consumed",
        "quote_send_grant",
        grant_id,
        after={"message_id": message_id, "quote_version_id": version.id},
        timeline=Timeline(
            "quote_sent",
            f"Quote version {version.version_no} sent",
            deal.id,
            deal.primary_contact_id,
            direction="out",
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
    )
    await deal_svc.on_quote_sent(session, s, deal, now, actor, valid_until=version.valid_until)  # D62-D64
    await _stage_after_sending(session, deal, version, actor, now)
    return True


async def _stage_after_sending(
    session: AsyncSession, deal: Deal, version: QuoteVersion, actor: Actor, now: datetime
) -> None:
    """#319 (16 Dec): a stage counts only once its quote reached the buyer. The first quote sent: QUALIFIED
    -> QUOTATION; the final quote sent (Approval 2 given): QUOTATION / NEGOTIATION -> READY_TO_CLOSE. A
    revised quote sent in NEGOTIATION keeps the stage (#327)."""
    stage = DealStage(deal.stage)
    if version.kind == "final" and stage in (DealStage.QUOTATION, DealStage.NEGOTIATION):
        await deal_svc.move_stage(
            session, deal, DealStage.READY_TO_CLOSE, actor, now=now, reason="final quote sent"
        )
    elif version.kind != "final" and stage is DealStage.QUALIFIED:
        await deal_svc.move_stage(session, deal, DealStage.QUOTATION, actor, now=now, reason="quote sent")
