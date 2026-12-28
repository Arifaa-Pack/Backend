"""The fixed line a buyer gets while our team decides something they asked (D65, #113): never silent, never a
price or a decision, and never the same sentence twice in a row.

28 Dec (Hamthan, fix.md 29): the question the AI had to write after every such line is gone. "Do you need all
4 pots on that day, or in batches?" made no sense to the buyer. What the order still needs is asked at the
end of the turn, like in every other reply (`runtime/next_step.py`), and nothing when nothing is missing.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from langchain_core.messages import AIMessage, BaseMessage

from kx.agents.roles.registry import Phrase, PromptStore

# D65 (#113): the first holding line per open request, then the shorter ones in turn
FIRST_HOLD: Final[dict[str, Phrase]] = {
    "special_price": Phrase.HOLD_SPECIAL_PRICE,
    "change_request": Phrase.HOLD_CHANGE_REQUEST,
    "review": Phrase.HOLD_REVIEW,
}
AGAIN: Final = (Phrase.HOLD_AGAIN, Phrase.HOLD_AGAIN_2)


def holding_line(
    prompts: PromptStore, open_request: str | None, history: Sequence[BaseMessage], language: str, name: str
) -> str:
    """#113 rule 1 / rule 3: the full holding line once in this conversation, then the two shorter lines in
    turn, so the buyer never gets the same sentence twice in a row (word for word). A question may follow it,
    so an earlier hold is recognised by how the message starts."""
    first = FIRST_HOLD.get(open_request or "review", Phrase.HOLD_REVIEW)
    lines = [prompts.phrase(p, language).format(name=name) for p in (first, *AGAIN)]
    said = [m.text for m in history if isinstance(m, AIMessage)]
    held = sum(1 for c in said if any(c.startswith(line) for line in lines))
    if held == 0:
        return lines[0]
    return lines[1 + (held - 1) % len(AGAIN)]
