"""Background work for the CRM: periodic job bodies and event handlers (no job-queue import: the app runs
them on Celery, D25).

Wire in the app:
    rt = CrmRuntime(databases, deps, publish=<publisher that hands crm outbox events to the bus>)
    periodic_jobs(rt)          # name -> coroutine for Beat (schedules in arifaa_pack.schedule)
    HANDLERS / dispatch(rt, e) # events the CRM consumes, run as `crm.handle_event` jobs

Each job runs in one CRM transaction and is safe to run twice: the sweep and the relay use
SKIP LOCKED, handlers are de-duplicated with kx.core.events.inbox_once in the same transaction.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import wraps
from typing import Any, Final

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.causes import FIXES
from kx.core.contracts import DealStage
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import (
    ConversationSummaryUpdated,
    DealQualified,
    MessageReceived,
    MessageStatus,
    OptedOut,
    PriceListChanged,
    PriceProposed,
    ProductPublished,
    QuoteNotDelivered,
    StaffNotice,
    StaffTelegramLinked,
    parse_payload,
)
from kx.core.events import Event, Publisher, inbox_once, relay_once
from kx.core.jobs import RetryLater
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.core.signed import read_staff_link
from kx.crm._shared import staff, telegram_chats
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.approvals import service as approvals
from kx.crm.catalogue import service as catalogue
from kx.crm.catalogue import website_gaps
from kx.crm.change_requests import service as change_requests
from kx.crm.contacts import consent, delivery, phone
from kx.crm.deals import (
    closing,
    empty_deals,
    followups,
    lost_proposals,
    reminders,
    summary,
    takeover,
    visitors,
    winback,
)
from kx.crm.deals import service as deal_svc
from kx.crm.deals.reminder_task import reminder_by_hand
from kx.crm.deps import CrmDeps
from kx.crm.models import Contact, Deal, StageHistory, User
from kx.crm.models.base import SCHEMA
from kx.crm.negotiation import service as negotiation
from kx.crm.notifications import alerts as staff_alerts
from kx.crm.pricing import fx
from kx.crm.pricing import proposals as price_proposals
from kx.crm.quotes import api as quotes
from kx.crm.quotes import expiry as quote_expiry
from kx.crm.quotes import issuing
from kx.crm.reports import scheduled as scheduled_reports
from kx.crm.retention import service as retention
from kx.crm.rules import OPEN_STAGES

log = get_logger(__name__)
_STAFF_KINDS: Final = frozenset({"approval_alert", "md_notice"})
_SIGNAL: Final[dict[str, phone.Signal]] = {"delivered": "delivered", "read": "read", "failed": "failed"}
_NOT_DELIVERED: Final = frozenset({"failed", "bounced"})
EventHandler = Callable[[AsyncSession, CrmDeps, Event], Awaitable[None]]
SUMMARY_CHARS: Final = 500
AI_SUMMARY_CHARS: Final = 1200
UNVERIFIED_KIND: Final = "message_in_unverified"  # M8 timeline kind: shown flagged, never a buyer reply


@dataclass(frozen=True, slots=True)
class CrmRuntime:
    databases: Databases
    deps: CrmDeps
    publish: Publisher


# ---------------------------------------------------------------- job bodies (plain async, testable)
async def run_fx_update(rt: CrmRuntime) -> dict[str, int]:
    """18 Nov: daily automatic FX rates (kx.crm.pricing.fx). Without a source configured, nothing happens."""
    source = rt.deps.fx_source
    if source is None:
        return {"skipped": 1}
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        run = await fx.update_rates(s, source, fx.wanted(rt.deps.base_currency))
    log.info(
        "fx.updated",
        as_of=str(run.as_of),
        saved=len(run.saved),
        refused=sorted(run.refused),
        missing=run.missing,
        kept_manual=run.kept_manual,
    )
    return {"saved": len(run.saved), "refused": len(run.refused), "missing": len(run.missing)}


async def run_approval_sweep(rt: CrmRuntime) -> int:
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        await reminders.announce_due(s, rt.deps.now())  # #378: a call or message the buyer asked for is due
        return await approvals.sweep_overdue(s, rt.deps) + await change_requests.sweep_escalations(s, rt.deps)


async def run_lost_proposals(rt: CrmRuntime) -> int:
    """Daily: deals to propose as LOST, and #367 (26 Dec) the empty ones (no product ever named) closed after
    30 days."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        await empty_deals.close_empty(s, rt.deps)
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        return await lost_proposals.propose_lost(s, rt.deps)


