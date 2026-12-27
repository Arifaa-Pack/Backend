"""Change requests (the SRS §13, D12): anything the buyer asks that the AI may not decide.

Types: product/variant, specification, printing/branding, quantity (below the MOQ or outside the tiers),
delivery, samples, payment (always a person, never the AI) and other.

1. The AI acknowledges without promising: "updated quotation within 4 working hours" (setting).
2. The card is created on the deal with the buyer's exact words, the table of what changes (field, value
   on the quote, value asked for) and the AI's notes; the salesperson is alerted at once (CHANGE_REQUESTED).
3. The salesperson revises the quote (a new version pre-filled from the card) and approves it.
4. Status: open -> in_progress -> resolved (the new version was approved and sent) or declined (the AI
   passes the reason on politely).
5. No action: the approval reminder ladder (§16), then escalation to the manager after 120 minutes. Before
   that the manager hears only of a quantity above the price list, or when the salesperson asks
   (`ask_manager`; 27 Dec, Hamthan: questions go to the salesperson first).

Timers count in alert hours 08:00-22:00 Asia/Dubai, the only staff hours the business flow defines.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.auth import Principal
from kx.core.contracts import ChangeField, ChangeType, TeamQuestion
from kx.core.db import get_or_404
from kx.core.errors import Conflict, RuleViolation
from kx.core.event_payloads import ChangeRequestClosed, ChangeRequested, StaffNotice
from kx.core.identity import new_id
from kx.core.no_prices import find_price
from kx.crm._shared import access, alert_text, staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.catalogue.api import ensure_in_catalogue
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import ChangeRequest, Deal, Quote, QuoteLine, QuoteVersion, User
from kx.crm.pricing import api as pricing
from kx.crm.quotes.api import latest_version, lines_of

OPEN: Final = ("open", "in_progress")
# 27 Dec: kept on the card (`ai_notes`), so it says so on the screen and to whoever gets the card later
NO_PRICE: Final = "Opened by the system: no price covers this quantity. The buyer did not ask for a change."
_ANSWERS_KEPT: Final = timedelta(days=30)  # #376: how long the AI is told an answer, and the last five
_MAX_ANSWERS: Final = 5
_ISSUED: Final = ("approved", "sent")
_QUOTED_FIELDS: Final = frozenset({"price", "unit_price", "discount", "quantity", "qty", "product"})
# card fields the CRM can fill from the quote ("current value on the quote", §13.2)
_ALIASES: Final = {"delivery": "delivery_time", "delivery_date": "delivery_time", "qty": "quantity"}


def _current_values(version: QuoteVersion | None, line: QuoteLine | None) -> dict[str, str | None]:
    if version is None:
        return {}
    return {
        "delivery_time": version.delivery_time_text,
        "incoterm": version.incoterm,
        "delivery_place": version.delivery_place,
        "payment_terms": version.payment_terms_text,
        # #362: "140 units (70,000 pcs)" for a line in units, else "70,000 pcs"
        "quantity": None
        if line is None
        else pricing.units_label(line.quantity, line.pieces_per_unit, line.unit),
        "product": None if line is None else line.description,
        "unit_price": None if line is None else f"{version.currency} {line.unit_price}",
    }


def fill_current(
    fields: Sequence[ChangeField], version: QuoteVersion | None, line: QuoteLine | None
) -> list[dict[str, str | None]]:
    """The AI gives field + requested value; the CRM, which knows the quote, fills the current value."""
    known = _current_values(version, line)
    out = []
    for f in fields:
        key = _ALIASES.get(f.field.lower(), f.field.lower())
        out.append({"field": key, "current": f.current or known.get(key), "requested": f.requested})
    return out


async def _quote_version(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """The version the buyer is looking at: the latest issued one, else the latest draft (review D6: the
    same query as quotes.latest_version, which it now uses)."""
    return await latest_version(session, deal_id, _ISSUED) or await latest_version(session, deal_id)


async def raise_change_request(
    session: AsyncSession,
    deps: CrmDeps,
    deal_id: uuid.UUID,
    *,
    type: ChangeType,
    buyer_text: str,
    fields: Sequence[ChangeField] = (),
    buyer_text_en: str | None = None,
    ai_notes: str | None = None,
    by_system: bool = False,
    actor: Actor,
) -> ChangeRequest:
    """§13.2: create the card, alert the salesperson, start the §16 ladder (via CHANGE_REQUESTED).
    `by_system`: no buyer asked for it, `buyer_text` is our own reason (a quantity without a price)."""
    if not buyer_text.strip():
        raise RuleViolation("a change request needs the buyer's words")
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    s = await deps.settings.get(session)
    now = deps.now()
    if type == "question" and (open_card := await _open_question(session, deal.id)) is not None:
        return await _ask_too(
            session, deal, open_card, buyer_text=buyer_text, fields=fields, actor=actor, now=now
        )
    version = await _quote_version(session, deal.id)
    line = (await lines_of(session, version.id))[0] if version is not None else None
    assignee = await staff.approver_for(session, deal)
    manager = await staff.manager_user(session)
    window = s.alert_window()
    cr_id = new_id()
    cr = ChangeRequest(
        id=cr_id,
        alert_ref=cr_id,
        deal_id=deal.id,
        quote_version_id=version.id if version else None,
        type=type,
        buyer_text=buyer_text[:4000],
        buyer_text_en=buyer_text_en,
        fields=fill_current(fields, version, line),
        ai_notes=NO_PRICE if by_system else ai_notes,
        status="open",
        assigned_to=assignee.id,
        sla_due_at=window.add_open_minutes(now, s.change_request_sla_working_hours * 60),
    )
    session.add(cr)
    await session.flush()
    await record(
        session,
        actor,
        "change_request.raised",
        "change_request",
        cr.id,
        after={"type": type, "assigned_to": assignee.id, "sla_due_at": cr.sla_due_at, "fields": cr.fields},
        timeline=Timeline(
            "change_request",
            f"Change request ({type}) for {assignee.full_name}: {buyer_text[:300]}",
            deal.id,
            deal.primary_contact_id,
            ref_type="change_request",
            ref_id=str(cr.id),
        ),
        emit=Emit(
            ev.CHANGE_REQUESTED,
            "change_request",
            cr.id,
            ChangeRequested(
                deal_ref=deal.id,
                deal_number=deal.number,
                change_request_ref=cr.id,
                type=type,
                assigned_to=staff.staff_contact(assignee),
                escalate_to=None if manager.id == assignee.id else staff.staff_contact(manager),
                sla_due_at=cr.sla_due_at,
                remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1]),
                escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                alert_ref=cr.alert_ref,
                headline=_headline(cr, deal),
                detail=await _detail(session, deal, cr, version),
            ),
        ),
    )
    return cr


def _headline(cr: ChangeRequest, deal: Deal) -> str:
    if cr.ai_notes == NO_PRICE:
        return f"No price for this quantity on {deal.number}"
    if cr.type == "question":
        return f"The buyer's question on {deal.number}"
    return f"The buyer asks for a change on {deal.number}"


def _what_to_do(cr: ChangeRequest) -> str:
    """Only a question is answered (#376); a change ends with a new quotation or a refusal."""
    if cr.type == "question":
        return "Answer it on the deal page: the AI passes your answer on to the buyer."
    if cr.quote_version_id is None:
        return "Make the quotation by hand on the deal page, or decline it: the AI tells the buyer."
    return "Revise the quotation on the deal page, or decline it: the AI tells the buyer."


async def _detail(session: AsyncSession, deal: Deal, cr: ChangeRequest, version: QuoteVersion | None) -> str:
    """27 Dec: the buyer's own words (or our reason), and what they already have from us."""
    wanted = [
        f"{str(f['field']).replace('_', ' ').capitalize()}: {f['requested']}"
        + (f" (now: {f['current']})" if f.get("current") else "")
        for f in cr.fields
        if f.get("requested")
    ]
    words = cr.buyer_text_en or cr.buyer_text
    return alert_text.detail(
        await alert_text.deal_facts(session, deal, version),
        *wanted[:5],
        f"Why: {words[:400]}" if cr.ai_notes == NO_PRICE else f'The buyer wrote: "{words[:400]}"',
        _what_to_do(cr),
    )


async def tell_manager(session: AsyncSession, cr: ChangeRequest, actor: Actor) -> None:
    """27 Dec (Hamthan): "below the minimum, or above the largest quantity: alert the salesperson and the
    manager". The card stays with the salesperson."""
    deal = await deal_svc.get_deal(session, cr.deal_id)
    owner, manager = await staff.approver_for(session, deal), await staff.manager_user(session)
    if manager.id == owner.id:
        return
    text = (
        f"Deal {deal.number}: the buyer asks for a quantity the price list does not cover: "
        f"{_asked(cr)[:300]}. {owner.full_name} has the request."
    )
    await _to_manager(session, cr, deal, manager, actor, text=text, key="quantity", action="manager_told")


async def _to_manager(
    session: AsyncSession,
    cr: ChangeRequest,
    deal: Deal,
    manager: User,
    actor: Actor,
    *,
    text: str,
    key: str,
    action: str,
) -> None:
    await record(
        session,
        actor,
        f"change_request.{action}",
        "change_request",
        cr.id,
        after={"manager": manager.id},
        timeline=Timeline(
            "change_request",
            text,
            deal.id,
            deal.primary_contact_id,
            ref_type="change_request",
            ref_id=str(cr.id),
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "change_request",
            cr.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(manager),),
                text=text,
                key=f"manager:{key}:{cr.id}",
            ),
        ),
    )


