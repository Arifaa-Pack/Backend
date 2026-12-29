"""28 Dec (Hamthan, fix.md 17, 18, 33, 38, 39): what the quotation forms show, and what they would send.

The forms started from the quotation alone: a revision for 60 kg went out with the old 40 kg, "send to Qatar"
landed in the delivery time, a manual quotation always said EXW, and nobody heard before sending that the
manager has to approve a price. `form_for` is what a form starts with: the order as it is discussed now
(`quotes/order.py`) beside the newest quotation, with the buyer's own price. `check_revision` and
`check_manual` work out the quotation the form would make, by the same code that makes it, and save nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.currencies import QUOTE_CURRENCIES
from kx.crm._shared import staff
from kx.crm._shared.quote_edits import CHECK_DATE, ManagerWhy, QuoteEdits, first_why
from kx.crm._shared.schemas import (
    CheckedLine,
    PriceAskOut,
    QuoteCheckOut,
    QuoteFormLine,
    QuoteFormOut,
    reason_text,
)
from kx.crm.approvals import api as approvals
from kx.crm.change_requests import api as change_requests
from kx.crm.deps import CrmDeps
from kx.crm.models import Approval, Deal, QuoteVersion, User
from kx.crm.negotiation import api as negotiation
from kx.crm.pricing.api import quote_totals
from kx.crm.quotes.delivery import by_date
from kx.crm.quotes.issuing import local_today
from kx.crm.quotes.offers import rounds_of
from kx.crm.quotes.order import WHY, Order, form_key, order_now, with_buyer
from kx.crm.quotes.repeats import WAITING, newest_version, says_the_same
from kx.crm.quotes.service import DraftLine, ManualLine, by_hand, revision

_EXW: Final = "EXW"
_DELIVERED: Final = "DAP"  # what a form suggests when the buyer wants it delivered; the salesperson chooses


async def form_for(session: AsyncSession, deps: CrmDeps, deal: Deal, *, final: bool = False) -> QuoteFormOut:
    """What the Revise, the Manual quote and the Special price form of this deal start with. `final`: what a
    final quotation made now would say, so it starts from the quotation the buyer has (29 Dec: after a refused
    revision the form showed the refused prices)."""
    newest = await with_buyer(session, deal.id) if final else await newest_version(session, deal.id)
    order = await order_now(session, deps, deal, newest)
    talk = await _price_talk(session, deps, deal)
    place = negotiation.place_words(order.city, order.country) or None
    wants = "collect" if order.collect else "deliver" if order.collect is False or order.city else None
    s = await deps.settings.get(session)
    incoterm = s.default_incoterm if newest is None else newest.incoterm
    if newest is None and wants == "deliver":
        incoterm = _DELIVERED
    when, theirs = order.delivery_time, order.from_buyer
    if newest is None and order.needed_by is not None and order.needed_by >= local_today(deps.now(), s):
        when, theirs = by_date(order.needed_by), True  # what the first quotation prints when none is typed
    waits = await _waits_for(session, newest)
    return QuoteFormOut(
        version_id=None if newest is None else newest.id,
        order_key=await form_key(session, deps, deal, newest),
        version_no=None if newest is None else newest.version_no,
        status=None if newest is None else newest.status,
        waits_for=waits.full_name if waits else None,
        waits_for_role=waits.role if waits else None,
        # The first quotation: the currency it will be written in, by the buyer's wish and the country
        currency=s.quote_currency(order.country, deal.currency) if newest is None else order.currency,
        asked_currency=None if newest is None else _asked_currency(deal, newest),
        lines=_lines(order, talk),
        delivery_time_text=when,
        delivery_place=await _where(session, deal, newest, place if wants == "deliver" else None),
        incoterm=incoterm,
        freight=None if order.freight is None else order.freight.line_total,
        freight_description=None if order.freight is None else order.freight.description,
        cover_note=None if newest is None else newest.cover_note or None,
        buyer_note=newest.change_summary if newest is not None and newest.status in WAITING else None,
        delivery_warning=CHECK_DATE if theirs else None,
        delivery=wants,
        place=place,
        check_delivery=newest is not None and _other_delivery(newest, wants, place),
        price_talk=talk,
    )


def _asked_currency(deal: Deal, version: QuoteVersion) -> str | None:
    """Dollars or dirhams, when the buyer asked for the other one while their first quotation waited."""
    return deal.currency if deal.currency in QUOTE_CURRENCIES and deal.currency != version.currency else None


async def _where(
    session: AsyncSession, deal: Deal, version: QuoteVersion | None, place: str | None
) -> str | None:
    """The delivery place a form starts with: the quotation's own words for it, which the salesperson may
    have written more exactly, or the `place` the buyer named since."""
    said = None if version is None else version.delivery_place
    if version is None or place is None or not said:
        return said or place
    since = [
        r["at"]
        for r in await change_requests.open_changes(session, deal.id)
        if r.get("field") == "delivery_place" and r.get("at")
    ]
    return place if any(datetime.fromisoformat(at) > version.created_at for at in since) else said


def _other_delivery(version: QuoteVersion, wants: str | None, place: str | None) -> bool:
    """The buyer wants it delivered and the quotation says collection or another place, or the other way
    round (fix.md 33: the form reminds the salesperson to check the Incoterm and the freight)."""
    ex_works = version.incoterm.upper() == _EXW
    if wants == "collect":
        return not ex_works
    if wants != "deliver":
        return False
    said = (version.delivery_place or "").casefold()
    return ex_works or (place is not None and not any(p.strip().casefold() in said for p in place.split(",")))


def _lines(order: Order, talk: PriceAskOut | None) -> list[QuoteFormLine]:
    """The order's lines; the price is negotiated on the first one, so the buyer's own price stands there."""
    out = []
    for n, ln in enumerate(order.lines):
        old = ln.quoted
        out.append(
            QuoteFormLine(
                line_no=ln.line_no,
                requirement_id=ln.requirement_id,
                product_id=ln.product_id,
                description=ln.description,
                unit=ln.unit,
                pieces_per_unit=ln.pieces_per_unit,
                quantity=ln.quantity,
                unit_price=ln.unit_price,
                quoted_quantity=None if old is None else old.quantity,
                quoted_price=None if old is None else old.unit_price,
                asked_price=talk.unit_price if n == 0 and talk is not None else None,
                why=None if ln.why is None else WHY[ln.why],
                replaces=old.description if old is not None and ln.replaced else None,
            )
        )
    return out


async def _price_talk(session: AsyncSession, deps: CrmDeps, deal: Deal) -> PriceAskOut | None:
    """The price as it is discussed on the quotation the buyer has: what they ask (the open price request,
    else the last price they named), the quantity, the quoted price and our last offer."""
    order = await order_now(session, deps, deal)
    if order.version is None or order.main is None or order.main.quoted is None:
        return None
    card = await change_requests.price_card(session, deal, lock=False)
    asked = (card.ask or {}).get("unit_price") if card is not None else None
    if asked is None:
        named = [r.buyer_ask_unit_price for r in await rounds_of(session, order.version.id)]
        asked = next((p for p in reversed(named) if p is not None), None)
    price = None if asked is None else Decimal(str(asked))
    return PriceAskOut.model_validate(negotiation.ask_of(order, price).as_json())


async def _waits_for(session: AsyncSession, version: QuoteVersion | None) -> User | None:
    if version is None or version.status not in WAITING:
        return None
    step = (
        select(User)
        .join(Approval, Approval.assigned_user_id == User.id)
        .where(Approval.quote_version_id == version.id, Approval.status.in_(approvals.OPEN))
    )
    return (await session.execute(step.limit(1))).scalar_one_or_none()


async def check_revision(
    session: AsyncSession, deps: CrmDeps, deal: Deal, base: QuoteVersion, edits: QuoteEdits
) -> QuoteCheckOut:
    """What "Revise" would make of these edits, from the version the form shows."""
    new = await revision(session, deps, deal, base, edits)
    unchanged = base.status in WAITING and await says_the_same(
        session, base, new.content, {"change_summary": edits.buyer_note, "cover_note": edits.cover_note}
    )
    return await _checked(
        session, new.drafts, new.lines.why, currency=new.currency, vat=new.vat, unchanged=unchanged
    )


async def check_manual(
    session: AsyncSession, deps: CrmDeps, deal: Deal, lines: Sequence[ManualLine], terms: QuoteEdits
) -> QuoteCheckOut:
    """What "Manual quote" would make of these lines (fix.md 38: who has to approve it, before it is sent)."""
    made = await by_hand(session, deps, deal, lines, terms)
    return await _checked(session, made.drafts, made.why, currency=made.currency, vat=made.vat)


async def _checked(
    session: AsyncSession,
    drafts: Sequence[DraftLine],
    why: Sequence[ManagerWhy | None],
    *,
    currency: str,
    vat: Decimal,
    unchanged: bool = False,
) -> QuoteCheckOut:
    totals = quote_totals((d.priced.line_total for d in drafts), vat)
    reason = None if unchanged else first_why(why)
    manager = await staff.manager_user(session) if reason is not None else None
    lines = []
    for n, d in enumerate(drafts):
        p = d.priced
        lines.append(
            CheckedLine(
                line_no=n + 1,
                description=p.description,
                quantity=p.quantity,
                unit=p.unit,
                pieces_per_unit=getattr(p, "pieces_per_unit", 1),
                unit_price=p.unit_price,
                line_total=p.line_total,
                line_type=getattr(p, "line_type", "product"),
                reason=why[n] if n < len(why) else None,
            )
        )
    return QuoteCheckOut(
        lines=lines,
        currency=currency,
        subtotal=totals.subtotal,
        vat_rate=vat,
        vat_amount=totals.vat_amount,
        total=totals.total,
        needs_manager=reason is not None,
        reason=reason,
        reason_text=reason_text(reason),
        manager_name=manager.full_name if manager is not None else None,
        unchanged=unchanged,
    )


async def seen_version(
    session: AsyncSession, deal: Deal, version_id: uuid.UUID | None
) -> QuoteVersion | None:
    """The version the form shows: the one it names when it is this deal's, else the newest."""
    newest = await newest_version(session, deal.id)
    if version_id is None or newest is None or version_id == newest.id:
        return newest
    named = await session.get(QuoteVersion, version_id)
    return named if named is not None and named.quote_id == newest.quote_id else newest
