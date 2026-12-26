"""Assemble pricing inputs from CRM data. The maths itself is kx.crm.pricing (pure); this module is the
I/O that feeds it.

* v1, `pricing.mode = 'price_list'` (D6): the manager's price list per product and quantity tier (list
  price + minimum), FX at the day's rate, VAT by delivery country. No staleness block (D14).
* v2, `pricing.mode = 'cost'` (kept, off): approved material rates, cost recipe, freight lane with its risk
  buffer, FX and the MD's margin band. Staleness is enforced HERE, at quote time: a rate not reviewed for
  `pricing.stale_block_days` raises RuleViolation, so quotes stay blocked even if the daily job never runs.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core.errors import RuleViolation
from kx.core.money import MONEY_PLACES, q
from kx.crm._shared.settings import BusinessSettings
from kx.crm.catalogue import api as catalogue
from kx.crm.models import (
    Company,
    Deal,
    DealRequirement,
    DeliveryEstimateRow,
    FreightLane,
    FxRate,
    MarginRuleRow,
    MaterialRate,
    Order,
    Product,
    ProductCategory,
    ProductCosting,
    ProductPriceTier,
    QuoteLine,
    StockItem,
    SupplierLeadTime,
)
from kx.crm.pricing.engine import estimate_delivery, freight_per_1000, resolve_band
from kx.crm.pricing.price_list import (
    ListLine,
    PriceTier,
    TierPrice,
    convert_tier,
    list_line,
    min_price_for,
    resolve_tier,
    tier_in_unit,
)
from kx.crm.pricing.types import (
    CostInputs,
    DeliveryInputs,
    FreightInputs,
    MarginBand,
    MarginRule,
    QuoteLineInput,
)
from kx.crm.pricing.units import in_pieces, pieces_per_unit_of, quantity_in_unit, units_label
from kx.crm.rules import Staleness, days_since, staleness

BASE = "AED"


@dataclass(frozen=True, slots=True)
class PricingInputs:
    """Everything needed to price one requirement and to snapshot its cost (MD-only)."""

    requirement: DealRequirement
    product: Product
    costing: ProductCosting
    rate: MaterialRate
    line: QuoteLineInput  # cost in the quote currency
    band: MarginBand
    lane: FreightLane | None
    staleness: Staleness
    rate_age_days: int

    @property
    def incoterm(self) -> str:
        # T13: unknown port / no lane -> EXW, freight quoted separately later
        return "CFR" if self.lane is not None else "EXW"


# ---------------------------------------------------------------- lookups
async def fx_to_aed(session: AsyncSession, currency: str, on: date) -> Decimal:
    """AED per 1 unit of `currency`, latest published on or before `on`."""
    if currency.upper() == BASE:
        return Decimal(1)
    stmt = (
        select(FxRate.rate_to_aed)
        .where(FxRate.currency == currency.upper(), FxRate.as_of <= on)
        .order_by(FxRate.as_of.desc())
        .limit(1)
    )
    if (rate := await session.scalar(stmt)) is None:
        raise RuleViolation(f"no FX rate for {currency} on or before {on}")
    return rate


async def current_rate(session: AsyncSession, material_code: str) -> MaterialRate | None:
    stmt = (
        select(MaterialRate)
        .where(MaterialRate.material_code == material_code, MaterialRate.status == "approved")
        .order_by(MaterialRate.effective_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def current_costing(session: AsyncSession, product_id: Any, now: datetime) -> ProductCosting:
    stmt = (
        select(ProductCosting)
        .where(ProductCosting.product_id == product_id, ProductCosting.effective_from <= now)
        .order_by(ProductCosting.effective_from.desc())
        .limit(1)
    )
    if (costing := (await session.execute(stmt)).scalar_one_or_none()) is None:
        raise RuleViolation("product has no cost recipe; the MD must enter one before quoting")
    return costing


async def best_lane(session: AsyncSession, country: str | None, port: str | None) -> FreightLane | None:
    """Prefer the buyer's port, then sea, then the lowest war-risk score, then the cheapest container."""
    if country is None:
        return None
    order: list[Any] = [(FreightLane.dest_port == port).desc().nulls_last()] if port else []
    order += [(FreightLane.mode == "sea").desc(), FreightLane.risk_score, FreightLane.container_cost]
    stmt = (
        select(FreightLane)
        .where(
            FreightLane.dest_country == country,
            FreightLane.is_active,
            FreightLane.container_cost.is_not(None),
        )
        .order_by(*order)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def margin_band(
    session: AsyncSession, category: str, customer_type: str | None, quantity: Decimal
) -> MarginBand:
    rows = (
        await session.execute(
            select(MarginRuleRow).where(MarginRuleRow.category_code == category, MarginRuleRow.is_active)
        )
    ).scalars()
    rules = [
        MarginRule(
            rule_id=r.id,
            category_code=r.category_code,
            customer_type=r.customer_type,
            min_qty=r.min_qty,
            max_qty=r.max_qty,
            markup_min_pct=r.markup_min_pct,
            markup_max_pct=r.markup_max_pct,
            max_concessions=r.max_concessions,
            priority=r.priority,
        )
        for r in rows
    ]
    try:
        return resolve_band(rules, category, customer_type, quantity)
    except LookupError as exc:
        raise RuleViolation(f"no margin range set for category {category}; the MD must set one") from exc


# ---------------------------------------------------------------- staleness
def assert_quotable(
    rate: MaterialRate | None, material_code: str, s: BusinessSettings, now: datetime
) -> tuple[Staleness, int]:
    """Block quoting on missing or stale approved rates (warn level is returned for the approver)."""
    if rate is None or rate.decided_at is None:
        raise RuleViolation(
            f"no approved price for material {material_code}; new quotes are blocked",
            material_code=material_code,
        )
    level = staleness(rate.decided_at, now, s.stale_warn_days, s.stale_block_days)
    age = days_since(rate.decided_at, now)
    if level == "block":
        raise RuleViolation(
            f"material price {material_code} not reviewed for {age} days; new quotes are blocked "
            f"until a manager approves a current price",
            material_code=material_code,
            days=age,
        )
    return level, age


# ---------------------------------------------------------------- assembly
def to_currency_inputs(cost: CostInputs, fx: Decimal) -> CostInputs:
    """Convert AED cost components to the quote currency (4 dp, the precision stored in quote_line_costs,
    so negotiation can rebuild the exact cost from the snapshot)."""
    if fx == 1:
        return cost

    def conv(v: Decimal) -> Decimal:
        return q(v / fx, MONEY_PLACES)

    return replace(
        cost,
        material_rate_per_kg=conv(cost.material_rate_per_kg),
        production_per_1000=conv(cost.production_per_1000),
        packaging_per_1000=conv(cost.packaging_per_1000),
        freight_per_1000=conv(cost.freight_per_1000),
    )


async def pricing_inputs(
    session: AsyncSession,
    deal: Deal,
    req: DealRequirement,
    *,
    s: BusinessSettings,
    quote_fx: Decimal,
    now: datetime,
) -> PricingInputs:
    if req.product_id is None or req.quantity is None:
        raise await line_not_matched(session, req)
    product = await session.get(Product, req.product_id)
    assert product is not None
    costing = await current_costing(session, product.id, now)
    rate = await current_rate(session, costing.material_code)
    level, age = assert_quotable(rate, costing.material_code, s, now)
    assert rate is not None
    today = now.date()
    rate_aed = rate.rate_per_unit * await fx_to_aed(session, rate.currency, today)
    lane = await best_lane(session, req.delivery_country, req.delivery_port)
    freight = Decimal(0)
    if lane is not None and lane.container_cost is not None and costing.pcs_per_40hc:
        lane_fx = await fx_to_aed(session, lane.currency, today)
        freight = freight_per_1000(
            FreightInputs(
                container_cost=lane.container_cost * lane_fx,
                surcharge=lane.surcharge * lane_fx,
                buffer_pct=lane.buffer_pct,
                pcs_per_40hc=costing.pcs_per_40hc,
            )
        )
    else:
        lane = None
    cost_aed = CostInputs(
        material_rate_per_kg=q(rate_aed, MONEY_PLACES),
        kg_per_1000=costing.kg_per_1000,
        yield_pct=costing.yield_pct,
        production_per_1000=costing.production_cost_per_1000,
        packaging_per_1000=costing.packaging_cost_per_1000,
        freight_per_1000=freight,
    )
    customer_type = None
    if deal.company_id is not None and (company := await session.get(Company, deal.company_id)) is not None:
        customer_type = company.customer_type
    band = await margin_band(session, product.category_code, customer_type, req.quantity)
    line = QuoteLineInput(
        description=_describe(product, req),
        quantity=req.quantity,
        cost=to_currency_inputs(cost_aed, quote_fx),
        unit=product.unit,
        product_id=product.id,
    )
    return PricingInputs(
        requirement=req,
        product=product,
        costing=costing,
        rate=rate,
        line=line,
        band=band,
        lane=lane,
        staleness=level,
        rate_age_days=age,
    )


# 19 Dec final live test: the CRM's own bookkeeping on a requirement (the ERP units of #80 / #92, the cartons
# of #114, a key starting with "_") was printed on the buyer's quote line and read back to them ("— erp_units:
# 100"). The quote shows units and cartons in their own columns; the line names only what the buyer asked for.
_OWN_SPEC_KEYS: Final = frozenset(
    {"erp_units", "units_pending", "cartons", "carton_pcs", "carton_units", "carton_plan", "carton_source"}
)


def _describe(product: Product, req: DealRequirement) -> str:
    spec = ", ".join(
        f"{k}: {v}"
        for k, v in sorted((req.spec or {}).items())
        if v not in (None, "") and k not in _OWN_SPEC_KEYS and not k.startswith("_")
    )
    return f"{product.name} ({product.sku})" + (f" — {spec}" if spec else "")


def vat_pct(req: DealRequirement, s: BusinessSettings) -> Decimal:
    """§10: UAE VAT on domestic supplies, the export rate (0 %) otherwise; both are settings."""
    return s.vat_for(req.delivery_country)


# ---------------------------------------------------------------- delivery estimate (T14)
async def build_delivery_estimate(
    session: AsyncSession,
    deal: Deal,
    req: DealRequirement,
    *,
    costing: ProductCosting,
    lane: FreightLane | None,
    now: datetime,
) -> DeliveryEstimateRow:
    """Rule-based estimate (stock, material wait, backlog, production, packing, transit + lane buffer),
    stored with its full input snapshot as training data for the later ML model. Independent of prices,
    so a delivery question is answered even while stale prices block quoting."""
    assert req.quantity is not None
    finished = await _available(session, StockItem.product_id == costing.product_id)
    raw = await _available(session, StockItem.material_code == costing.material_code, raw=True)
    need_kg = req.quantity / 1000 * costing.kg_per_1000 * 100 / costing.yield_pct
    shortfall = raw is None or raw < need_kg  # unknown stock: promise the safer (later) date
    lead = (
        await session.scalar(
            select(func.min(SupplierLeadTime.lead_time_days)).where(
                SupplierLeadTime.material_code == costing.material_code
            )
        )
        or 0
    )
    backlog_qty = await session.scalar(
        select(func.coalesce(func.sum(QuoteLine.quantity), 0))
        .join(Order, Order.final_quote_version_id == QuoteLine.quote_version_id)
        .where(Order.status == "in_production", QuoteLine.product_id == costing.product_id)
    ) or Decimal(0)
    backlog_days = math.ceil(backlog_qty / costing.pieces_per_day)
    di = DeliveryInputs(
        today=now.date(),
        quantity=req.quantity,
        pieces_per_day=costing.pieces_per_day,
        finished_stock=finished or Decimal(0),
        backlog_days=backlog_days,
        material_shortfall=shortfall,
        supplier_lead_days=int(lead),
        packing_days=costing.packing_days,
        transit_days=lane.transit_days if lane else 0,
        buffer_days=lane.buffer_days if lane else 0,
    )
    est = estimate_delivery(di)
    row = DeliveryEstimateRow(
        deal_id=deal.id,
        lane_id=lane.id if lane else None,
        backlog_days=di.backlog_days,
        production_days=est.production_days,
        material_wait_days=est.material_wait_days,
        packing_days=di.packing_days,
        transit_days=di.transit_days,
        buffer_days=di.buffer_days,
        estimated_ready=est.ready_date,
        estimated_delivery=est.delivery_date,
        inputs={
            "today": di.today.isoformat(),
            "quantity": str(di.quantity),
            "pieces_per_day": di.pieces_per_day,
            "finished_stock": str(di.finished_stock),
            "backlog_days": di.backlog_days,
            "material_shortfall": di.material_shortfall,
            "supplier_lead_days": di.supplier_lead_days,
            "packing_days": di.packing_days,
            "transit_days": di.transit_days,
            "buffer_days": di.buffer_days,
            "product_id": str(costing.product_id),
            "material_code": costing.material_code,
            "lane_code": lane.code if lane else None,
            "lane_risk_score": lane.risk_score if lane else None,
        },
    )
    session.add(row)
    await session.flush()
    return row


async def _available(session: AsyncSession, cond: Any, *, raw: bool = False) -> Decimal | None:
    item_type = "raw" if raw else "finished"
    row = (
        await session.execute(
            select(StockItem.quantity, StockItem.reserved_quantity).where(
                StockItem.item_type == item_type, cond
            )
        )
    ).first()
    return None if row is None else max(row[0] - row[1], Decimal(0))


# ---------------------------------------------------------------- v1: price list (D6, §10, §11.1)
class PricingNeeded(RuleViolation):
    """D8 / §10: custom, printed, unpriced or new products. The AI never guesses a price: the
    salesperson prices them by hand ("Pricing needed" task)."""


class PriceMissing(PricingNeeded):
    """#126 (decided 3 Dec): every product must have a price. This catalogue item has none (no current
    tier, or switched off for quoting), so besides the salesperson's "Pricing needed" task the manager and
    the MD are warned. A custom-printing item is priced by hand by design (D8) and is not this case."""

    def __init__(self, detail: str, product: Product, **extra: Any) -> None:
        super().__init__(detail, sku=product.sku, **extra)
        self.product_id, self.sku, self.name = product.id, product.sku, product.name


class QuantityOutsideTiers(RuleViolation):
    """D12 / §13 "Quantity": below the MOQ (`reason` below_moq) or outside the listed tiers (outside_tiers:
    the catalogue needs a tier, #206, so the manager is warned). A change request goes to the salesperson;
    the AI promises nothing."""

    def __init__(self, detail: str, product: Product, **extra: Any) -> None:
        super().__init__(detail, sku=product.sku, **extra)
        self.product_id, self.sku, self.name = product.id, product.sku, product.name


# #206 (16 Dec): what the salesperson can do when the backend may not price a line
BY_HAND: Final = "quote it by hand (manual quotation) and negotiate it yourself"


# Requirement spec keys that mean the buyer wants printing or branding (§13 "Printing / branding").
PRINT_KEYS: Final = frozenset({"printing", "print", "logo", "branding", "custom_print", "custom_printing"})
_NO: Final = frozenset({"", "no", "none", "false", "0", "plain"})


def wants_printing(spec: dict[str, Any]) -> bool:
    """Printed variants are priced by the salesperson (§10 "Custom printing allowed")."""
    return any(k.lower() in PRINT_KEYS and str(v).strip().lower() not in _NO for k, v in spec.items() if v)


@dataclass(frozen=True, slots=True)
class ListPricingInputs:
    """One requirement priced from the price list, with the snapshot negotiation needs (staff-only). #362:
    the line counts units of `pieces_per_unit` pieces (the price list's unit) and its prices are per unit."""

    requirement: DealRequirement
    product: Product
    tiers: tuple[PriceTier, ...]  # AED, the product's current price-list version
    tier: TierPrice  # AED, minimum resolved (tier value or category %)
    line: ListLine  # quote currency
    snapshot_list: Decimal  # quote currency
    snapshot_min: Decimal  # quote currency, rounded up
    description: str
    pieces_per_unit: int = 1


def _tier(r: ProductPriceTier) -> PriceTier:
    return PriceTier(r.id, r.min_qty, r.max_qty, r.list_price, r.min_price, r.pieces_per_unit)


async def current_tiers(session: AsyncSession, product_id: Any, now: datetime) -> tuple[PriceTier, ...]:
    """The product's current price-list version: the tiers with the latest valid_from not after `now`
    (a newer valid_from is a scheduled next version; §10 "a change affects new quotes only")."""
    latest = (
        select(func.max(ProductPriceTier.valid_from))
        .where(ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from <= now)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(ProductPriceTier)
            .where(ProductPriceTier.product_id == product_id, ProductPriceTier.valid_from == latest)
            .order_by(ProductPriceTier.min_qty)
        )
    ).scalars()
    return _in_one_unit([_tier(r) for r in rows])