async def ask_manager(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, note: str | None, p: Principal
) -> ChangeRequest:
    """27 Dec (Hamthan: "the manager only when the salesperson asks"): the salesperson asks for help on an
    open card. The manager is told now instead of after 120 minutes; either of them can answer it."""
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    manager = await staff.manager_user(session)
    if p.user_id == manager.id:
        raise RuleViolation(
            "you are the manager: answer or decline the request yourself", reason="is_manager"
        )
    if cr.escalated_at is not None:
        raise Conflict("the manager was told already", reason="already_escalated")
    cr.escalated_at = deps.now()
    await session.flush()
    asker = await session.get(User, p.user_id) if p.user_id is not None else None
    said = f' Their note: "{note.strip()[:500]}".' if note and note.strip() else ""
    text = (
        f"{asker.full_name if asker is not None else 'The salesperson'} asks for your help on deal "
        f'{deal.number}. The buyer wrote: "{_asked(cr)[:300]}".{said}'
    )
    await _to_manager(
        session, cr, deal, manager, Actor.user(p), text=text, key="asked", action="manager_asked"
    )
    return cr


async def _open_question(session: AsyncSession, deal_id: uuid.UUID) -> ChangeRequest | None:
    return await session.scalar(
        select(ChangeRequest)
        .where(
            ChangeRequest.deal_id == deal_id,
            ChangeRequest.type == "question",
            ChangeRequest.status.in_(OPEN),
        )
        .order_by(ChangeRequest.created_at)
        .limit(1)
        .with_for_update()
    )


