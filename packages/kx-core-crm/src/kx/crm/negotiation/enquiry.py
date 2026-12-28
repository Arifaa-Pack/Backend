"""28 Dec (Hamthan, fix.md 13, 28, 32, 34): what the buyer changes on the quotation they have is saved at
once.

"Every change updates the saved order first, then the full summary is shown again." One writing for a message
that only changes the order (`order_changes`) and for one that names a quantity with a price (`service`): the
enquiry says what they want now, and the deal's one request card says what that changes, for the salesperson
and the manager. Before, a change waited beside the enquiry for a yes, so the AI went back to 40 kg after the
buyer said 60 kg.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contact_text import country_name
from kx.core.contracts import Changed, RequirementPatch
from kx.crm._shared import alert_text
from kx.crm._shared.journal import Actor
from kx.crm.change_requests import api as change_requests
from kx.crm.change_requests.api import Ask, Change
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Deal, DealRequirement, QuoteVersion
from kx.crm.pricing.api import units_label
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import WHY, Order, OrderLine, day_words, time_words

_COUNTED: Final = ("quantity", "unit", "pieces_per_unit", "spec")
_PRODUCT: Final = ("product_id", "product_text", *_COUNTED)
_PLACE: Final = ("delivery_city", "delivery_country")
_COLLECT: Final[dict[bool, str]] = {True: "collection from our factory", False: "delivery"}
# what the manager hears of at once too (27 Dec): the catalogue does not cover the quantity
_FOR_THE_MANAGER: Final = frozenset({"below_moq", "outside_list", "below_minimum"})
OTHER_TIME: Final = "our quotation says another delivery time for this date"
OTHER_PLACE: Final = "the delivery on the quotation is priced for another place"
BY_HAND: Final = "our salesperson is correcting this quotation"
NOT_KNOWN: Final = "this line of the quotation is not on the enquiry"


@dataclass(frozen=True, slots=True)
class Wish:
    """What one message changes, by quotation line and in the line's own units. Empty or None: not named."""

    quantities: Mapping[int, Decimal] = field(default_factory=dict)
    product: tuple[int, str] | None = None  # the line, and the catalogue item they want instead
    needed_by: date | None = None
    city: str | None = None
    country: str | None = None
    collect: bool | None = None

    @property
    def empty(self) -> bool:
        return not self.quantities and self.product is None and self.needed_by is None and not self.moves

    @property
    def moves(self) -> bool:
        """Another place, or collecting instead of delivery."""
        return bool(self.city or self.country) or self.collect is not None

    @property
    def lines(self) -> frozenset[int]:
        return frozenset(self.quantities) | ({self.product[0]} if self.product is not None else frozenset())


@dataclass(frozen=True, slots=True)
class Saved:
    """The order with the change, what the message changed against what was discussed before it, and why a
    person has to act on it first (None: our price for all of it is known)."""

    order: Order
    changed: tuple[Changed, ...]
    why: str | None = None


def place_words(city: str | None, country: str | None) -> str:
    """ "Murzuk, Libya"."""
    return ", ".join(x for x in (city, country_name(country) if country else None) if x)


def said(changed: Sequence[Changed]) -> str:
    """What the buyer changed, for staff ("quantity 60 kg instead of 40 kg; delivery by 9 January 2027")."""
    return quotes.in_words(changed, several=len({c.line_no for c in changed if c.line_no is not None}) > 1)


def news(order: Order, wish: Wish) -> Wish:
    """Only what is not discussed already."""
    now = {ln.line_no: ln for ln in order.lines}
    known = order.version is not None and _needs_a_person(order.version, wish)
    return replace(
        wish,
        quantities={n: q for n, q in sorted(wish.quantities.items()) if q != now[n].quantity},
        needed_by=None if wish.needed_by == order.needed_by and not known else wish.needed_by,
        city=None if _same(wish.city, order.city) and wish.country in (None, order.country) else wish.city,
        country=None if wish.country == order.country else wish.country,
        collect=None if wish.collect == order.collect else wish.collect,
    )


