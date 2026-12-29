"""28 Dec (Hamthan, fix.md 6, 32, 34): every change the buyer wants on their quotation, on one open card per
deal.

"Every change from the buyer shows on the Requests page for the salesperson and the manager. One card per deal
holds all open changes, so there is still no new card for every message." One row per thing (the quantity of a
line, the date, the place ...): a newer wish replaces the older one, a wish back to what the quotation says
takes the row away. Each row says who acts next:

* `buyer`: our price is known, the AI shows the new summary and waits for their yes (shown, nobody is
  alerted);
* `team`: a person decides (printing, a quantity the price list does not cover ...): alert and reminders.

Once a quotation with the changes waits for approval the card waits for that approval, whose own reminders
run.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import ChangeType
from kx.core.event_payloads import ChangeRequested
from kx.core.identity import new_id
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.change_requests.cards import (
    NO_PRICE,
    SINGLE,
    add_words,
    again_key,
    close,
    detail,
    line_of,
    on_a_quote,
    open_card,
    open_rows,
    row_words,
    tell,
    title,
)
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import ChangeRequest, Deal, QuoteVersion

Waits = Literal["team", "buyer"]
# the type of a card with several changes: the one that matters most for the price
_ORDER: Final = ("product", "spec", "printing", "quantity", "delivery", "samples", "other")
_TYPE_OF: Final[dict[str, ChangeType]] = {
    "quantity": "quantity",
    "unit_price": "quantity",  # the price they named with a quantity a person prices
    "product": "product",
    "delivery_date": "delivery",
    "delivery_time": "delivery",
    "delivery_place": "delivery",
    "collection": "delivery",
    "incoterm": "delivery",
}
KEPT: Final = "the buyer keeps the quotation as it is"


@dataclass(frozen=True, slots=True)
class Change:
    """One thing the buyer wants different. `value`: for the revision form (the figure, the ISO date, the city
    and country); `was`: what the enquiry said before, to put it back when the change is declined; `manager`:
    the manager hears of it at once too (27 Dec: a quantity the price list does not cover)."""

    field: str
    requested: str
    current: str | None = None  # what the quotation says
    line_no: int | None = None
    value: Any = None
    was: tuple[dict[str, Any], ...] = ()
    waits: Waits = "team"
    why: str | None = None  # why a person has to act first
    type: ChangeType | None = None
    manager: bool = False


@dataclass(frozen=True, slots=True)
class _Said:
    """What came with the changes: the buyer's own words, or our own `reason` (nobody asked for a change: no
    price covers the quantity they asked in the first place)."""

    words: str
    reason: str | None = None

    @property
    def kept(self) -> str:
        return (self.reason or self.words).strip()


def _merged(
    rows: Sequence[dict[str, Any]], changes: Sequence[Change], *, said: _Said, now: datetime
) -> list[dict[str, Any]]:
    out = [{"state": "open", **r} for r in rows]  # a row from before 28 Dec has no state: open
    for c in changes:
        old = next(
            (
                r
                for r in out
                if r.get("state", "open") == "open"
                and r.get("field") == c.field
                and r.get("line_no") == c.line_no
            ),
            None,
        )
        current = (old or {}).get("current") or c.current
        if current is not None and c.requested == current:  # back to what the quotation says
            if old is not None:
                old["state"] = "withdrawn"
            continue
        row = {
            "field": c.field,
            "line_no": c.line_no,
            "current": current,
            "requested": c.requested[:500],
            "value": c.value,
            "was": (old or {}).get("was") or list(c.was),
            "words": said.words.strip()[:500],
            "since": (old or {}).get("since") or now.isoformat(),  # when `was` was true
            "at": now.isoformat(),
            "waits": c.waits,
            "why": c.why or said.reason,
            "type": c.type or _TYPE_OF.get(c.field, "other"),
            "state": "open",
        }
        if old is None:
            out.append(row)
        else:
            out[out.index(old)] = row
    return out


def card_type(rows: Sequence[dict[str, Any]], default: str = "other") -> str:
    kinds = {str(r.get("type") or _TYPE_OF.get(str(r.get("field")), default)) for r in rows}
    return next((t for t in _ORDER if t in kinds), default)


def _waits_for(cr: ChangeRequest) -> Literal["team", "buyer", "approval"]:
    free = [r for r in open_rows(cr) if not r.get("version_id")]  # not in a quotation that waits
    if any(r.get("waits", "team") == "team" for r in free):
        return "team"
    return "buyer" if free or cr.resolved_version_id is None else "approval"


def waits_now(cr: ChangeRequest, now: datetime) -> bool:
    """Say on the card who acts next; True when it is a person's turn and it was not before."""
    after = _waits_for(cr)
    changed = after != cr.waits_for
    if changed:
        cr.waits_for, cr.waits_since = after, now
    return changed and after == "team"