async def _ask_too(
    session: AsyncSession,
    deal: Deal,
    cr: ChangeRequest,
    *,
    buyer_text: str,
    fields: Sequence[ChangeField],
    actor: Actor,
    now: datetime,
) -> ChangeRequest:
    """#376 (26 Dec): one card holds every question that waits for an answer, so a buyer who asks three things
    is one alert with three questions. The salesperson is reminded at most once an hour."""
    asked = [f.requested for f in fields] or [buyer_text[:500]]
    known = {str(f.get("requested", "")).casefold() for f in cr.fields}
    new = [q for q in asked if q.casefold() not in known]
    if new:
        cr.fields = [*cr.fields, *({"field": "question", "current": None, "requested": q} for q in new)]
        cr.buyer_text = f"{cr.buyer_text}\n{buyer_text}"[:4000]
        await session.flush()
    owner = await staff.approver_for(session, deal)
    text = f"Deal {deal.number}: the buyer waits for our answer: {'; '.join(new or asked)[:300]}"
    await record(
        session,
        actor,
        "change_request.asked_too",
        "change_request",
        cr.id,
        after={"questions": new},
        timeline=Timeline(
            "change_request",
            text,
            deal.id,
            deal.primary_contact_id,
            ref_type="change_request",
            ref_id=str(cr.id),
        ),
        emit=Emit(
            ev.STAFF_NOTICE,
            "change_request",
            cr.id,
            StaffNotice(
                deal_ref=deal.id,
                notify=(staff.staff_contact(owner),),
                text=text,
                key=f"question:{cr.id}:{now:%Y%m%d%H}",
            ),
        ),
    )
    return cr


