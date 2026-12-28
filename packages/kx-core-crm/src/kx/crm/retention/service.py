"""Retention (T20): lost leads anonymised after 12 months, open leads idle 24 months closed and
anonymised, won customers kept 5 years after their last win.

Anonymising blanks the person's identifiers in the CRM and emits CONTACT_ANONYMISED with the recipient
hashes computed BEFORE blanking, so automation and agents can purge their own copies (chats, audio,
transcripts) without the CRM ever sending them the raw address. Deal and order rows stay for reporting.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Final

from sqlalchemy import (
    ColumnElement,
    Exists,
    Select,
    Text,
    and_,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.event_payloads import ContactAnonymised, StaffNotice
from kx.core.identity import Channel, recipient_hash
from kx.core.logging import get_logger
from kx.core.retention import PruneRule
from kx.core.settings import RetentionSettings
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm._shared.telegram_chats import buyer_hashes, of_the_saved_buyer
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    AuditEvent,
    ChangeRequest,
    Company,
    Contact,
    ContactExpiredDetail,
    ContactTelegramChat,
    Deal,
    Payment,
    Quote,
    QuoteVersion,
    Task,
    TimelineEvent,
)
from kx.crm.quotes.api import FileRemover
from kx.crm.rules import OPEN_STAGES

MESSAGE_KINDS: Final = ("message_in", "message_out", "call")
_KEPT_OF_A_ROW: Final = ("field", "line_no", "type", "state")  # of a change-request card, after an erase
# #132 (4 Dec SRS review): timeline lines that copy the buyer's own words or contact details (the website
# enquiry note, the stop words, a change request, the contact capture, the AI's notes and hand-overs)
BUYER_TEXT_KINDS: Final = (
    "note",
    "opt_out",
    "change_request",
    "final_quote_needed",
    "open_request",
    "order_change",
    "contact",
    "contact_match",
    "contact_merged",
    "phone",
    "summary",
    "ai_note",
    "ai_handoff",
    "reminder_asked",
)
# keys of task payloads that hold the buyer's words (the stop review, a message nobody answered, a reason;
# #232 the win-back message written from their conversation)
BUYER_TEXT_KEYS: Final = ("buyer_text", "buyer_reason", "message", "ask_unit_price_words", "draft", "sent")
REMOVED: Final = "[removed under retention policy]"
BATCH: Final = 200


log = get_logger(__name__)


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
    """The buyer's personal data goes, with that of the website visits shown under them (28 Dec: they repeat
    the buyer's phone or email)."""
    for visit in await deal_svc.shown_with(session, contact):
        if deal_svc.buyer_id_of(visit) == contact.id:
            await anonymise_contact(session, visit, reason, now)
    # #365: all phones; never the saved buyer's address that a visitor only typed (28 Dec)
    theirs = {*contact_hashes(contact), *await buyer_hashes(session, contact)}
    hashes = tuple(sorted(theirs - await of_the_saved_buyer(session, contact)))
    await session.execute(delete(ContactTelegramChat).where(ContactTelegramChat.contact_id == contact.id))
    for attr in IDENTIFYING:
        setattr(contact, attr, None)
    contact.anonymised_at = now
    contact.confirmed_at, contact.contact_check = None, {}  # #179: the check's hashes of the details
    # #216 / #297: the buyer's expired phones, emails and Telegram ids (the notes may name the buyer)
    await session.execute(
        update(ContactExpiredDetail)
        .where(ContactExpiredDetail.contact_id == contact.id)
        .values(value=None, note="[removed under retention policy]")
    )
    await session.execute(
        update(TimelineEvent)
        .where(TimelineEvent.contact_id == contact.id, TimelineEvent.kind.in_(MESSAGE_KINDS))
        .values(summary="[removed under retention policy]", summary_en=None)  # #323: its English too
    )
    # M8: unverified emails sit on the buyer's deal without the contact (never linked by address alone)
    await session.execute(
        update(TimelineEvent)
        .where(
            TimelineEvent.kind == "message_in_unverified",
            TimelineEvent.deal_id.in_(select(Deal.id).where(Deal.primary_contact_id == contact.id)),
        )
        .values(summary="[removed under retention policy]", summary_en=None)
        .execution_options(synchronize_session=False)
    )
    # D8: the AI's summary of the conversation is a copy of what the buyer said (the transcripts are deleted);
    # #132: the LOST note too (free text about the buyer)
    await session.execute(
        update(Deal)
        .where(Deal.primary_contact_id == contact.id)
        .values(ai_summary=None, ai_summary_at=None, lost_note=None)
        .execution_options(synchronize_session=False)
    )
    await _erase_buyer_text(session, contact)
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


