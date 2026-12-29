"""28 Dec (fix.md 4, 5, 6, 32, 34): what a request says, the same words everywhere.

`title` is the one name of a request: on the Requests page, in the Inbox, in the alert and in the
notification. Before, the Inbox said "Below range review" and the alert "a change request", so nobody could
recognise it.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import ChangeRequestClosed, StaffNotice
from kx.crm._shared import alert_text, staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm.models import ChangeRequest, Deal, QuoteVersion, User
from kx.crm.pricing import api as pricing

OPEN: Final = ("open", "in_progress")
# 27 Dec: kept on the card (`ai_notes`), so it says so on the screen and to whoever gets the card later
NO_PRICE: Final = "Opened by the system: no price covers this quantity. The buyer did not ask for a change."
# single cards: a price below the minimum (the manager answers), a question, payment terms (always a person)
SINGLE: Final = frozenset({"price", "question", "payment"})
_WORDS: Final = 4000  # the buyer's words kept on a card
_TITLE: Final = 110

FIELD_NAMES: Final[dict[str, str]] = {
    "quantity": "quantity",
    "product": "product",
    "delivery_date": "delivery date",
    "delivery_time": "delivery time",
    "delivery_place": "delivery place",
    "collection": "collect or deliver",
    "incoterm": "delivery terms",
    "unit_price": "price",
    "payment_terms": "payment terms",
    "spec": "specification",
}


# 29 Dec: a quotation of v1 says nothing about these. A revision linked to "30 days credit?" closed that
# request when it went out, and the buyer heard nothing
_NOT_ON_A_QUOTE: Final = frozenset({"question", "payment", "payment_terms", "samples", "sample"})


def field_name(field: object) -> str:
    key = str(field or "").strip().lower()
    return FIELD_NAMES.get(key) or key.replace("_", " ") or "change"


def open_rows(cr: ChangeRequest) -> list[dict[str, Any]]:
    """The rows of the card nobody has settled yet (a row from before 28 Dec has no state: open)."""
    return [r for r in cr.fields if r.get("state", "open") == "open"]


def takes_a_quote(cr: ChangeRequest) -> bool:
    """A new quotation can answer it; else it is answered or declined."""
    if cr.type in ("question", "payment"):
        return False
    return cr.type != "samples" or any(on_a_quote(r) for r in open_rows(cr))


def on_a_quote(row: dict[str, Any]) -> bool:
    return str(row.get("field") or "").strip().lower() not in _NOT_ON_A_QUOTE


# what only a new quotation can say (27 Dec: "Answer" closed such a request and nobody made one)
QUOTED_FIELDS: Final = frozenset({"price", "unit_price", "discount", "quantity", "product", "delivery_date"})


def takes_an_answer(cr: ChangeRequest) -> bool:
    """A few words from our team settle it."""
    names = {str(r.get("field") or "") for r in open_rows(cr)}
    return cr.type not in ("quantity", "product") and not names & QUOTED_FIELDS


def ask_words(ask: dict[str, Any] | None) -> str:
    """ "AED 300 per kg for 60 kg": the buyer's price with the quantity it is for."""
    ask = ask or {}
    per, unit = int(ask.get("pieces_per_unit") or 1), str(ask.get("unit") or "pcs")
    price, quantity = ask.get("unit_price"), ask.get("quantity")
    said = (
        "a better price"
        if price is None
        else alert_text.price_words(Decimal(str(price)), str(ask.get("currency") or "AED"), per, unit)
    )
    if quantity is not None:
        said += f" for {pricing.units_label(Decimal(str(quantity)), per, unit)}"
    return said


def title(cr: ChangeRequest) -> str:
    rows = open_rows(cr) or list(cr.fields)
    if cr.type == "price":
        said = f"Price request: {ask_words(cr.ask)}"
    elif cr.ai_notes == NO_PRICE:
        amount = next((str(r["requested"]) for r in rows if r.get("requested")), "")
        said = f"No price for this quantity{f': {amount}' if amount else ''}"
    elif cr.type == "question":
        said = f"Question: {asked(cr)}"
    elif cr.type == "payment":
        said = "Request: payment terms"
    else:
        names = list(dict.fromkeys(field_name(r.get("field")) for r in rows)) or [field_name(cr.type)]
        said = f"Request: {asked(cr)}" if names == ["other"] else f"Change request: {', '.join(names)}"
    return said if len(said) <= _TITLE else said[: _TITLE - 1].rstrip() + "…"


def asked(cr: ChangeRequest) -> str:
    """What the buyer asked, in one line."""
    rows = open_rows(cr) or list(cr.fields)
    return "; ".join(str(r["requested"]) for r in rows if r.get("requested"))[:500] or cr.buyer_text[:500]


def what_asked(cr: ChangeRequest) -> str:
    """Exactly what this request asks, for the AI and the declined message (28 Dec, fix.md 15): "quantity 10
    units; delivery place Murzuk, Qatar"."""
    if cr.type == "price":
        return ask_words(cr.ask)
    if cr.type in ("question", "payment"):
        return asked(cr)
    rows = open_rows(cr) or list(cr.fields)
    return "; ".join(f"{field_name(r.get('field'))} {r['requested']}" for r in rows if r.get("requested"))[
        :500
    ]


def add_words(cr: ChangeRequest, words: str) -> None:
    """The buyer's newest words under the earlier ones (fix.md 34: what they said while it was open was
    lost)."""
    said = words.strip()
    if said and said not in cr.buyer_text:
        cr.buyer_text = f"{cr.buyer_text}\n{said}"[-_WORDS:]
        cr.buyer_text_en = None  # the translation was of the earlier words only