async def team_questions(
    session: AsyncSession, deal_id: uuid.UUID, now: datetime
) -> tuple[TeamQuestion, ...]:
    """#376: what the AI knows about the buyer's questions to our team: waiting, or answered lately."""
    rows = (
        await session.execute(
            select(ChangeRequest)
            .where(
                ChangeRequest.deal_id == deal_id,
                ((ChangeRequest.type == "question") & ChangeRequest.status.in_(OPEN))
                | (ChangeRequest.answer.is_not(None) & (ChangeRequest.closed_at > now - _ANSWERS_KEPT)),
            )
            .order_by(ChangeRequest.created_at.desc())
            .limit(_MAX_ANSWERS)
        )
    ).scalars()
    return tuple(TeamQuestion(asked=_asked(cr), answer=cr.answer) for cr in rows)


def _asked(cr: ChangeRequest) -> str:
    return (
        "; ".join(str(f["requested"]) for f in cr.fields if f.get("requested"))[:500] or cr.buyer_text[:500]
    )


async def reroute(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> int:
    """§9.4 reassignment / §3 takeover: open cards go to the person now responsible, with a fresh ladder
    (the previous person's reminders stop because their alert_ref is no longer current)."""
    s = await deps.settings.get(session)
    now = deps.now()
    window = s.alert_window()
    assignee = await staff.approver_for(session, deal)
    manager = await staff.manager_user(session)
    cards = await open_for_deal(session, deal.id)
    for cr in cards:
        if cr.assigned_to == assignee.id:
            continue
        cr.assigned_to, cr.alert_ref = assignee.id, new_id()
        await session.flush()
        await record(
            session,
            actor,
            "change_request.rerouted",
            "change_request",
            cr.id,
            after={"assigned_to": assignee.id},
            emit=Emit(
                ev.CHANGE_REQUESTED,
                "change_request",
                cr.id,
                ChangeRequested(
                    deal_ref=deal.id,
                    deal_number=deal.number,
                    change_request_ref=cr.id,
                    type=cr.type,
                    assigned_to=staff.staff_contact(assignee),
                    escalate_to=None if manager.id == assignee.id else staff.staff_contact(manager),
                    sla_due_at=cr.sla_due_at,
                    remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1]),
                    escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                    alert_ref=cr.alert_ref,
                    headline=_headline(cr, deal),
                    detail=await _detail(session, deal, cr, await _quote_version(session, deal.id)),
                ),
            ),
        )
    return len(cards)


async def _card(session: AsyncSession, cr_id: uuid.UUID, *, lock: bool = True) -> tuple[ChangeRequest, Deal]:
    cr = await get_or_404(session, ChangeRequest, cr_id, f"change request {cr_id} not found", lock=lock)
    return cr, await deal_svc.get_deal(session, cr.deal_id)


def _ensure_open(cr: ChangeRequest) -> None:
    if cr.status not in OPEN:
        raise Conflict(f"change request is already {cr.status}")


def _ensure_quote_answers(cr: ChangeRequest) -> None:
    """#376: the buyer was told our team will answer the question. A new quotation that closed the card would
    end its reminders with the buyer still waiting, so a question is answered or declined."""
    if cr.type == "question":
        raise RuleViolation(
            "this card is the buyer's question: answer it or decline it; a new quotation does not answer it",
            reason="question_needs_answer",
        )


