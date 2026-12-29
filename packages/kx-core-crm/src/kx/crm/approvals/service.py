"""Human approval of every buyer-facing quote (the SRS §3, §11.3, §14.4, §16; D1, D3).

* Approval 1 (first quote and every revised quote) and Approval 2 (the final quote) are both approved by
  the deal's **salesperson**; the **manager** may approve any deal; the **MD** only a deal it has taken
  over (D1). There is no second check. Who may decide is `kx.crm._shared.access.ensure_can_approve`.
* A unit price below the tier minimum first needs a **special_price** approval by the manager (D3). Once
  approved it unlocks that price for that quote version only, and the salesperson's approval follows.
* No action: reminders at 30 and 60 minutes, escalation to the manager at 120 minutes, all counted in
  alert hours 08:00-22:00 Asia/Dubai (the timer pauses outside), so a quote submitted at 21:30 escalates
  at 09:30 next day (§16, §23 scenario 6).
* The 4 Nov MD value limit is off in v1; when `approval.md_value_limit_aed` is set, quotes above it go to
  the MD instead.
* Approve releases the version to the buyer with its own single-use send grant.
* 28 Dec (fix.md 4, 32, 34): the alert says what the buyer changed and whether they confirmed the summary in
  the chat, and every decision settles the buyer's own request behind it: an approval closes it, a rejected
  special price is told to the buyer by the AI, any other rejection gives the change back to the salesperson.
* 28 Dec (fix.md 38, 44): the manager's step says why it is theirs (`reason`: a price below the minimum, or an
  item without a catalogue price), and what the manager or the MD decides is told to the salesperson.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.auth import Principal, Role
from kx.core.db import get_or_404
from kx.core.errors import Conflict, RuleViolation
from kx.core.event_payloads import (
    ApprovalOverdue,
    QuoteCorrectionRequested,
    QuoteRejected,
    QuoteSubmitted,
    StaffNotice,
)
from kx.core.identity import new_id
from kx.core.money import display
from kx.core.units import quantity_words
from kx.crm._shared import access, alert_text, staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.quote_edits import MADE, MANAGER_WHY, ManagerWhy, made_as, to_look_at
from kx.crm._shared.settings import BusinessSettings
from kx.crm.change_requests import api as change_requests
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Approval, ApprovalEvent, Deal, Quote, QuoteVersion, User
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import GrantPolicy, issue_to_buyer

ApprovalKind = Literal["initial", "revision", "counter", "final", "special_price"]
RequiredRole = Literal["sales", "manager", "md"]
Decision = Literal["approve", "reject", "correct"]
OPEN = ("pending", "overdue")
# 27 Dec: the headline of the alert and what to do about it
_ALERT: Final[dict[str, tuple[str, str]]] = {
    "final": (
        "Buyer agreed: finalize {deal}",
        "The buyer said yes to these terms. Open the deal and approve the final quotation: the PDF goes to "
        "the buyer as soon as you approve it.",
    ),
    "below_minimum": (
        "Special price to approve on {deal}",
        "Open the deal and approve or refuse the special price; the salesperson then approves the quotation.",
    ),
    "no_catalogue_price": (
        "Manager approval on {deal}: no catalogue price for this item",
        "The salesperson typed this price by hand. Open the deal and approve it, ask for a correction or "
        "reject it; the salesperson then approves the quotation.",
    ),
    "initial": (
        "Quotation to approve on {deal}",
        "Check it and approve it: the PDF goes to the buyer as soon as you approve it.",
    ),
}
_PAYLOAD_KIND: dict[str, Literal["commercial", "final", "special_price"]] = {
    "initial": "commercial",
    "revision": "commercial",
    "counter": "commercial",
    "final": "final",
    "special_price": "special_price",
}
_POLICY: dict[Role, GrantPolicy] = {Role.SALES: "sales", Role.MANAGER: "manager", Role.MD: "md"}
# what the AI passes on for a rejected special price: the approver's note was written for the team
_NOT_APPROVED: Final = "Our manager cannot give this price"


def initial_role(total_aed: object, s: BusinessSettings) -> RequiredRole:
    """D1: the salesperson. Only with `approval.md_value_limit_aed` set do larger quotes go to the MD."""
    limit = s.md_value_limit_aed
    return "md" if limit is not None and total_aed > limit else "sales"  # type: ignore[operator]


async def _context(session: AsyncSession, version_id: uuid.UUID) -> tuple[QuoteVersion, Quote, Deal]:
    row = (
        await session.execute(
            select(QuoteVersion, Quote, Deal)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .join(Deal, Deal.id == Quote.deal_id)
            .where(QuoteVersion.id == version_id)
        )
    ).one()
    return row.tuple()


def _said_by_buyer(version: QuoteVersion) -> str | None:
    """28 Dec (fix.md 28): the first quotation goes to the approver at once, also while the buyer has not
    confirmed the details yet; the alert says which of the two it is."""
    if version.buyer_confirmed_at is not None:
        return "The buyer confirmed these details in the chat."
    if version.kind == "initial":
        return "Not confirmed by the buyer yet."
    return None


async def open_approval(
    session: AsyncSession,
    deps: CrmDeps,
    s: BusinessSettings,
    *,
    deal: Deal,
    quote: Quote,
    version: QuoteVersion,
    kind: ApprovalKind,
    role: RequiredRole,
    actor: Actor,
    now: datetime,
    why: ManagerWhy | None = None,
) -> Approval:
    """Open one approval step and emit QUOTE_SUBMITTED: automation alerts the approver now and runs the
    reminder ladder; `escalate_to` (the manager) is called in at the 120-minute mark (§16). `why`: the
    manager's step only."""
    manager = await staff.manager_user(session)
    if kind == "special_price":
        approver, escalate = manager, None  # the manager is the top of this step (D3)
    elif role == "md":
        approver, escalate = await staff.md_user(session), None
    else:
        approver, escalate = await staff.approver_for(session, deal), manager
    if escalate is not None and escalate.id == approver.id:
        escalate = None
    await quotes.note_first_yes(session, deps, deal, version)
    minutes = s.escalate_after_minutes()
    due = s.alert_window().add_open_minutes(now, minutes)
    approval = Approval(
        id=new_id(),
        quote_version_id=version.id,
        kind=kind,
        reason=(why or "below_minimum") if kind == "special_price" else None,
        required_role="manager" if kind == "special_price" else role,
        assigned_user_id=approver.id,
        approver_user_id=deal.owner_user_id,
        window_minutes=minutes,
        submitted_at=now,
        deadline_at=due,
    )
    session.add(approval)
    await session.flush()
    total_display = f"{version.currency} {display(version.total, version.currency):,}"
    head, todo = await _headline(session, deal, version, approval, approver)
    await record(
        session,
        actor,
        f"approval.opened.{kind}",
        "approval",
        approval.id,
        after={"quote_version_id": version.id, "approver": approver.id, "deadline_at": due},
        timeline=Timeline(
            "approval",
            f"Quote {quote.number} v{version.version_no} awaits {approver.full_name}'s "
            f"{_step_name(approval)} ({total_display})",
            deal.id,
            deal.primary_contact_id,
            ref_type="approval",
            ref_id=str(approval.id),
        ),
        emit=Emit(
            ev.QUOTE_SUBMITTED,
            "quote",
            quote.id,
            QuoteSubmitted(
                approval_ref=approval.id,
                quote_ref=quote.id,
                quote_version_ref=version.id,
                deal_ref=deal.id,
                kind=_PAYLOAD_KIND[kind],
                reason=approval.reason,
                required_role=approval.required_role,
                approver=staff.staff_contact(approver),
                escalate_to=None if escalate is None else staff.staff_contact(escalate),
                due_at=due,
                quote_number=quote.number,
                total_display=total_display,
                # §16: WhatsApp reminder at 30, alert call at 60 alert-hour minutes; escalation at `due_at`
                remind_at=tuple(s.alert_window().add_open_minutes(now, m) for m in s.reminder_minutes[:-1]),
                headline=head,
                detail=alert_text.detail(
                    await alert_text.deal_facts(session, deal, version),
                    f"Quotation: {quote.number} version {version.version_no}",
                    *to_look_at(version.approver_summary),
                    _said_by_buyer(version),
                    todo,
                ),
            ),
        ),
    )
    if kind == "special_price":  # #14 (1 Dec): the manager AND the MD are alerted; the MD may approve too
        md = await staff.md_user(session)
        if md.id != approver.id:
            await record(
                session,
                actor,
                "approval.md_notified",
                "approval",
                approval.id,
                emit=Emit(
                    ev.STAFF_NOTICE,
                    "approval",
                    approval.id,
                    StaffNotice(
                        deal_ref=deal.id,
                        notify=(staff.staff_contact(md),),
                        text=f"{head} ({quote.number}, {total_display}): you or the manager can approve "
                        "it in the CRM.",
                        key=f"special-price-md:{approval.id}",
                    ),
                ),
            )
    return approval


