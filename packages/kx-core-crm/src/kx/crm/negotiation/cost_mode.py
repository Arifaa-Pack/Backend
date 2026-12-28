"""v2 (`pricing.mode = 'cost'`, kept): the negotiation on the MD-only cost snapshot instead of the price list.

The per-piece cost is rebuilt UNROUNDED (cost/1000 / 1000) so the ladder top equals the quoted price exactly;
the number of concessions comes from the margin rule.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import CounterVerdict
from kx.core.errors import RuleViolation
from kx.crm._shared.settings import BusinessSettings
from kx.crm.models import Deal, MarginRuleRow, QuoteLineCost, QuoteVersion
from kx.crm.pricing.api import CostInputs, MarginBand, NegotiationState, evaluate_counter, unit_cost_per_1000
from kx.crm.quotes import api as quotes
from kx.crm.quotes.api import Order

_THOUSAND: Final = Decimal(1000)


@dataclass(frozen=True, slots=True)
class CostNegotiation:
    version: QuoteVersion
    state: NegotiationState


def unrounded_unit_cost(c: QuoteLineCost) -> Decimal:
    """Per-piece cost rebuilt from the snapshot: unit_cost_per_1000(...) / 1000 (exact, 7 dp)."""
    return (
        unit_cost_per_1000(
            CostInputs(
                material_rate_per_kg=c.material_rate,
                kg_per_1000=c.kg_per_1000,
                yield_pct=c.yield_pct,
                production_per_1000=c.production_per_1000,
                packaging_per_1000=c.packaging_per_1000,
                freight_per_1000=c.freight_per_1000,
            )
        )
        / _THOUSAND
    )


async def load(
    session: AsyncSession, deal: Deal, s: BusinessSettings, order: Order
) -> CostNegotiation | None:
    """Engine state for the order's main line (None before any quotation)."""
    version, main = order.version, order.main
    if version is None or main is None or main.unit_price is None or main.quantity is None:
        return None
    _, cost = (await quotes.costs_of(session, version.id))[0]
    rule = cost.margin_rule_id
    held = select(MarginRuleRow.max_concessions).where(MarginRuleRow.id == rule)
    max_c = None if rule is None else await session.scalar(held)
    band = MarginBand(
        markup_min_pct=cost.markup_min_pct,
        markup_max_pct=cost.markup_max_pct,
        max_concessions=s.max_concessions_default if max_c is None else max_c,
        rule_id=rule,
    )
    state = NegotiationState(
        unit_cost=unrounded_unit_cost(cost),
        band=band,
        concessions_used=deal.concessions_used,
        current_offer_unit_price=main.unit_price,
        base_quantity=main.quantity,
        currency=version.currency,
    )
    return CostNegotiation(version, state)


def replace_base(state: NegotiationState, held: Decimal) -> NegotiationState:
    """`held`: the quantity before this message, so a larger one counts as something they give."""
    return replace(state, base_quantity=held)


def counter(state: NegotiationState, ask: Decimal | None, quantity: Decimal | None) -> CounterVerdict:
    if ask is None:
        raise RuleViolation("in cost mode a counter-offer needs the buyer's price", reason="no_price")
    return evaluate_counter(state, ask, quantity)
