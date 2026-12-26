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
from collections.abc import Callable
from typing import Final

# a sentence and the space / line break after it (kept, so the pieces join back exactly)
_PIECE: Final = re.compile(r".+?(?:[.!?؟。](?=\s)|\n|$)\s*", re.DOTALL)
CONFIRM_LINES: Final[set[str]] = set()  # every guard's confirm lines, in every language (filled at import)
# 26 Dec (live test: "I also need to correct myself ...", about a sentence the buyer never saw): the model
# reads "your last answer" as its earlier message, so each guard's note says which text it means
UNSEEN_DRAFT: Final = (
    "The buyer has not seen that draft: never apologise for it, never mention a draft, a mistake or a "
    "correction, and never take back one of your earlier messages."
)


def pieces(text: str) -> list[str]:
    """`text` in sentence pieces, each with the whitespace that follows it: "".join(pieces(t)) == t."""
    return [m.group(0) for m in _PIECE.finditer(text) if m.group(0)]


def drop_sentences(text: str, bad: Callable[[str], bool], confirm: str, *, add_confirm: bool = True) -> str:
    """The reply without the sentences `bad` flags, then one confirm line (none if the reply has one already),
    placed before a closing question. `add_confirm=False` (WP-H3, 15 Dec): the buyer did not ask about what
    was dropped, so the reply simply goes without it; "Our team will confirm the certificates ..." after a
    question about foil sizes read as the AI passing the buyer to the sales team. The confirm line still
    stands alone when nothing else is left."""
    kept = [p for p in pieces(text) if p.strip() and not bad(p)]
    if not kept:
        return confirm
    if not add_confirm:
        return "".join(kept).strip()
    if any(line in "".join(kept) for line in CONFIRM_LINES | {confirm}):
        return "".join(kept).strip()
    if kept[-1].strip().endswith(("?", "؟")):  # the reply still ends with its question
        sep = "\n" if len(kept) > 1 and "\n" in kept[-2] else " "  # a list stays a list
        head = "".join(kept[:-1]).rstrip()
        return f"{f'{head}{sep}' if head else ''}{confirm}{sep}{kept[-1].strip()}"
    sep = "\n" if "\n" in "".join(kept).strip() else " "
    return f"{''.join(kept).rstrip()}{sep}{confirm}"


# #295 (15 Dec, Hamthan): at most one friendly emoji in a website, WhatsApp or Telegram reply, none in an
# email. One emoji = a pictograph with its skin tone, variation selector and zero-width-joined parts, or a
# flag (two regional letters). A check on the AI's own reply (#304), not on the buyer's words.
_PICTO: Final = "\u2600-\u27bf\U0001f000-\U0001faff"
_MODS: Final = "\ufe0f\U0001f3fb-\U0001f3ff"
EMOJI: Final = re.compile(
    rf"[\U0001f1e6-\U0001f1ff]{{2}}|[{_PICTO}][{_MODS}]*(?:\u200d[{_PICTO}][{_MODS}]*)*"
)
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


def one_emoji(text: str, channel: str) -> str:
    """The reply with its first emoji only (none on email): the model is asked for at most one; weaker models
    sprinkle them. The spacing an emoji leaves behind is tidied."""
    keep = 0 if channel == "email" else 1
    seen = 0

    def cut(match: re.Match[str]) -> str:
        nonlocal seen
        seen += 1
        return match.group(0) if seen <= keep else ""

    out = EMOJI.sub(cut, text)
    if out == text:
        return text
    lines = (_SPACE_BEFORE_MARK.sub(r"\1", _LOOSE_SPACE.sub(" ", line)).strip() for line in out.split("\n"))
    return "\n".join(lines).strip()
