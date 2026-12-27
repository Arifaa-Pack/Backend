"""Price-list maintenance (the SRS §3, §10, §20; D6).

* Only the manager and admin edit the price list; every change is logged with who, when, old and new value.
* A quote keeps the prices from the moment it was approved (its own snapshot); a change affects new quotes.
* Excel import: one row per product per tier. Every row is validated before anything is saved (minimum <=
  list, tiers do not overlap, product codes exist); any error -> nothing is saved and the row errors come
  back. A valid file becomes the products' next price-list version (one `valid_from` for the whole file).
* #212 / #210 (16 Dec, Hamthan): the upload is first previewed (`prepare_import`, nothing saved): every tier
  with its old and new price; a price moving more than `pricing.big_change_pct` (30 %) needs an extra
  confirm; saving a file with bad rows answers 422 with every bad row (as the product workbook does).
* #362 (26 Dec, the units standard): quantities and prices are in the product's unit (its "Pieces per unit":
  a `1*1000 PCS` item counts units of 1,000 pieces, priced per unit; an item sold loose counts pieces or
  kg). Each tier keeps the pieces of the unit it was written in (`pieces_per_unit`).
"""

from __future__ import annotations

import asyncio
import io
import itertools
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook  # type: ignore[import-untyped]  # types-openpyxl not in uv.lock
from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.db import get_or_404
from kx.core.errors import Conflict, NotFound, RuleViolation
from kx.core.event_payloads import PriceListChanged
from kx.core.money import CENT, q
from kx.core.units import per_words
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.models import Product, ProductPriceTier, QuoteLineTier
from kx.crm.pricing.price_list import PriceTier, tier_in_unit, tier_warnings
from kx.crm.pricing.service import current_tiers_many
from kx.crm.pricing.units import pieces_per_unit_of

COLUMNS: Final = ("sku", "min_qty", "max_qty", "list_price", "min_price", "currency")


@dataclass(frozen=True, slots=True)
class TierRow:
    row: int
    sku: str
    min_qty: Decimal
    max_qty: Decimal | None
    list_price: Decimal
    min_price: Decimal | None
    currency: str = "AED"


@dataclass(frozen=True, slots=True)
class RowError:
    row: int
    field: str
    error: str


def _dec(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, float):  # spreadsheets store numbers as floats: go through their text form
        value = repr(value)
    try:
        return Decimal(str(value).replace(",", "").strip())
    except InvalidOperation as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def parse_rows(rows: Iterable[Sequence[Any]], known_skus: set[str]) -> tuple[list[TierRow], list[RowError]]:
    """Validate every row (pure). Row numbers are the spreadsheet's (header = row 1)."""
    parsed: list[TierRow] = []
    errors: list[RowError] = []
    for n, raw in enumerate(rows, start=2):
        cells = list(raw) + [None] * (len(COLUMNS) - len(raw))
        if all(c in (None, "") for c in cells[: len(COLUMNS)]):
            continue
        sku = str(cells[0] or "").strip()
        values: dict[str, Decimal | None] = {}
        for idx, name in enumerate(COLUMNS[1:5], start=1):
            try:
                values[name] = _dec(cells[idx])
            except ValueError as exc:
                errors.append(RowError(n, name, str(exc)))
        if sku not in known_skus:
            errors.append(RowError(n, "sku", f"unknown product code {sku!r}"))
        lo, hi, lp, mp = (values.get(k) for k in ("min_qty", "max_qty", "list_price", "min_price"))
        if lo is None or lo <= 0:
            errors.append(RowError(n, "min_qty", "min_qty must be a positive number"))
        if lp is None or lp <= 0:
            errors.append(RowError(n, "list_price", "list_price must be a positive number"))
        if hi is not None and lo is not None and hi < lo:
            errors.append(RowError(n, "max_qty", "max_qty is below min_qty"))
        if mp is not None and lp is not None and mp > lp:
            errors.append(RowError(n, "min_price", "the minimum is above the list price"))
        if mp is not None and mp <= 0:
            errors.append(RowError(n, "min_price", "min_price must be positive"))
        currency = str(cells[5] or "AED").strip().upper()
        if currency != "AED":
            errors.append(RowError(n, "currency", "prices are entered in AED (§10)"))
        if lo is not None and lp is not None and lo > 0 and lp > 0:
            parsed.append(TierRow(n, sku, lo, hi, lp, mp, currency))
    errors += overlap_errors(parsed)
    return parsed, errors


