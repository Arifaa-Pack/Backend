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
# beside those: how a second sentence sends them to the colleague once more ("You can reach him on +971 ...")
_OF_A_REFERRAL: Final = _NOTHING_NEW | frozenset(
    _WORDS.findall("him her them he she they clear answer answers give gives get call or at here number yes")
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
    return _without(text, _is_question)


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


def one_referral(reply: str, colleague: str | None, phone: str | None, known: str = "") -> str:
    """The reply that sends the buyer to our salesperson once. 30 Dec (live check): "For the food safety
    question, Rizwan can give you a clear answer on +971 ... Rizwan, your salesperson, can give you a clear
    answer on food safety for this cling film. You can reach him on +971 ...". What the colleague will do ("he
    will call you") is news. `known`: the products of the order."""
    name = _first(colleague)
    digits = "".join(_FIGURES.findall(phone or ""))[-7:]
    seen = set(_WORDS.findall(known.casefold()))
    kept: list[str] = []
    sent = False
    for piece in pieces(reply):
        words = _WORDS.findall(piece.casefold())
        has_number = bool(digits) and digits in "".join(_FIGURES.findall(piece))
        about_them = has_number or (bool(name) and name in words) or _THEM.search(piece) is not None
        refers = about_them and (has_number or _GO_TO_THEM.search(piece) is not None)
        if sent and refers and set(words) - seen <= _OF_A_REFERRAL and not _is_question(piece):
            continue
        sent = sent or refers
        seen.update(words)
        kept.append(piece)
    return "".join(kept).strip()


def _first(name: str | None) -> str:
    return (name or "").split(" ")[0].casefold()


_THEM: Final = re.compile(r"\b(?:him|her|them)\b", re.IGNORECASE)
_GO_TO_THEM: Final = re.compile(
    r"\b(?:you (?:can|could|may)|please|feel free to|just)\b[^.!?\n]*"
    r"\b(?:reach|contact|call|ask|message|speak|talk|write)\b"
    r"|\bcan (?:also )?(?:give|help|answer|confirm|tell|advise)\b",
    re.IGNORECASE,
)
# another person in the sentence: "he" may be the buyer's manager then
_SOMEBODY_ELSE: Final = re.compile(
    r"\b(?:your|his|her|the|a|my|our) (?:\w+ )?(?:manager|boss|partner|colleague|husband|wife|brother|sister"
    r"|son|friend|customer|client|buyer|chef|owner|team)\b",
    re.IGNORECASE,
)
_HIM: Final = re.compile(
    r"\b(reach|call|contact|message|email|text|ask|speak (?:to|with)|talk to|write to)\s+(?:him|her)\b"
    r"|\b(give|send)\s+(?:him|her)(?=\s+an? (?:quick )?(?:call|ring|message|text|email)\b)",
    re.IGNORECASE,
)
_HE: Final = re.compile(r"\b(?:he|she)(?= (?:will|can)\b|['\u2019]s\b)", re.IGNORECASE)
_HIS: Final = re.compile(
    r"\b(?:his|her)(?= (?:(?:direct|mobile|phone|whatsapp) )?(?:number|phone|mobile|email|line)\b)",
    re.IGNORECASE,
)


def by_name(reply: str, colleague: str | None) -> str:
    """ "You can reach Rizwan on ...", never "him": nobody told the AI which (30 Dec, live check). Only where
    it can be nobody else: in the sentence that names our colleague or the next one, and no other person is
    in it."""
    first = (colleague or "").split(" ")[0]
    named = re.compile(rf"\b{re.escape(first)}\b", re.IGNORECASE) if first else None
    if named is None:
        return reply
    out: list[str] = []
    before: str | None = None
    for piece in pieces(reply):
        here = named.search(piece)
        name = here.group() if here is not None else before
        if name is not None and _SOMEBODY_ELSE.search(piece) is None:
            at = here.end() if here is not None else 0
            rest = _HIM.sub(rf"\1\2 {name}", piece[at:])
            out.append(piece[:at] + _HIS.sub(f"{name}'s", _HE.sub(name, rest)))
        else:
            out.append(piece)
        before = here.group() if here is not None else None
    return "".join(out).strip()


def _is_question(piece: str) -> bool:
    return without_last_emojis(piece).endswith(QUESTION_MARKS)


_LINE: Final = 6  # words: a shorter sentence is a courtesy, not a statement
_SAME: Final = 0.9  # word for word


def not_again(reply: str, said: Sequence[str]) -> str:
    """The reply, to a message that is only an email address or a phone number, without a statement our last
    two replies made word for word. 30 Dec (live check): "Our sales team will confirm the delivery time on
    your quotation." stood in three replies in a row. A reply never ends up empty."""
    before = [p for text in said[-2:] for p in pieces(text)]

    def repeats(piece: str) -> bool:
        if len(_WORDS.findall(piece)) < _LINE or _is_question(piece):
            return False
        figures = _FIGURES.findall(piece)
        return any(likeness(piece, b) >= _SAME and _FIGURES.findall(b) == figures for b in before)

    left = _without(reply, repeats)
    return left if any(not _is_question(p) for p in pieces(left)) else reply


# what a counter-offer never calls itself: the buyer hears that there is nothing more to talk about
_BEST: Final = re.compile(
    r"\b(?:very )?(?:best|final|lowest|minimum|last)(?:(?:,| and)? (?:possible|best|final|lowest))*\s+"
    r"(?=(?:offer|price|rate)\b)",
    re.IGNORECASE,
)
_BEST_WE_CAN: Final = re.compile(r"\bthe (?:very )?best (i|we) can (do|offer)\b", re.IGNORECASE)


def not_the_best(offer: str) -> str:
    """ "Our offer is AED 309.67", never "our best offer": it was the first of several (30 Dec)."""
    return _BEST.sub("", _BEST_WE_CAN.sub(r"what \1 can \2", offer))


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


_DETAILS_BELOW: Final = re.compile(
    r"\b(?:address|e-?mail|details)\b(?:[^.!?\n]{0,24}\b(?:shown|listed|given|written))? below\b",
    re.IGNORECASE,
)
_LINK: Final = re.compile(r"\blink\b|\btap\b|://", re.IGNORECASE)


def without_details_below(text: str) -> str:
    """The reply without a sentence about the address or the details under it, when none are shown there (30
    Dec, live check: "once you confirm the address shown below", and nothing was)."""

    def announced(piece: str) -> bool:
        return _DETAILS_BELOW.search(piece) is not None and _LINK.search(piece) is None

    return _without(text, announced) or text


def beneath(text: str, line: str) -> str:
    """`line` after the reply; on a line of its own when the reply ends with a link."""
    last = text.rstrip().rsplit("\n", 1)[-1]
    return f"{text.rstrip()}{chr(10) * 2 if '://' in last else ' '}{line}".strip()


__all__ = [
    "beneath",
    "beside_payment",
    "by_name",
    "not_again",
    "not_the_best",
    "one_detail",
    "one_referral",
    "said_once",
    "without_asking",
    "without_details_below",
    "without_one",
    "without_questions",
    "without_summary_below",
]
