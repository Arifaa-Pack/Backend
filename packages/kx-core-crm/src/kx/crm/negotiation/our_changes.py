"""30 Dec (live check): what our team changed on the order since the buyer last read it.

The salesperson made it 14 units between our summary (13) and the buyer's yes: the new summary asked again
without a word about it, and a yes to it would have been to 14. So every summary names what is different from
what the buyer knows: what they read last (the newest summary, kept in the deal's history as
`deal.order_shown`, or the quotation sent after it), with what they changed in the chat since.

The history of each line says who wrote a detail last, so the buyer's own date is never called ours, and lines
are compared by the line itself, never by their place in the list. A unit price that moved is named too,
unless the chat told it (a price round) or the buyer's own change moved it.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import Changed
from kx.crm._shared import alert_text
from kx.crm.models import AuditEvent, Deal, DealRequirement, NegotiationRound, Product
from kx.crm.negotiation.enquiry import COLLECT, place_words
from kx.crm.pricing.api import units_label
from kx.crm.quotes.api import Order, OrderLine, day_words

SHOWN: Final = "deal.order_shown"
_PRODUCT: Final = ("product_id", "product_text")
_QUANTITY: Final = ("quantity", "pieces_per_unit", "unit")
_DATE: Final = ("needed_by",)
_PLACE: Final = ("delivery_city", "delivery_country")
_COLLECT: Final = ("delivery_terms",)


@dataclass(frozen=True, slots=True)
class _Line:
    """One line as the buyer read it."""

    product: str  # the catalogue item, else the words
    item: str
    amount: str
    price: Decimal | None


@dataclass(frozen=True, slots=True)
class _Read:
    """What the buyer read last. `place` None: the quotation does not print it, and no summary came before."""

    at: datetime
    lines: Mapping[str, _Line]
    needed_by: str | None
    place: str | None
    collect: bool | None
    key: str | None = None


def as_read(order: Order) -> dict[str, Any]:
    """What the summary says, kept with it (`deals.order_check`, and so in the deal's history)."""
    return {
        "lines": [
            {
                "key": _key(ln),
                "product": _product(ln),
                "item": ln.description,
                "amount": ln.amount,
                "price": None if ln.unit_price is None else str(ln.unit_price),
            }
            for ln in order.lines
        ],
        "needed_by": None if order.needed_by is None else order.needed_by.isoformat(),
        "place": place_words(order.city, order.country),
        "collect": order.collect,
    }


async def by_our_team(session: AsyncSession, deal: Deal, order: Order) -> tuple[Changed, ...]:
    """What our team changed, in words; () while the order is as the buyer knows it."""
    if order.version is None and deal.order_check is None:
        return ()  # they have read nothing yet
    read = await _last_read(session, deal, order)
    if read is None or read.key == order.key:
        return ()
    history = await _history(session, deal)
    lines = await _lines(session, read, order, history)
    return (*lines, *await _taken_off(session, read, order), *_delivery(read, order, history))


# ---------------------------------------------------------------------- what the buyer read last
def _key(line: OrderLine) -> str:
    """The quotation's line, else the enquiry's."""
    return f"line {line.line_no}" if line.line_no is not None else str(line.requirement_id)


def _product(line: OrderLine) -> str:
    return str(line.product_id or line.description)


async def _last_read(session: AsyncSession, deal: Deal, order: Order) -> _Read | None:
    stmt = (
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == "deal",
            AuditEvent.entity_id == str(deal.id),
            AuditEvent.action == SHOWN,
        )
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    row = await session.scalar(stmt)
    check: dict[str, Any] = {} if row is None else (row.after or {}).get("order_check") or {}
    summary = None if row is None or not check.get("read") else _summary(check, row.at)
    version = None if order.version is None else str(order.version.id)
    if summary is not None and check.get("version_id") == version:
        return summary
    return None if order.version is None else _quotation(order, summary)


def _summary(check: dict[str, Any], at: datetime) -> _Read:
    read = check["read"]
    lines = {
        ln["key"]: _Line(
            ln["product"], ln["item"], ln["amount"], None if ln["price"] is None else Decimal(ln["price"])
        )
        for ln in read["lines"]
    }
    return _Read(at, lines, read["needed_by"], read["place"], read["collect"], check["key"])


def _quotation(order: Order, before: _Read | None) -> _Read:
    """The quotation, when no summary came after it. It does not print the place: what the buyer read about
    that is in the summary `before` it."""
    version = order.version
    assert version is not None
    lines = {
        _key(ln): _Line(
            product=str(q.product_id or q.description),
            item=q.description,
            amount=units_label(q.quantity, q.pieces_per_unit, q.unit),
            price=q.unit_price,
        )
        for ln in order.lines
        if (q := ln.quoted) is not None
    }
    day = version.delivery_requested_date
    return _Read(
        at=version.created_at,
        lines=lines,
        needed_by=None if day is None else day.isoformat(),
        place=None if before is None else before.place,
        collect=None if before is None else before.collect,
    )


# ---------------------------------------------------------------------- who wrote what
@dataclass(frozen=True, slots=True)
class _Row:
    """One saved change of a line."""

    line: str
    actor: str
    at: datetime
    before: Mapping[str, Any]
    after: Mapping[str, Any]

    def changed(self, fields: Sequence[str]) -> bool:
        return any(_value(f, self.before.get(f)) != _value(f, self.after.get(f)) for f in fields)


def _value(field: str, held: Any) -> Any:
    return Decimal(str(held)) if field == "quantity" and held is not None else held  # "14.00" is 14


@dataclass(frozen=True, slots=True)
class _History:
    """Every saved change of the enquiry's lines, oldest first, the deleted lines' too."""

    rows: tuple[_Row, ...]

    def _of(self, fields: Sequence[str], line: uuid.UUID | None) -> list[_Row]:
        return [r for r in self.rows if (line is None or r.line == str(line)) and r.changed(fields)]

    def ours(
        self, fields: Sequence[str], line: uuid.UUID | None = None, since: datetime | None = None
    ) -> bool:
        """A colleague wrote it last (`since`: after that)."""
        held = self._of(fields, line)
        return bool(held) and held[-1].actor == "user" and (since is None or held[-1].at > since)

    def said(
        self, fields: Sequence[str], since: datetime, line: uuid.UUID | None = None
    ) -> Mapping[str, Any] | None:
        """The detail as the buyer changed it in the chat after they read the order."""
        held = [r for r in self._of(fields, line) if r.actor == "ai" and r.at > since]
        return held[-1].after if held else None


async def _history(session: AsyncSession, deal: Deal) -> _History:
    lines = await session.scalars(select(DealRequirement.id).where(DealRequirement.deal_id == deal.id))
    stmt = (
        select(AuditEvent)
        .where(
            AuditEvent.entity_type == "deal_requirement",
            AuditEvent.entity_id.in_([str(i) for i in lines]),
            AuditEvent.action == "deal.requirement_updated",
        )
        .order_by(AuditEvent.id)
    )
    return _History(
        tuple(
            _Row(r.entity_id, r.actor_type, r.at, r.before or {}, r.after or {})
            for r in await session.scalars(stmt)
        )
    )


# ---------------------------------------------------------------------- what is different
async def _lines(session: AsyncSession, read: _Read, order: Order, history: _History) -> list[Changed]:
    out: list[Changed] = []
    for n, line in enumerate(order.lines, start=1):
        no, of = (line.line_no or n) if len(order.lines) > 1 else None, line.requirement_id
        was = read.lines.get(_key(line))
        if was is None:
            if history.ours(_PRODUCT, of):
                out.append(Changed(field="added", now=_item(line.amount, line.description), line_no=no))
            continue
        by_buyer = False  # they changed this line in the chat, and heard what it does to the price
        other = _product(line) != was.product
        if other:
            if history.ours(_PRODUCT, of):
                item = await _named(session, history.said(_PRODUCT, read.at, of)) or was.item
                out.append(Changed(field="product", now=line.description, was=item, line_no=no))
            else:
                by_buyer = True
        if history.ours(_QUANTITY, of):
            said = history.said(_QUANTITY, read.at, of)
            amount = was.amount if said is None else _amount(said, line.unit)
            if line.amount and line.amount != amount:
                out.append(Changed(field="quantity", now=line.amount, was=amount or None, line_no=no))
        elif line.amount != was.amount:
            by_buyer = True
        told = await _told(session, order, read.at) if n == 1 else None
        before, now = told or was.price, line.unit_price
        if before is not None and now is not None and now != before and not by_buyer:
            old = None if other else _price(order, line, before)  # another item: nothing to compare with
            out.append(Changed(field="unit_price", now=_price(order, line, now), was=old, line_no=no))
    return out


def _price(order: Order, line: OrderLine, price: Decimal) -> str:
    return alert_text.price_words(price, order.currency, line.pieces_per_unit, line.unit)


def _item(amount: str, item: str) -> str:
    return f"{amount} of {item}" if amount else item


def _amount(said: Mapping[str, Any], unit: str) -> str:
    if said.get("quantity") is None:
        return ""
    return units_label(
        Decimal(str(said["quantity"])), said.get("pieces_per_unit") or 1, said.get("unit") or unit
    )


async def _named(session: AsyncSession, said: Mapping[str, Any] | None) -> str | None:
    """The product as the buyer named it in the chat since."""
    if said is None:
        return None
    product = await session.get(Product, uuid.UUID(said["product_id"])) if said.get("product_id") else None
    return product.name if product is not None else said.get("product_text")


async def _told(session: AsyncSession, order: Order, since: datetime) -> Decimal | None:
    """The price the chat said last: a price move of ours, theirs we accepted, the manager's."""
    if order.version is None:
        return None
    rounds = (
        select(NegotiationRound.offered_unit_price)
        .where(
            NegotiationRound.quote_version_id == order.version.id,
            NegotiationRound.offered_unit_price.is_not(None),
            NegotiationRound.at > since,
        )
        .order_by(NegotiationRound.round_no.desc())
        .limit(1)
    )
    return await session.scalar(rounds)


async def _taken_off(session: AsyncSession, read: _Read, order: Order) -> list[Changed]:
    now = {_key(ln) for ln in order.lines}
    out = []
    for key, was in read.lines.items():
        if key in now or key.startswith("line "):
            continue
        line = await session.get(DealRequirement, uuid.UUID(key))
        if line is not None and line.deleted_at is not None and _is_a_colleague(line.deleted_by):
            out.append(Changed(field="removed", now=was.item))
    return out


def _is_a_colleague(by: str | None) -> bool:
    try:
        return uuid.UUID(by or "") is not None
    except ValueError:  # the AI or the system
        return False


def _delivery(read: _Read, order: Order, history: _History) -> list[Changed]:
    out: list[Changed] = []
    day, said = order.needed_by, history.said(_DATE, read.at)
    known = read.needed_by if said is None else said.get("needed_by")
    shown = order.version is None or order.from_buyer  # else the quotation's own delivery time stands
    if day is not None and shown and day.isoformat() != known and history.ours(_DATE):
        out.append(Changed(field="delivery_date", now=day_words(day), day=day))
    since = read.at if read.place is None else None
    place, said = place_words(order.city, order.country), history.said(_PLACE, read.at)
    there = (
        read.place if said is None else place_words(said.get("delivery_city"), said.get("delivery_country"))
    )
    if place and place.casefold() != (there or "").casefold() and history.ours(_PLACE, since=since):
        out.append(Changed(field="delivery_place", now=place, was=there or None))
    said = history.said(_COLLECT, read.at)
    way = read.collect if said is None else said.get("delivery_terms") == "collect"
    if order.collect is not None and order.collect != way and history.ours(_COLLECT, since=since):
        out.append(Changed(field="collection", now=COLLECT[order.collect]))
    return out