def overlap_errors(rows: Sequence[TierRow]) -> list[RowError]:
    """§10: a product's tiers never overlap (bounds inclusive; no max = no upper limit)."""
    out: list[RowError] = []
    by_sku: dict[str, list[TierRow]] = defaultdict(list)
    for r in rows:
        by_sku[r.sku].append(r)
    for tiers in by_sku.values():
        tiers.sort(key=lambda t: t.min_qty)
        for a, b in itertools.pairwise(tiers):
            if a.max_qty is None or b.min_qty <= a.max_qty:
                out.append(RowError(b.row, "min_qty", f"overlaps the tier on row {a.row}"))
    return out


# ---------------------------------------------------------------- database
def _snapshot(t: ProductPriceTier) -> dict[str, Any]:
    return {
        "product_id": t.product_id,
        "min_qty": t.min_qty,
        "max_qty": t.max_qty,
        "list_price": t.list_price,
        "min_price": t.min_price,
        "pieces_per_unit": t.pieces_per_unit,  # #362: the history says "10 units", not a bare 10
        "valid_from": t.valid_from,
    }


TierStatus = Literal["current", "scheduled", "superseded"]
DUBAI: Final = ZoneInfo("Asia/Dubai")  # a price list starts on a Dubai day


async def version_at(session: AsyncSession, product_id: uuid.UUID, at: datetime) -> datetime | None:
    """The valid_from of the product's price-list version in force at `at` (None: no tiers yet)."""
    return await session.scalar(
        select(func.max(ProductPriceTier.valid_from)).where(
            ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from <= at
        )
    )


async def tiers_for(
    session: AsyncSession, product_id: uuid.UUID, now: datetime, *, history: bool = False
) -> list[tuple[ProductPriceTier, TierStatus]]:
    """The price list as the manager edits it (CRM-01, 2 Dec e2e): the current version and any scheduled one,
    each tier with its status; superseded versions only with `history` (their changes are in the history)."""
    current = await version_at(session, product_id, now)
    stmt = (
        select(ProductPriceTier)
        .where(ProductPriceTier.product_id == product_id)
        .order_by(ProductPriceTier.valid_from.desc(), ProductPriceTier.min_qty)
    )
    out: list[tuple[ProductPriceTier, TierStatus]] = []
    for t in (await session.execute(stmt)).scalars():
        status: TierStatus = (
            "scheduled" if t.valid_from > now else "current" if t.valid_from == current else "superseded"
        )
        if history or status != "superseded":
            out.append((t, status))
    return out


async def warnings_for(session: AsyncSession, product: Product, now: datetime) -> dict[uuid.UUID | None, str]:
    """27 Dec: what looks wrong in the item's price list in force and in each scheduled one, by tier."""
    lists: dict[datetime, list[PriceTier]] = defaultdict(list)
    for t, _ in await tiers_for(session, product.id, now):
        lists[t.valid_from].append(
            PriceTier(t.id, t.min_qty, t.max_qty, t.list_price, t.min_price, t.pieces_per_unit)
        )
    out: dict[uuid.UUID | None, str] = {}
    for tiers in lists.values():
        unit = "units" if tiers[0].pieces_per_unit > 1 else product.unit
        moq = Decimal(product.moq) if product.moq is not None else None
        out |= tier_warnings(tiers, moq=moq, unit=unit)
    return out