def _ensure_answer_is_enough(cr: ChangeRequest) -> None:
    """27 Dec: "Answer" on a buyer's price or quantity request closed it, and the buyer waited for a quotation
    nobody was asked to make. Such a request ends with a new quotation or with a "no"."""
    asked = {str(f.get("field") or "") for f in cr.fields}
    if cr.type in ("quantity", "product") or asked & _QUOTED_FIELDS:
        raise RuleViolation(
            "the buyer asks for another price, quantity or product, so they need a new quotation: use Revise "
            "quote, or Decline with the reason. To write to them meanwhile, use the chat on the deal page",
            reason="needs_revision",
        )


async def start(session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, p: Principal) -> ChangeRequest:
    """Open -> In progress (the salesperson picked it up)."""
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    if cr.status == "open":
        cr.status, cr.started_at = "in_progress", deps.now()
        await session.flush()
        await record(
            session,
            Actor.user(p),
            "change_request.started",
            "change_request",
            cr.id,
            before={"status": "open"},
            after={"status": "in_progress"},
        )
    return cr


async def link_revision(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, version_id: uuid.UUID, p: Principal
) -> ChangeRequest:
    """ "Revise quote" from the card: the new version answers this request once it is approved and sent."""
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    _ensure_quote_answers(cr)
    version = await session.get(QuoteVersion, version_id)
    quote = await session.get(Quote, version.quote_id) if version else None
    if version is None or quote is None or quote.deal_id != deal.id:
        raise RuleViolation("the revised version must belong to the same deal")
    cr.resolved_version_id = version.id
    if cr.status == "open":
        cr.status, cr.started_at = "in_progress", deps.now()
    await session.flush()
    await record(
        session,
        Actor.user(p),
        "change_request.revision_drafted",
        "change_request",
        cr.id,
        after={"version_id": version.id},
        timeline=Timeline(
            "change_request",
            f"Revised quote v{version.version_no} drafted for the change request ({cr.type})",
            deal.id,
            deal.primary_contact_id,
            ref_type="change_request",
            ref_id=str(cr.id),
        ),
    )
    return cr


async def _close(
    session: AsyncSession,
    cr: ChangeRequest,
    deal: Deal,
    *,
    status: Literal["resolved", "declined"],
    actor: Actor,
    now: datetime,
    tell_buyer: bool = True,
) -> None:
    cr.status, cr.closed_at = status, now
    await session.flush()
    if status == "declined":
        what = f"declined: {cr.decline_reason}"
    else:
        what = f"answered: {cr.answer}" if cr.answer else "resolved (new version sent)"
    await record(
        session,
        actor,
        f"change_request.{status}",
        "change_request",
        cr.id,
        after={"status": status, "decline_reason": cr.decline_reason, "version_id": cr.resolved_version_id},
        timeline=Timeline(
            "change_request",
            f"Change request ({cr.type}) {what}",
            deal.id,
            deal.primary_contact_id,
            ref_type="change_request",
            ref_id=str(cr.id),
        ),
        emit=Emit(
            ev.CHANGE_REQUEST_CLOSED,
            "change_request",
            cr.id,
            ChangeRequestClosed(
                deal_ref=deal.id,
                change_request_ref=cr.id,
                status=status,
                decline_reason=cr.decline_reason,
                resolved_version_ref=cr.resolved_version_id,
                question=_asked(cr) if cr.answer else None,
                answer=cr.answer if tell_buyer else None,
            ),
        ),
    )


async def resolve(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, version_id: uuid.UUID, p: Principal
) -> ChangeRequest:
    """Mark resolved with the version that answered it (that version must already be issued). §13.4
    "Resolved (new version sent)": WP-E28, a version newer than the one the buyer asked to change (the quote
    the card was raised on cannot answer it). A request that needs no new quote is answered (`answer`) or
    declined with its reason."""
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    _ensure_quote_answers(cr)
    version = await session.get(QuoteVersion, version_id)
    quote = await session.get(Quote, version.quote_id) if version else None
    if version is None or quote is None or quote.deal_id != deal.id or version.status not in _ISSUED:
        raise RuleViolation("resolve with an approved and sent version of this deal")
    raised_on = await session.get(QuoteVersion, cr.quote_version_id) if cr.quote_version_id else None
    newer = (
        version.version_no > raised_on.version_no
        if raised_on is not None and raised_on.quote_id == version.quote_id
        else version.created_at > cr.created_at
    )
    if not newer:
        raise RuleViolation(
            "resolve with the new version made for this request (revise the quote first)",
            reason="no_new_version",
        )
    cr.resolved_version_id = version.id
    await _close(session, cr, deal, status="resolved", actor=Actor.user(p), now=deps.now())
    return cr