def _in_one_unit(tiers: Sequence[PriceTier]) -> tuple[PriceTier, ...]:
    """#362 (27 Dec): every tier of a price list counts the same unit, the first tier's. A list saved before
    a pack was corrected can hold two ("1 - 9 units of 500" beside "10 units of 1,000 and more"): reading the
    second price in the first one's unit doubled the quotation."""
    return tuple(tier_in_unit(t, tiers[0].pieces_per_unit) for t in tiers)


async def current_tiers_many(
    session: AsyncSession, product_ids: Collection[Any], now: datetime
) -> dict[Any, tuple[PriceTier, ...]]:
    """`current_tiers` for many products in one query (review N1, 19 Nov: the workbook preview, apply and
    price-list export ran one query per product). Same rows, same order; no tiers maps to ()."""
    if not product_ids:
        return {}
    newer = aliased(ProductPriceTier)
    latest = (
        select(func.max(newer.valid_from))
        .where(newer.product_id == ProductPriceTier.product_id, newer.valid_from <= now)
        .scalar_subquery()
    )
    rows = (
        await session.execute(
            select(ProductPriceTier)
            .where(ProductPriceTier.product_id.in_(list(product_ids)), ProductPriceTier.valid_from == latest)
            .order_by(ProductPriceTier.product_id, ProductPriceTier.min_qty)
        )
    ).scalars()
    out: dict[Any, list[PriceTier]] = {pid: [] for pid in product_ids}
    for r in rows:
        out[r.product_id].append(_tier(r))
    return {pid: _in_one_unit(tiers) for pid, tiers in out.items()}