def _same(a: str | None, b: str | None) -> bool:
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def _needs_a_person(version: QuoteVersion, wish: Wish) -> bool:
    """Our salesperson knows the date the buyer names and quoted another delivery time: their call."""
    day = wish.needed_by
    if day is None or day != version.delivery_requested_date or not version.delivery_time_text:
        return False
    return day_words(day) not in version.delivery_time_text


async def save(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    wish: Wish,
    *,
    words: str,
    actor: Actor,
    person: str | None = None,
    ask: Decimal | None = None,
) -> Saved:
    """Write the change on the enquiry and on the deal's one request card, and price the order again.
    `person`: why somebody works on this quotation already; `ask`: the price they named with it, for whoever
    prices the new quantity by hand."""
    version = order.version
    assert version is not None
    reqs = await deal_svc.requirements_of(session, deal.id)
    was = await _write(session, deal, order, wish, reqs, actor=actor)
    after = await quotes.order_now(session, deps, deal, version)
    with_manager = await change_requests.price_card(session, deal, lock=False) is not None
    rows = [
        *_line_rows(after, wish, was, with_manager=with_manager),
        *_delivery_rows(order, after, wish, was),
    ]
    if ask is not None and (by_hand := next((r for r in rows if r.waits == "team"), None)) is not None:
        rows.append(_price_row(after, ask, by_hand))
    if person is not None:
        rows = [replace(r, waits="team", why=r.why or person) for r in rows]
    await change_requests.note_changes(session, deps, deal, rows, words=words, version=version, actor=actor)
    why = next((r.why for r in rows if r.waits == "team"), None)
    return Saved(after, _changed(order, after, wish), why)


async def _write(
    session: AsyncSession,
    deal: Deal,
    order: Order,
    wish: Wish,
    reqs: Sequence[DealRequirement],
    *,
    actor: Actor,
) -> dict[str, tuple[dict[str, Any], ...]]:
    """The change on the enquiry. Returns what it said before, by what changed (`product:1`, `needed_by`
    ...)."""
    was: dict[str, tuple[dict[str, Any], ...]] = {}
    lines = {ln.line_no: ln for ln in order.lines}
    by_id = {r.id: r for r in reqs}
    if wish.product is not None and (held := lines[wish.product[0]].requirement_id) is not None:
        line_no, sku = wish.product
        req = by_id[held]
        was[f"product:{line_no}"] = (deal_svc.as_it_was(req, *_PRODUCT),)
        was[f"quantity:{line_no}"] = (deal_svc.as_it_was(req, *_COUNTED),)  # before the new product
        patch = RequirementPatch(
            requirement_id=req.id, product_sku=sku, corrects=True, units=wish.quantities.get(line_no)
        )
        await deal_svc.patch_requirement(session, deal, patch, actor, after_quote=True)
    for line_no, quantity in wish.quantities.items():
        if wish.product is not None and wish.product[0] == line_no:
            continue  # written with the new product
        line = lines[line_no]
        if line.requirement_id is None:
            continue  # a person finds out which product of the enquiry it is
        req = by_id[line.requirement_id]
        was[f"quantity:{line_no}"] = (deal_svc.as_it_was(req, *_COUNTED),)
        await deal_svc.take_quoted_quantity(
            session,
            deal,
            req,
            quantity=quantity,
            pieces_per_unit=line.pieces_per_unit,
            unit=line.unit,
            actor=actor,
            said=f"The buyer wants {units_label(quantity, line.pieces_per_unit, line.unit)} now",
        )
    if wish.needed_by is not None:
        was["needed_by"] = tuple(deal_svc.as_it_was(r, "needed_by") for r in reqs)
    if wish.city or wish.country:
        was["place"] = tuple(deal_svc.as_it_was(r, *_PLACE) for r in reqs)
    if wish.collect is not None:
        was["collect"] = tuple(deal_svc.as_it_was(r, "delivery_terms") for r in reqs)
    if wish.needed_by is not None or wish.moves:
        named = {
            "needed_by": wish.needed_by,
            "delivery_city": wish.city,
            "delivery_country": wish.country,
            "delivery_terms": None if wish.collect is None else ("collect" if wish.collect else "deliver"),
        }
        patch = RequirementPatch.model_validate({k: v for k, v in named.items() if v is not None})
        await deal_svc.patch_requirement(session, deal, patch, actor)
    return was