def what_to_do(cr: ChangeRequest) -> str:
    """Only a question is answered (#376); a change ends with a new quotation or a refusal."""
    if cr.type == "price":
        return "The manager or the MD accepts it, sets another price or declines it. The AI tells the buyer."
    if cr.type == "question":
        return (
            "Check the AI's answer: confirm it, or give the right one. The AI tells the buyer."
            if cr.ai_answer
            else "Answer it: the AI passes your answer on to the buyer."
        )
    if cr.quote_version_id is None:
        return "Make the quotation by hand on the deal page, or decline it: the AI tells the buyer."
    return "Revise the quotation from the request, or decline it: the AI tells the buyer."


def row_words(row: dict[str, Any]) -> str:
    name = field_name(row.get("field")).capitalize()
    now = f" (on the quotation: {row['current']})" if row.get("current") else ""
    return f"{name}: {row['requested']}{now}"


async def detail(session: AsyncSession, deal: Deal, cr: ChangeRequest, version: QuoteVersion | None) -> str:
    """27 Dec: the buyer's own words (or our reason), and what they already have from us. 28 Dec: a question
    shows our message before it and the AI's answer, a price request what is quoted now."""
    rows = [row_words(r) for r in open_rows(cr) if r.get("requested") and cr.type != "question"]
    words = cr.buyer_text_en or cr.buyer_text
    return alert_text.detail(
        await alert_text.deal_facts(session, deal, version),
        *rows[:5],
        our_offer(cr),
        f'We wrote before: "{cr.chat_before[-400:]}"' if cr.chat_before else None,
        f"Why: {words[-400:]}" if cr.ai_notes == NO_PRICE else f'The buyer wrote: "{words[-400:]}"',
        f'The AI answered: "{cr.ai_answer[:600]}"' if cr.ai_answer else None,
        what_to_do(cr),
    )


def our_offer(cr: ChangeRequest) -> str | None:
    """ "Our last offer: AED 322.50 per kg for 60 kg", when it is not the quotation's own price."""
    ask = cr.ask or {}
    if cr.type != "price" or ask.get("offer_price") is None:
        return None
    offered = {**ask, "unit_price": ask["offer_price"], "quantity": ask.get("offer_quantity")}
    return f"Our last offer: {ask_words(offered)}"


def line_of(cr: ChangeRequest, deal: Deal, text: str) -> Timeline:
    return Timeline(
        "change_request",
        text,
        deal.id,
        deal.primary_contact_id,
        ref_type="change_request",
        ref_id=str(cr.id),
    )


async def tell(
    session: AsyncSession,
    cr: ChangeRequest,
    deal: Deal,
    people: Sequence[User],
    actor: Actor,
    *,
    text: str,
    key: str,
    action: str,
    more: str = "",
    after: dict[str, Any] | None = None,
) -> None:
    """One notice about this request to these people, on the deal's history too; a click opens the request."""
    to = {u.id: staff.staff_contact(u) for u in people}
    await record(
        session,
        actor,
        f"change_request.{action}",
        "change_request",
        cr.id,
        after=after or {"told": [str(i) for i in to]},
        timeline=line_of(cr, deal, text),
        emit=Emit(
            ev.STAFF_NOTICE,
            "change_request",
            cr.id,
            StaffNotice(
                deal_ref=deal.id, notify=tuple(to.values()), text=text, key=key, detail=more, card_ref=cr.id
            ),
        )
        if to
        else (),
    )


def again_key(cr: ChangeRequest, now: datetime) -> str:
    """ "The buyer asked again" reaches each person at most once an hour per request."""
    return f"again:{cr.id}:{now:%Y%m%d%H}"


async def close(
    session: AsyncSession,
    cr: ChangeRequest,
    deal: Deal,
    *,
    status: Literal["resolved", "declined", "withdrawn"],
    said: str,
    actor: Actor,
    now: datetime,
    tell_buyer: bool = True,
    confirmed: bool = False,
) -> None:
    """The request is settled. `said`: how, for the deal's history. The AI hears of it (CHANGE_REQUEST_CLOSED)
    and tells the buyer an answer or a refusal; a request the buyer took back tells nobody."""
    name, what = title(cr), what_asked(cr)
    left = {"resolved": "done", "declined": "declined", "withdrawn": "withdrawn"}[status]
    cr.fields = [{**r, "state": left} if r.get("state", "open") == "open" else r for r in cr.fields]
    cr.status, cr.closed_at = status, now
    await session.flush()
    await record(
        session,
        actor,
        f"change_request.{status}",
        "change_request",
        cr.id,
        after={"status": status, "decline_reason": cr.decline_reason, "version_id": cr.resolved_version_id},
        timeline=line_of(cr, deal, f"{name}: {said}"),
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
                question=what if cr.answer else None,
                answer=cr.answer if tell_buyer else None,
                type=cr.type,
                what=what,
                confirmed=confirmed,
            ),
        )
        if status != "withdrawn"
        else (),
    )


async def open_card(
    session: AsyncSession, deal_id: uuid.UUID, *types: str, but: Sequence[str] = (), lock: bool = True
) -> ChangeRequest | None:
    """The open card of these types on the deal (`but`: of any type except these), oldest first. Locked,
    unless it is only read."""
    stmt = select(ChangeRequest).where(ChangeRequest.deal_id == deal_id, ChangeRequest.status.in_(OPEN))
    if types:
        stmt = stmt.where(ChangeRequest.type.in_(types))
    if but:
        stmt = stmt.where(ChangeRequest.type.not_in(but))
    stmt = stmt.order_by(ChangeRequest.created_at).limit(1)
    return await session.scalar(stmt.with_for_update() if lock else stmt)