async def decide(
    session: AsyncSession,
    deps: CrmDeps,
    approval_id: uuid.UUID,
    principal: Principal,
    *,
    decision: Decision,
    note: str | None = None,
) -> Approval:
    # #368 (26 Dec): the deal row first, as the buyer's change takes it, so a change arriving in the same
    # second either finds this decision made (and becomes a revision) or replaces the approval first
    await session.execute(
        select(Deal.id)
        .join(Quote, Quote.deal_id == Deal.id)
        .join(QuoteVersion, QuoteVersion.quote_id == Quote.id)
        .join(Approval, Approval.quote_version_id == QuoteVersion.id)
        .where(Approval.id == approval_id)
        .with_for_update(of=Deal)
    )
    approval = await get_or_404(
        session, Approval, approval_id, f"approval {approval_id} not found", lock=True
    )
    version, quote, deal = await _context(session, approval.quote_version_id)
    access.ensure_can_approve(principal, deal, approval, covering=await staff.covering_user(session, deal))
    if approval.status not in OPEN:
        raise Conflict(f"approval is already {approval.status}")
    if decision != "approve" and not (note and note.strip()):
        raise RuleViolation("a reject or correction needs a note for the team")
    actor, now = Actor.user(principal), deps.now()
    s = await deps.settings.get(session)
    status = {"approve": "approved", "reject": "rejected", "correct": "correction_requested"}[decision]
    approval.status, approval.decided_by, approval.decided_at, approval.decision_note = (
        status,
        actor.user_id,
        now,
        note,
    )
    session.add(
        ApprovalEvent(approval_id=approval.id, kind="decided", detail={"decision": decision, "note": note})
    )
    await session.flush()
    decider = await session.get(User, actor.user_id)
    by = "" if decider is None else f" by {decider.full_name}"
    label = _step_name(approval)
    timeline = Timeline(
        "approval",
        f"{label[:1].upper()}{label[1:]}: {status.replace('_', ' ')}{by}" + (f" — {note}" if note else ""),
        deal.id,
        deal.primary_contact_id,
        ref_type="approval",
        ref_id=str(approval.id),
    )
    await record(
        session,
        actor,
        f"approval.{status}",
        "approval",
        approval.id,
        before={"status": "pending"},
        after={"status": status, "note": note},
        timeline=timeline,
    )
    match decision:
        case "approve" if approval.kind == "special_price":
            # #101 / #113: the manager decided the buyer's open price request; the AI pitches the result once
            # the revised quote is approved and sent
            price = await _price_of(session, version)
            await change_requests.price_settled(session, deal, actor, now, price=price)
            # D3: the price is unlocked for this version only; now the salesperson approves the quote
            await open_approval(
                session,
                deps,
                s,
                deal=deal,
                quote=quote,
                version=version,
                kind=version.kind,  # type: ignore[arg-type]
                role="sales",
                actor=actor,
                now=now,
            )
        case "approve":
            await issue_to_buyer(
                session,
                deps,
                s,
                deal=deal,
                quote=quote,
                version=version,
                approval=approval,
                kind="final" if approval.kind == "final" else "commercial",
                actor=actor,
                now=now,
                policy=_POLICY.get(principal.role, "sales"),
            )
            await change_requests.resolve_for_version(session, version, actor, now)  # §13.4
            # 27 Dec: the new quotation is our answer to a price the manager had not decided yet
            await change_requests.price_settled(session, deal, actor, now, why="a new quotation went out")
            if approval.kind == "final":  # #7: the final quote's channel is taken over
                # #319 (16 Dec): READY_TO_CLOSE follows when the final quote is sent (grants.consume_grant)
                await deal_svc.hand_over(session, deal, actor, now)
        case "reject":
            version.status = "rejected"
            await change_requests.version_stopped(session, deal, version.id, waits="team", now=now)
            await record(
                session,
                actor,
                "quote.rejected",
                "quote_version",
                version.id,
                emit=Emit(
                    ev.QUOTE_REJECTED,
                    "quote",
                    quote.id,
                    QuoteRejected(
                        approval_ref=approval.id, quote_ref=quote.id, deal_ref=deal.id, reason=note or ""
                    ),
                ),
            )
            if approval.kind == "special_price":
                await _special_price_rejected(session, deps, s, deal, version, actor=actor, now=now)
        case _:
            version.status = "correction_requested"
            await change_requests.version_stopped(session, deal, version.id, waits="team", now=now)
            await record(
                session,
                actor,
                "quote.correction_requested",
                "quote_version",
                version.id,
                emit=Emit(
                    ev.QUOTE_CORRECTION_REQUESTED,
                    "quote",
                    quote.id,
                    QuoteCorrectionRequested(
                        approval_ref=approval.id, quote_ref=quote.id, deal_ref=deal.id, note=note or ""
                    ),
                ),
            )
    await session.flush()
    if decider is not None:
        await _tell_salesperson(session, deal, quote, version, approval, decider=decider, actor=actor)
    return approval