async def resolve_for_version(
    session: AsyncSession, version: QuoteVersion, actor: Actor, now: datetime
) -> int:
    """Called when a version is approved: the cards it answers are resolved (§13.4 "new version sent")."""
    cards = list(
        (
            await session.execute(
                select(ChangeRequest)
                .where(ChangeRequest.resolved_version_id == version.id, ChangeRequest.status.in_(OPEN))
                .with_for_update()
            )
        ).scalars()
    )
    for cr in cards:
        await _close(
            session, cr, await deal_svc.get_deal(session, cr.deal_id), status="resolved", actor=actor, now=now
        )
    return len(cards)


async def answer(
    session: AsyncSession,
    deps: CrmDeps,
    cr_id: uuid.UUID,
    text: str,
    p: Principal,
    *,
    tell_buyer: bool = True,
) -> ChangeRequest:
    """#376 (26 Dec, Hamthan: a promise only with a real task): the salesperson answers what the AI did not
    know; the AI passes it on where the buyer talks to us and may repeat it as a fact. Never a price: that is
    a quotation (§11.1)."""
    if not text.strip():
        raise RuleViolation("write the answer the buyer should get")
    if find_price(text) is not None:
        raise RuleViolation(
            "a price goes to the buyer on a quotation, not in an answer", reason="price_in_answer"
        )
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    _ensure_answer_is_enough(cr)
    if tell_buyer:
        await ensure_in_catalogue(session, text)
    cr.answer = text.strip()[:1000]
    await _close(
        session, cr, deal, status="resolved", actor=Actor.user(p), now=deps.now(), tell_buyer=tell_buyer
    )
    return cr


async def decline(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, reason: str, p: Principal
) -> ChangeRequest:
    """Declined with the salesperson's reason; the AI tells the buyer politely (§13.4)."""
    if not reason.strip():
        raise RuleViolation("declining needs a reason the AI can pass on to the buyer")
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    _ensure_open(cr)
    cr.decline_reason = reason.strip()[:1000]
    await _close(session, cr, deal, status="declined", actor=Actor.user(p), now=deps.now())
    return cr


async def sweep_escalations(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """§13.5 / §16: an open card nobody acted on for 120 alert-hour minutes is escalated to the manager
    (marked on the card and the timeline; automation's ladder already alerts the manager)."""
    now = now or deps.now()
    s = await deps.settings.get(session)
    window = s.alert_window()
    cards = list(
        (
            await session.execute(
                select(ChangeRequest)
                .where(ChangeRequest.status == "open", ChangeRequest.escalated_at.is_(None))
                .order_by(ChangeRequest.created_at)
                .with_for_update(skip_locked=True)
                .limit(200)
            )
        ).scalars()
    )
    done = 0
    for cr in cards:
        if window.add_open_minutes(cr.created_at, s.escalate_after_minutes()) > now:
            continue
        cr.escalated_at = now
        deal = await deal_svc.get_deal(session, cr.deal_id)
        await record(
            session,
            Actor.system("change_request_sweep"),
            "change_request.escalated",
            "change_request",
            cr.id,
            timeline=Timeline(
                "change_request",
                f"Change request ({cr.type}) not picked up — escalated to the manager",
                deal.id,
                deal.primary_contact_id,
                ref_type="change_request",
                ref_id=str(cr.id),
            ),
        )
        done += 1
    await session.flush()
    return done


async def open_for_deal(session: AsyncSession, deal_id: uuid.UUID) -> list[ChangeRequest]:
    stmt = (
        select(ChangeRequest)
        .where(ChangeRequest.deal_id == deal_id, ChangeRequest.status.in_(OPEN))
        .order_by(ChangeRequest.created_at)
    )
    return list((await session.execute(stmt)).scalars())