async def _erase_buyer_text(session: AsyncSession, contact: Contact) -> None:
    """#132 (decided 3 Dec; found 4 Dec in the SRS review): the buyer's words outside the message lines go
    too: the timeline lines that copy them, the change requests' exact words (and translation) and AI notes,
    and the buyer's text kept in task payloads. Numbers, amounts and stages stay. The audit log is
    write-once by design (a trigger refuses updates), so its rows are not touched (OPEN_QUESTIONS #157)."""
    deals = select(Deal.id).where(Deal.primary_contact_id == contact.id)
    await session.execute(
        update(TimelineEvent)
        .where(
            TimelineEvent.deal_id.in_(deals) | (TimelineEvent.contact_id == contact.id),
            TimelineEvent.kind.in_(BUYER_TEXT_KINDS),
        )
        .values(summary=REMOVED, summary_en=None)
        .execution_options(synchronize_session=False)
    )
    for card in (
        await session.execute(select(ChangeRequest).where(ChangeRequest.deal_id.in_(deals)))
    ).scalars():
        card.buyer_text, card.buyer_text_en, card.ai_notes = REMOVED, None, None
        card.chat_before = card.ai_answer = None
        # what changed and how it ended stays; the question, the place and their words go (28 Dec)
        card.fields = [{k: v if k in _KEPT_OF_A_ROW else None for k, v in row.items()} for row in card.fields]
    await session.flush()
    stripped: ColumnElement[Any] = Task.payload.expression
    for key in BUYER_TEXT_KEYS:
        stripped = stripped.op("-")(key)
    await session.execute(
        update(Task)
        .where(Task.deal_id.in_(deals))
        .values(payload=stripped)
        .execution_options(synchronize_session=False)
    )


async def erase_files(session: AsyncSession, deps: CrmDeps, contact: Contact, now: datetime) -> int:
    """#132 (decided 3 Dec): a buyer who asks for their information to be deleted gets it deleted, files
    included: the quote PDFs and Requirement Summary PDFs we sent them and their payment proofs are removed
    from storage, and the payment references and notes are cleared. Deals, quotes and orders keep only their
    numbers and amounts, with no personal data. Returns how many files were removed (a file that cannot be
    removed now is logged; its key is cleared either way)."""
    deals = select(Deal.id).where(deal_svc.deals_of(contact.id))
    versions = list(
        (
            await session.execute(
                select(QuoteVersion)
                .join(Quote, Quote.id == QuoteVersion.quote_id)
                .where(Quote.deal_id.in_(deals), QuoteVersion.pdf_s3_key.is_not(None))
            )
        ).scalars()
    )
    payments = list((await session.execute(select(Payment).where(Payment.deal_id.in_(deals)))).scalars())
    summaries = (
        await session.execute(
            select(AuditEvent.after).where(
                AuditEvent.action == "deal.requirement_summary",
                AuditEvent.entity_id.in_(select(cast(Deal.id, Text)).where(deal_svc.deals_of(contact.id))),
            )
        )
    ).scalars()
    keys = [v.pdf_s3_key for v in versions if v.pdf_s3_key]
    keys += [p.proof_s3_key for p in payments if p.proof_s3_key]
    keys += [str(a["pdf_s3_key"]) for a in summaries if a and a.get("pdf_s3_key")]
    for v in versions:
        v.pdf_s3_key = None
    for pay in payments:
        pay.proof_s3_key = pay.reference = pay.note = None
    await session.flush()
    removed = 0
    remover = deps.uploader if isinstance(deps.uploader, FileRemover) else None
    for key in dict.fromkeys(keys):
        if remover is None:
            break
        try:
            await remover.remove(key)
            removed += 1
        except Exception:  # storage down: the key is cleared, the orphan is logged for a person to remove
            log.warning("retention.file_not_removed", key=key, exc_info=True)
    await record(
        session,
        Actor.system("retention"),
        "contact.files_erased",
        "contact",
        contact.id,
        after={"files": len(dict.fromkeys(keys)), "removed": removed, "at": now.isoformat()},
    )
    return removed


