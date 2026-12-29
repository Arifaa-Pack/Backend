"""30 Dec (live check with the real AI): "Yes, the 8325 comes with its own lid, so you get the container and
lid together", to a buyer whose order holds the container alone; two messages later the price was "with the
lid included". The website shows one product, "Aluminium Container & Lid (8325)"; the catalogue has two items,
each with its own price. A buyer who reads that expects the lid in the box.

So a sentence of ours that says a lid comes with the order stands only when a line of the order names a lid (a
pot and its lid are one item). Else the model writes the reply once more, and what it still claims is replaced
by the fact. A check on the AI's own words (#304), never on the buyer's.
"""

from __future__ import annotations

import re
from typing import Final

from kx.agents.guard.text import UNSEEN_DRAFT, drop_sentences
from kx.core.contracts import DealContext
from kx.core.visible_text import pieces

_INCLUDED: Final = re.compile(
    r"\blids?\b[^.!?\n]{0,30}\b(?:is|are|comes?)\s+(?:already\s+)?(?:included|part|with|along)\b"
    r"|\b(?:comes?|supplied|sold|delivered|together|complete|includes?|including)\b[^.!?\n]{0,25}?\b(?:with|and|its|the|a)?"
    r"\s*(?:own|matching|fitting)?\s*lids?\b"
    r"|\blids?\b(?:\s+\w+)?\s+included\b|\bcontainer and (?:its )?lid together\b"
    # "12 units of the 8325 aluminium container (with its matching lid)"
    r"|\bcontainers?\b[^.!?\n]{0,14}?\bwith\s+(?:its|their|the|an?)\s+(?:(?:own|matching|fitting)\s+)*lids?\b",
    re.IGNORECASE,
)
# the sentence says that the lid is something else, offers it, or speaks about all we make
_APART: Final = re.compile(
    r"\b(?:separate(?:ly)?|extra|optional|not\s+(?:included|part)|without|add(?:ed|ing)?|on\s+its\s+own|"
    r"item\s+of\s+its\s+own|if\s+you|would\s+you|shall\s+i|do\s+you|range|catalogue|our\s+products)\b",
    re.IGNORECASE,
)
_LID: Final = re.compile(r"\blids?\b", re.IGNORECASE)

NOTE: Final = (
    "IMPORTANT: the draft you just wrote for THIS reply said that a lid is included ({refused}). The buyer's "
    "order holds the item without a lid: the lid is an item of its own, with its own price. "
    f"{UNSEEN_DRAFT} Write this reply again without that. When they ask about a lid, say that there is a "
    "matching one and offer to add it."
)
SEPARATE: Final = {
    "en": "The lid is an item of its own and is not on this order yet.",
    "ar": "الغطاء صنف منفصل وليس ضمن هذا الطلب بعد.",
}


def _names(deal: DealContext) -> list[str]:
    said = [r.product_text or r.product_sku or "" for r in deal.requirements]
    if deal.order is not None:
        said += [ln.description for ln in deal.order.lines]
    if deal.latest_quote is not None:
        said += [ln.description for ln in deal.latest_quote.lines]
    return [n for n in said if n]


def lid_claims(text: str, deal: DealContext) -> list[str]:
    """The sentences that give the buyer a lid their order does not hold."""
    names = _names(deal)
    if not names or any(_LID.search(n) for n in names):
        return []
    found = []
    for piece in pieces(text):
        s = piece.strip()
        if _INCLUDED.search(s) and not _APART.search(s) and not s.endswith(("?", "\u061f", "\uff1f")):
            found.append(s)
    return found


def without_lid_claims(text: str, deal: DealContext, language: str) -> str:
    """The reply minus those sentences, with the fact in their place."""
    line = SEPARATE.get(language, SEPARATE["en"])
    return drop_sentences(text, lambda s: bool(lid_claims(s, deal)), line)