async def note_changes(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    changes: Sequence[Change],
    *,
    words: str,
    version: QuoteVersion | None,
    actor: Actor,
    reason: str | None = None,
    words_en: str | None = None,
    notes: str | None = None,
) -> ChangeRequest | None:
    """Write the changes on the deal's open card, or open one. None when nothing is left to change (the buyer
    is back to the quotation). The salesperson is alerted when a person has to act, and again for every new
    detail then; a change that only waits for the buyer's yes is shown without an alert."""
    now, said = deps.now(), _Said(words, reason)
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    rows = _merged(cr.fields if cr is not None else (), changes, said=said, now=now)
    left = [r for r in rows if r["state"] == "open"]
    manager = any(c.manager for c in changes)
    if cr is None:
        if not left:
            return None
        cr = await _new_card(
            session, deps, deal, rows=rows, said=said, words_en=words_en, version=version, now=now
        )
        cr.ai_notes = NO_PRICE if reason else notes
        await _announce(session, deps, deal, cr, version=version, actor=actor, manager=manager)
        return cr
    if reason is None:
        _hear(cr, rows, words, words_en, notes)
    cr.fields = rows
    if not left:
        await withdrawn(session, deal, cr, actor, now)
        return None
    cr.type = card_type(left, cr.type)
    if waits_now(cr, now):
        await alert(session, deps, deal, cr, version=version, actor=actor, action="raised", manager=manager)
        return cr
    await session.flush()
    news = "; ".join(row_words(r) for r in left if r.get("at") == now.isoformat())
    await _tell_news(session, deal, cr, news, version=version, actor=actor, now=now, manager=manager)
    return cr


def _hear(
    cr: ChangeRequest, rows: list[dict[str, Any]], words: str, words_en: str | None, notes: str | None
) -> None:
    """The buyer's own words on the card. On one the system opened they replace our reason, which stays on its
    row."""
    if cr.ai_notes == NO_PRICE:
        for row in rows:
            row["why"] = row.get("why") or cr.buyer_text
        cr.buyer_text, cr.buyer_text_en, cr.ai_notes = words.strip()[:4000] or cr.buyer_text, words_en, None
    add_words(cr, words)
    if words_en and cr.buyer_text == words.strip():
        cr.buyer_text_en = words_en
    if notes:
        cr.ai_notes = notes


async def _new_card(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    *,
    rows: list[dict[str, Any]],
    said: _Said,
    words_en: str | None,
    version: QuoteVersion | None,
    now: datetime,
) -> ChangeRequest:
    s = await deps.settings.get(session)
    cr_id = new_id()
    cr = ChangeRequest(
        id=cr_id,
        alert_ref=cr_id,
        deal_id=deal.id,
        quote_version_id=None if version is None else version.id,
        type=card_type(rows),
        buyer_text=said.kept[:4000] or "The buyer changed the order",
        buyer_text_en=words_en,
        fields=rows,
        status="open",
        waits_for="buyer",
        waits_since=now,
        asked_again=0,
        assigned_to=(await staff.approver_for(session, deal)).id,
        sla_due_at=s.alert_window().add_open_minutes(now, s.change_request_sla_working_hours * 60),
    )
    cr.waits_for = _waits_for(cr)
    session.add(cr)
    await session.flush()
    return cr


