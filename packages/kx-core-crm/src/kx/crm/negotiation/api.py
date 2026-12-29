"""What other CRM slices may use from the `negotiation` slice (ADR-0001 rule 5).

Another slice, or `kx.crm.deps`, imports `negotiation` only through this module (import-linter enforces it):
everything else in `kx/crm/negotiation/` is internal to the slice. Adding a name here widens the slice's
interface, so it is a reviewed change. Names resolve lazily (PEP 562): importing this module loads
nothing, so the slices that call each other (quotes and approvals) import in the same order as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.negotiation.enquiry import ask_of, place_words
    from kx.crm.negotiation.final_quote import NoAnswerWhy, final_quote_needed, staff_final_quote
    from kx.crm.negotiation.locks import FALLBACK_STAGES
    from kx.crm.negotiation.reviews import pause_ai, resume_ai
    from kx.crm.negotiation.service import decline_special_price, manager_offer

# public name -> the module that defines it
_EXPORTS: dict[str, str] = {
    "FALLBACK_STAGES": "kx.crm.negotiation.locks",
    "NoAnswerWhy": "kx.crm.negotiation.final_quote",
    # 28 Dec (fix.md 17, 33): the quotation forms start with the buyer's price and place
    "ask_of": "kx.crm.negotiation.enquiry",
    "place_words": "kx.crm.negotiation.enquiry",
    "final_quote_needed": "kx.crm.negotiation.final_quote",
    "manager_offer": "kx.crm.negotiation.service",
    "decline_special_price": "kx.crm.negotiation.service",
    "pause_ai": "kx.crm.negotiation.reviews",
    "resume_ai": "kx.crm.negotiation.reviews",
    "staff_final_quote": "kx.crm.negotiation.final_quote",
}

__all__ = [
    "FALLBACK_STAGES",
    "NoAnswerWhy",
    "ask_of",
    "decline_special_price",
    "final_quote_needed",
    "manager_offer",
    "pause_ai",
    "place_words",
    "resume_ai",
    "staff_final_quote",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
