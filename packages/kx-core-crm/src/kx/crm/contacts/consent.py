"""§8.1 STOP in the CRM (D18): consent rows, the Opted out badge, notices and the LOST proposal.

Two ways in, one rule set:
* automation matched a rule (or the unsubscribe link, or the 24-hour timer) and already suppressed the
  addresses -> `consent.opted_out.v1` (origin automation) -> `apply_opt_out` here;
* the AI read the meaning of a sentence (step 6) or a salesperson recorded it -> `record_opt_out` applies
  it here AND announces `consent.opted_out.v1` (origin crm, with every address of the person) so automation
  suppresses, cancels the queue and sends the one confirmation.

The AI may add a stop, never remove one: nothing in this module lifts a stop. Step 7 ("the buyer writes again
later") restarts a normal conversation; follow-ups resume only after a fresh, logged consent (a person).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import DealStage
from kx.core.event_payloads import ConsentScope, OptedOut, StaffNotice, StopSource, StopUnclear
from kx.crm._shared import staff, trash
from kx.crm._shared.buyer_channels import address_on
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.telegram_chats import buyer_hashes
from kx.crm.deals import api as deals
from kx.crm.deps import CrmDeps
from kx.crm.models import Consent, Contact, Deal, Task
from kx.crm.rules import OPEN_STAGES

# CRM consent channels per stop scope (crm.consents CHECK: whatsapp, email, call, marketing, telegram ...)
_CONSENT_CHANNELS: Final[dict[str, tuple[str, ...]]] = {
    "all": ("whatsapp", "email", "call", "marketing", "telegram"),
    "whatsapp": ("whatsapp",),
    "email": ("email",),
    "phone": ("call",),
    "telegram": ("telegram",),  # #116: a stop said on Telegram stops Telegram (kx.core.optout.where_said)
}
# 3 Dec (#147): a stop counts only on the channel it is said on, so the timeline names that channel only
_SCOPE_TEXT: Final = {
    "all": "Buyer opted out: no more messages or calls on any channel",
    "whatsapp": "Buyer stopped WhatsApp messages (the other channels go on)",
    "email": "Buyer stopped our e-mails (the other channels go on)",
    "phone": "Buyer asked not to be called (the other channels go on)",
    "telegram": "Buyer stopped Telegram messages (the other channels go on)",
}
# step 6 ("use email instead"): after a channel stop the buyer is reached on the first of these they have
_NEXT_CHANNEL: Final[dict[str, tuple[str, ...]]] = {
    "whatsapp": ("email", "telegram"),
    "telegram": ("email", "whatsapp"),
    "email": ("whatsapp", "telegram"),
}


def next_channel(contact: Contact, stopped: str) -> str | None:
    """Step 6: a stop on one written channel moves the buyer's preferred channel to one that still reaches
    them ("use email instead" on WhatsApp -> email). None: nothing moves. A preference for another written
    channel stays: a Telegram buyer who stops email keeps Telegram (#116)."""
    if contact.preferred_channel in _NEXT_CHANNEL and contact.preferred_channel != stopped:
        return None
    return next((c for c in _NEXT_CHANNEL.get(stopped, ()) if address_on(contact, c)), None)


async def apply_opt_out(
    session: AsyncSession,
    deps: CrmDeps,
    *,
    deal: Deal | None,
    contact: Contact,
    scope: ConsentScope,
    source: StopSource,
    words: str | None,
    reason: str | None,
    decided_by: str,
    channel: str,
    actor: Actor,
) -> None:
    now = deps.now()
    for consent_channel in _CONSENT_CHANNELS[scope]:
        session.add(
            Consent(
                contact_id=contact.id,
                channel=consent_channel,
                status="revoked",
                wording=(words or "(unsubscribe link)")[:2000],
                evidence={"source": source, "decided_by": decided_by, "scope": scope, "reason": reason},
                captured_via=channel,
            )
        )
    if (instead := next_channel(contact, scope)) is not None:  # "use email instead" (step 6)
        await deals.choose_channel(session, contact, instead, actor, at=now, why=_SCOPE_TEXT[scope])
    await session.flush()
    if deal is None:
        return
    if scope != "all":
        await record(
            session,
            actor,
            "consent.channel_stopped",
            "deal",
            deal.id,
            after={"scope": scope, "source": source},
            timeline=Timeline("opt_out", _SCOPE_TEXT[scope], deal.id, contact.id, channel=channel),
        )
        return
    await _opted_out_badge(session, deps, deal, contact, source=source, reason=reason, actor=actor, now=now)


async def _opted_out_badge(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    contact: Contact,
    *,
    source: StopSource,
    reason: str | None,
    actor: Actor,
    now: datetime,
) -> None:
    """Step 8: Opted out badge; salesperson and manager notified; LOST proposed (reason Opted out, or the
    buyer's own) for the salesperson to confirm. Step 2: the AI stops."""
    first = deal.opted_out_at is None
    deal.opted_out_at = deal.opted_out_at or now
    if deal.ai_enabled or deal.ai_paused_reason != "opt_out":
        deal.ai_enabled, deal.ai_paused_reason, deal.ai_paused_at = False, "opt_out", now
    await session.flush()
    if not first:
        return
    owner = await staff.approver_for(session, deal)
    manager = await staff.manager_user(session)
    notify = tuple({u.id: staff.staff_contact(u) for u in (owner, manager)}.values())
    why = f" ({reason})" if reason else ""
    await record(
        session,
        actor,
        "deal.opted_out",
        "deal",
        deal.id,
        after={"opted_out_at": now, "source": source, "reason": reason},
        timeline=Timeline("opt_out", _SCOPE_TEXT["all"] + why, deal.id, contact.id),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=notify,
                text=f"Deal {deal.number}: the buyer opted out{why}. LOST is proposed for you to confirm.",
                key=f"opted-out:{deal.id}",
            ),
        ),
    )
    if DealStage(deal.stage) in OPEN_STAGES and not await _open_lost_proposal(session, deal.id):
        session.add(
            Task(
                deal_id=deal.id,
                kind="lost_proposal",
                assigned_user_id=owner.id,
                due_at=now,
                payload={"lost_reason": "opted_out", "buyer_reason": reason, "source": source},
            )
        )
        await session.flush()


