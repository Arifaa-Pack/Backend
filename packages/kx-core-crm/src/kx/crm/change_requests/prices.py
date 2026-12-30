"""28 Dec (Hamthan, fix.md 4, 5, 6, 8): the buyer asks a price the AI may not give. One request per deal.

Before, it was a task: it never showed on the Requests page, the Inbox said "Below range review", a second
message about the same offer became another request, and only the salesperson heard that the buyer asked
again.

* Only the manager or the MD answers it (accept, another price, decline); the salesperson sees it, and hears
  the same alerts.
* A later message about the same offer (another price, a quantity) updates it. The same figures once more
  count as "asked again".
* The AI tells the buyer the answer at once, a refusal too (with our last valid offer).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.errors import Conflict, RuleViolation
from kx.core.event_payloads import NegotiationPaused
from kx.core.identity import new_id
from kx.crm._shared import alert_text, staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.change_requests.cards import (
    OPEN,
    add_words,
    again_key,
    ask_words,
    close,
    detail,
    line_of,
    open_card,
    tell,
    title,
)
from kx.crm.deps import CrmDeps
from kx.crm.models import ChangeRequest, Deal, QuoteVersion

PriceWhy = Literal["below_range", "concessions_exhausted", "custom_item"]
_FIGURES: Final = ("unit_price", "quantity")


@dataclass(frozen=True, slots=True)
class Ask:
    """The price and quantity the buyer asks, and what they have from us, in the quotation line's own units.
    `offer_price`: our last price below the quotation's own."""

    unit_price: Decimal | None
    quantity: Decimal | None
    currency: str
    product: str
    unit: str = "pcs"
    pieces_per_unit: int = 1
    quoted_price: Decimal | None = None
    quoted_quantity: Decimal | None = None
    offer_price: Decimal | None = None
    offer_quantity: Decimal | None = None

    def as_json(self) -> dict[str, Any]:
        """Every figure as it is typed (AED 300, not 300.000000)."""
        out: dict[str, Any] = {
            "currency": self.currency,
            "product": self.product,
            "unit": self.unit,
            "pieces_per_unit": self.pieces_per_unit,
        }
        for name in (*_FIGURES, "quoted_price", "quoted_quantity", "offer_price", "offer_quantity"):
            amount: Decimal | None = getattr(self, name)
            out[name] = None if amount is None else format(amount.normalize(), "f")
        return out


async def price_card(session: AsyncSession, deal: Deal, *, lock: bool = True) -> ChangeRequest | None:
    """The open price request of the deal, locked unless it is only read."""
    return await open_card(session, deal.id, "price", lock=lock)


async def last_decision(session: AsyncSession, deal: Deal) -> ChangeRequest | None:
    """The newest price request of the deal, when the manager or the MD answered it: with a price, or a no."""
    stmt = select(ChangeRequest).where(ChangeRequest.deal_id == deal.id, ChangeRequest.type == "price")
    newest = await session.scalar(stmt.order_by(ChangeRequest.created_at.desc()).limit(1))
    return newest if newest is not None and newest.status in ("resolved", "declined") else None


async def ask_price(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    ask: Ask,
    *,
    words: str,
    why: PriceWhy,
    version: QuoteVersion | None,
    actor: Actor,
) -> ChangeRequest:
    """Open the request, or bring the open one up to date with what the buyer says now."""
    now = deps.now()
    if (cr := await price_card(session, deal)) is not None:
        await _again(session, deal, cr, ask, words=words, version=version, actor=actor, now=now)
        return cr
    s = await deps.settings.get(session)
    window = s.alert_window()
    respond_by = window.add_open_minutes(now, s.below_range_reply_minutes)
    owner, manager = await staff.approver_for(session, deal), await staff.manager_user(session)
    md = await staff.md_user(session)
    cr_id = new_id()
    cr = ChangeRequest(
        id=cr_id,
        alert_ref=cr_id,
        deal_id=deal.id,
        quote_version_id=None if version is None else version.id,
        type="price",
        buyer_text=words.strip()[:4000] or "The buyer asked for a better price",
        fields=[],
        status="open",
        waits_for="team",
        waits_since=now,
        ask=ask.as_json(),
        asked_again=0,
        assigned_to=manager.id,
        sla_due_at=respond_by,
    )
    session.add(cr)
    await session.flush()
    others = {u.id: staff.staff_contact(u) for u in (owner, md) if u.id != manager.id}
    by = alert_text.by_time(respond_by, s.alert_hours.tz)
    await record(
        session,
        actor,
        "change_request.raised",
        "change_request",
        cr.id,
        after={"type": "price", "assigned_to": manager.id, "ask": cr.ask, "why": why},
        timeline=line_of(cr, deal, f"{title(cr)}: {manager.full_name} or the MD answers by {by}"),
        emit=Emit(
            ev.NEGOTIATION_PAUSED,
            "deal",
            deal.id,
            NegotiationPaused(
                deal_ref=deal.id,
                deal_number=deal.number,
                reason="below_range" if why == "custom_item" else why,
                alert=(staff.staff_contact(manager),),
                respond_by=respond_by,
                notify=tuple(others.values()),  # #14 / D70: the MD may decide it too
                request_ref=cr.alert_ref,
                remind_at=tuple(window.add_open_minutes(now, m) for m in s.reminder_minutes[:-1]),
                escalate_at=window.add_open_minutes(now, s.escalate_after_minutes()),
                escalate_to=None if md.id == manager.id else staff.staff_contact(md),
                card_ref=cr.id,
                also_remind=(staff.staff_contact(owner),) if owner.id != manager.id else (),
                headline=f"{title(cr)} ({deal.number})",
                detail=f"{await detail(session, deal, cr, version)}\nPlease answer by {by}.",
            ),
        ),
    )
    return cr


