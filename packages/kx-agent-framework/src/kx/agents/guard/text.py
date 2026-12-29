"""Removing sentences from a reply without breaking it (4 Dec, the owner: "the AI's answers are
grammatically bad, a buyer can't understand them").

The claims and spec guards drop a sentence that states a fact no tool gave. They used to split on sentence
ends AND line breaks and glue the rest back with single spaces (a list became one run-on line), and each
appended its own "Our team will confirm ..." line, so one reply could end with two of them after the closing
question. Now the reply keeps its own spacing and line breaks, gets at most ONE confirm line in all, and still
ends with its question when it had one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Final

from kx.core.visible_text import EMOJI, pieces

CONFIRM_LINES: Final[set[str]] = set()  # every guard's confirm lines, in every language (filled at import)
# 26 Dec (live test: "I also need to correct myself ...", about a sentence the buyer never saw): the model
# reads "your last answer" as its earlier message, so each guard's note says which text it means
UNSEEN_DRAFT: Final = (
    "The buyer has not seen that draft: never apologise for it, never mention a draft, a mistake or a "
    "correction, and never take back one of your earlier messages."
)


def drop_sentences(text: str, bad: Callable[[str], bool], confirm: str) -> str:
    """The reply without the sentences `bad` flags, then one confirm line (none if the reply has one already),
    placed before a closing question. Whether the buyer asked about it at all is read once at the end of the
    turn (`AgentService._ask_team`): "Our team will confirm the certificates ..." after a question about foil
    sizes read as the AI passing the buyer to the sales team (WP-H3), and a word list on the buyer's message
    took "per day 5kg" for a question (28 Dec, fix.md 7)."""
    kept = [p for p in pieces(text) if p.strip() and not bad(p)]
    if not kept:
        return confirm
    if any(line in "".join(kept) for line in CONFIRM_LINES | {confirm}):
        return "".join(kept).strip()
    if kept[-1].strip().endswith(("?", "؟", "\uff1f")):  # the reply still ends with its question
        sep = "\n" if len(kept) > 1 and "\n" in kept[-2] else " "  # a list stays a list
        head = "".join(kept[:-1]).rstrip()
        return f"{f'{head}{sep}' if head else ''}{confirm}{sep}{kept[-1].strip()}"
    sep = "\n" if "\n" in "".join(kept).strip() else " "
    return f"{''.join(kept).rstrip()}{sep}{confirm}"


def before_the_question(text: str, line: str) -> str:
    """`line` after the reply, or before the question it ends with."""
    parts = [p for p in pieces(text) if p.strip()]
    if not parts or not parts[-1].strip().endswith(("?", "\u061f", "\uff1f")):
        return f"{text.rstrip()} {line}".strip()
    head = "".join(parts[:-1]).rstrip()
    return " ".join(p for p in (head, line, parts[-1].strip()) if p)


# 27 Dec (live test: 'The buyer just said "yes" to our question ... so I should write only ...' reached the
# buyer): a sentence in which the model talks to itself about the buyer, its task or its instructions. A reply
# to a buyer never needs one. A check on the AI's own words (#304), whichever model wrote them.
_INNER: Final = re.compile(
    r"\b(?:the|this|our) (?:buyer|user|customer|visitor)(?:'s|\u2019s)? (?:just |now |only |already |also )*"
    r"(?:has|is|was|wants|said|says|asked|asks|agreed|agrees|confirmed|confirms|replied|message|wrote|gave|"
    r"seems|did|does)\b"
    r"|\bI (?:should|need to|must|have to|am supposed to|will|can)(?: now| only| just| simply)* "
    r"(?:write|reply|respond|output|produce|generate|compose|phrase)\b"
    r"|\b(?:my|these|the system) instructions?\b|\bsystem prompt\b|\b(?:INSTRUCTION|ALLOWED PRICES)\b"
    r"|\bfollow-up question\b|\bfixed (?:message|sentence|line)\b"
    # 30 Dec (live check): "The system will ask for your name next, so you can answer it there."
    r"|\b(?:the|our) system (?:will|asks?|puts?|shows?|needs?|writes?|adds?|sends?|then)\b",
    re.IGNORECASE,
)


def without_inner_notes(text: str) -> str:
    """The reply without the model's notes to itself; "" when nothing was meant for the buyer."""
    if _INNER.search(text) is None:
        return text
    kept = "".join(p for p in pieces(text) if p.strip() and _INNER.search(p) is None).strip()
    for mark in ('"', "\u201c", "\u201d"):  # 'so I should write only: "Great! Which city?"'
        if kept.count(mark) == 1:
            kept = kept.replace(mark, "").strip()
    return kept