async def _flush(session: AsyncSession) -> None:
    try:
        await session.flush()
    except IntegrityError as exc:  # the exclusion / CHECK constraints are the last word
        raise RuleViolation(
            "tiers of a product may not overlap and the minimum may not exceed the list price"
        ) from exc


async def _refuse_overlap(
    session: AsyncSession,
    product_id: uuid.UUID,
    valid_from: datetime,
    min_qty: Decimal,
    max_qty: Decimal | None,
    *,
    skip: uuid.UUID | None = None,
) -> None:
    """§10 "tiers never overlap" (ARIFA-002): refused with the tier it overlaps, before the database's
    exclusion constraint answers with a generic message; #192 / #197 (16 Dec): an edit (PATCH) too, not only a
    new tier. Tier quantities are in the item's units (#192)."""
    for old in (
        await session.execute(
            select(ProductPriceTier).where(
                ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from == valid_from
            )
        )
    ).scalars():
        if old.id != skip and _overlaps(old.min_qty, old.max_qty, min_qty, max_qty):
            upper = f"{old.max_qty:,.0f}" if old.max_qty is not None else "and more"
            raise RuleViolation(
                f"this tier overlaps the tier {old.min_qty:,.0f} - {upper} units (a product's tiers never "
                "overlap): change that tier first, or pick quantities outside it",
                reason="tier_overlap",
                tier_id=str(old.id),
            )


async def add_tier(
    session: AsyncSession,
    product_id: uuid.UUID,
    *,
    min_qty: Decimal,
    max_qty: Decimal | None,
    list_price: Decimal,
    min_price: Decimal | None,
    valid_from: datetime | None,
    now: datetime,
    actor: Actor,
) -> ProductPriceTier:
    """Add one tier to the product's price list (§10). Without a date it joins the version in force, so tiers
    added one at a time make ONE complete price list; before, each became its own version and only the last
    one priced (CRM-01, 2 Dec e2e, WP-E4). A date that starts a new version copies the tiers in force on that
    date (minus the ones the new tier replaces), so a scheduled version is complete too. #362 (27 Dec): a
    price list counts one unit; after the item's pack changed, the copies are converted to today's unit, and
    a tier in today's unit cannot join a list in the old one."""
    product = await session.get(Product, product_id)
    if product is None:
        raise NotFound(f"product {product_id} not found")
    if min_price is not None and min_price > list_price:
        raise RuleViolation("the minimum may not exceed the list price")
    per = pieces_per_unit_of(product.carton_qty)  # #362: in the product's units
    priced_before = await version_at(session, product_id, now) is not None
    if valid_from is None:
        valid_from = await version_at(session, product_id, now) or now
    elif not await session.scalar(
        select(
            exists().where(
                ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from == valid_from
            )
        )
    ):
        base = await version_at(session, product_id, valid_from)
        if base is not None:
            for row in await _tiers_of(session, product_id, base):
                old = _in_todays_unit(row, per)
                if old is not None and not _overlaps(old.min_qty, old.max_qty, min_qty, max_qty):
                    session.add(
                        ProductPriceTier(
                            product_id=product_id,
                            min_qty=old.min_qty,
                            max_qty=old.max_qty,
                            list_price=old.list_price,
                            min_price=old.min_price,
                            pieces_per_unit=per,
                            valid_from=valid_from,
                            created_by=actor.user_id,
                        )
                    )
    await _refuse_other_unit(session, product, valid_from, per)
    await _refuse_overlap(session, product_id, valid_from, min_qty, max_qty)
    tier = ProductPriceTier(
        product_id=product_id,
        min_qty=min_qty,
        max_qty=max_qty,
        list_price=list_price,
        min_price=min_price,
        pieces_per_unit=per,
        valid_from=valid_from,
        created_by=actor.user_id,
    )
    session.add(tier)
    await _flush(session)
    if not priced_before and valid_from <= now and product.is_active and not product.is_quotable:
        product.is_quotable = True  # D8: an imported item is quotable once a manager prices it (CRM-14)
    await record(
        session,
        actor,
        "price_tier.created",
        "price_tier",
        tier.id,
        after=_snapshot(tier),
        emit=_price_changed(tier.product_id),
    )
    return tier