async def _open_lost_proposal(session: AsyncSession, deal_id: uuid.UUID) -> bool:
    found = await session.scalar(
        select(Task.id).where(Task.deal_id == deal_id, Task.kind == "lost_proposal", Task.status == "open")
    )
    return found is not None


async def record_opt_out(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    scope: ConsentScope,
    words: str,
    reason: str | None,
    decided_by: str,
    source: StopSource,
    actor: Actor,
    deletion_request: bool = False,
    channel: str = "crm",
    said_by: Contact | None = None,
) -> None:
    """A stop decided in the CRM (the AI read the meaning, step 6; or a salesperson after a conversation the
    buyer started, step 4): apply it here and hand it to automation with every address of the person.
    #124 (2 Dec): a request to delete their data stops every channel and alerts the manager, who deletes it
    ("Delete this buyer's data"). `said_by` (29 Dec): somebody who writes from an address that was only typed
    in the website chat of this enquiry: their own addresses are stopped, never the buyer's."""
    if deletion_request:
        scope = "all"
    contact = said_by or await session.get(Contact, deal.primary_contact_id)
    assert contact is not None  # FK
    await apply_opt_out(
        session,
        deps,
        deal=deal,
        contact=contact,
        scope=scope,
        source=source,
        words=words,
        reason=reason,
        decided_by=decided_by,
        channel=channel,
        actor=actor,
    )
    await record(
        session,
        actor,
        "consent.opted_out",
        "deal",
        deal.id,
        after={"scope": scope, "source": source, "decided_by": decided_by},
        emit=Emit(
            ev.CONSENT_OPTED_OUT,
            "deal",
            deal.id,
            OptedOut(
                contact_ref=contact.id,
                deal_ref=deal.id,
                address_hashes=await buyer_hashes(session, contact),  # every phone of theirs (#365)
                scope=scope,
                source=source,
                channel=channel,  # where the buyer said it: automation confirms there (step 3)
                exact_words=words,
                reason=reason,
                language=contact.language,
                decided_by=decided_by,
                at=deps.now(),
                origin="crm",
            ),
        ),
    )
    if deletion_request:
        typed = await deals.typed_detail_of(session, contact)
        erase_at = await _hide_for_deletion(session, deps, contact, actor)
        manager = await staff.manager_user(session)
        also = (
            f" They had typed the phone or email of {typed.full_name or 'a saved buyer'}, which proves "
            "nothing: that buyer's own data is untouched. If it was them, delete it on their page."
            if typed is not None
            else ""
        )
        await record(
            session,
            actor,
            "contact.deletion_requested",
            "contact",
            contact.id,
            after={"words": words[:500], "erase_after": erase_at.isoformat()},
            timeline=Timeline(
                "opt_out",
                "The buyer asked for their data to be deleted and confirmed it: hidden now, erased for good "
                f"on {erase_at:%d %b %Y}",
                deal.id,
                contact.id,
            ),
            emit=Emit(
                ev.STAFF_NOTICE,
                "deal",
                deal.id,
                StaffNotice(
                    deal_ref=deal.id,
                    notify=(staff.staff_contact(manager),),
                    text=f"Deal {deal.number}: the buyer asked for their data to be deleted and confirmed "
                    f"it. Every channel is stopped; their data is hidden now and erased for good on "
                    f"{erase_at:%d %b %Y}. If this was a mistake, restore the buyer from Deleted items "
                    f"before then.{also}",
                    key=f"deletion-request:{contact.id}",
                ),
            ),
        )


