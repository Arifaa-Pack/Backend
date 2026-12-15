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
    if kept[-1].strip().endswith(("?", "؟")) and len(kept) > 1:
        sep = "\n" if "\n" in kept[-2] else " "  # a list stays a list
        head = "".join(kept[:-1]).rstrip()
        return f"{head}{sep}{confirm}{sep}{kept[-1].strip()}"
    sep = "\n" if "\n" in "".join(kept).strip() else " "
    return f"{''.join(kept).rstrip()}{sep}{confirm}"