def _in_todays_unit(row: ProductPriceTier, per: int) -> PriceTier | None:
    """A tier copied into a new price list, in the item's unit of today; None when it holds no whole unit of
    it ("1 - 1 units of 500" of an item now sold per 1,000). Prices per unit have two decimals: the list price
    rounds, the minimum rounds up and never passes it."""
    tier = tier_in_unit(
        PriceTier(row.id, row.min_qty, row.max_qty, row.list_price, row.min_price, row.pieces_per_unit), per
    )
    if row.pieces_per_unit == per:
        return tier
    if tier.max_qty is not None and tier.max_qty < max(tier.min_qty, Decimal(1)):
        return None
    if per <= 1:
        return tier
    price = q(tier.list_price, CENT)
    floor = tier.min_price
    if floor is not None:
        floor = min(floor.quantize(CENT, rounding=ROUND_CEILING), price)
    return replace(tier, list_price=price, min_price=floor)


async def _refuse_other_unit(session: AsyncSession, product: Product, valid_from: datetime, per: int) -> None:
    """#362: a tier counts the item's unit of today, so it cannot join a price list in another unit."""
    joined = await _tiers_of(session, product.id, valid_from)
    other = next((t for t in joined if t.pieces_per_unit != per), None)
    if other is not None:
        raise RuleViolation(
            f"this price list is {per_words(other.pieces_per_unit, product.unit)}, and the item is now sold "
            f"{per_words(per, product.unit)}: give the new price a 'valid from' date of its own, and the "
            "other tiers are converted to the new unit",
            reason="price_list_units",
            field="valid_from",
        )


def _price_changed(product_id: uuid.UUID) -> Emit:
    """#131 (3 Dec): a price of this product changed; the CRM expires the sent quotes it outdated."""
    return Emit(ev.PRICE_LIST_CHANGED, "product", product_id, PriceListChanged(product_refs=(product_id,)))


def _overlaps(a_min: Decimal, a_max: Decimal | None, b_min: Decimal, b_max: Decimal | None) -> bool:
    return (b_max is None or a_min <= b_max) and (a_max is None or b_min <= a_max)


async def _tiers_of(
    session: AsyncSession, product_id: uuid.UUID, version: datetime
) -> list[ProductPriceTier]:
    stmt = select(ProductPriceTier).where(
        ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from == version
    )
    return list((await session.execute(stmt)).scalars())


async def _move_version(session: AsyncSession, tier: ProductPriceTier, to: datetime, now: datetime) -> int:
    """26 Dec (Hamthan, #364): a new "valid from" for the price list the tier is in; how many tiers moved.
    All its quantities move together: one tier moved alone would start a price list with one quantity in it,
    and every other quantity would have no price. Refused when the item would be left without a price until
    the new date, or when the list would jump over another one (the prices in force would silently change)."""
    product_id, old = tier.product_id, tier.valid_from
    others = select(func.min(ProductPriceTier.valid_from)).where(
        ProductPriceTier.product_id == product_id,
        ProductPriceTier.valid_from != old,
        ProductPriceTier.valid_from.between(min(old, to), max(old, to)),
    )
    if (between := await session.scalar(others)) is not None:
        raise RuleViolation(
            f"another price list of this item starts on {_day(between)}: pick a date that keeps the two in "
            "their order, or change that price list first",
            reason="price_list_order",
            field="valid_from",
        )
    earlier = select(
        exists().where(ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from < old)
    )
    if old <= now < to and not await session.scalar(earlier):
        raise RuleViolation(
            f"this is the item's only price list, so with this date the item would have no price until "
            f"{_day(to)}: keep it, and add the new prices with that date instead",
            reason="price_list_gap",
            field="valid_from",
        )
    rows = await _tiers_of(session, product_id, old)
    for row in rows:
        row.valid_from = to
    await _flush(session)
    if old > now >= to:  # a scheduled first price list now counts: the item can be quoted (as in add_tier)
        product = await session.get(Product, product_id)
        if product is not None and product.is_active:
            product.is_quotable = True
    return len(rows)