async def _announce(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    cr: ChangeRequest,
    *,
    version: QuoteVersion | None,
    actor: Actor,
    manager: bool,
) -> None:
    if cr.waits_for == "team":
        await alert(session, deps, deal, cr, version=version, actor=actor, action="raised", manager=manager)
        return
    said = "; ".join(row_words(r) for r in open_rows(cr))
    await record(
        session,
        actor,
        "change_request.raised",
        "change_request",
        cr.id,
        after={"type": cr.type, "waits_for": cr.waits_for, "fields": cr.fields},
        timeline=line_of(cr, deal, f"The buyer changed the order: {said[:400]} (waiting for their yes)"),
    )


async def _tell_news(
    session: AsyncSession,
    deal: Deal,
    cr: ChangeRequest,
    news: str,
    *,
    version: QuoteVersion | None,
    actor: Actor,
    now: datetime,
    manager: bool,
) -> None:
    """A new detail on a card that is open already: told to whoever works on it, else only written down."""
    if cr.waits_for != "team":
        await record(
            session,
            actor,
            "change_request.updated",
            "change_request",
            cr.id,
            after={"fields": cr.fields, "waits_for": cr.waits_for},
            timeline=line_of(cr, deal, f"The buyer changed the order: {news[:400]}") if news else None,
        )
        return
    people = [await staff.approver_for(session, deal)]
    if manager:
        people.append(await staff.manager_user(session))
    new = f"new detail from the buyer: {news[:300]}" if news else "the buyer asked again"
    await tell(
        session,
        cr,
        deal,
        people,
        actor,
        text=f"{title(cr)} ({deal.number}): {new}",
        key=f"change:{cr.id}:{now:%Y%m%d%H%M%S}" if news else again_key(cr, now),
        action="detail_added" if news else "asked_again",
        more=await detail(session, deal, cr, version),
    )


async def alert(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    cr: ChangeRequest,
    *,
    version: QuoteVersion | None,
    actor: Actor,
    action: Literal["raised", "rerouted"],
    manager: bool = False,
) -> None:
    """A person has to act: the salesperson is alerted at once and reminded like an approval (§13.5, §16), the
    manager after 120 minutes, or at once as well (`manager`: a buyer's question, a quantity the price list
    does not cover)."""
    s, now = await deps.settings.get(session), deps.now()
    window = s.alert_window()
    assignee, boss = await staff.approver_for(session, deal), await staff.manager_user(session)
    if action == "raised":
        cr.sla_due_at = window.add_open_minutes(now, s.change_request_sla_working_hours * 60)
        cr.waits_since = now
    cr.assigned_to, cr.alert_ref = assignee.id, new_id()  # a new ladder: earlier reminders stop
    await session.flush()
    told = (staff.staff_contact(boss),) if manager and boss.id != assignee.id else ()
    await record(
        session,
        actor,
        f"change_request.{action}",
        "change_request",
        cr.id,
        after={
            "type": cr.type,
            "assigned_to": assignee.id,
            "sla_due_at": cr.sla_due_at,
            "fields": cr.fields,
        },
        timeline=line_of(cr, deal, f"{title(cr)} for {assignee.full_name}: {cr.buyer_text[-300:]}")
        if action == "raised"
        else None,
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
                escalate_to=None if boss.id == assignee.id else staff.staff_contact(boss),
                sla_due_at=cr.sla_due_at,
                remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1]),
                escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                alert_ref=cr.alert_ref,
                notify=told,
                headline=f"{title(cr)} ({deal.number})",
                detail=await detail(session, deal, cr, version),
            ),
        ),
    )


