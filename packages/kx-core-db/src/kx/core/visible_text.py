"""#380 (26 Dec): the characters nobody sees go out of a message before anything reads it.

A zero-width space inside "AC-1" (copied from a PDF or another chat) hid the product number from the website's
page move, an address copied from a contact card carries direction marks, and text written in invisible "tag"
characters can carry instructions the buyer never saw. What people do see stays: letters and their marks,
emoji, line breaks, and the joiners that shape Persian, Hindi and Sinhala words or build one emoji.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

_JOINERS: Final = "\u200c\u200d"
_LINES: Final = "\n\r\t"
_SEEN: Final = frozenset(
    "\u0600\u0601\u0602\u0603\u0604\u0605\u06dd\u070f\u08e2"
)  # format class, yet printed
# blank although their class says letter, mark or symbol (fillers, the empty Braille cell)
_BLANK: Final = frozenset("\u034f\u115f\u1160\u2800\u3164\uffa0")


def visible_text(text: str) -> str:
    """`text` without its invisible characters; unchanged when it has none."""
    if text.isprintable() and not _BLANK.intersection(text):
        return text
    return "".join(c for i, c in enumerate(text) if _stays(text, i, c))


def _stays(text: str, i: int, c: str) -> bool:
    if c in _JOINERS:  # between two letters or emoji it joins; anywhere else it only hides
        return 0 < i < len(text) - 1 and not text[i - 1].isascii() and not text[i + 1].isascii()
    if c in _BLANK or 0xE0100 <= ord(c) <= 0xE01EF:
        return False
    kind = unicodedata.category(c)
    return (kind != "Cf" or c in _SEEN) and (kind != "Cc" or c in _LINES)


# a sentence and the space / line break after it (kept, so the pieces join back exactly). 29 Dec: Chinese
# writes no space after its marks and Hindi ends a sentence with its own, so a whole answer was one sentence
# and went out of the reply together with the question behind it
_PIECE: Final = re.compile(
    r".+?(?:[.!?\u061f\u0964](?=\s)|[\u3002\uff01\uff1f](?![\u3002\uff01\uff1f\u201d\u300d\uff09])|\n|$)\s*",
    re.DOTALL,
)


def pieces(text: str) -> list[str]:
    """`text` in sentence pieces, each with the whitespace that follows it: "".join(pieces(t)) == t."""
    return [m.group(0) for m in _PIECE.finditer(text) if m.group(0)]


# One emoji: a pictograph with its skin tone, variation selector and zero-width-joined parts, or a flag (two
# regional letters). Read by the guard and by the turn engine, so it lives here (27 Dec).
_PICTO: Final = "\u2600-\u27bf\U0001f000-\U0001faff"
_MODS: Final = "\ufe0f\U0001f3fb-\U0001f3ff"
EMOJI: Final = re.compile(
    rf"[\U0001f1e6-\U0001f1ff]{{2}}|[{_PICTO}][{_MODS}]*(?:\u200d[{_PICTO}][{_MODS}]*)*"
)
