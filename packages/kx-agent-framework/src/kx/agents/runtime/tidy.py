"""The last look at our own reply before it goes out (30 Dec, live check with the real AI).

"How would you like to receive the quotation? And where should we deliver it?": the buyer answers one, the
other is lost. "That way we can also send you documents by email." was left over from a question the system
had taken out. "For food safety, Rizwan can confirm the details" came twice in one message. A question stood
on the line of a link.

Checks on the AI's own words (#304), never on the buyer's. The patterns are English, the language the AI
drifts in; a reply in another language only loses what our own code can see for sure.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final

from kx.agents.runtime.next_step import (
    QUESTION_MARKS,
    Needed,
    detail_of,
    likeness,
    questions_in,
    without_last_emojis,
)
from kx.core.visible_text import EMOJI, pieces

_WORDS: Final = re.compile(r"\w+")
_FIGURES: Final = re.compile(r"\d+")
_AGAIN: Final = 0.6
_LEAST_WORDS: Final = 4
# words that say nothing new when a second sentence sends the buyer to the same colleague for the same thing
_NOTHING_NEW: Final = frozenset(
    _WORDS.findall(
        "please contact question questions who can you your for on about details detail team our sales "
        "salesperson help with directly reach also any more information the a is are will be to of and this "
        "that it"
    )
)
_LEANS: Final = re.compile(
    r"(?:it|this|that|these|those|they|so|then|once|until then|otherwise)\b", re.IGNORECASE
)


def _plain(piece: str) -> str:
    return EMOJI.sub("", piece).strip()


def _without(text: str, bad: Callable[[str], bool]) -> str:
    """The text without the sentences `bad` flags, and without what leans on one in the same paragraph ("That
    way we can also send you documents by email")."""
    kept: list[str] = []
    gone = False
    for piece in pieces(text):
        if bad(piece):
            gone = True
        elif not (gone and _LEANS.match(_plain(piece))):
            kept.append(piece)
            gone = False
        if "\n" in piece[len(piece.rstrip()) :]:  # the paragraph ends
            gone = False
    return "".join(kept).strip()


def without_questions(text: str) -> str:
    """The reply without any question of its own: the system asks this turn's one question in fixed words."""
    return _without(text, lambda p: without_last_emojis(p).endswith(QUESTION_MARKS))


def without_one(reply: str, question: str) -> str:
    """The reply without this one question."""
    at = reply.rfind(question)
    head, rest = reply[:at].rstrip(), reply[at + len(question) :]
    joint = "\n" if rest.startswith("\n") else " "
    return f"{head}{joint}{rest.strip()}".strip()


def one_detail(reply: str, open_: Sequence[Needed]) -> str:
    """The reply with one question for a detail of the order: the one the order needs first."""
    asks = [(q, d) for q in questions_in(reply) if (d := detail_of(q)) is not None]
    if len({d for _, d in asks}) < 2:
        return reply
    order = [n.detail for n in open_]
    best = min(asks, key=lambda a: order.index(a[1]) if a[1] in order else len(order))
    for question, _ in asks:
        if question != best[0]:
            reply = without_one(reply, question)
    return reply


def said_once(text: str) -> str:
    """The reply without a sentence that only says an earlier one again."""
    kept: list[str] = []
    for piece in pieces(text):
        if not any(_again(piece, k) for k in kept):
            kept.append(piece)
    return "".join(kept).strip()


def _again(later: str, earlier: str) -> bool:
    words, before = _WORDS.findall(later.casefold()), set(_WORDS.findall(earlier.casefold()))
    if len(words) < _LEAST_WORDS or _FIGURES.findall(later) != _FIGURES.findall(earlier):
        return False
    return set(words) - before <= _NOTHING_NEW and likeness(later, earlier) >= _AGAIN


_ASKS: Final = re.compile(
    r"\b(?:share|give|tell|send|leave|provide|need|type|drop)\b[^.!?\n]{0,40}"
    r"\b(?:name|phone|number|e-?mail)\b",
    re.IGNORECASE,
)


def without_asking(text: str) -> str:
    """The reply without a plain "please share your name and a phone number": our own question asks for it."""
    return _without(text, lambda p: _ASKS.search(p) is not None)


_PAYMENT: Final = re.compile(
    r"\b(?:pay(?:ment|ments|ing|s)?|l/?c|letters? of credit|bank (?:transfer|details)|advance|deposit"
    r"|credit)\b|دفع|付款|信用证|भुगतान|கட்டண|ගෙවීම",
    re.IGNORECASE,
)
_TO_US: Final = re.compile(r"\b(?:team|salesperson|colleague|person)\b", re.IGNORECASE)


def beside_payment(reply: str, line: str, colleague: str | None) -> str:
    """The reply beside our own line about the payment ("rizwan from our sales team will go through the
    payment details with you"), without a sentence that says the same in other words."""
    if _PAYMENT.search(line) is None:
        return reply
    name = (colleague or "").split(" ")[0].casefold()

    def said(piece: str) -> bool:
        ours = _TO_US.search(piece) is not None or (bool(name) and name in piece.casefold())
        return ours and _PAYMENT.search(piece) is not None

    return _without(reply, said)


_SUMMARY_BELOW: Final = re.compile(
    r"\b(?:summary|overview|terms|order (?:shown|listed|as it stands))\b[^.!?\n]{0,48}"
    r"\b(?:below|under(?:neath)?)\b"
    r"|\b(?:below|under(?:neath)?)\b[^.!?\n]{0,32}\b(?:summary|overview|terms)\b",
    re.IGNORECASE,
)


def without_summary_below(text: str) -> str:
    """The reply without a sentence about the summary under it, when none goes under it."""
    return _without(text, lambda p: _SUMMARY_BELOW.search(p) is not None)


def beneath(text: str, line: str) -> str:
    """`line` after the reply; on a line of its own when the reply ends with a link."""
    last = text.rstrip().rsplit("\n", 1)[-1]
    return f"{text.rstrip()}{chr(10) * 2 if '://' in last else ' '}{line}".strip()


__all__ = [
    "beneath",
    "beside_payment",
    "one_detail",
    "said_once",
    "without_asking",
    "without_one",
    "without_questions",
    "without_summary_below",
]
