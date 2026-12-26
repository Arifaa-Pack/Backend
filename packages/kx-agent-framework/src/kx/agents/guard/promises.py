"""#376 (26 Dec, Hamthan): a promise only with a real task behind it.

Live test 23 Dec: "I'll have the capacity confirmed, and I'll let you know", "our team will check", and nobody
was told: no card, no alert, no answer. The prompt asks the AI to pass such a question on with
raise_change_request; when a reply promises an answer without it, the turn itself opens the card
(`AgentService._ask_team`). A check on the AI's own reply (#304), never on the buyer's words. The quotation is
no such promise: it has its own approval, and before it goes out a delivery date is confirmed on it (#368).
"""

from __future__ import annotations

import re
from typing import Final

from kx.agents.guard.text import CONFIRM_LINES, pieces

_WHO: Final = (
    r"(?:we|i|they|(?:our|the|a|your) (?:sales |technical |production )?"
    r"(?:team|salesperson|colleague|specialist|manager)|someone)"
)
_WILL: Final = r"(?:['\u2019]ll|\s+will|\s+(?:am|are|is) going to)"
_ANSWERS: Final = (
    r"(?:confirm|check|verify|find out|look into|get back|come back|let you know|"
    r"(?:have|get) [^.!?\n]{1,60}?(?:confirmed|checked|verified))"
)
_PROMISE: Final = re.compile(
    rf"\b{_WHO}{_WILL}\b[^.!?\n]{{0,80}}?\b{_ANSWERS}\b"
    r"|سيؤكد|سنؤكد|سأؤكد|سيتحقق|سنتحقق|سأتحقق|سيعود إليك|سنعود إليك|سأعود إليك",
    re.IGNORECASE,
)
_QUOTATION: Final = re.compile(r"\bquot(?:e|es|ation|ations)\b|عرض (?:ال)?(?:سعر|أسعار)", re.IGNORECASE)
_DELIVERY: Final = re.compile(
    r"\bdeliver|\bship|\bdate\b|\blead time\b|\btiming\b|توصيل|تسليم|شحن", re.IGNORECASE
)
_ASKS: Final = ("?", "\u061f", "\uff1f")


def promised_answer(reply: str, *, before_quote: bool = False) -> str | None:
    """The sentence that promises the buyer an answer from our team, or None. `before_quote`: no quotation is
    out yet, so a sentence about the delivery is answered by the quotation."""
    for piece in pieces(reply):
        sentence = piece.strip()
        if any(line in sentence for line in CONFIRM_LINES):
            return sentence
        if sentence.endswith(_ASKS) or _QUOTATION.search(sentence):
            continue
        if before_quote and _DELIVERY.search(sentence):
            continue
        if _PROMISE.search(sentence):
            return sentence
    return None