def _step_name(approval: Approval) -> str:
    """The step in words, on the timeline: "manager approval (no catalogue price for this item)"."""
    if approval.kind != "special_price":
        return f"{approval.kind} quote approval"
    if approval.reason == "no_catalogue_price":
        return f"manager approval ({MANAGER_WHY['no_catalogue_price']})"
    return "special price approval"


async def _headline(
    session: AsyncSession, deal: Deal, version: QuoteVersion, approval: Approval, approver: User
) -> tuple[str, str]:
    """The alert's headline and what to do. 28 Dec (fix.md 44): once the manager approved the price, the
    salesperson reads who did ("hamthan approved your manual quotation for D-2026-00096")."""
    key = approval.reason or approval.kind
    head, todo = _ALERT.get(key, _ALERT["initial"])
    if approval.kind == "special_price":
        return head.format(deal=deal.number), todo
    before = (
        select(User)
        .join(Approval, Approval.decided_by == User.id)
        .where(
            Approval.quote_version_id == version.id,
            Approval.kind == "special_price",
            Approval.status == "approved",
        )
    )
    manager = (await session.execute(before.limit(1))).scalar_one_or_none()
    if manager is None or manager.id == approver.id:
        return head.format(deal=deal.number), todo
    said = f"{manager.full_name} approved {_theirs(version, approver)} for {deal.number}"
    return said, "Approve it now to send it to the buyer."


