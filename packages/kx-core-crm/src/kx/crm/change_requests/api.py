"""What other CRM slices may use from the `change_requests` slice (ADR-0001 rule 5).

Another slice, or `kx.crm.deps`, imports `change_requests` only through this module (import-linter
enforces it): everything else in `kx/crm/change_requests/` is internal to the slice. Adding a name here
widens the slice's interface, so it is a reviewed change. Names resolve lazily (PEP 562): importing this
module loads nothing, so the slices that call each other (quotes and approvals) import in the same order
as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.change_requests.cards import OPEN, ask_words, field_name, title
    from kx.crm.change_requests.changes import (
        Change,
        drop_changes,
        drop_price_wishes,
        in_version,
        note_changes,
        to_team,
        version_stopped,
    )
    from kx.crm.change_requests.prices import (
        Ask,
        PriceWhy,
        ask_price,
        follow_ask,
        last_decision,
        price_card,
        price_declined,
        price_settled,
    )
    from kx.crm.change_requests.service import (
        follow_version,
        open_changes,
        raise_change_request,
        reroute,
        resolve_for_version,
        team_questions,
    )

# public name -> the module that defines it
_EXPORTS: dict[str, str] = {
    "OPEN": "kx.crm.change_requests.cards",
    "ask_words": "kx.crm.change_requests.cards",
    "field_name": "kx.crm.change_requests.cards",
    "title": "kx.crm.change_requests.cards",
    # 28 Dec (fix.md 6, 32): the one card with every change of the quotation
    "Change": "kx.crm.change_requests.changes",
    "drop_changes": "kx.crm.change_requests.changes",
    "drop_price_wishes": "kx.crm.change_requests.changes",
    "in_version": "kx.crm.change_requests.changes",
    "note_changes": "kx.crm.change_requests.changes",
    "to_team": "kx.crm.change_requests.changes",
    "version_stopped": "kx.crm.change_requests.changes",
    "open_changes": "kx.crm.change_requests.service",
    "follow_version": "kx.crm.change_requests.service",  # 29 Dec: the quotation it waited for was replaced
    # 28 Dec (fix.md 4): a price below the minimum
    "Ask": "kx.crm.change_requests.prices",
    "PriceWhy": "kx.crm.change_requests.prices",
    "ask_price": "kx.crm.change_requests.prices",
    "follow_ask": "kx.crm.change_requests.prices",
    "last_decision": "kx.crm.change_requests.prices",  # 30 Dec: "why not?" is no new request
    "price_card": "kx.crm.change_requests.prices",
    "price_declined": "kx.crm.change_requests.prices",
    "price_settled": "kx.crm.change_requests.prices",
    "raise_change_request": "kx.crm.change_requests.service",
    "reroute": "kx.crm.change_requests.service",
    "resolve_for_version": "kx.crm.change_requests.service",
    "team_questions": "kx.crm.change_requests.service",
}

__all__ = [
    "OPEN",
    "Ask",
    "Change",
    "PriceWhy",
    "ask_price",
    "ask_words",
    "drop_changes",
    "drop_price_wishes",
    "field_name",
    "follow_ask",
    "follow_version",
    "in_version",
    "last_decision",
    "note_changes",
    "open_changes",
    "price_card",
    "price_declined",
    "price_settled",
    "raise_change_request",
    "reroute",
    "resolve_for_version",
    "team_questions",
    "title",
    "to_team",
    "version_stopped",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