def _day(at: datetime) -> str:
    local = at.astimezone(DUBAI)
    return f"{local.day} {local:%b %Y}"


async def update_tier(
    session: AsyncSession, tier_id: uuid.UUID, changes: dict[str, Any], actor: Actor, *, now: datetime
) -> ProductPriceTier:
    """Edit in place with the old and new value in the audit log (§3). Open quotes keep their snapshot.
    #192 / #197 (16 Dec): the new quantities are checked before anything is written, so an edit that would
    overlap another tier names that tier (before, the database refused it with a generic message). #364
    (26 Dec): a new `valid_from` moves the whole price list the tier belongs to (`_move_version`)."""
    tier = await get_or_404(session, ProductPriceTier, tier_id, f"price tier {tier_id} not found", lock=True)
    before = _snapshot(tier)
    to = changes.get("valid_from")
    moved = await _move_version(session, tier, to, now) if to is not None and to != tier.valid_from else 0
    new = {k: changes.get(k, getattr(tier, k)) for k in ("min_qty", "max_qty", "list_price", "min_price")}
    if new["max_qty"] is not None and new["max_qty"] < new["min_qty"]:
        raise RuleViolation(
            "the tier's highest quantity is below its lowest quantity", reason="tier_bounds", field="max_qty"
        )
    if new["min_price"] is not None and new["min_price"] > new["list_price"]:
        raise RuleViolation("the minimum may not exceed the list price")
    await _refuse_overlap(
        session, tier.product_id, tier.valid_from, new["min_qty"], new["max_qty"], skip=tier.id
    )
    for key, value in new.items():
        setattr(tier, key, value)
    tier.updated_by = actor.user_id
    await _flush(session)
    await record(
        session,
        actor,
        "price_tier.updated",
        "price_tier",
        tier.id,
        before=before,
        after=_snapshot(tier) | ({"tiers_moved": moved} if moved else {}),
        emit=_price_changed(tier.product_id),
    )
    return tier


async def delete_tier(session: AsyncSession, tier_id: uuid.UUID, actor: Actor, now: datetime) -> None:
    tier = await get_or_404(session, ProductPriceTier, tier_id, f"price tier {tier_id} not found", lock=True)
    if await session.scalar(select(exists().where(QuoteLineTier.price_tier_id == tier.id))):
        raise Conflict("this tier priced quotes already: add a new price-list version instead")
    before = _snapshot(tier)
    product_id = tier.product_id
    await session.delete(tier)
    await session.flush()
    if await version_at(session, product_id, now) is None:  # no price left: it cannot be quoted (CRM-14)
        product = await session.get(Product, product_id)
        if product is not None:
            product.is_quotable = False
    await record(
        session,
        actor,
        "price_tier.deleted",
        "price_tier",
        tier_id,
        before=before,
        emit=_price_changed(product_id),
    )


@dataclass(frozen=True, slots=True)
class TierMove:
    """#212 (16 Dec): one uploaded tier against the price in force today for the same quantity."""

    row: int
    sku: str
    min_qty: Decimal
    max_qty: Decimal | None
    old_price: Decimal | None  # None: no price yet for this quantity (a new product or a new band)
    new_price: Decimal
    old_min_price: Decimal | None
    new_min_price: Decimal | None
    move_pct: Decimal | None  # (new - old) / old in %, one decimal; None without an old price
    big: bool  # moves more than `pricing.big_change_pct`: the upload needs `confirm`


@dataclass(frozen=True, slots=True)
class ImportResult:
    saved: int
    errors: tuple[RowError, ...]
    moves: tuple[TierMove, ...] = ()