async def run_website_gaps(rt: CrmRuntime) -> int:
    """Daily: #381 (26 Dec) priced items the website does not show, which the AI cannot offer: the manager and
    the admin hear of each one once."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        new = await website_gaps.tell_new_gaps(s, rt.deps.now())
    if new:
        log.info("crm.website_gaps", new=new)
    return new


async def run_winback(rt: CrmRuntime) -> int:
    """Daily: #232 (16 Dec) a deal LOST 3 days ago gets one win-back message for its salesperson to check."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        return await winback.propose(s, rt.deps)


async def run_closing_reminders(rt: CrmRuntime) -> int:
    """Daily: #128 (3 Dec) a deal waiting at READY_TO_CLOSE is reminded (salesperson at 2, manager at 4)."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        return await closing.remind_closing(s, rt.deps)


async def run_price_staleness(rt: CrmRuntime) -> int:
    """Daily: expire quotes past their validity (§24); PRICE_STALE at warn/block level in cost mode (v2)."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        settings = await rt.deps.settings.get(s)
        stale = 0
        if settings.pricing_mode == "cost":  # D14: no staleness warning or block in price-list mode (v1)
            stale = await price_proposals.emit_stale(
                s, settings, rt.deps.now(), Actor.system("price_staleness")
            )
        expired = await quote_expiry.expire_quotes(s, rt.deps)  # D64, #129-#131: expiry and re-quotes
    log.info("crm.price_staleness", stale=stale, expired_quotes=expired)
    return stale


async def run_retention(rt: CrmRuntime) -> dict[str, int]:
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        counts = await retention.run_retention(s, rt.deps)
    log.info("crm.retention", **counts)
    return counts


async def run_scheduled_reports(rt: CrmRuntime) -> int:
    """§21: the daily summary and the weekly report, once each when their time (a setting) has passed."""
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        sent = await scheduled_reports.send_due(s, rt.deps)
    if sent:
        log.info("crm.scheduled_reports", sent=sent)
    return sent


async def run_outbox_relay(rt: CrmRuntime, limit: int = 100) -> int:
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        return await relay_once(s, SCHEMA, rt.publish, limit)


