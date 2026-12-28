"""27 Dec (live check; §11, #368): the AI never promises a delivery day.

A buyer wrote "15 January 2027 is ok. 30 cm, 50 rolls" and read "We can supply 50 rolls ... for delivery by 15
January 2027". Nobody had said so: the day is the buyer's wish until our salesperson confirms it on the
quotation (the CRM warns them to check it). The prompt asks for this; the check reads the finished reply,
whichever model wrote it. A sentence saying that we can or will deliver by a day, or within a time no tool
gave, is written again once without the promise; else it is left out, and one fixed line says who confirms it.

A check on the AI's own words (#304), never on the buyer's. A question, a sentence that leaves the day to our
team, the usual delivery time a tool returned, and a day our salesperson confirmed on the quotation all stand.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Self

from langchain_core.messages import BaseMessage, ToolMessage

from kx.agents.guard.text import UNSEEN_DRAFT, drop_sentences
from kx.core.contracts import DealContext
from kx.core.visible_text import pieces

_MONTHS: Final = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTHS_AR: Final = (
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
)
_MONTH: Final = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# a day named in the reply: 15 January, January 15, 15 يناير
_NAMED_DAY: Final = re.compile(
    rf"\b(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m1>{_MONTH})\b"
    rf"|\b(?P<m2>{_MONTH})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\b"
    rf"|(?P<d3>\d{{1,2}})\s+(?P<m3>{'|'.join(_MONTHS_AR)})",
    re.IGNORECASE,
)
_NUMBER_DAY: Final = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b")
# the buyer's day without its date ("by then", "we can meet your deadline")
_THAT_DAY: Final = re.compile(
    r"\b(?:by|before|on|for)\s+(?:then|(?:that|this|your)\s+(?:date|day|time|deadline))\b"
    r"|\bmeet\s+(?:that|this|your|the)\s+(?:\w+\s+){0,2}?(?:date|day|deadline)\b"
    r"|\b(?:tomorrow|(?:this|next)\s+week)\b",
    re.IGNORECASE,
)
_SPAN: Final = re.compile(
    r"(?P<a>\d+|one|two|three|four|five|six|seven|eight|nine|ten)(?:\s*(?:-|\u2013|to)\s*(?P<b>\d+))?"
    r"\s+(?:working\s+|business\s+)?(?P<unit>hour|day|week|month)s?\b",
    re.IGNORECASE,
)
_WORD: Final = r"[\w'\u2019-]+\s+"
_PROMISE: Final = re.compile(
    r"\b(?:we|i|they|our team|arifaa?(?: pack(?:ing|aging)?)?)"
    r"(?:['\u2019]ll|\s+(?:can|could|will|(?:are|am) (?:able|happy|going) to|(?:guarantee|promise)(?: to)?))"
    r"\s+"
    rf"(?:{_WORD}){{0,3}}?(?:suppl(?:y|ied)|deliver\w*|ship\w*|dispatch\w*|provide|meet|manage|"
    rf"do\s+(?:it|that|this)|have\s+(?:{_WORD}){{0,6}}?ready)\b"
    r"|\b(?:can|will|shall)\s+(?:arrive|reach\s+you|be\s+(?:\w+\s+){0,2}?"
    r"(?:deliver\w*|suppl\w*|ship\w*|dispatch\w*|ready|with\s+you))\b"
    r"|\b(?:is|are)\s+(?:\w+\s+)?(?:possible|feasible|doable|achievable|guaranteed|no\s+problem)\b"
    r"|\bworks\s+for\s+us\b"
    r"|(?:يمكننا|نستطيع|بإمكاننا|سوف|سنقوم|سيتم)[^.!?\u061f\n]{0,40}?(?:توصيل|تسليم|توريد|شحن|نوصل|نسلم)"
    r"|سنوصل|سنسلم|سنشحن",
    re.IGNORECASE,
)
# the sentence itself leaves the day to our team
_LEFT_TO_TEAM: Final = re.compile(
    r"\b(?:whether|if|subject\s+to)\b"
    r"|\b(?:team|salesperson|colleagues?|manager)\b[^.!?\n]{0,60}?\b(?:confirm|check|verif|review)\w*"
    r"|\bconfirm(?:ed|s)?\s+(?:by|on|with|in)\b|يؤكد|سيؤكد|تأكيد",
    re.IGNORECASE,
)
_ASKS: Final = ("?", "\u061f", "\uff1f")

NOTE: Final = (
    "IMPORTANT: the draft you just wrote for THIS reply promised a delivery day ({refused}). Nobody has "
    "confirmed it: the day is the buyer's wish until our salesperson confirms it on the quotation. "
    f"{UNSEEN_DRAFT} Write this reply again: keep everything else, say that you noted the date they want, "
    "never that we can or will deliver by it."
)
CONFIRM: Final = {
    "en": "Our sales team checks the delivery date and gives it on your quotation.",
    "ar": "يتحقق فريق المبيعات لدينا من موعد التسليم ويذكره في عرض السعر.",
}


def _days(text: str) -> set[tuple[int, int]]:
    """The (day, month) pairs a text names in words."""
    found: set[tuple[int, int]] = set()
    for m in _NAMED_DAY.finditer(text):
        day, month = m["d1"] or m["d2"] or m["d3"], m["m1"] or m["m2"] or m["m3"]
        names = _MONTHS_AR if m["m3"] else _MONTHS
        found.add((int(day), names.index(month if m["m3"] else month[:3].lower()) + 1))
    return found


def _spans(text: str) -> set[tuple[str, ...]]:
    """The lengths of time a text names: ("10", "14", "day")."""
    return {
        (*(n.lower() for n in (m["a"], m["b"]) if n is not None), m["unit"].lower())
        for m in _SPAN.finditer(text)
    }


@dataclass(frozen=True, slots=True)
class Confirmed:
    """What our side has said about the delivery: the usual time a tool returned this turn, and the day on the
    quotation the buyer has (our salesperson confirmed it) or in our team's own answers."""

    days: frozenset[tuple[int, int]] = frozenset()
    spans: frozenset[tuple[str, ...]] = frozenset()

    @classmethod
    def of(cls, deal: DealContext, messages: Sequence[BaseMessage]) -> Self:
        quoted = deal.latest_quote.delivery_time_text if deal.latest_quote is not None else None
        ours = "\n".join((quoted or "", *(q.answer for q in deal.team_questions if q.answer is not None)))
        told = "\n".join(m.text for m in messages if isinstance(m, ToolMessage))
        return cls(frozenset(_days(ours)), frozenset(_spans(f"{ours}\n{told}")))


def _unconfirmed(sentence: str, confirmed: Confirmed) -> bool:
    named = _days(sentence)
    if named:
        return not named <= confirmed.days
    if _NUMBER_DAY.search(sentence) or _THAT_DAY.search(sentence):
        return not confirmed.days
    spans = _spans(sentence)
    return bool(spans) and not spans <= confirmed.spans


def promises(reply: str, confirmed: Confirmed) -> list[str]:
    """The sentences of our own reply that promise a delivery day or time nobody confirmed."""
    out = []
    for piece in pieces(reply):
        s = piece.strip()
        if s.endswith(_ASKS) or _LEFT_TO_TEAM.search(s) or not _PROMISE.search(s):
            continue
        if _unconfirmed(s, confirmed):
            out.append(s)
    return out


def without_promises(reply: str, confirmed: Confirmed, language: str) -> str:
    """The reply minus those sentences, with the line that says who confirms the day (before its question)."""
    line = CONFIRM.get(language, CONFIRM["en"])
    return drop_sentences(reply, lambda s: bool(promises(s, confirmed)), line)


__all__ = ["CONFIRM", "NOTE", "Confirmed", "promises", "without_promises"]
