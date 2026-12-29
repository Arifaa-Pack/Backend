"""What other CRM slices may use from the `deals` slice (ADR-0001 rule 5).

Another slice, or `kx.crm.deps`, imports `deals` only through this module (import-linter enforces it):
everything else in `kx/crm/deals/` is internal to the slice. Adding a name here widens the slice's
interface, so it is a reviewed change. Names resolve lazily (PEP 562): importing this module loads
nothing, so the slices that call each other (quotes and approvals) import in the same order as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm._shared.stops import stopped_channels
    from kx.crm.deals.contact_via import choose_channel
    from kx.crm.deals.followups import on_quote_sent, pause, restart_if_waiting, stop_followups
    from kx.crm.deals.identity import (
        ask_email_again,
        buyers_by_deal,
        claim_details,
        edit_identity,
        email_trusted,
        expired_details,
        is_confirmed,
        saved_buyer_ref,
    )
    from kx.crm.deals.qualify import after_save, order_saved
    from kx.crm.deals.reminder_task import reminder_by_hand
    from kx.crm.deals.service import (
        add_note,
        as_it_was,
        contact_of,
        get_deal,
        hand_over,
        lock_waiting,
        move_stage,
        patch_requirement,
        put_back,
        requirements_of,
        set_next_action,
        take_quoted_quantity,
    )
    from kx.crm.deals.takeover import (
        BUYER_CHANNELS,
        channel_state,
        close_open_requests,
        open_request,
        release,
        take_over,
        taken_over,
    )
    from kx.crm.deals.views import deal_detail, visible_to
    from kx.crm.deals.visitors import (
        buyer_id_of,
        buyer_of_deal,
        deals_of,
        goes_with,
        let_go_of,
        not_the_same,
        only_repeats,
        same_buyer,
        shown_with,
        typed_detail_of,
    )

# public name -> the module that defines it
_EXPORTS: dict[str, str] = {
    "BUYER_CHANNELS": "kx.crm.deals.takeover",
    "ask_email_again": "kx.crm.deals.identity",
    "buyer_id_of": "kx.crm.deals.visitors",
    "buyer_of_deal": "kx.crm.deals.visitors",
    "buyers_by_deal": "kx.crm.deals.identity",
    "add_note": "kx.crm.deals.service",
    # 28 Dec (fix.md 32): what the enquiry said before a change, and saying it again
    "as_it_was": "kx.crm.deals.service",
    "put_back": "kx.crm.deals.service",
    "channel_state": "kx.crm.deals.takeover",
    # 28 Dec (fix.md 45, 46): what every save of a deal or of its buyer starts
    "after_save": "kx.crm.deals.qualify",
    "choose_channel": "kx.crm.deals.contact_via",
    "lock_waiting": "kx.crm.deals.service",
    "order_saved": "kx.crm.deals.qualify",
    "claim_details": "kx.crm.deals.identity",
    "close_open_requests": "kx.crm.deals.takeover",
    "contact_of": "kx.crm.deals.service",
    "deal_detail": "kx.crm.deals.views",
    "deals_of": "kx.crm.deals.visitors",
    "edit_identity": "kx.crm.deals.identity",
    "email_trusted": "kx.crm.deals.identity",
    "expired_details": "kx.crm.deals.identity",
    "get_deal": "kx.crm.deals.service",
    "goes_with": "kx.crm.deals.visitors",
    "hand_over": "kx.crm.deals.service",
    "is_confirmed": "kx.crm.deals.identity",
    "let_go_of": "kx.crm.deals.visitors",
    "move_stage": "kx.crm.deals.service",
    "not_the_same": "kx.crm.deals.visitors",
    "only_a_visit": "kx.crm.deals.service",
    "only_repeats": "kx.crm.deals.visitors",
    "on_quote_sent": "kx.crm.deals.followups",
    "open_request": "kx.crm.deals.takeover",
    "pause": "kx.crm.deals.followups",
    "release": "kx.crm.deals.takeover",
    "reminder_by_hand": "kx.crm.deals.reminder_task",
    "restart_if_waiting": "kx.crm.deals.followups",
    "patch_requirement": "kx.crm.deals.service",
    "requirements_of": "kx.crm.deals.service",
    "same_buyer": "kx.crm.deals.visitors",
    "saved_buyer_ref": "kx.crm.deals.identity",
    "set_next_action": "kx.crm.deals.service",
    "shown_with": "kx.crm.deals.visitors",
    "take_quoted_quantity": "kx.crm.deals.service",
    "stop_followups": "kx.crm.deals.followups",
    "stopped_channels": "kx.crm._shared.stops",
    "take_over": "kx.crm.deals.takeover",
    "taken_over": "kx.crm.deals.takeover",
    "typed_detail_of": "kx.crm.deals.visitors",
    "visible_to": "kx.crm.deals.views",
}

__all__ = [
    "BUYER_CHANNELS",
    "add_note",
    "after_save",
    "as_it_was",
    "ask_email_again",
    "buyer_id_of",
    "buyer_of_deal",
    "buyers_by_deal",
    "channel_state",
    "choose_channel",
    "claim_details",
    "close_open_requests",
    "contact_of",
    "deal_detail",
    "deals_of",
    "edit_identity",
    "email_trusted",
    "expired_details",
    "get_deal",
    "goes_with",
    "hand_over",
    "is_confirmed",
    "let_go_of",
    "lock_waiting",
    "move_stage",
    "not_the_same",
    "on_quote_sent",
    "only_repeats",
    "open_request",
    "order_saved",
    "patch_requirement",
    "pause",
    "put_back",
    "release",
    "reminder_by_hand",
    "requirements_of",
    "restart_if_waiting",
    "same_buyer",
    "saved_buyer_ref",
    "set_next_action",
    "shown_with",
    "stop_followups",
    "stopped_channels",
    "take_over",
    "take_quoted_quantity",
    "taken_over",
    "typed_detail_of",
    "visible_to",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
