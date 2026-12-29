"""Deterministic router (the Orchestrator role): which graph and role answer a buyer turn, decided from the
deal's state alone, so the price-bearing deal graph is reached only once a quote was sent and every routing
decision is unit-testable.

#301 (16 Dec, Hamthan): no predefined word list reads the buyer's message here any more. The price, counter,
agreement, payment, change and topic words are gone (#244-#250, the tester's K-1 ... K-5). After a quote every
message goes to the deal graph, whose one model reading of the message with the conversation's history
decides what the buyer means: a counter-offer, an acceptance, a question, a change, payment, or the request
our team is deciding (#247, #251). Before a quote the conversation agent reads the message itself, and the
first quote is drafted at full qualification, with no price word needed (#246). What stays fixed is what the
business fixed: an opt-out is silent (§8.1), a channel a person took over is quiet (D65), and a won or lost
deal has its own role.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from kx.agents.roles.registry import GraphName
from kx.core.contracts import AiRole, DealContext, DealStage

_CONTACT_FIELDS: Final = frozenset(
    {"contact_name", "contact_phone_or_email", "preferred_channel", "whatsapp_number", "email_address"}
)
# before any quote; every other open stage (QUOTATION, NEGOTIATION, READY_TO_CLOSE ...) comes after one
_BEFORE_QUOTE: Final = frozenset({DealStage.NEW, DealStage.QUALIFIED})
_CLOSED: Final = frozenset({DealStage.WON, DealStage.LOST})


@dataclass(frozen=True, slots=True)
class Route:
    """`hold` (D65, #113 rule 3): a fixed holding line, no LLM, no price, and the salesperson is re-alerted:
    the buyer writes on a taken-over channel nobody answered within the fallback working hours. A request our
    team is deciding (a special price, a change request, a review) is held by the deal graph, which reads
    whether the message is about it (#251)."""

    action: Literal["reply", "silent", "acknowledge", "hold"]
    graph: GraphName | None
    role: AiRole
    reason: str


def quote_issued(deal: DealContext) -> bool:
    """The buyer has our quotation. In QUOTATION the first version may still wait for Approval 1, so a sent
    version's prices or lines must be on the deal; every later open stage had one sent."""
    if deal.stage in _BEFORE_QUOTE or deal.stage in _CLOSED:
        return False
    return (
        deal.stage is not DealStage.QUOTATION
        or bool(deal.allowed_prices)
        or deal.latest_quote is not None
        or deal.revision_waiting is not None  # #368: the sent one is being replaced
        or deal.quote_expired  # 29 Dec: they had one; it is no first quotation any more
    )


def _qualification_role(deal: DealContext) -> AiRole:
    missing = set(deal.missing_fields)
    if missing - _CONTACT_FIELDS:
        return AiRole.LEAD_QUALIFICATION
    return AiRole.CONTACT_CAPTURE if missing else AiRole.LEAD_QUALIFICATION


def route(
    deal: DealContext,
    *,
    channel: str | None = None,
    first_turn: bool = False,
    disabled: frozenset[AiRole] = frozenset(),
) -> Route:
    """Step 1 (D65, #113): opt-out first (fully silent, §8.1), then the channels a person took over (quiet
    there only; after the fallback working hours a holding line), then the deal's stage. The AI is never
    silent otherwise. #301: the buyer's words play no part here; the graph that answers reads them."""
    conv = GraphName.CONVERSATION
    if not deal.ai_enabled:  # an opt-out (or the company-wide AI switch): no reply on any channel
        return Route("silent", None, AiRole.ORCHESTRATOR, "ai_disabled")
    if channel is not None and channel in deal.quiet_channels:
        return Route("silent", None, AiRole.ORCHESTRATOR, "taken_over")
    if channel is not None and channel in deal.fallback_channels:
        return Route("hold", None, AiRole.COMMUNICATION, "takeover_fallback")
    if deal.stage is DealStage.LOST:
        return Route("reply", conv, AiRole.CONCIERGE, "lost_reengage")
    if deal.stage is DealStage.WON:
        if AiRole.REPEAT_SALES in disabled:  # v2 agent off (D14): the salesperson answers won customers
            return Route("silent", None, AiRole.ORCHESTRATOR, "won_salesperson")
        return Route("reply", conv, AiRole.REPEAT_SALES, "won_customer")
    if quote_issued(deal):  # #247: every message after a quote; the deal graph reads what it means
        return Route("reply", GraphName.DEAL, AiRole.DEAL_CLOSER, "after_quote")
    if deal.stage not in _BEFORE_QUOTE:  # QUOTATION: the first version waits for Approval 1
        return Route("reply", conv, AiRole.QUOTATION, "quote_pending")
    if deal.stage is DealStage.QUALIFIED:  # #246: the quotation is being prepared, no price word needed
        return Route("reply", conv, AiRole.QUOTATION, "qualified")
    if first_turn:
        return Route("reply", conv, AiRole.CONCIERGE, "first_turn")
    return Route("reply", conv, _qualification_role(deal), "qualify")
