"""Requests (the SRS §13, D12): what the buyer asks that a person has to see, answer or approve.

Types: a price below the minimum (`prices.py`, the manager or the MD answers), a change of the quotation
(`changes.py`: product/variant, specification, printing, quantity, delivery, samples and other, all on one
card per deal), a question and payment terms (always a person, never the AI).

1. The card is created on the deal with the buyer's exact words, what changes (value on the quotation, value
   asked for) and what the AI answered; whoever has to act is alerted at once (CHANGE_REQUESTED).
2. A question (28 Dec, decision 6): the AI gives its suggestion at once from the product details, and the
   salesperson AND the manager get the question with our message before it and the AI's answer. They confirm
   the answer or give the right one, and the AI tells the buyer.
3. A change: the salesperson approves the quotation that is prepared behind it, revises it, or declines it
   (the AI passes the reason on politely, and the enquiry says again what it said before).
4. Status: open -> in_progress -> resolved | declined | withdrawn (the buyer took it back). A card that waits
   for the buyer's yes or for an approval (`waits_for`) reminds nobody by itself.
5. No action: the reminder ladder (§16), then the manager after 120 minutes. Before that the manager hears of
   a change only when the price list does not cover the quantity, or when the salesperson asks
   (`ask_manager`).

Timers count in alert hours 08:00-22:00 Asia/Dubai, the only staff hours the business flow defines.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal
from kx.core.contracts import ChangeField, ChangeType, TeamQuestion
from kx.core.db import get_or_404
from kx.core.errors import Conflict, RuleViolation
from kx.core.identity import new_id
from kx.core.no_prices import find_price
from kx.crm._shared import access, staff
from kx.crm._shared.journal import Actor, record
from kx.crm.catalogue.api import ensure_in_catalogue
from kx.crm.change_requests import changes
from kx.crm.change_requests.cards import (
    OPEN,
    SINGLE,
    add_words,
    again_key,
    asked,
    close,
    detail,
    line_of,
    open_card,
    open_rows,
    takes_a_quote,
    takes_an_answer,
    tell,
    title,
    what_asked,
)
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import ChangeRequest, Deal, Quote, QuoteLine, QuoteVersion, User
from kx.crm.pricing import api as pricing
from kx.crm.quotes import api as quotes
from kx.crm.rules import CLOSED_AS_LOST

_ANSWERS_KEPT: Final = timedelta(days=30)  # #376: how long the AI is told an answer, and the last five
_MAX_ANSWERS: Final = 5
_LOOKED_AT: Final = 20
_ISSUED: Final = ("approved", "sent")
_WAITING: Final = ("draft", "pending_approval", "overdue", "correction_requested", "rejected")
# the names the AI may use for the same thing, and what the CRM can fill from the quotation (§13.2)
_ALIASES: Final = {"delivery": "delivery_time", "qty": "quantity", "city": "delivery_place"}


# ---------------------------------------------------------------- raising
def _current_values(version: QuoteVersion | None, line: QuoteLine | None) -> dict[str, str | None]:
    if version is None:
        return {}
    return {
        "delivery_time": version.delivery_time_text,
        "delivery_date": version.delivery_time_text,
        "incoterm": version.incoterm,
        "delivery_place": version.delivery_place,
        # #362: "140 units (70,000 pcs)" for a line in units, else "70,000 pcs"
        "quantity": None
        if line is None
        else pricing.units_label(line.quantity, line.pieces_per_unit, line.unit),
        "product": None if line is None else line.description,
        "unit_price": None if line is None else f"{version.currency} {line.unit_price}",
    }


def _rows_of(
    fields: Sequence[ChangeField],
    type: ChangeType,
    words: str,
    version: QuoteVersion | None,
    line: QuoteLine | None,
    *,
    manager: bool,
) -> list[changes.Change]:
    """The AI gives field + requested value; the CRM, which knows the quotation, fills the current value.
    `manager`: a quantity the price list does not cover, which the manager hears of at once too (27 Dec)."""
    known = _current_values(version, line)
    out = []
    for f in fields:
        key = _ALIASES.get(f.field.strip().lower(), f.field.strip().lower()) or type
        now = f.current or known.get(key)
        out.append(changes.Change(key, f.requested, now, type=type, manager=manager))
    if not out:
        out.append(changes.Change(type, words.strip()[:500], known.get(type), type=type, manager=manager))
    return out


async def quotation_of(session: AsyncSession, deal_id: uuid.UUID) -> QuoteVersion | None:
    """The version the buyer is looking at: the one they have, else the latest draft."""
    return await quotes.with_buyer(session, deal_id) or await quotes.latest_version(session, deal_id)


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
    ai_answer: str | None = None,
    chat_before: str | None = None,
) -> ChangeRequest:
    """§13.2: a person has to act. `by_system`: no buyer asked for it, `buyer_text` is our own reason (a
    quantity without a price). `ai_answer`, `chat_before`: for a question, what the AI told the buyer and our
    message before it."""
    if not buyer_text.strip():
        raise RuleViolation("a change request needs the buyer's words")
    deal = await deal_svc.get_deal(session, deal_id, lock=True)
    version = await quotation_of(session, deal.id)
    if type in ("question", "payment"):
        said = [f.requested for f in fields if f.requested.strip()] or [buyer_text.strip()[:500]]
        return await _single(
            session,
            deps,
            deal,
            type,
            [{"field": type, "current": None, "requested": q[:500]} for q in said],
            words=buyer_text,
            words_en=buyer_text_en,
            ai_answer=ai_answer,
            chat_before=chat_before,
            version=version,
            actor=actor,
        )
    lines = await quotes.lines_of(session, version.id) if version is not None else []
    told = (
        type == "quantity" and actor.type == "ai" and not by_system
    )  # `warn_catalogue_gap` tells them itself
    rows = _rows_of(fields, type, buyer_text, version, lines[0] if lines else None, manager=told)
    cr = await changes.note_changes(
        session,
        deps,
        deal,
        rows,
        words="" if by_system else buyer_text,
        reason=buyer_text if by_system else None,
        version=version,
        actor=actor,
        words_en=buyer_text_en,
        notes=ai_notes,
    )
    if cr is None:
        raise RuleViolation("the quotation says this already", reason="nothing_changes")
    return cr


async def _single(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    type: ChangeType,
    rows: list[dict[str, Any]],
    *,
    words: str,
    words_en: str | None,
    ai_answer: str | None,
    chat_before: str | None,
    version: QuoteVersion | None,
    actor: Actor,
) -> ChangeRequest:
    """#376 (26 Dec): one card holds every question that waits for an answer, so a buyer who asks three things
    is one card with three questions; the same for payment terms. 28 Dec (decision 6): the manager hears of a
    question at once too."""
    now = deps.now()
    told = {
        "ai_answer": (ai_answer or "").strip()[:2000] or None,
        "before": chat_before,
        "words": words.strip(),
    }
    marked = [{**r, **told, "at": now.isoformat(), "state": "open"} for r in rows]
    cr = await open_card(session, deal.id, type)
    if cr is not None:
        await _ask_too(session, deal, cr, marked, words=words, version=version, actor=actor, now=now)
        return cr
    s = await deps.settings.get(session)
    cr_id = new_id()
    cr = ChangeRequest(
        id=cr_id,
        alert_ref=cr_id,
        deal_id=deal.id,
        quote_version_id=None if version is None else version.id,
        type=type,
        buyer_text=words.strip()[:4000],
        buyer_text_en=words_en,
        fields=marked,
        status="open",
        waits_for="team",
        waits_since=now,
        chat_before=None if chat_before is None else chat_before.strip()[:2000] or None,
        ai_answer=told["ai_answer"],
        asked_again=0,
        assigned_to=(await staff.approver_for(session, deal)).id,
        sla_due_at=s.alert_window().add_open_minutes(now, s.change_request_sla_working_hours * 60),
    )
    session.add(cr)
    await session.flush()
    await changes.alert(
        session, deps, deal, cr, version=version, actor=actor, action="raised", manager=type == "question"
    )
    return cr


async def _ask_too(
    session: AsyncSession,
    deal: Deal,
    cr: ChangeRequest,
    rows: list[dict[str, Any]],
    *,
    words: str,
    version: QuoteVersion | None,
    actor: Actor,
    now: datetime,
) -> None:
    """Another question while one waits: told at once; the same one again at most once an hour."""
    known = {str(r.get("requested", "")).casefold() for r in cr.fields}
    new = [r for r in rows if str(r["requested"]).casefold() not in known]
    if new:
        cr.fields = [*cr.fields, *new]
        add_words(cr, words)
        answers = dict.fromkeys(str(r["ai_answer"]) for r in open_rows(cr) if r.get("ai_answer"))
        cr.ai_answer = "\n".join(answers)[:4000] or None
        cr.chat_before = new[0]["before"] or cr.chat_before
    else:
        cr.asked_again, cr.asked_again_at = cr.asked_again + 1, now
    await session.flush()
    people = [await staff.approver_for(session, deal)]
    if cr.type == "question":
        people.append(await staff.manager_user(session))
    said = "; ".join(str(r["requested"]) for r in new or rows)[:300]
    news = f"the buyer asks too: {said}" if new else f"the buyer asked again: {said}"
    await tell(
        session,
        cr,
        deal,
        people,
        actor,
        text=f"{'Question' if cr.type == 'question' else 'Request'} on {deal.number}: {news}",
        key=f"question:{cr.id}:{now:%Y%m%d%H%M%S}" if new else again_key(cr, now),
        action="asked_too" if new else "asked_again",
        more=await detail(session, deal, cr, version),
        after={"questions": [r["requested"] for r in new]},
    )


_ASKED_FIRST: Final = {"price": 0, "question": 2}  # which of several open requests "any news?" is about


async def asked_again(session: AsyncSession, deal: Deal, *, words: str, actor: Actor, now: datetime) -> bool:
    """28 Dec (fix.md 8, 34): the buyer asks what became of something our team has to answer. The request
    counts it and keeps their words, and whoever answers it is told: for a price and a question the manager
    and the salesperson (before, only the salesperson, and without the words). False when nothing waits for
    our team."""
    waiting = [cr for cr in await open_for_deal(session, deal.id, lock=True) if cr.waits_for == "team"]
    if not waiting:
        return False
    cr = min(waiting, key=lambda card: _ASKED_FIRST.get(card.type, 1))
    cr.asked_again, cr.asked_again_at = cr.asked_again + 1, now
    add_words(cr, words)
    await session.flush()
    people = [await staff.approver_for(session, deal)]
    if cr.type in _ASKED_FIRST or cr.escalated_at is not None:
        people.append(await staff.manager_user(session))
    await tell(
        session,
        cr,
        deal,
        people,
        actor,
        text=f"{title(cr)} ({deal.number}): the buyer asked again",
        key=again_key(cr, now),
        action="asked_again",
        more=await detail(session, deal, cr, await quotation_of(session, deal.id)),
        after={"asked_again": cr.asked_again},
    )
    return True


# ---------------------------------------------------------------- what the AI knows
async def team_questions(
    session: AsyncSession, deal_id: uuid.UUID, now: datetime
) -> tuple[TeamQuestion, ...]:
    """#376: what the AI knows about the buyer's questions to our team: waiting, or answered lately. 28 Dec
    (fix.md 15): and what our team declined lately, for a website visitor we could not write to, until the
    buyer asks for something of that kind again."""
    cards = await session.scalars(
        select(ChangeRequest)
        .where(
            ChangeRequest.deal_id == deal_id,
            ChangeRequest.status.in_(OPEN) | (ChangeRequest.closed_at > now - _ANSWERS_KEPT),
        )
        .order_by(ChangeRequest.created_at.desc())
        .limit(_LOOKED_AT)
    )
    out: list[TeamQuestion] = []
    newer: set[str] = set()
    for cr in cards:
        if (cr.type == "question" and cr.status in OPEN) or (cr.answer and cr.type != "price"):
            out.append(TeamQuestion(asked=asked(cr), answer=cr.answer))
        elif cr.status == "declined" and cr.type not in newer and cr.decline_reason != CLOSED_AS_LOST:
            what = "a special price" if cr.type == "price" else what_asked(cr)
            out.append(TeamQuestion(asked=what, answer=f"Not possible. {cr.decline_reason or ''}".strip()))
        newer.add(cr.type)
    return tuple(out[:_MAX_ANSWERS])


async def open_changes(session: AsyncSession, deal_id: uuid.UUID) -> list[dict[str, Any]]:
    """The changes of the quotation that are open now, with who acts next (for the order the AI shows)."""
    cr = await open_card(session, deal_id, but=tuple(SINGLE), lock=False)
    return [] if cr is None else open_rows(cr)


# ---------------------------------------------------------------- the people who act
async def _card(session: AsyncSession, cr_id: uuid.UUID) -> tuple[ChangeRequest, Deal]:
    """The card and its deal, locked, the deal first: a buyer's message takes them in this order too. Taken
    the other way round, the two waited for each other and one of them failed (29 Dec)."""
    cr = await get_or_404(session, ChangeRequest, cr_id, f"change request {cr_id} not found")
    deal = await deal_svc.get_deal(session, cr.deal_id, lock=True)
    await session.refresh(cr, with_for_update=True)
    return cr, deal


async def _mine(session: AsyncSession, cr_id: uuid.UUID, p: Principal) -> tuple[ChangeRequest, Deal]:
    """The open card, for somebody who may work on its deal. A price request has its own answers."""
    cr, deal = await _card(session, cr_id)
    await access.check_edit(session, p, deal)
    if cr.status not in OPEN:
        raise Conflict(f"change request is already {cr.status}")
    if cr.type == "price":
        raise RuleViolation(
            "this is a price request: the manager or the MD accepts it, sets another price or declines it",
            reason="price_request",
        )
    return cr, deal


async def ask_manager(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, note: str | None, p: Principal
) -> ChangeRequest:
    """27 Dec: the salesperson asks for help on an open card. The manager is told now instead of after 120
    minutes; either of them can answer it."""
    cr, deal = await _mine(session, cr_id, p)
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
        f'{deal.number}. The buyer wrote: "{asked(cr)[:300]}".{said}'
    )
    await tell(
        session,
        cr,
        deal,
        (manager,),
        Actor.user(p),
        text=text,
        key=f"manager:asked:{cr.id}",
        action="manager_asked",
        more=await detail(session, deal, cr, await quotation_of(session, deal.id)),
    )
    return cr


async def reroute(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> int:
    """§9.4 reassignment / §3 takeover: open cards go to the person now responsible, with a fresh ladder
    (the previous person's reminders stop because their alert_ref is no longer current). A price request stays
    with the manager."""
    assignee = await staff.approver_for(session, deal)
    cards = await open_for_deal(session, deal.id)
    version = await quotation_of(session, deal.id)
    for cr in cards:
        if cr.type == "price" or cr.assigned_to == assignee.id:
            continue
        if cr.waits_for == "team":
            await changes.alert(session, deps, deal, cr, version=version, actor=actor, action="rerouted")
        else:  # it waits for the buyer or for an approval: nobody is alerted about the card itself
            cr.assigned_to, cr.alert_ref = assignee.id, new_id()
            await session.flush()
    return len(cards)


async def start(session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, p: Principal) -> ChangeRequest:
    """Open -> In progress (the salesperson picked it up)."""
    cr, _ = await _mine(session, cr_id, p)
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


def _ensure_quote_answers(cr: ChangeRequest) -> None:
    """#376: the buyer was told our team will answer the question. A new quotation that closed the card would
    end its reminders with the buyer still waiting, so a question is answered or declined. 29 Dec: the same
    for payment terms and samples, which no quotation of v1 says."""
    if not takes_a_quote(cr):
        about = {"payment": "about payment", "samples": "about samples"}.get(cr.type, "the buyer's question")
        raise RuleViolation(
            f"this card is {about}: answer it or decline it; a new quotation does not answer it",
            reason="question_needs_answer",
        )


def _ensure_answer_is_enough(cr: ChangeRequest) -> None:
    """27 Dec: "Answer" on a buyer's price or quantity request closed it, and the buyer waited for a quotation
    nobody was asked to make. Such a request ends with a new quotation or with a "no"."""
    if not takes_an_answer(cr):
        raise RuleViolation(
            "the buyer asks for another price, quantity, date or product, so they need a new quotation: use "
            "Revise quote, or Decline with the reason. To write to them meanwhile, use the chat on the deal "
            "page",
            reason="needs_revision",
        )


async def _version_of(session: AsyncSession, deal: Deal, version_id: uuid.UUID) -> QuoteVersion | None:
    version = await session.get(QuoteVersion, version_id)
    quote = await session.get(Quote, version.quote_id) if version is not None else None
    return version if quote is not None and quote.deal_id == deal.id else None


async def link_revision(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, version_id: uuid.UUID, p: Principal
) -> ChangeRequest:
    """ "Revise quote" from the card: the new version answers this request once it is approved and sent."""
    cr, deal = await _mine(session, cr_id, p)
    _ensure_quote_answers(cr)
    version = await _version_of(session, deal, version_id)
    if version is None:
        raise RuleViolation("the revised version must belong to the same deal")
    now = deps.now()
    again = cr.resolved_version_id == version.id  # the same form sent twice (fix.md 19)
    changes.put_in(cr, version)
    changes.waits_now(cr, now)
    if cr.status == "open":
        cr.status, cr.started_at = "in_progress", now
    await session.flush()
    if again:
        return cr
    await record(
        session,
        Actor.user(p),
        "change_request.revision_drafted",
        "change_request",
        cr.id,
        after={"version_id": version.id},
        timeline=line_of(cr, deal, f"Revised quote v{version.version_no} drafted for: {title(cr)}"),
    )
    return cr


async def resolve(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, version_id: uuid.UUID, p: Principal
) -> ChangeRequest:
    """Mark resolved with the version that answered it (that version must already be issued). §13.4
    "Resolved (new version sent)": WP-E28, a version newer than the one the buyer asked to change (the quote
    the card was raised on cannot answer it). A request that needs no new quote is answered (`answer`) or
    declined with its reason."""
    cr, deal = await _mine(session, cr_id, p)
    _ensure_quote_answers(cr)
    version = await _version_of(session, deal, version_id)
    if version is None or version.status not in _ISSUED:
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
    said = _SENT.format(version.version_no)
    await close(session, cr, deal, status="resolved", said=said, actor=Actor.user(p), now=deps.now())
    return cr


_SENT: Final = "resolved, quotation v{} went out"


def _says(row: dict[str, Any], version: QuoteVersion, lines: Sequence[QuoteLine], raised: datetime) -> bool:
    """The quotation that goes out says what this row asked for (or was made for it). `raised`: when the
    request was opened, for a row that does not say when it came."""
    if row.get("version_id") is not None:
        return bool(row["version_id"] == str(version.id))
    value, field = row.get("value"), row.get("field")
    line = next((ln for ln in lines if ln.line_no == (row.get("line_no") or 1)), None)
    since = datetime.fromisoformat(str(row["at"])) if row.get("at") else raised
    match field:
        case "quantity" if value is None:
            # 29 Dec: no figure could be put on it (no price covers the quantity, a hand-priced order that
            # changed), so the quotation made for it afterwards answers it. It stayed open for ever, stopped
            # the follow-ups and kept the buyer's yes waiting. What the buyer said in words is answered by a
            # quotation a person made, not by one the system drafted meanwhile
            by_person = version.created_by_type == "user"
            return since < version.created_at and (by_person or not row.get("words"))
        case "quantity":
            return line is not None and value is not None and Decimal(str(value)) == line.quantity
        case "product":
            return line is not None and value is not None and str(line.product_id) == str(value)
        case "delivery_date":
            asked_for = version.delivery_requested_date
            return value is not None and asked_for is not None and asked_for.isoformat() == str(value)
        case "delivery_place" | "collection" | "unit_price":  # the approver saw it
            return value is not None and since < version.created_at
        case _:
            return False


async def resolve_for_version(
    session: AsyncSession, version: QuoteVersion, actor: Actor, now: datetime
) -> int:
    """Called when a version is approved: the changes it answers are resolved (§13.4 "new version sent"). A
    card with something else still open stays, for that alone. Before 28 Dec only a card the salesperson had
    linked by hand was closed, so a request stayed open after the quotation with the change went out."""
    quote = await session.get(Quote, version.quote_id)
    assert quote is not None
    lines = await quotes.lines_of(session, version.id)
    done = 0
    for cr in await open_for_deal(session, quote.deal_id, lock=True):
        if cr.type in ("price", "question"):
            continue
        rows = open_rows(cr)
        linked = cr.resolved_version_id == version.id and not any(r.get("version_id") for r in rows)
        met = rows if linked else [r for r in rows if _says(r, version, lines, cr.created_at)]
        if rows and not met:
            continue
        deal = await deal_svc.get_deal(session, quote.deal_id)
        if len(met) < len(rows):
            cr.fields = [{**r, "state": "done"} if r in met else r for r in cr.fields]
            cr.resolved_version_id = None
            changes.waits_now(cr, now)
            await session.flush()
            continue
        cr.resolved_version_id = version.id
        said = _SENT.format(version.version_no)
        await close(session, cr, deal, status="resolved", said=said, actor=actor, now=now)
        done += 1
    return done


async def follow_version(session: AsyncSession, deal: Deal, version: QuoteVersion, now: datetime) -> None:
    """29 Dec: a newer quotation took the place of the one that waited with the buyer's changes (corrected
    from the deal page, or typed by hand), so the request goes on with it. A change the new one does not say
    is with our team again. Before, the request kept pointing at the replaced one and never closed."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    if cr is None or cr.resolved_version_id in (None, version.id):
        return
    old = await session.get(QuoteVersion, cr.resolved_version_id)
    if old is None or old.status != "superseded":
        return
    lines = await quotes.lines_of(session, version.id)
    rows, held = [], False
    for row in cr.fields:
        if row.get("state", "open") != "open" or row.get("version_id") != str(old.id):
            rows.append(row)
            continue
        plain = {k: v for k, v in row.items() if k != "version_id"}
        if row.get("value") is None or _says(plain, version, lines, cr.created_at):
            rows.append({**plain, "version_id": str(version.id)})
            held = True
        else:
            rows.append({**plain, "waits": "team"})
    linked_as_a_whole = not any(r.get("version_id") for r in cr.fields)
    cr.fields = rows
    cr.resolved_version_id = version.id if held or linked_as_a_whole else None
    if changes.waits_now(cr, now):  # whoever left it out is on it already: nobody is alerted
        cr.status, cr.started_at = "in_progress", cr.started_at or now
    await session.flush()


