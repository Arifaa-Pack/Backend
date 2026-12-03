"""Retention (T20): lost leads anonymised after 12 months, open leads idle 24 months closed and
anonymised, won customers kept 5 years after their last win.

Anonymising blanks the person's identifiers in the CRM and emits CONTACT_ANONYMISED with the recipient
hashes computed BEFORE blanking, so automation and agents can purge their own copies (chats, audio,
transcripts) without the CRM ever sending them the raw address. Deal and order rows stay for reporting.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import ColumnElement, Exists, Select, and_, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.event_payloads import ContactAnonymised
from kx.core.identity import Channel, recipient_hash
from kx.core.retention import PruneRule
from kx.core.settings import RetentionSettings
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Company, Contact, Deal, TimelineEvent
from kx.crm.rules import OPEN_STAGES

MESSAGE_KINDS: Final = ("message_in", "message_out", "call")
BATCH: Final = 200


def months_ago(now: datetime, months: int) -> datetime:
    return now - timedelta(days=round(months * 30.4375))


# every identifier of the person on the contact record, blanked when they are anonymised (§22, #124); the
# Telegram chat id is an address like the phone (#116) and the WhatsApp profile name is a name they chose
IDENTIFYING: Final = (
    "full_name",
    "designation",
    "phone_e164",
    "whatsapp_e164",
    "email",
    "telegram_chat_id",
    "whatsapp_profile_name",
    "visitor_ref",
)


def contact_hashes(c: Contact) -> tuple[str, ...]:
    """The recipient hash of every address the CRM holds for the person: automation and the agents purge
    their copies by these, and keep them as the stop (the raw address never leaves the CRM)."""
    pairs: tuple[tuple[Channel, str | None], ...] = (
        ("phone", c.phone_e164),
        ("whatsapp", c.whatsapp_e164),
        ("email", c.email),
        ("telegram", c.telegram_chat_id),
    )
    return tuple(sorted({recipient_hash(ch, addr) for ch, addr in pairs if addr}))


async def anonymise_contact(session: AsyncSession, contact: Contact, reason: str, now: datetime) -> None:
    hashes = contact_hashes(contact)
    for attr in IDENTIFYING:
        setattr(contact, attr, None)
    contact.anonymised_at = now
    await session.execute(
        update(TimelineEvent)
        .where(TimelineEvent.contact_id == contact.id, TimelineEvent.kind.in_(MESSAGE_KINDS))
        .values(summary="[removed under retention policy]")
    )
    # M8: unverified emails sit on the buyer's deal without the contact (never linked by address alone)
    await session.execute(
        update(TimelineEvent)
        .where(
            TimelineEvent.kind == "message_in_unverified",
            TimelineEvent.deal_id.in_(select(Deal.id).where(Deal.primary_contact_id == contact.id)),
        )
        .values(summary="[removed under retention policy]")
        .execution_options(synchronize_session=False)
    )
    # D8: the AI's summary of the conversation is a copy of what the buyer said (the transcripts are deleted)
    await session.execute(
        update(Deal)
        .where(Deal.primary_contact_id == contact.id)
        .values(ai_summary=None, ai_summary_at=None)
        .execution_options(synchronize_session=False)
    )
    if contact.company_id is not None:
        others = await session.scalar(
            select(func.count()).where(
                Contact.company_id == contact.company_id,
                Contact.id != contact.id,
                Contact.anonymised_at.is_(None),
            )
        )
        if not others:
            await session.execute(
                update(Company)
                .where(Company.id == contact.company_id)
                .values(name="[anonymised]", vat_trn=None, website=None, notes=None, anonymised_at=now)
            )
    await session.flush()
    await record(
        session,
        Actor.system("retention"),
        "contact.anonymised",
        "contact",
        contact.id,
        after={"reason": reason},
        emit=Emit(
            ev.CONTACT_ANONYMISED,
            "contact",
            contact.id,
            ContactAnonymised(contact_ref=contact.id, recipient_hashes=hashes),
        ),
    )


def _live_contacts() -> Select[Contact]:
    return select(Contact).where(Contact.anonymised_at.is_(None))


def _has_deal(*conds: ColumnElement[bool]) -> Exists:
    return exists().where(Deal.primary_contact_id == Contact.id, *conds)


async def run_retention(session: AsyncSession, deps: CrmDeps) -> dict[str, int]:
    """One pass of the three §22 policies (daily job). Returns counts per policy. A policy set to 0 never
    runs: #73 (1 Dec) switched all three off (nothing deleted or anonymised for now); they are ready to switch
    on."""
    s = await deps.settings.get(session)
    counts = {"lost": 0, "idle": 0, "won": 0}
    if not (
        s.retention_lost_lead_months or s.retention_open_lead_chat_months or s.retention_won_customer_years
    ):
        return counts
    return await _policies(session, deps, s, counts)


async def _policies(
    session: AsyncSession, deps: CrmDeps, s: BusinessSettings, counts: dict[str, int]
) -> dict[str, int]:
    now = deps.now()
    open_stages = [st.value for st in OPEN_STAGES]
    if s.retention_lost_lead_months:
        await _lost_leads(session, s, now, open_stages, counts)
    if s.retention_open_lead_chat_months:
        await _idle_leads(session, s, now, open_stages, counts)
    if s.retention_won_customer_years:
        await _won_customers(session, s, now, open_stages, counts)
    return counts


async def _lost_leads(
    session: AsyncSession, s: BusinessSettings, now: datetime, open_stages: list[str], counts: dict[str, int]
) -> None:
    lost_cut = months_ago(now, s.retention_lost_lead_months)

    # 1. lost leads: every deal lost > 12 months ago, nothing open or won since
    lost = (
        _live_contacts()
        .where(
            _has_deal(Deal.stage == DealStage.LOST.value, Deal.lost_at < lost_cut),
            ~_has_deal(Deal.stage.in_([*open_stages, DealStage.WON.value])),
            ~_has_deal(Deal.lost_at >= lost_cut),
        )
        .limit(BATCH)
    )
    for c in (await session.execute(lost)).scalars():
        await anonymise_contact(session, c, "lost_lead", now)
        counts["lost"] += 1


async def _idle_leads(
    session: AsyncSession, s: BusinessSettings, now: datetime, open_stages: list[str], counts: dict[str, int]
) -> None:
    """2. open leads with no activity for 24 months: close as LOST (no response) and anonymise."""
    idle_cut = months_ago(now, s.retention_open_lead_chat_months)
    idle = (
        select(Deal)
        .join(Contact, Contact.id == Deal.primary_contact_id)
        .where(
            Contact.anonymised_at.is_(None),
            Deal.stage.in_(open_stages),
            Deal.updated_at < idle_cut,
            ~exists().where(TimelineEvent.deal_id == Deal.id, TimelineEvent.at >= idle_cut),
        )
        .limit(BATCH)
        .with_for_update(of=Deal, skip_locked=True)
    )
    actor = Actor.system("retention")
    for deal in list((await session.execute(idle)).scalars()):
        await deal_svc.move_stage(
            session,
            deal,
            DealStage.LOST,
            actor,
            now=now,
            lost_reason="no_response_postponed",
            reason="retention: idle 24 months",
        )
        await anonymise_contact(session, await deal_svc.contact_of(session, deal), "idle_open_lead", now)
        counts["idle"] += 1


async def _won_customers(
    session: AsyncSession, s: BusinessSettings, now: datetime, open_stages: list[str], counts: dict[str, int]
) -> None:
    """3. won customers: last win older than 5 years and nothing open."""
    won_cut = now - timedelta(days=round(s.retention_won_customer_years * 365.25))
    last_win = (
        select(func.max(Deal.won_at))
        .where(Deal.primary_contact_id == Contact.id)
        .correlate(Contact)
        .scalar_subquery()
    )
    won = (
        _live_contacts()
        .where(and_(last_win.is_not(None), last_win < won_cut), ~_has_deal(Deal.stage.in_(open_stages)))
        .limit(BATCH)
    )
    for c in (await session.execute(won)).scalars():
        await anonymise_contact(session, c, "won_customer_expired", now)
        counts["won"] += 1


__all__ = ["anonymise_contact", "contact_hashes", "months_ago", "run_retention"]


def plumbing_rules(r: RetentionSettings) -> tuple[PruneRule, ...]:
    """D48: the only rows the nightly job deletes from the crm database (Business tier): published outbox,
    handled inbox and old idempotency keys. Deals, quotes, audit and timeline are never deleted; the policies
    above anonymise (§22)."""
    return (
        PruneRule("crm", "outbox_events", "published_at", r.plumbing_days),
        PruneRule("crm", "inbox_events", "processed_at", r.plumbing_days),
        PruneRule("crm", "idempotency_keys", "created_at", r.plumbing_days),
    )