def _line_rows(
    after: Order, wish: Wish, was: Mapping[str, tuple[dict[str, Any], ...]], *, with_manager: bool
) -> list[Change]:
    """One row for each line's product and quantity. While a price request is open the manager decides both
    together (fix.md 6: one offer became two requests), so nobody else is asked about the quantity. A line
    that is not on the enquiry only has its row: a person decides."""
    several = len(after.lines) > 1
    rows = []
    for n, line in enumerate(after.lines):
        if line.line_no not in wish.lines or line.quoted is None:
            continue
        no = line.line_no if several else None
        known = line.requirement_id is not None
        decided_there = with_manager and n == 0 and line.why != "freight" and known
        why = (WHY[line.why] if line.why is not None else None) if known else NOT_KNOWN
        team = why is not None and not decided_there
        note: dict[str, Any] = {
            "line_no": no,
            "waits": "team" if team else "buyer",
            "why": why if team else None,
            "manager": team and line.why in _FOR_THE_MANAGER,
        }
        if wish.product is not None and wish.product[0] == line.line_no:
            now = line.description if known else wish.product[1]
            rows.append(
                Change(
                    "product",
                    now,
                    line.quoted.description,
                    value=str(line.product_id) if known else None,
                    was=was.get(f"product:{line.line_no}", ()),
                    **note,
                )
            )
        if (wanted := wish.quantities.get(line.line_no or 0)) is not None:
            asked = line if known else replace(line, quantity=wanted)
            rows.append(quantity_row(asked, was.get(f"quantity:{line.line_no}", ()), **note))
    return rows


def quantity_row(line: OrderLine, was: tuple[dict[str, Any], ...] = (), **note: Any) -> Change:
    assert line.quoted is not None and line.quantity is not None
    return Change(
        "quantity",
        line.amount,
        units_label(line.quoted.quantity, line.quoted.pieces_per_unit, line.quoted.unit),
        value=format(line.quantity.normalize(), "f"),
        was=was,
        **note,
    )


def _price_row(order: Order, ask: Decimal, beside: Change) -> Change:
    """The price they named for a quantity a person has to price (staff see it; the AI never uses it, Q3)."""
    line = order.main
    assert line is not None and line.quoted is not None
    quoted = line.quoted
    return Change(
        "unit_price",
        alert_text.price_words(ask, order.currency, line.pieces_per_unit, line.unit),
        alert_text.price_words(quoted.unit_price, order.currency, quoted.pieces_per_unit, quoted.unit),
        line_no=beside.line_no,
        value=format(ask.normalize(), "f"),
        why=beside.why,
    )


async def note_price(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    order: Order,
    ask: Decimal | None,
    *,
    words: str,
    actor: Actor,
) -> None:
    """A price for a quantity our salesperson is pricing already: it goes on that request (one offer is one
    request, fix.md 6). None: they only asked again."""
    line = order.main
    assert line is not None and line.why is not None
    no = line.line_no if len(order.lines) > 1 else None
    beside = Change("quantity", line.amount, line_no=no, why=WHY[line.why])
    rows = [] if ask is None else [_price_row(order, ask, beside)]
    await change_requests.note_changes(
        session, deps, deal, rows, words=words, version=order.version, actor=actor
    )


def ask_of(order: Order, unit_price: Decimal | None) -> Ask:
    """The buyer's price for the main product and the quantity discussed now, beside what they have from
    us."""
    line = order.main
    assert line is not None and line.quoted is not None
    ours = None if line.unit_price == line.quoted.unit_price else line.unit_price
    return Ask(
        unit_price=unit_price,
        quantity=line.quantity,
        currency=order.currency,
        product=line.description,
        unit=line.unit,
        pieces_per_unit=line.pieces_per_unit,
        quoted_price=line.quoted.unit_price,
        quoted_quantity=line.quoted.quantity,
        offer_price=ours,
        offer_quantity=None if ours is None else line.quantity,
    )