async def answer(
    session: AsyncSession,
    deps: CrmDeps,
    cr_id: uuid.UUID,
    text: str,
    p: Principal,
    *,
    tell_buyer: bool = True,
) -> ChangeRequest:
    """#376 (26 Dec, Hamthan: a promise only with a real task): the team answers what the buyer asked, or
    corrects what the AI told them; the AI passes it on where the buyer talks to us and may repeat it as a
    fact. Never a price: that is a quotation (§11.1)."""
    if not text.strip():
        raise RuleViolation("write the answer the buyer should get")
    if find_price(text) is not None:
        raise RuleViolation(
            "a price goes to the buyer on a quotation, not in an answer", reason="price_in_answer"
        )
    cr, deal = await _mine(session, cr_id, p)
    _ensure_answer_is_enough(cr)
    if tell_buyer:
        await ensure_in_catalogue(session, text)
    cr.answer = text.strip()[:1000]
    await _answered(session, deps, cr, deal, p, tell_buyer=tell_buyer, confirmed=False)
    return cr


async def confirm_answer(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, p: Principal, *, tell_buyer: bool = True
) -> ChangeRequest:
    """28 Dec (decision 6): "The answer is right": what the AI told the buyer stands, and is a fact from now
    on. The AI tells them shortly that our team confirmed it, unless `tell_buyer` is off."""
    cr, deal = await _mine(session, cr_id, p)
    if cr.type != "question" or not cr.ai_answer:
        raise RuleViolation("the AI gave no answer to confirm here: write the answer", reason="no_ai_answer")
    cr.answer = cr.ai_answer[:1000]
    await _answered(session, deps, cr, deal, p, tell_buyer=tell_buyer, confirmed=True)
    return cr