async def tiers_of_version(session: AsyncSession, tier_id: Any) -> tuple[PriceTier, ...]:
    """All tiers of the price-list version a quote line was priced from (same product and valid_from)."""
    row = await session.get(ProductPriceTier, tier_id)
    if row is None:
        return ()
    rows = (
        await session.execute(
            select(ProductPriceTier)
            .where(
                ProductPriceTier.product_id == row.product_id, ProductPriceTier.valid_from == row.valid_from
            )
            .order_by(ProductPriceTier.min_qty)
        )
    ).scalars()
    return tuple(_tier(r) for r in rows)


async def category_min_pct(session: AsyncSession, category_code: str) -> Decimal | None:
    return await session.scalar(
        select(ProductCategory.min_discount_pct).where(ProductCategory.code == category_code)
    )


async def line_not_matched(session: AsyncSession, req: DealRequirement) -> PricingNeeded:
    """4 Dec (the owner: "the product is in the catalogue but approving the AI's quotation says it is not"):
    the deal line named the website product (the 8342 "Container & Lid" covers several ERP items) but no
    exact catalogue item, so nothing could be priced, and the screen had no way to pick the item. The refusal
    now names the line and the catalogue items to pick from (PATCH /v1/deals/{id}/requirements/{line})."""
    website = (req.spec or {}).get("website_product")
    candidates: list[str] = []
    if website:
        rows = await session.execute(
            select(Product.sku)
            .where(
                func.lower(Product.cms_product_id) == str(website).lower(),
                Product.sellable,
                Product.is_active,
            )
            .order_by(Product.sku)
        )
        candidates = list(rows.scalars())
    what = "a quantity" if req.product_id is not None else "the exact catalogue item"
    return PricingNeeded(
        f"the line '{req.product_text or website or 'product'}' needs {what} before it can be priced: "
        "pick it on the deal (or quote it by hand)",
        reason="line_not_matched" if req.product_id is None else "line_no_quantity",
        requirement_id=str(req.id),
        candidates=candidates,
    )