def _delivery_rows(
    before: Order, after: Order, wish: Wish, was: Mapping[str, tuple[dict[str, Any], ...]]
) -> list[Change]:
    version = after.version
    assert version is not None
    rows = []
    if wish.needed_by is not None:
        theirs = _needs_a_person(version, wish)
        rows.append(
            Change(
                "delivery_date",
                day_words(wish.needed_by),
                None if theirs else time_words(version.delivery_time_text, version.delivery_requested_date),
                value=wish.needed_by.isoformat(),
                was=was["needed_by"],
                waits="team" if theirs else "buyer",
                why=OTHER_TIME if theirs else None,
            )
        )
    if not wish.moves:
        return rows
    priced = after.freight is not None or (after.incoterm or "EXW").upper() != "EXW"
    note: dict[str, Any] = {"waits": "team" if priced else "buyer", "why": OTHER_PLACE if priced else None}
    if wish.city or wish.country:
        place = {"city": after.city, "country": after.country}
        now, old = place_words(after.city, after.country), place_words(before.city, before.country)
        rows.append(Change("delivery_place", now, old or None, value=place, was=was["place"], **note))
    if wish.collect is not None:
        old_way = None if before.collect is None else _COLLECT[before.collect]
        rows.append(
            Change(
                "collection", _COLLECT[wish.collect], old_way, value=wish.collect, was=was["collect"], **note
            )
        )
    return rows


def _changed(old: Order, new: Order, wish: Wish) -> tuple[Changed, ...]:
    out: list[Changed] = []
    before = {ln.line_no: ln for ln in old.lines}
    for line in new.lines:
        was = before.get(line.line_no)
        if was is None or line.line_no not in wish.lines:
            continue
        no = line.line_no if len(new.lines) > 1 else None
        if line.requirement_id is None:  # only asked: a person finds the product first
            if (wanted := wish.quantities.get(line.line_no or 0)) is not None:
                asked = replace(line, quantity=wanted)
                out.append(Changed(field="quantity", now=asked.amount, was=was.amount, line_no=no))
            continue
        if line.product_id != was.product_id:
            out.append(Changed(field="product", now=line.description, was=was.description, line_no=no))
        if line.amount != was.amount:
            out.append(Changed(field="quantity", now=line.amount, was=was.amount or None, line_no=no))
        if line.unit_price is not None and was.unit_price is not None and line.unit_price != was.unit_price:
            now_price, was_price = _price(new, line), _price(old, was)
            out.append(Changed(field="unit_price", now=now_price, was=was_price, line_no=no))
    if wish.needed_by is not None:
        was_by = time_words(old.delivery_time, old.needed_by)
        out.append(
            Changed(field="delivery_date", now=day_words(wish.needed_by), was=was_by, day=wish.needed_by)
        )
    if wish.city or wish.country:
        was_there = place_words(old.city, old.country) or None
        out.append(Changed(field="delivery_place", now=place_words(new.city, new.country), was=was_there))
    if wish.collect is not None:
        was_way = None if old.collect is None else _COLLECT[old.collect]
        out.append(Changed(field="collection", now=_COLLECT[wish.collect], was=was_way))
    return tuple(out)


def _price(order: Order, line: OrderLine) -> str:
    assert line.unit_price is not None
    return alert_text.price_words(line.unit_price, order.currency, line.pieces_per_unit, line.unit)


async def recheck(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> Order:
    """The manager's price request is settled: a quantity they decided on with it goes to the salesperson when
    no price of ours covers it still. Returns the order now."""
    order = await quotes.order_now(session, deps, deal)
    line = order.main
    if line is None or line.why is None or line.quoted is None or line.quantity == line.quoted.quantity:
        return order
    held = [
        r
        for r in await change_requests.open_changes(session, deal.id)
        if r.get("field") == "quantity" and r.get("line_no") in (None, line.line_no)
    ]
    if held and held[0].get("waits") == "team":
        return order
    no = held[0].get("line_no") if held else (line.line_no if len(order.lines) > 1 else None)
    row = quantity_row(
        line, line_no=no, waits="team", why=WHY[line.why], manager=line.why in _FOR_THE_MANAGER
    )
    words = str(held[0].get("words") or "") if held else ""
    await change_requests.note_changes(
        session, deps, deal, [row], words=words, version=order.version, actor=actor
    )
    return order