@dataclass(frozen=True, slots=True)
class PreparedImport:
    """#212: an uploaded price list read and checked, nothing saved yet."""

    rows: tuple[TierRow, ...]
    products: dict[str, uuid.UUID]
    errors: tuple[RowError, ...]
    moves: tuple[TierMove, ...]

    @property
    def big(self) -> tuple[TierMove, ...]:
        return tuple(m for m in self.moves if m.big)


XLSX_MAX_UNPACKED: Final = 100 * 1024 * 1024  # a real price list or catalogue is a few MB unpacked
XLSX_MAX_RATIO: Final = 200  # zip bombs pack far tighter than spreadsheets do


def check_xlsx(data: bytes) -> None:
    """L2 (security review 19 Nov): refuse a zip bomb before openpyxl unpacks it. An .xlsx is a zip; its
    directory states each member's unpacked size, so this costs nothing and reads no member."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            unpacked = sum(i.file_size for i in z.infolist())
    except (zipfile.BadZipFile, ValueError) as exc:
        raise RuleViolation("the file is not a readable .xlsx workbook") from exc
    if unpacked > XLSX_MAX_UNPACKED or unpacked > XLSX_MAX_RATIO * max(len(data), 1):
        raise RuleViolation("the workbook unpacks to far more data than a price list holds")


def _read_rows(data: bytes) -> list[tuple[Any, ...]]:
    """The data rows of the price-list sheet (CPU work; runs in a worker thread)."""
    check_xlsx(data)
    try:
        sheet = load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
    except Exception as exc:
        raise RuleViolation("the file is not a readable .xlsx workbook") from exc
    assert sheet is not None
    return list(sheet.iter_rows(min_row=2, values_only=True))


_PCT: Final = Decimal("0.1")


def tier_move(r: TierRow, tiers: Sequence[PriceTier], big_change_pct: Decimal) -> TierMove:
    """#212: the uploaded tier against today's tier holding the same lowest quantity (pure)."""
    old = next(
        (t for t in tiers if t.min_qty <= r.min_qty and (t.max_qty is None or r.min_qty <= t.max_qty)), None
    )
    pct = (
        None
        if old is None
        else ((r.list_price - old.list_price) * 100 / old.list_price).quantize(_PCT, ROUND_HALF_UP)
    )
    return TierMove(
        row=r.row,
        sku=r.sku,
        min_qty=r.min_qty,
        max_qty=r.max_qty,
        old_price=None if old is None else old.list_price,
        new_price=r.list_price,
        old_min_price=None if old is None else old.min_price,
        new_min_price=r.min_price,
        move_pct=pct,
        big=pct is not None and abs(pct) > big_change_pct,
    )


async def prepare_import(
    session: AsyncSession, data: bytes, *, at: datetime, big_change_pct: Decimal
) -> PreparedImport:
    """#212 / #210: read and check the whole file and compare each tier with today's price; saves nothing."""
    rows = await asyncio.to_thread(_read_rows, data)  # review B2: openpyxl parsing off the event loop
    products = {p.sku: p.id for p in (await session.execute(select(Product))).scalars()}
    parsed, errors = parse_rows(rows, set(products))
    known = [r for r in parsed if r.sku in products]
    current = await current_tiers_many(session, list({products[r.sku] for r in known}), at)
    moves = tuple(tier_move(r, current.get(products[r.sku], ()), big_change_pct) for r in known)
    return PreparedImport(tuple(parsed), products, tuple(errors), moves)


def refuse_bad_rows(prepared: PreparedImport) -> None:
    """#210 (16 Dec): saving a file with bad rows answers 422 with every bad row and what is wrong in it."""
    if prepared.errors:
        bad = len({e.row for e in prepared.errors})
        raise RuleViolation(
            f"the price list has {bad} bad row{'s' if bad != 1 else ''}: nothing was saved; correct "
            f"{'them' if bad != 1 else 'it'} and upload the file again",
            reason="price_list_rows",
            errors=[{"row": e.row, "field": e.field, "error": e.error} for e in prepared.errors],
        )