async def _answered(
    session: AsyncSession,
    deps: CrmDeps,
    cr: ChangeRequest,
    deal: Deal,
    p: Principal,
    *,
    tell_buyer: bool,
    confirmed: bool,
) -> None:
    said = "the AI's answer is right" if confirmed else f"answered: {cr.answer}"
    now = deps.now()
    await close(
        session,
        cr,
        deal,
        status="resolved",
        said=said,
        actor=Actor.user(p),
        now=now,
        tell_buyer=tell_buyer,
        confirmed=confirmed,
    )
    await _follow_up_again(session, deps, deal, Actor.user(p))


async def _follow_up_again(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> None:
    """#113 rule 2: a request our team had to answer stopped the follow-ups; they start again when the
    quotation still waits for the buyer."""
    await deal_svc.restart_if_waiting(session, await deps.settings.get(session), deal, actor, deps.now())


async def decline(
    session: AsyncSession, deps: CrmDeps, cr_id: uuid.UUID, reason: str, p: Principal
) -> ChangeRequest:
    """Declined with the salesperson's reason; the AI tells the buyer politely (§13.4). 28 Dec: a quotation
    that waits with this change is stopped, and the enquiry says again what it said before, so nobody goes on
    with the refused date or quantity."""
    if not reason.strip():
        raise RuleViolation("declining needs a reason the AI can pass on to the buyer")
    cr, deal = await _mine(session, cr_id, p)
    actor = Actor.user(p)
    if cr.resolved_version_id is not None:
        waiting = await session.get(QuoteVersion, cr.resolved_version_id)
        if waiting is not None and waiting.status in _WAITING:
            await quotes.take_back(session, deps, deal, waiting, actor=actor, why=f"{title(cr)} was declined")
    await changes.put_back(session, deal, open_rows(cr), actor)
    cr.resolved_version_id = None
    cr.decline_reason = reason.strip()[:1000]
    said = f"declined: {cr.decline_reason}"
    await close(session, cr, deal, status="declined", said=said, actor=actor, now=deps.now())
    await _follow_up_again(session, deps, deal, actor)
    return cr


async def sweep_escalations(session: AsyncSession, deps: CrmDeps, now: datetime | None = None) -> int:
    """§13.5 / §16: an open card nobody acted on for 120 alert-hour minutes is escalated to the manager
    (marked on the card and the timeline; automation's ladder already alerts the manager). A card that waits
    for the buyer or an approval waits for nobody here; a price request is the manager's already. A deal
    somebody works on at this moment is left for the next sweep."""
    now = now or deps.now()
    s = await deps.settings.get(session)
    window = s.alert_window()
    cards = list(
        (
            await session.execute(
                select(ChangeRequest, Deal)
                .join(Deal, Deal.id == ChangeRequest.deal_id)
                .where(
                    ChangeRequest.status == "open",
                    ChangeRequest.waits_for == "team",
                    ChangeRequest.type != "price",
                    ChangeRequest.escalated_at.is_(None),
                )
                .order_by(ChangeRequest.created_at)
                .with_for_update(of=(Deal, ChangeRequest), skip_locked=True)
                .limit(200)
            )
        ).tuples()
    )
    done = 0
    for cr, deal in cards:
        if window.add_open_minutes(cr.waits_since, s.escalate_after_minutes()) > now:
            continue
        cr.escalated_at = now
        await record(
            session,
            Actor.system("change_request_sweep"),
            "change_request.escalated",
            "change_request",
            cr.id,
            timeline=line_of(cr, deal, f"{title(cr)}: not picked up, escalated to the manager"),
        )
        done += 1
    await session.flush()
    return done


async def open_for_deal(
    session: AsyncSession, deal_id: uuid.UUID, *, lock: bool = False
) -> list[ChangeRequest]:
    stmt = (
        select(ChangeRequest)
        .where(ChangeRequest.deal_id == deal_id, ChangeRequest.status.in_(OPEN))
        .order_by(ChangeRequest.created_at)
    )
    return list((await session.execute(stmt.with_for_update() if lock else stmt)).scalars())