# #295 (15 Dec), 27 Dec (Hamthan: "add more emojis"): at most two friendly emojis in a website, WhatsApp or
# Telegram reply, none in an email. A check on the AI's own reply (#304), not on the buyer's words.
MAX_EMOJIS: Final = 2
_LOOSE_SPACE: Final = re.compile(r"[ \t]{2,}")
_SPACE_BEFORE_MARK: Final = re.compile(r"[ \t]+([.,!?\u061f\u060c])")


# #374 (26 Dec, Hamthan: "in the chat we should not say order number, it really confuses the users; instead
# we will say enquiry reference ID"): the number a buyer hears, in the AI's own reply, whichever model wrote
# it. A buyer's own "purchase order number" stays.
_ORDER_NUMBER: Final = re.compile(
    r"(?<!purchase )\b(?:order|deal|ticket)\s+"
    r"(?:reference(?:\s+(?:id|number|no\.?))?|ref\.|number|no\.|id)(?!\w)",
    re.IGNORECASE,
)
_NUMBERED: Final = re.compile(r"\b(?:order|deal|ticket)(?=\s+#?D-\d{4}-\d)", re.IGNORECASE)
_ORDER_NUMBER_AR: Final = re.compile(r"(?:رقم\s+)?مرجع\s+(?:الطلب|طلبك)|رقم\s+(?:الطلب|طلبك)")


def enquiry_reference(text: str) -> str:
    """The reply with "order number", "order reference" and "deal D-2026-..." said as the enquiry reference
    ID."""

    def cased(match: re.Match[str], words: str) -> str:
        return words[0].upper() + words[1:] if match.group(0)[0].isupper() else words

    text = _ORDER_NUMBER.sub(lambda m: cased(m, "enquiry reference ID"), text)
    text = _NUMBERED.sub(lambda m: cased(m, "enquiry"), text)
    return _ORDER_NUMBER_AR.sub(
        lambda m: "رقم مرجع استفسارك" if m.group(0).endswith("ك") else "رقم مرجع الاستفسار", text
    )


_ROLLS_SAID: Final = re.compile(r"\b(\d[\d,]*(?:\.\d+)?)\s+rolls?\b", re.IGNORECASE)


def foil_in_kg(text: str, weights: Mapping[Decimal, Decimal]) -> str:
    """27 Dec (Hamthan: foil in kg only, never rolls; live check: "your quotation for 15 rolls of foil" for a
    line of 22.5 kg). `weights`: rolls -> kg of the foil on the enquiry. A reply that says the kg as well
    explains the two to a buyer who counts in rolls, and stays. A check on the AI's own words (#304)."""

    def said(match: re.Match[str]) -> str:
        kg = weights.get(Decimal(match.group(1).replace(",", "")))
        weight = "" if kg is None else f"{kg.normalize():f} kg"
        return weight if weight and weight not in text else match.group(0)

    return _ROLLS_SAID.sub(said, text) if weights else text


_CALENDARS: Final = frozenset({"\U0001f4c5", "\U0001f4c6", "\U0001f5d3"})


def few_emojis(text: str, channel: str) -> str:
    """The reply with its first two emojis only (none on email): the model is asked for one or two; weaker
    models sprinkle them. 28 Dec (fix.md 31): never a calendar, which shows a day of its own ("17" beside
    "next Saturday"). The spacing an emoji leaves behind is tidied."""
    keep = 0 if channel == "email" else MAX_EMOJIS
    seen = 0

    def cut(match: re.Match[str]) -> str:
        nonlocal seen
        if match.group(0)[0] in _CALENDARS:
            return ""
        seen += 1
        return match.group(0) if seen <= keep else ""

    out = EMOJI.sub(cut, text)
    if out == text:
        return text
    lines = (_SPACE_BEFORE_MARK.sub(r"\1", _LOOSE_SPACE.sub(" ", line)).strip() for line in out.split("\n"))
    return "\n".join(lines).strip()