def refuse_unconfirmed(prepared: PreparedImport, big_change_pct: Decimal, *, confirm: bool) -> None:
    """#212 (16 Dec): a price that moves more than the setting needs the manager's extra confirm."""
    if prepared.big and not confirm:
        raise RuleViolation(
            f"{len(prepared.big)} price{'s' if len(prepared.big) != 1 else ''} move more than "
            f"{big_change_pct:f} %: check them in the preview, then upload again with confirm=true",
            reason="price_list_big_change",
            big_changes=[
                {
                    "row": m.row,
                    "sku": m.sku,
                    "min_qty": str(m.min_qty),
                    "old_price": str(m.old_price),
                    "new_price": str(m.new_price),
                    "move_pct": str(m.move_pct),
                }
                for m in prepared.big
            ],
        )


async def import_xlsx(
    session: AsyncSession,
    data: bytes,
    *,
    valid_from: datetime,
    actor: Actor,
    confirm: bool = False,
    big_change_pct: Decimal = Decimal(30),
    file_name: str | None = None,
) -> ImportResult:
    """§10 Excel import: validate every row, then save all of them as one new price-list version. #210: bad
    rows answer 422 with every one; #212: a big price move needs `confirm`."""
    prepared = await prepare_import(session, data, at=valid_from, big_change_pct=big_change_pct)
    refuse_bad_rows(prepared)
    refuse_unconfirmed(prepared, big_change_pct, confirm=confirm)
    return await save_import(session, prepared, valid_from=valid_from, actor=actor, file_name=file_name)


async def save_import(
    session: AsyncSession,
    prepared: PreparedImport,
    *,
    valid_from: datetime,
    actor: Actor,
    file_name: str | None = None,
) -> ImportResult:
    """Save a checked upload as the products' next price-list version (one `valid_from` for the file)."""
    parsed, products = prepared.rows, prepared.products
    ids = {products[r.sku] for r in parsed}
    packs = dict(
        (await session.execute(select(Product.id, Product.carton_qty).where(Product.id.in_(ids))))
        .tuples()
        .all()
    )
    for r in parsed:
        session.add(
            ProductPriceTier(
                product_id=products[r.sku],
                min_qty=r.min_qty,
                max_qty=r.max_qty,
                list_price=r.list_price,
                min_price=r.min_price,
                pieces_per_unit=pieces_per_unit_of(packs.get(products[r.sku])),  # #362: the product's units
                currency=r.currency,
                valid_from=valid_from,
                created_by=actor.user_id,
            )
        )
    await _flush(session)
    await record(
        session,
        actor,
        "price_list.imported",
        "price_list",
        valid_from.isoformat(),
        after={
            "rows": len(parsed),
            "products": sorted({r.sku for r in parsed}),
            "valid_from": valid_from,
            "file_name": file_name,  # #288: the import history
        },
        emit=Emit(ev.PRICE_LIST_CHANGED, "price_list", valid_from.isoformat(), PriceListChanged()),
    )
    return ImportResult(len(parsed), (), prepared.moves)


def _qty(q: Decimal) -> int | str:
    return int(q) if q == q.to_integral_value() else str(q)


async def export_xlsx(session: AsyncSession, now: datetime) -> bytes:
    """The current price list (latest version per product not after `now`), same columns as the import."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "price list"
    ws.append(list(COLUMNS))
    all_products = list((await session.execute(select(Product).order_by(Product.sku))).scalars())
    by_product = await current_tiers_many(session, [p.id for p in all_products], now)  # review N1: 1 query
    for product in all_products:
        for t in by_product[product.id]:
            ws.append(  # quantities as whole numbers, prices as exact text: never a float (money rule)
                [
                    product.sku,
                    _qty(t.min_qty),
                    None if t.max_qty is None else _qty(t.max_qty),
                    str(t.list_price),
                    None if t.min_price is None else str(t.min_price),
                    "AED",
                ]
            )
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
