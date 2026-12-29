"""What other CRM slices may use from the `quotes` slice (ADR-0001 rule 5).

Another slice, or `kx.crm.deps`, imports `quotes` only through this module (import-linter enforces it):
everything else in `kx/crm/quotes/` is internal to the slice. Adding a name here widens the slice's
interface, so it is a reviewed change. Names resolve lazily (PEP 562): importing this module loads
nothing, so the slices that call each other (quotes and approvals) import in the same order as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from kx.crm._shared.surface import resolve

if TYPE_CHECKING:
    from kx.crm.quotes.allowed import allowed_prices_for, pieces_per_unit
    from kx.crm.quotes.buyer_changes import (
        OrderFacts,
        follow_order,
        order_facts,
        priced_by_hand,
        revise_for_buyer,
        what_changed,
        with_price,
    )
    from kx.crm.quotes.delivery import day_words, time_words, wanted_by
    from kx.crm.quotes.expiry import outdated_quotes, set_auto_refresh
    from kx.crm.quotes.form import check_manual, check_revision, form_for, seen_version
    from kx.crm.quotes.grants import GrantPolicy, SendChannel, recipient, recipient_on
    from kx.crm.quotes.issuing import buyer_country, issue_to_buyer, lines_of, local_today
    from kx.crm.quotes.offers import Offer, asks_and_moves, newest_offer, offer_for, offer_in, rounds_of
    from kx.crm.quotes.order import (
        WHY,
        Order,
        OrderLine,
        in_words,
        note_first_yes,
        order_now,
        with_buyer,
    )
    from kx.crm.quotes.pdf import (
        FileRemover,
        Letterhead,
        PdfUploader,
        QuoteRenderer,
        SummaryDocument,
        SummaryLine,
        plain_spec,
        summary_caption,
        summary_key,
        summary_phrase,
    )
    from kx.crm.quotes.repeats import WAITING, newest_version
    from kx.crm.quotes.service import (
        ISSUED,
        ManualLine,
        costs_of,
        create_final_version,
        draft_first_quote,
        last_sent,
        latest_version,
        manual_quote,
        pricing_done,
        pricing_needed,
        request_quote,
        revise_quote,
        take_back,
        tiers_of,
        warn_catalogue_gap,
    )
    from kx.crm.quotes.views import approvals_out, version_made, versions_out

# public name -> the module that defines it
_EXPORTS: dict[str, str] = {
    "GrantPolicy": "kx.crm.quotes.grants",
    # #368 (26 Dec): the quotation follows what the buyer changes in the chat
    "WAITING": "kx.crm.quotes.repeats",
    "Offer": "kx.crm.quotes.offers",
    "newest_offer": "kx.crm.quotes.offers",
    "asks_and_moves": "kx.crm.quotes.offers",
    "offer_in": "kx.crm.quotes.offers",
    "offer_for": "kx.crm.quotes.offers",
    # 28 Dec (fix.md 13, 28): the order as it is discussed now, read by everyone
    "WHY": "kx.crm.quotes.order",
    "Order": "kx.crm.quotes.order",
    "OrderLine": "kx.crm.quotes.order",
    "in_words": "kx.crm.quotes.order",
    "note_first_yes": "kx.crm.quotes.order",
    "order_now": "kx.crm.quotes.order",
    "with_buyer": "kx.crm.quotes.order",
    "last_sent": "kx.crm.quotes.service",
    # 28 Dec (fix.md 17, 18, 38): what the quotation forms start with, and what they would make
    "check_manual": "kx.crm.quotes.form",
    "check_revision": "kx.crm.quotes.form",
    "form_for": "kx.crm.quotes.form",
    "newest_version": "kx.crm.quotes.repeats",
    "seen_version": "kx.crm.quotes.form",
    "take_back": "kx.crm.quotes.service",
    "rounds_of": "kx.crm.quotes.offers",
    "day_words": "kx.crm.quotes.delivery",
    "time_words": "kx.crm.quotes.delivery",
    "follow_order": "kx.crm.quotes.buyer_changes",
    "OrderFacts": "kx.crm.quotes.buyer_changes",
    "order_facts": "kx.crm.quotes.buyer_changes",
    "priced_by_hand": "kx.crm.quotes.buyer_changes",
    "revise_for_buyer": "kx.crm.quotes.buyer_changes",
    "wanted_by": "kx.crm.quotes.delivery",
    "what_changed": "kx.crm.quotes.buyer_changes",
    "with_price": "kx.crm.quotes.buyer_changes",  # 29 Dec: the manager's price while a revision waits
    "ISSUED": "kx.crm.quotes.service",
    "Letterhead": "kx.crm.quotes.pdf",
    "ManualLine": "kx.crm.quotes.service",
    "FileRemover": "kx.crm.quotes.pdf",
    "PdfUploader": "kx.crm.quotes.pdf",
    "QuoteRenderer": "kx.crm.quotes.pdf",
    "SendChannel": "kx.crm.quotes.grants",
    "SummaryDocument": "kx.crm.quotes.pdf",
    "SummaryLine": "kx.crm.quotes.pdf",
    "allowed_prices_for": "kx.crm.quotes.allowed",
    "pieces_per_unit": "kx.crm.quotes.allowed",
    "buyer_country": "kx.crm.quotes.issuing",
    "costs_of": "kx.crm.quotes.service",
    "create_final_version": "kx.crm.quotes.service",
    "draft_first_quote": "kx.crm.quotes.service",
    "issue_to_buyer": "kx.crm.quotes.issuing",
    "latest_version": "kx.crm.quotes.service",
    "lines_of": "kx.crm.quotes.issuing",
    "local_today": "kx.crm.quotes.issuing",
    "manual_quote": "kx.crm.quotes.service",
    # 28 Dec (fix.md 45): the AI reported that a person has to price it, and the price that came after all
    "pricing_done": "kx.crm.quotes.service",
    "pricing_needed": "kx.crm.quotes.service",
    "recipient": "kx.crm.quotes.grants",
    "recipient_on": "kx.crm.quotes.grants",
    "request_quote": "kx.crm.quotes.service",
    "revise_quote": "kx.crm.quotes.service",
    "set_auto_refresh": "kx.crm.quotes.expiry",
    "summary_caption": "kx.crm.quotes.pdf",
    "summary_key": "kx.crm.quotes.pdf",
    "summary_phrase": "kx.crm.quotes.pdf",
    "tiers_of": "kx.crm.quotes.service",
    "approvals_out": "kx.crm.quotes.views",
    "version_made": "kx.crm.quotes.views",
    "versions_out": "kx.crm.quotes.views",
    "outdated_quotes": "kx.crm.quotes.expiry",
    "plain_spec": "kx.crm.quotes.pdf",
    "warn_catalogue_gap": "kx.crm.quotes.service",
}

__all__ = [
    "ISSUED",
    "WAITING",
    "WHY",
    "FileRemover",
    "GrantPolicy",
    "Letterhead",
    "ManualLine",
    "Offer",
    "Order",
    "OrderFacts",
    "OrderLine",
    "PdfUploader",
    "QuoteRenderer",
    "SendChannel",
    "SummaryDocument",
    "SummaryLine",
    "allowed_prices_for",
    "approvals_out",
    "asks_and_moves",
    "buyer_country",
    "check_manual",
    "check_revision",
    "costs_of",
    "create_final_version",
    "day_words",
    "draft_first_quote",
    "follow_order",
    "form_for",
    "in_words",
    "issue_to_buyer",
    "last_sent",
    "latest_version",
    "lines_of",
    "local_today",
    "manual_quote",
    "newest_offer",
    "newest_version",
    "note_first_yes",
    "offer_for",
    "offer_in",
    "order_facts",
    "order_now",
    "outdated_quotes",
    "pieces_per_unit",
    "plain_spec",
    "priced_by_hand",
    "pricing_done",
    "pricing_needed",
    "recipient",
    "recipient_on",
    "request_quote",
    "revise_for_buyer",
    "revise_quote",
    "rounds_of",
    "seen_version",
    "set_auto_refresh",
    "summary_caption",
    "summary_key",
    "summary_phrase",
    "take_back",
    "tiers_of",
    "time_words",
    "version_made",
    "versions_out",
    "wanted_by",
    "warn_catalogue_gap",
    "what_changed",
    "with_buyer",
    "with_price",
]


def __getattr__(name: str) -> Any:
    return resolve(globals(), _EXPORTS, name)