def _theirs(version: QuoteVersion, person: User) -> str:
    """ "your manual quotation" for who made it, "the manual quotation" for anybody else."""
    whose = "your" if version.created_by == str(person.id) else "the"
    return f"{whose} {MADE[made_as(version.kind, version.approver_summary)]}"


async def _tell_salesperson(
    session: AsyncSession,
    deal: Deal,
    quote: Quote,
    version: QuoteVersion,
    approval: Approval,
    *,
    decider: User,
    actor: Actor,
) -> None:
    """28 Dec (fix.md 44): what the manager or the MD decided about a quotation, to its salesperson. Before,
    only their own approval was announced; a correction or a refusal reached nobody. An approved price opens
    the salesperson's own approval, whose alert says it, and a final quotation has its own notice."""
    person = await staff.approver_for(session, deal)
    told_already = approval.status == "approved" and approval.kind in ("special_price", "final")
    if person.id == decider.id or told_already:
        return
    it, note = _theirs(version, person), (approval.decision_note or "").strip()
    said = {
        "approved": f"{decider.full_name} approved {it} for {deal.number}: it goes to the buyer now",
        "correction_requested": (
            f"{decider.full_name} asks for a correction of {it} for {deal.number}: {note}"
        ),
        "rejected": f"{decider.full_name} rejected {it} for {deal.number}: {note}",
    }[approval.status]
    todo = None if approval.status == "approved" else "Open the deal and revise the quotation."
    await record(
        session,
        actor,
        "approval.salesperson_told",
        "approval",
        approval.id,
        after={"notified": person.id},
        emit=Emit(
            ev.STAFF_NOTICE,
            "approval",
            approval.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(person),),
                text=said if len(said) <= _NOTICE else f"{said[: _NOTICE - 1]}\u2026",
                detail=alert_text.detail(
                    await alert_text.deal_facts(session, deal, version),
                    f"Quotation: {quote.number} version {version.version_no}",
                    f"Note: {note}" if note else None,
                    todo,
                ),
                key=f"decided:{approval.id}",
            ),
        ),
    )


_NOTICE: Final = 300  # one line; the whole note is in the detail


async def _price_of(session: AsyncSession, version: QuoteVersion) -> str:
    """ "AED 300 per kg for 60 kg": the price of the quotation's main line, as the price request keeps it."""
    line = next(ln for ln in await quotes.lines_of(session, version.id) if ln.line_type == "product")
    price = alert_text.price_words(line.unit_price, version.currency, line.pieces_per_unit, line.unit)
    return f"{price} for {quantity_words(line.quantity, line.pieces_per_unit, line.unit)}"