async def follow_ask(
    session: AsyncSession,
    deal: Deal,
    ask: Ask,
    *,
    words: str,
    version: QuoteVersion | None,
    actor: Actor,
    now: datetime,
) -> None:
    """The quantity or the product behind an open price request changed: the request says so. Nothing when no
    request is open, or it says that already."""
    cr = await price_card(session, deal)
    if cr is None:
        return
    new, held = ask.as_json(), cr.ask or {}
    if any(new[k] != held.get(k) for k in ("quantity", "product")):
        await _again(session, deal, cr, ask, words=words, version=version, actor=actor, now=now)


async def _again(
    session: AsyncSession,
    deal: Deal,
    cr: ChangeRequest,
    ask: Ask,
    *,
    words: str,
    version: QuoteVersion | None,
    actor: Actor,
    now: datetime,
) -> None:
    """One offer in several messages ("300, final offer", then "and 60 kg") stays one request; the manager and
    the salesperson hear every new figure, and once an hour that the buyer asked the same again (#8)."""
    held, new = cr.ask or {}, ask.as_json()
    # a figure they do not repeat still counts, for the same product in the same unit (29 Dec)
    same = all(held.get(k) in (None, new[k]) for k in ("product", "unit", "pieces_per_unit"))
    asks = {**held, **new, **({k: held.get(k) for k in _FIGURES if new[k] is None} if same else {})}
    before = ask_words(held)
    changed = any(asks.get(k) != held.get(k) for k in (*_FIGURES, "product"))
    cr.ask = asks
    add_words(cr, words)
    if not changed:
        cr.asked_again, cr.asked_again_at = cr.asked_again + 1, now
    await session.flush()
    news = f"the buyer changed it (before: {before})" if changed else "the buyer asked again"
    people = (await staff.manager_user(session), await staff.approver_for(session, deal))
    await tell(
        session,
        cr,
        deal,
        people,
        actor,
        text=f"{title(cr)} ({deal.number}): {news}",
        key=f"price:{cr.id}:{now:%Y%m%d%H%M%S}" if changed else again_key(cr, now),
        action="price_changed" if changed else "asked_again",
        more=await detail(session, deal, cr, version),
        after={"ask": cr.ask, "asked_again": cr.asked_again},
    )


def ensure_answerable(
    cr: ChangeRequest, unit_price: Decimal | None = None, quantity: Decimal | None = None
) -> None:
    """The price request still waits. With figures ("Accept 300"): they are what the buyer asks now, not what
    they asked before the last message."""
    if cr.type != "price":
        raise RuleViolation("this is not a price request", reason="not_a_price_request")
    if cr.status not in OPEN:
        raise Conflict(f"the price request is already {cr.status}", reason="already_closed")
    if unit_price is None:
        return
    held = {k: (cr.ask or {}).get(k) for k in _FIGURES}
    seen = {"unit_price": unit_price, "quantity": quantity}
    if any(v is not None and (held[k] is None or Decimal(str(held[k])) != v) for k, v in seen.items()):
        raise Conflict(
            f"the buyer asks {ask_words(cr.ask)} now: look at the request again", reason="ask_changed"
        )


async def price_settled(
    session: AsyncSession,
    deal: Deal,
    actor: Actor,
    now: datetime,
    *,
    price: str | None = None,
    why: str = "",
) -> bool:
    """Nothing is left for the manager to decide: they set a `price` ("AED 300 per kg for 60 kg"; the AI hears
    it through `negotiation.special_price_set`), or `why` it settled itself (the buyer came back with a price
    we may give, they agreed, a new quotation went out). False when no price request was open."""
    cr = await price_card(session, deal)
    if cr is None:
        return False
    if price is None:
        await close(session, cr, deal, status="withdrawn", said=f"closed, {why}", actor=actor, now=now)
        return True
    cr.answer = price
    await close(
        session,
        cr,
        deal,
        status="resolved",
        said=f"approved: {price}",
        actor=actor,
        now=now,
        tell_buyer=False,
    )
    return True


async def price_declined(
    session: AsyncSession, deal: Deal, reason: str, actor: Actor, now: datetime
) -> ChangeRequest | None:
    """The manager or the MD said no: the AI tells the buyer at once (28 Dec, decision 5; before, the
    salesperson had to). None when no price request was open."""
    cr = await price_card(session, deal)
    if cr is None:
        return None
    cr.decline_reason = reason.strip()[:1000]
    await close(session, cr, deal, status="declined", said=f"declined: {reason}", actor=actor, now=now)
    return cr