async def list_pricing_inputs(
    session: AsyncSession, req: DealRequirement, *, quote_fx: Decimal, now: datetime
) -> ListPricingInputs:
    """§11.1 steps 1-3 for one requirement. No staleness block in price-list mode (D14)."""
    if req.product_id is None or req.quantity is None:
        raise await line_not_matched(session, req)
    product = await session.get(Product, req.product_id)
    assert product is not None
    # #109 (1 Dec): Arifa's own item first; when it has not enough stock for the quantity, the same item of
    # another brand that has (and has a price) is quoted, and the quote line names its brand. #362: the deal
    # counts the item's units; another brand's item is judged on the same pieces
    product = await catalogue.offered_item(
        session, product, in_pieces(req.quantity, req.pieces_per_unit), now
    )
    per_unit = pieces_per_unit_of(product.carton_qty)
    # #206 (16 Dec): every refusal names the line, the exact cause and what the salesperson can do
    line = f"line '{req.product_text or product.sku}'"
    where = {"requirement_id": str(req.id)}
    if not product.is_active or not product.is_quotable:
        if product.custom_printing:  # D8: priced by hand by design
            raise PricingNeeded(
                f"{line}: {product.sku} is priced by hand: {BY_HAND}",
                reason="priced_by_hand",
                sku=product.sku,
                **where,
            )
        raise PriceMissing(  # #126: the manager is warned too
            f"{line}: {product.sku} has no list price: {BY_HAND}; the manager is told to price it",
            product,
            reason="price_missing",
            **where,
        )
    if wants_printing(req.spec):
        raise PricingNeeded(
            f"{line}: printed {product.sku}: the salesperson prices printed variants by hand ({BY_HAND})",
            reason="priced_by_hand",
            sku=product.sku,
            **where,
        )
    units = quantity_in_unit(req.quantity, req.pieces_per_unit, per_unit)
    if product.moq is not None and units < product.moq:  # #362: the MOQ is in the item's units
        raise QuantityOutsideTiers(
            f"{line}: {units_label(units, per_unit, product.unit)} is below the minimum order of "
            f"{product.sku} ({units_label(Decimal(product.moq), per_unit, product.unit)})",
            product,
            reason="below_moq",
            **where,
        )
    tiers = await current_tiers(session, product.id, now)
    if not tiers:
        raise PriceMissing(
            f"{line}: {product.sku} has no price list yet: {BY_HAND}; the manager is told to add its price "
            "tiers",
            product,
            reason="price_missing",
            **where,
        )
    # #362: the quote counts the price list's units (whole units, rounded up) and prices per unit; every tier
    # of one price-list version has the same unit
    tier_unit = tiers[0].pieces_per_unit
    qty = quantity_in_unit(req.quantity, req.pieces_per_unit, tier_unit)
    try:
        tier = resolve_tier(tiers, qty)
    except LookupError as exc:
        raise QuantityOutsideTiers(
            f"{line}: {units_label(qty, tier_unit, product.unit)} is outside the price tiers of "
            f"{product.sku}: "
            f"{BY_HAND}; the manager is told to add a tier",
            product,
            reason="outside_tiers",
            **where,
        ) from exc
    floor = min_price_for(tier, await category_min_pct(session, product.category_code))
    tier = TierPrice(tier.list_price, floor, tier.tier_id, tier.pieces_per_unit)
    in_quote = convert_tier(tier, quote_fx)
    assert in_quote.min_price is not None
    return ListPricingInputs(
        requirement=req,
        product=product,
        tiers=tiers,
        tier=tier,
        line=list_line(tier, qty, quote_fx),
        snapshot_list=in_quote.list_price,
        snapshot_min=min(in_quote.min_price, in_quote.list_price),
        description=_describe(product, req),
        pieces_per_unit=tier_unit,
    )


def lead_time_text(product: Product) -> str | None:
    """D10: the product's default delivery time, shown on the quote; the salesperson can edit it."""
    lo, hi = product.default_lead_days_min, product.default_lead_days_max
    if lo is None and hi is None:
        return None
    if lo is not None and hi is not None and lo != hi:
        span = f"{lo}–{hi}"  # noqa: RUF001 - en dash, as written in §10
    else:
        span = str(lo if lo is not None else hi)
    return f"{span} working days after order confirmation"  # #7: no payment wording


async def fx_with_date(session: AsyncSession, currency: str, on: date) -> tuple[Decimal, date | None]:
    """AED per 1 unit of `currency` and the date of that rate (printed on the quote, §10). A manager
    override is simply the fx_rates row for that day (source 'manager')."""
    if currency.upper() == BASE:
        return Decimal(1), None
    row = (
        await session.execute(
            select(FxRate.rate_to_aed, FxRate.as_of)
            .where(FxRate.currency == currency.upper(), FxRate.as_of <= on)
            .order_by(FxRate.as_of.desc())
            .limit(1)
        )
    ).first()
    if row is None:
        raise RuleViolation(f"no FX rate for {currency} on or before {on}")
    return row[0], row[1]