async def _special_price_rejected(
    session: AsyncSession,
    deps: CrmDeps,
    s: BusinessSettings,
    deal: Deal,
    version: QuoteVersion,
    *,
    actor: Actor,
    now: datetime,
) -> None:
    """WP-E28 (#101, §12.2 rule 4): a special price the manager rejects on the approval screen is a decline,
    as with the "Decline" button on the buyer's price request: the request is closed and the AI tells the
    buyer at once, politely, with our last valid offer (28 Dec, decision 5; before, the salesperson got a task
    to tell them). The manager's note was written for the team: it stays on the approval. 29 Dec: the
    quotation the buyer has counts again, so their "ok, then your price" is taken; it waited for the refused
    one."""
    if await change_requests.price_declined(session, deal, _NOT_APPROVED, actor, now) is None:
        return  # the salesperson proposed it unasked: the rejection on their screen is the answer
    why = "the special price was not approved"
    await quotes.take_back(session, deps, deal, version, actor=actor, why=why)
    await deal_svc.restart_if_waiting(session, s, deal, actor, now)


async def reroute_open(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> int:
    """§9.4 / §23 scenario 6 ("the manager ... reassigns the deal to Ravi"): after a reassignment, takeover
    or hand-back, each pending approval is cancelled and re-opened for the person now responsible, so the
    previous person's reminders stop and the new one is alerted. The manager's special-price step stays."""
    s = await deps.settings.get(session)
    now = deps.now()
    rows = (
        await session.execute(
            select(Approval, QuoteVersion, Quote)
            .join(QuoteVersion, QuoteVersion.id == Approval.quote_version_id)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .where(Quote.deal_id == deal.id, Approval.status.in_(OPEN), Approval.kind != "special_price")
        )
    ).tuples()
    target = await staff.approver_for(session, deal)
    moved = 0
    for a, version, quote in list(rows):
        if a.assigned_user_id == target.id:
            continue
        a.status = "cancelled"
        await session.flush()
        await open_approval(
            session,
            deps,
            s,
            deal=deal,
            quote=quote,
            version=version,
            kind=a.kind,  # type: ignore[arg-type]
            role=a.required_role,  # type: ignore[arg-type]
            actor=actor,
            now=now,
        )
        moved += 1
    return moved


async def sweep_overdue(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """5-minute backstop for §16: approvals past their 120-minute (alert-hour) window are marked overdue
    and escalated to the manager, who may approve or reassign (§23 scenario 6). SKIP LOCKED lets two
    workers sweep at once without double alerts."""
    now = now or deps.now()
    stmt = (
        select(Approval)
        .join(QuoteVersion, QuoteVersion.id == Approval.quote_version_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .join(Deal, Deal.id == Quote.deal_id)
        .where(Approval.status == "pending", Approval.deadline_at <= now, Deal.deleted_at.is_(None))
        .order_by(Approval.deadline_at)
        # 29 Dec: with its deal, as a buyer's message takes them; one in use waits for the next sweep
        .with_for_update(of=(Deal, Approval), skip_locked=True)
        .limit(200)
    )
    approvals = list((await session.execute(stmt)).scalars())
    if not approvals:
        return 0
    manager = staff.staff_contact(await staff.manager_user(session))
    actor = Actor.system("approval_sweep")
    for a in approvals:
        version, _quote, deal = await _context(session, a.quote_version_id)
        a.status, a.escalated_at, a.escalation_step = "overdue", now, max(a.escalation_step, 3)
        if version.status == "pending_approval":
            version.status = "overdue"
        session.add(
            ApprovalEvent(approval_id=a.id, kind="overdue", detail={"deadline_at": a.deadline_at.isoformat()})
        )
        session.add(ApprovalEvent(approval_id=a.id, kind="escalated_to_manager", detail={"by": "sweep"}))
        await record(
            session,
            actor,
            "approval.overdue",
            "approval",
            a.id,
            after={"deadline_at": a.deadline_at},
            timeline=Timeline(
                "approval",
                "Approval overdue — escalated to the manager",
                deal.id,
                deal.primary_contact_id,
                ref_type="approval",
                ref_id=str(a.id),
            ),
            emit=Emit(
                ev.APPROVAL_OVERDUE,
                "approval",
                a.id,
                ApprovalOverdue(
                    approval_ref=a.id, deal_ref=deal.id, overdue_since=a.deadline_at, escalate_to=manager
                ),
            ),
        )
    await session.flush()
    return len(approvals)