# ---------------------------------------------------------------- event handlers
def once(name: str) -> Callable[[EventHandler], EventHandler]:
    """Run the handler at most once per event (inbox row written in the handler's own transaction)."""

    def wrap(fn: EventHandler) -> EventHandler:
        @wraps(fn)
        async def handler(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
            if await inbox_once(session, SCHEMA, event.event_id, name):
                await fn(session, deps, event)

        return handler

    return wrap


@once("crm.price_proposed")
async def on_price_proposed(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """A scraper observation becomes a *proposed* material rate awaiting manager approval."""
    p = parse_payload(event, PriceProposed)
    if await price_proposals.propose_rate(session, p, Actor.system("price_scraper")) is None:
        log.warning("crm.price_proposed.unknown_material", material=p.material_code)


UNMATCHED_RETRY_WINDOW: Final = timedelta(seconds=60)


@once("crm.message_received")
async def on_message_received(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """Inbound buyer message -> deal timeline (text truncated; full chat stays in automation/agents)."""
    m = parse_payload(event, MessageReceived)
    if not m.sender_verified or m.junk:  # #145 (16 Dec): a junk email is shown and checked the same way
        await _unverified_message(session, deps, m)
        return
    deal = await _deal_for_message(session, m, proven=True)
    if deal is None:
        # D-3 (live test 18 Nov): the first message of a new buyer arrives while the agents are still creating
        # the deal (8 ms later in the test), so it was dropped. A fresh message is retried (6, 18, 42 s);
        # rolling back also removes the inbox row, so the retry runs the handler again.
        if deps.now() - m.received_at < UNMATCHED_RETRY_WINDOW:
            raise RetryLater(f"no deal yet for message {m.message_ref}")
        log.info("crm.message_received.unmatched", message_ref=str(m.message_ref))
        return
    # §8.1: a stop arrives as its own event (consent.opted_out.v1 -> on_opted_out); here only the timeline
    if m.channel == "whatsapp":  # §8.2: the buyer replied from that number -> Verified (+ profile name)
        contact = await session.get(Contact, deal.primary_contact_id)
        if contact is not None:
            await phone.apply_signal(session, contact, "reply", m.received_at, profile_name=m.profile_name)
    await record(
        session,
        Actor.system("inbound"),
        "message.received",
        "deal",
        deal.id,
        timeline=Timeline(
            "message_in",
            _summary(m),
            deal.id,
            deal.primary_contact_id,
            channel=m.channel,
            direction="in",
            ref_type="inbound_message",
            ref_id=str(m.message_ref),
            actor_type="buyer",
            at=m.received_at,  # in order on the timeline even when recorded after a retry (D-3)
        ),
    )
    # 19 Dec: on a channel a person took over, every buyer message alerts them and the salesperson at once
    await takeover.notify_buyer_wrote(session, deal, m.channel, str(m.message_ref), Actor.system("inbound"))
    # D63 (#98): the reply cancels what is pending; the one fresh sequence runs from the buyer's last message
    await followups.on_buyer_message(session, await deps.settings.get(session), deal, m.received_at)
    # #198 / #319 (16 Dec): the buyer replied after the quote reached them: QUOTATION -> NEGOTIATION by itself
    if DealStage(deal.stage) is DealStage.QUOTATION and await _after_the_quote(session, deal, m.received_at):
        await deal_svc.move_stage(
            session,
            deal,
            DealStage.NEGOTIATION,
            Actor.system("inbound"),
            now=deps.now(),
            reason="buyer replied to the quote",
        )
    # #138 (WP-E13): after a sent quote, a message the AI will not answer may be an acceptance nobody sees
    if DealStage(deal.stage) in negotiation.FALLBACK_STAGES and (
        why := await _why_the_ai_is_quiet(session, deps, deal, m.channel)
    ):
        await negotiation.final_quote_needed(
            session, deps, deal, why=why, channel=m.channel, text=m.text, actor=Actor.system("inbound")
        )


async def _after_the_quote(session: AsyncSession, deal: Deal, received_at: datetime) -> bool:
    """#198: the message came after the quote reached the buyer (the deal entered QUOTATION when it was
    sent, #319); a message written before it is no reply to it."""
    entered = await session.scalar(
        select(func.max(StageHistory.at)).where(
            StageHistory.deal_id == deal.id, StageHistory.to_stage == DealStage.QUOTATION.value
        )
    )
    return entered is not None and received_at >= entered


async def _why_the_ai_is_quiet(
    session: AsyncSession, deps: CrmDeps, deal: Deal, channel: str
) -> negotiation.NoAnswerWhy | None:
    """#138: why the AI will not answer this buyer message on its merits, from the same CRM state the agents'
    router reads (D65, #113): the AI switched off, the channel taken over (quiet, or the 12-hour holding
    line), or an open special-price / review request (it only holds the buyer on the price). An open change
    request is left out: the buyer asked for a change, a revised quote follows from the card. None = the AI
    answers (an opt-out is silent too, but no quote may go to that buyer)."""
    s = await deps.settings.get(session)
    if not (deal.ai_enabled and s.flag("ai_enabled", True)):  # the deal's own switch or the company's
        return "ai_off"
    quiet, fallback = await takeover.channel_state(session, s, deal, deps.now())
    if channel in quiet or channel in fallback:
        return "taken_over"
    match await takeover.open_request(session, deal):
        case "special_price":
            return "special_price"
        case "review":
            return "review"
        case _:
            return None


def _summary(m: MessageReceived) -> str:
    """The timeline line: the text, marked when it is a voice note's transcript (#106: no audio is kept)."""
    if m.voice_note:
        return ("Voice note: " + m.text)[:SUMMARY_CHARS] if m.text else "(voice note with no words)"
    return m.text[:SUMMARY_CHARS] or "(attachment)"


@once("crm.opted_out")
async def on_opted_out(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """§8.1 step 8: a stop automation applied (a rule, the unsubscribe link, the 24-hour timer). A stop the
    CRM decided itself (origin crm) is already applied."""
    p = parse_payload(event, OptedOut)
    if p.origin == "crm":
        return
    contact = await session.get(Contact, p.contact_ref) if p.contact_ref else None
    if contact is None and p.address_hashes:
        contact = await deal_svc.contact_by_recipient_hash(session, p.address_hashes[0])
    if contact is None:
        log.info("crm.opted_out.unknown_contact", log_ref=str(p.log_ref))
        return
    deal = await session.get(Deal, p.deal_ref) if p.deal_ref else None
    deal = deal or await _latest_deal(session, contact.id)
    await consent.apply_opt_out(
        session,
        deps,
        deal=deal,
        contact=contact,
        scope=p.scope,
        source=p.source,
        words=p.exact_words,
        reason=p.reason,
        decided_by=p.decided_by,
        channel=p.channel,
        actor=Actor.system(f"opt_out:{p.source}"),
    )
    missing = set(await telegram_chats.buyer_hashes(session, contact)) - set(p.address_hashes)
    if p.scope == "all" and (missing or p.contact_ref is None):
        # step 2 "stop at once, everywhere": automation knew one address (e.g. the email link); hand it the
        # person and every address the CRM holds
        await record(
            session,
            Actor.system(f"opt_out:{p.source}"),
            "consent.opt_out_extended",
            "contact",
            contact.id,
            emit=Emit(
                ev.CONSENT_OPTED_OUT,
                "contact",
                contact.id,
                p.model_copy(
                    update={
                        "contact_ref": contact.id,
                        "deal_ref": deal.id if deal else p.deal_ref,
                        "address_hashes": tuple(sorted(missing)),
                        "origin": "crm",
                        "log_ref": None,
                    }
                ),
            ),
        )


@once("crm.phone_status")
async def on_message_status(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """§8.2 step 3: read WhatsApp's signals silently (Delivered, Read, failed) for messages to the buyer. A
    message that never left (our gate, the kill switch, the provider's refusal) says nothing about the number.
    #382 (27 Dec): a message the buyer did not get, on any channel, is told to the salesperson; a WhatsApp
    Requirement Summary goes by email instead (§8.2 step 4)."""
    p = parse_payload(event, MessageStatus)
    if p.kind in _STAFF_KINDS:
        return
    deal = await session.get(Deal, p.deal_ref) if p.deal_ref is not None else None
    if p.error and p.error.startswith("unknown:"):  # D6: delivery unknown (any channel): tell, never a signal
        if deal is not None:
            await phone.delivery_unknown(session, deal, p.kind or "message", p.channel or "")
        return
    if p.channel == "whatsapp" and p.contact_ref is not None and not delivery.never_left(p):
        signal = _SIGNAL.get(p.status)
        contact = await session.get(Contact, p.contact_ref)
        if signal is not None and contact is not None:
            await phone.apply_signal(session, contact, signal, p.at)
    if deal is None or p.status not in _NOT_DELIVERED:
        return
    if p.kind == "summary_pdf" and p.channel == "whatsapp":
        await summary.summary_not_delivered(session, deps, deal)
    else:
        await delivery.tell_not_delivered(session, deal, p)
        if p.kind == delivery.BUYER_REMINDER:
            await reminder_by_hand(session, deal, told_at=p.at)  # its task is now the salesperson's


@once("crm.requirement_summary")
async def on_deal_qualified(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """§5 step 3 / §6.5 / §17 row 1: the qualified deal's Requirement Summary goes to the buyer; a deal a
    salesperson entered by hand also gets its first quote (#103, WP-E6), an AI deal at full qualification
    (#246)."""
    p = parse_payload(event, DealQualified)
    deal = await session.get(Deal, p.deal_ref)
    if deal is not None:
        await summary.send_requirement_summary(session, deps, deal)
        await _first_quote_of_manual_deal(session, deps, deal)
        await _first_quote_at_full_qualification(session, deps, deal)


async def _first_quote_at_full_qualification(session: AsyncSession, deps: CrmDeps, deal: Deal) -> None:
    """#246 (16 Dec, Hamthan): an AI deal gets its first quote as soon as it is fully qualified and the
    quotation channel is known, with no price word from the buyer; it still goes out only after Approval 1,
    and the AI tells the buyer it is being prepared. The deal row is locked first, as the AI's own request
    takes it (`CrmGatewayImpl.request_quote`), so the two never draft twice. A BASIC deal keeps the AI's
    request (the "Pricing needed" task). In its own savepoint, like the manual deal's."""
    if deal.source == "manual":  # _first_quote_of_manual_deal
        return
    deal = await deal_svc.get_deal(session, deal.id, lock=True)
    if DealStage(deal.stage) is not DealStage.QUALIFIED or deal.qualification != "full":
        return
    if await quotes.latest_version(session, deal.id) is not None:
        return
    try:
        quotes.recipient(await deal_svc.contact_of(session, deal))
    except RuleViolation:  # no WhatsApp, Telegram or email yet: the AI asks where, then requests the quote
        log.info("crm.first_quote.no_channel", deal_ref=str(deal.id))
        return
    deal_id = deal.id
    try:
        async with session.begin_nested():
            await quotes.draft_first_quote(session, deps, deal_id, Actor.system("full_qualification"))
    except Exception as exc:  # the summary still goes out; the salesperson can request the quote by hand
        log.warning(
            "crm.first_quote_failed",
            deal_ref=str(deal_id),
            error=type(exc).__name__,
            cause="first_quote_not_drafted",
            fix=FIXES["first_quote_not_drafted"],
            exc_info=True,
        )


async def _first_quote_of_manual_deal(session: AsyncSession, deps: CrmDeps, deal: Deal) -> None:
    """#103 (SRS §8 qualification levels; CRM-10): a deal entered by hand has no AI conversation, so nobody
    asked for its quote. FULL gets the automatic quotation (approval 1 by the salesperson, as usual), BASIC
    the "Pricing needed" task: the same code as the AI's quotation tool (`quotes.draft_first_quote`).
    Only a manual deal still QUALIFIED with no quote version (an AI deal is drafted by
    `_first_quote_at_full_qualification`, #246); a salesperson who pressed "Request quote" first already has a
    version. In its own savepoint: if
    drafting fails, the Requirement Summary still goes out and the salesperson can press "Request quote"."""
    if deal.source != "manual" or DealStage(deal.stage) is not DealStage.QUALIFIED:
        return
    if await quotes.latest_version(session, deal.id) is not None:
        return
    deal_id = deal.id
    try:
        async with session.begin_nested():
            await quotes.draft_first_quote(session, deps, deal_id, Actor.system("manual_deal"))
    except Exception:  # the summary must still go out; the salesperson can request the quote by hand
        log.warning("crm.manual_deal.first_quote_failed", deal_ref=str(deal_id), exc_info=True)


@once("crm.price_list_changed")
async def on_price_list_changed(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """#131 (decided 3 Dec): a catalogue price changed, so the sent list-price quotes it outdated expire now
    and their re-quotes are drafted for approval (a negotiated quote keeps its own 7 days, #130)."""
    p = parse_payload(event, PriceListChanged)
    await quote_expiry.expire_outdated(session, deps, frozenset(p.product_refs) or None)


@once("crm.cms_product")
async def on_product_published(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """§7 / D22: a CMS publish or unpublish mirrors the descriptive product record by product code."""
    await catalogue.mirror_product(session, parse_payload(event, ProductPublished), deps.now())


@once("crm.quote_not_delivered")
async def on_quote_not_delivered(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """D32: the same approved quote by email (its own grant), else the salesperson is told to call."""
    await issuing.resend_by_email(session, deps, parse_payload(event, QuoteNotDelivered))


@once("crm.ai_summary")
async def on_summary_updated(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """§7A.2 (D23): the short AI summary at the top of the deal page. A display field, not a business state:
    written without bumping the deal version (staff edits are not refused because the AI re-summarised),
    audited but kept off the timeline (it changes every few turns). An older summary never replaces a newer
    one (events can arrive out of order)."""
    p = parse_payload(event, ConversationSummaryUpdated)
    result = await session.execute(
        update(Deal)
        .where(
            Deal.id == p.deal_ref,
            (Deal.ai_summary_at.is_(None)) | (Deal.ai_summary_at < p.at),
        )
        .values(ai_summary=p.summary[:AI_SUMMARY_CHARS], ai_summary_at=p.at)
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", 0):
        await record(session, Actor.system("ai_summary"), "deal.ai_summary_updated", "deal", p.deal_ref)


async def _latest_deal(session: AsyncSession, contact_id: uuid.UUID) -> Deal | None:
    stmt = (
        select(Deal)
        .where(Deal.primary_contact_id == contact_id)
        .order_by(Deal.stage.in_([s.value for s in OPEN_STAGES]).desc(), Deal.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _unverified_message(session: AsyncSession, deps: CrmDeps, m: MessageReceived) -> None:
    """M8: an email whose SPF/DKIM/DMARC did not pass; #145 (16 Dec): or one the spam filter filed as junk.
    It goes on the timeline of the deal its address
    claims, flagged and not attributed to the contact (no contact update, no buyer-reply signal), and the
    manager and that deal's salesperson are alerted. Automation already skipped the stop rule; the agents
    do not answer it. #138: after a sent quote it may be an acceptance, so the salesperson also gets the
    `final_quote_needed` task (a person checks it and makes the final quote; nothing changes on its own)."""
    junk = m.junk and m.sender_verified  # #145: from the Junk folder (a forged one says so first)
    # by the address only: to show it, never to act on it
    claimed = await _deal_for_message(session, m, proven=False)
    manager = await staff.manager_user(session)
    owner = await staff.owner_of(session, claimed) if claimed is not None else None
    notify = tuple({u.id: staff.staff_contact(u) for u in (owner, manager) if u is not None}.values())
    where = f"Deal {claimed.number}" if claimed is not None else "Sales inbox"
    entity = ("deal", claimed.id) if claimed is not None else ("inbound_message", m.message_ref)
    await record(
        session,
        Actor.system("inbound"),
        "message.received_junk" if junk else "message.received_unverified",
        entity[0],
        entity[1],
        after={"sender_verified": m.sender_verified, "junk": m.junk, "message_ref": str(m.message_ref)},
        timeline=(
            Timeline(
                UNVERIFIED_KIND,
                f"{'Filed as junk' if junk else 'Sender not verified'}: {m.text}"[:SUMMARY_CHARS],
                claimed.id,
                None,  # not linked to the buyer's contact by the address alone
                channel=m.channel,
                direction="in",
                ref_type="inbound_message",
                ref_id=str(m.message_ref),
                actor_type="system",
                at=m.received_at,
            )
            if claimed is not None
            else None
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            entity[0],
            entity[1],
            StaffNotice(
                deal_ref=claimed.id if claimed is not None else None,
                notify=notify,
                text=f"{where}: the spam filter filed an email as junk. The AI did not answer it (it may be "
                "spam) and nothing was changed automatically; please check it in the CRM."
                if junk
                else f"{where}: an email failed the sender checks (SPF/DKIM/DMARC) and may be forged. The AI "
                "did not answer it and nothing was changed automatically; please check it.",
                key=f"{'junk' if junk else 'unverified'}-email:{m.message_ref}",
            ),
        ),
    )
    if claimed is not None and DealStage(claimed.stage) in negotiation.FALLBACK_STAGES:
        await negotiation.final_quote_needed(
            session,
            deps,
            claimed,
            why="unverified_email",
            channel=m.channel,
            text=m.text,
            actor=Actor.system("inbound"),
        )


async def _deal_for_message(session: AsyncSession, m: MessageReceived, *, proven: bool) -> Deal | None:
    """The deal a message belongs to. `proven`: the sender passed the checks, so the address is theirs: a
    website visitor who had typed it is this buyer after all (the quotation went to it, and this may be the
    answer)."""
    if m.channel == "telegram":
        await telegram_chats.telegram_wrote(session, m.from_address_hash)
    if m.deal_ref is not None and (deal := await session.get(Deal, m.deal_ref)) is not None:
        return deal
    contact_id = m.contact_ref
    if contact_id is None and (c := await deal_svc.contact_by_recipient_hash(session, m.from_address_hash)):
        contact_id = c.id
        if proven:
            await visitors.join_who_wrote(session, c, m.from_address_hash, Actor.system("inbound"))
    if contact_id is None:
        return None
    return await _latest_deal(session, contact_id)


@once("crm.staff_telegram_linked")
async def on_staff_telegram_linked(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """#149 (16 Dec): a staff member started the bot from the CRM's link: that chat becomes their Telegram
    alert channel (one chat, one user), and the chat is told so. A forged or expired link changes nothing."""
    linked = parse_payload(event, StaffTelegramLinked)
    user_id = read_staff_link(deps.link_secret, linked.payload, now=deps.now()) if deps.link_secret else None
    user = await session.get(User, user_id) if user_id is not None else None
    if user is None or not user.is_active:
        log.warning(
            "staff.telegram_link_refused",
            cause="staff_link_invalid",
            fix="the link is forged, older than 24 hours or for a deactivated user: open a new one in the "
            "CRM (Profile > Telegram)",
        )
        return
    await session.execute(
        update(User)
        .where(User.telegram_chat_id == linked.chat_id, User.id != user.id)
        .values(telegram_chat_id=None)
    )
    before = user.telegram_chat_id is not None
    user.telegram_chat_id = linked.chat_id
    await session.flush()
    only_telegram = staff.staff_contact(user).model_copy(update={"whatsapp": None, "email_alerts": False})
    await record(
        session,
        Actor.system("telegram"),
        "user.telegram_linked",
        "user",
        user.id,
        before={"telegram_linked": before},
        after={"telegram_linked": True},
        emit=Emit(
            ev.STAFF_NOTICE,
            "user",
            user.id,
            StaffNotice(
                deal_ref=None,
                notify=(only_telegram,),
                text=f"{user.full_name}: Telegram alerts are on. CRM notices will also come to this chat.",
                key=f"telegram-linked:{user.id}:{linked.chat_id}",
            ),
        ),
    )


@once("crm.staff_alert")
async def on_staff_alert(session: AsyncSession, deps: CrmDeps, event: Event) -> None:
    """D71 (#2): the CRM bell and the browser push for a staff alert (automation sends WhatsApp / email)."""
    await staff_alerts.on_staff_alert(session, deps, event)


HANDLERS: Final[dict[str, EventHandler]] = {
    **dict.fromkeys(staff_alerts.ALERT_EVENTS, on_staff_alert),
    ev.PRICE_PROPOSED: on_price_proposed,
    ev.MESSAGE_RECEIVED: on_message_received,
    ev.CONSENT_OPTED_OUT: on_opted_out,
    ev.MESSAGE_STATUS: on_message_status,
    ev.DEAL_QUALIFIED: on_deal_qualified,
    ev.CONVERSATION_SUMMARY_UPDATED: on_summary_updated,
    ev.CATALOGUE_PRODUCT_PUBLISHED: on_product_published,
    ev.PRICE_LIST_CHANGED: on_price_list_changed,
    ev.QUOTE_NOT_DELIVERED: on_quote_not_delivered,
    ev.STAFF_TELEGRAM_LINKED: on_staff_telegram_linked,  # #149
}


async def dispatch(rt: CrmRuntime, event: Event, handler: EventHandler | None = None) -> bool:
    """Run the CRM handler for `event` in a CRM transaction. False when the CRM does not handle it."""
    fn = handler or HANDLERS.get(event.event_type)
    if fn is None:
        return False
    async with rt.databases.transaction(LogicalDb.CRM) as s:
        await fn(s, rt.deps, event)
    return True


# ---------------------------------------------------------------- periodic jobs (Beat, by name)
Periodic = Callable[[datetime], Awaitable[Any]]


def periodic_jobs(rt: CrmRuntime) -> dict[str, Periodic]:
    """CRM work Beat runs on a timer. Times are UTC in `arifaa_pack.schedule` (Dubai = UTC+4)."""

    async def relay(_: datetime) -> int:
        total = 0
        while (n := await run_outbox_relay(rt)) == 100:  # drain bursts without waiting for the next tick
            total += n
        return total + n

    async def sweep(_: datetime) -> int:
        return await run_approval_sweep(rt)

    async def staleness(_: datetime) -> int:
        return await run_price_staleness(rt)

    async def lost(_: datetime) -> int:
        return await run_lost_proposals(rt)

    async def closing_(_: datetime) -> int:
        return await run_closing_reminders(rt)

    async def winback_(_: datetime) -> int:
        return await run_winback(rt)

    async def website_gaps_(_: datetime) -> int:
        return await run_website_gaps(rt)

    async def retention_(_: datetime) -> dict[str, int]:
        return await run_retention(rt)

    async def reports(_: datetime) -> int:
        return await run_scheduled_reports(rt)

    async def fx_rates(_: datetime) -> dict[str, int]:
        return await run_fx_update(rt)

    return {
        "relay.crm": relay,
        "crm.approval_sweep": sweep,
        "crm.price_staleness": staleness,
        "crm.lost_proposals": lost,
        "crm.closing_reminders": closing_,
        "crm.winback": winback_,
        "crm.website_gaps": website_gaps_,
        "crm.retention": retention_,
        "crm.scheduled_reports": reports,
        "crm.fx_rates": fx_rates,
    }