def _live_contacts() -> Select[Contact]:
    return select(Contact).where(Contact.anonymised_at.is_(None))


def _has_deal(*conds: ColumnElement[bool]) -> Exists:
    """A deal of the buyer, or of a website visit shown under them (28 Dec): such a visit keeps them alive."""
    return exists().where(_theirs(), *conds)


def _theirs() -> ColumnElement[bool]:
    visit = aliased(Contact)
    shown = select(visit.id).where(visit.same_as_id == Contact.id, visit.same_as_why.in_(("typed", "joined")))
    return or_(Deal.primary_contact_id == Contact.id, Deal.primary_contact_id.in_(shown.correlate(Contact)))


async def run_retention(session: AsyncSession, deps: CrmDeps) -> dict[str, int]:
    """One pass of the three §22 policies (daily job). Returns counts per policy. A policy set to 0 never
    runs: #73 (1 Dec) switched all three off (nothing deleted or anonymised for now); they are ready to switch
    on."""
    s = await deps.settings.get(session)
    counts = {"lost": 0, "idle": 0, "won": 0}
    counts |= await requested_erasures(session, deps)  # #303: always, whatever the §22 switches say
    if not (
        s.retention_lost_lead_months or s.retention_open_lead_chat_months or s.retention_won_customer_years
    ):
        return counts
    return await _policies(session, deps, s, counts)


async def requested_erasures(session: AsyncSession, deps: CrmDeps) -> dict[str, int]:
    """#303 (16 Dec, Hamthan): the buyers who asked for their data to be deleted and confirmed it are hidden
    at once (`contacts.erase_after`); this nightly pass reminds the manager the day before ("erased tomorrow;
    restore it today if this was a mistake") and erases them for good on the day (anonymised as §22: invoice
    numbers and amounts stay, VAT law). A buyer the manager restored is never erased."""
    now = deps.now()
    stmt = select(Contact).where(Contact.erase_after.is_not(None)).order_by(Contact.erase_after).limit(BATCH)
    counts = {"erase_reminders": 0, "erased": 0, "erase_cancelled": 0}
    for contact in (await session.execute(stmt)).scalars().all():
        due = contact.erase_after
        assert due is not None
        if contact.deleted_at is None:  # restored by the manager: the erase is cancelled
            contact.erase_after, contact.erase_reminded_at = None, None
            counts["erase_cancelled"] += 1
        elif due <= now:
            await anonymise_contact(session, contact, "deletion_request", now)
            contact.erase_after = None
            counts["erased"] += 1
        elif due - timedelta(days=1) <= now and contact.erase_reminded_at is None:
            await _erase_reminder(session, contact, due)
            contact.erase_reminded_at = now
            counts["erase_reminders"] += 1
    await session.flush()
    return counts


async def _erase_reminder(session: AsyncSession, contact: Contact, due: datetime) -> None:
    """#303: the second notice to the manager, the day before the erase."""
    deal_ref = await session.scalar(
        select(Deal.id).where(Deal.primary_contact_id == contact.id).order_by(Deal.created_at.desc()).limit(1)
    )
    manager = await staff.manager_user(session)
    who = contact.full_name or "a buyer"
    await record(
        session,
        Actor.system("retention"),
        "contact.erase_reminder",
        "contact",
        contact.id,
        after={"erase_after": due.isoformat()},
        emit=Emit(
            ev.STAFF_NOTICE,
            "contact",
            contact.id,
            StaffNotice(
                deal_ref=deal_ref,
                notify=(staff.staff_contact(manager),),
                text=f"Tomorrow ({due:%d %b %Y}) the data of {who} is erased for good: the buyer asked for "
                "it. If this was a mistake, restore the buyer from Deleted items today.",
                key=f"erase-reminder:{contact.id}",
            ),
        ),
    )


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
    last_win = select(func.max(Deal.won_at)).where(_theirs()).correlate(Contact).scalar_subquery()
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