async def check_with_buyer(
    session: AsyncSession, deal: Deal, *, words: str, deletion_request: bool, actor: Actor
) -> None:
    """28 Dec (fix.md 3): a stop or a deletion asked in a website chat on a saved buyer's enquiry. Anyone may
    have started that chat, so nothing is stopped or deleted: the salesperson and the manager check it with
    the buyer first."""
    owner = await staff.owner_of(session, deal)
    manager = await staff.manager_user(session)
    what = "their data to be deleted" if deletion_request else "us to stop contacting them"
    why = (
        "Nothing is stopped or deleted yet: that website chat need not be the buyer's own. Please check it "
        "with the buyer on their own WhatsApp, email or Telegram first."
    )
    await record(
        session,
        actor,
        "consent.request_to_check",
        "deal",
        deal.id,
        after={"words": words[:500], "deletion": deletion_request},
        timeline=Timeline(
            "opt_out",
            f'The website chat asked for {what}: "{words[:200]}". {why}',
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "deal",
            deal.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=tuple(
                    {u.id: staff.staff_contact(u) for u in (owner, manager) if u is not None}.values()
                ),
                text=f"Deal {deal.number}: the website chat asked for {what}. {why}",
                key=f"opt-out-to-check:{deal.id}:{'delete' if deletion_request else 'stop'}",
            ),
        ),
    )


ERASE_DAYS: Final = 30  # #303: a confirmed deletion request is erased for good after 30 days


async def _hide_for_deletion(
    session: AsyncSession, deps: CrmDeps, contact: Contact, actor: Actor
) -> datetime:
    """#303 (16 Dec, Hamthan): the buyer's data is hidden at once (the buyer and their deals, a soft delete
    the manager can restore for 30 days) and erased for good after 30 days by the nightly job, which reminds
    the manager the day before (`kx.crm.retention.requested_erasures`). The opt-out record stays. Their
    website visits hold their phone or email too, so they go with them (28 Dec: `goes_with`)."""
    now = deps.now()
    erase_at = now + timedelta(days=ERASE_DAYS)
    records = (contact, *await deals.goes_with(session, contact))
    theirs = select(Deal).where(
        Deal.primary_contact_id.in_([c.id for c in records]), Deal.deleted_at.is_(None)
    )
    for deal in (await session.execute(theirs)).scalars().all():
        await trash.soft_delete(session, "deal", deal, actor=actor, reason=trash.DELETION_REASON, now=now)
    for record_of_them in records:
        if record_of_them.deleted_at is None:
            await trash.soft_delete(
                session, "contact", record_of_them, actor=actor, reason=trash.DELETION_REASON, now=now
            )
    contact.erase_after, contact.erase_reminded_at = erase_at, None
    await session.flush()
    return erase_at


async def flag_unclear_stop(
    session: AsyncSession, deps: CrmDeps, deal: Deal, *, words: str, live: bool, actor: Actor
) -> None:
    """Step 6, unclear: follow-ups pause at once. Live -> the AI asks one question and no answer within
    `optout.unclear_answer_hours` is an opt-out. Not live -> the salesperson reviews it (a task)."""
    settings = await deps.settings.get(session)
    now = deps.now()
    owner = await staff.approver_for(session, deal)
    if not live:
        session.add(
            Task(
                deal_id=deal.id,
                kind="optout_review",
                assigned_user_id=owner.id,
                due_at=now,
                payload={"buyer_text": words[:2000]},
            )
        )
        await session.flush()
    await deals.reminder_by_hand(session, deal)  # its message is cancelled with the other follow-ups
    answer_by = now + settings.optout_unclear_answer if live else None
    await record(
        session,
        actor,
        "consent.stop_unclear",
        "deal",
        deal.id,
        after={"live": live},
        timeline=Timeline(
            "opt_out",
            (
                "Unclear stop: the AI asked whether to stop messaging; follow-ups paused"
                if live
                else f"Unclear stop for {owner.full_name} to review; follow-ups paused"
            )
            + f": “{words[:300]}”",
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.CONSENT_STOP_UNCLEAR,
            "deal",
            deal.id,
            StopUnclear(
                contact_ref=deal.primary_contact_id,
                deal_ref=deal.id,
                live=live,
                exact_words=words,
                asked_at=now,
                answer_by=answer_by,
            ),
        ),
    )