async def to_team(
    session: AsyncSession, deps: CrmDeps, deal: Deal, why: str, *, version: QuoteVersion | None, actor: Actor
) -> None:
    """A person has to act on the open changes after all (no price could be made for them)."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    if cr is None:
        return
    cr.fields = [
        {**r, "waits": "team", "why": r.get("why") or why}
        if r.get("state", "open") == "open" and not r.get("version_id")
        else r
        for r in cr.fields
    ]
    if waits_now(cr, deps.now()):
        await alert(session, deps, deal, cr, version=version, actor=actor, action="raised")
    await session.flush()


async def withdrawn(
    session: AsyncSession, deal: Deal, cr: ChangeRequest, actor: Actor, now: datetime, *, why: str = KEPT
) -> None:
    await close(session, cr, deal, status="withdrawn", said=f"closed, {why}", actor=actor, now=now)


_PRICES: Final = frozenset({"price", "unit_price", "discount"})


async def drop_price_wishes(
    session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor, *, why: str
) -> bool:
    """30 Dec (live check): "200 for the lids?", then "ok, at your price, send the final one": the price our
    team had to decide still held the order back. False when no price wish was open on the card."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    rows = [] if cr is None else [r for r in open_rows(cr) if str(r.get("field") or "") in _PRICES]
    if cr is None or not rows:
        return False
    cr.fields = [{**r, "state": "withdrawn"} if r in rows else r for r in cr.fields]
    if open_rows(cr):
        waits_now(cr, deps.now())
        await session.flush()
    else:
        await withdrawn(session, deal, cr, actor, deps.now(), why=why)
    return True


async def drop_changes(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> str | None:
    """The buyer wants the quotation as it was sent after all: the enquiry says again what it said before.
    Returns what was dropped, in words; None when no change was open."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    if cr is None:
        return None
    rows = [r for r in open_rows(cr) if r.get("was")]
    if not rows:
        return None  # nothing the enquiry holds: a request for a person stays with them
    await put_back(session, deal, rows, actor)
    said = "; ".join(row_words(r) for r in rows)
    cr.fields = [{**r, "state": "withdrawn"} if r in rows else r for r in cr.fields]
    if open_rows(cr):
        waits_now(cr, deps.now())
        await session.flush()
    else:
        await withdrawn(session, deal, cr, actor, deps.now())
    return said


async def put_back(session: AsyncSession, deal: Deal, rows: Sequence[dict[str, Any]], actor: Actor) -> None:
    """The enquiry as it was before these changes, the newest change first."""
    for row in sorted(rows, key=lambda r: str(r.get("since") or r.get("at") or ""), reverse=True):
        if row.get("was"):
            await deal_svc.put_back(session, deal, row["was"], actor)


async def in_version(
    session: AsyncSession, deal: Deal, version: QuoteVersion, actor: Actor, now: datetime
) -> None:
    """A quotation with the changes the order holds waits for approval now: they wait for that approval, and
    close with it (`resolve_for_version`). What a person still has to decide (printing ...) is not in it."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    if cr is None or not any(r.get("waits") == "buyer" for r in open_rows(cr)):
        return
    put_in(cr, version, only_the_order=True)
    waits_now(cr, now)
    await session.flush()
    await record(
        session,
        actor,
        "change_request.in_version",
        "change_request",
        cr.id,
        after={"version_id": version.id, "waits_for": cr.waits_for},
    )


def put_in(cr: ChangeRequest, version: QuoteVersion, *, only_the_order: bool = False) -> None:
    """The open rows are answered by this version: all of them that a quotation can say when the salesperson
    revised it from the card, else those the order itself holds."""

    def answered(r: dict[str, Any]) -> bool:
        if r.get("state", "open") != "open":
            return False
        return r.get("waits") == "buyer" or (not only_the_order and on_a_quote(r))

    cr.fields = [{**r, "version_id": str(version.id)} if answered(r) else r for r in cr.fields]
    cr.resolved_version_id = version.id


async def version_stopped(
    session: AsyncSession, deal: Deal, version_id: uuid.UUID, *, waits: Waits, now: datetime
) -> None:
    """The quotation with the changes no longer waits: the buyer changed the order again (`buyer`), or the
    approver sent it back (`team`: they are on it already, so nobody is alerted)."""
    cr = await open_card(session, deal.id, but=tuple(SINGLE))
    if cr is None or cr.resolved_version_id != version_id:
        return
    cr.fields = [
        {**{k: v for k, v in r.items() if k != "version_id"}, "waits": waits}
        if r.get("version_id") == str(version_id) and r.get("state", "open") == "open"
        else r
        for r in cr.fields
    ]
    cr.resolved_version_id = None
    if waits_now(cr, now):
        cr.status, cr.started_at = "in_progress", cr.started_at or now
    await session.flush()
