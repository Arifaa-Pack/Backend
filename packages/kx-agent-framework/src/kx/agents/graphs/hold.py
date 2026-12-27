"""The fixed lines the deal graph sends, each followed by a question the AI writes (#150, #250, #251, #301).

A holding line (a special price, a change request or a review our team is deciding) and the acknowledgements
of what only the salesperson decides (a change request, payment, a special price, a revised quotation) keep
their fixed, staff-editable sentence. The question after it is written by the AI from the conversation: the
fixed "would you like a sample or the lid option?" went to a buyer who had just asked for no lid, and samples
are the salesperson's decision (#150, live test). When the model fails, the question comes from what the deal
still needs (WP-H3's next questions), so the buyer is never left without one.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from langchain_core.messages import AIMessage, BaseMessage

from kx.agents.graphs.compose import compose
from kx.agents.guard.text import pieces
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import Phrase, PromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import next_question
from kx.core.causes import FIXES
from kx.core.logging import content, get_logger

log = get_logger(__name__)
QUESTION_MARKS: Final = ("?", "\u061f", "\uff1f")
_QUESTION_CHARS: Final = 240
# D65 (#113): the first holding line per open request, then the shorter ones in turn
FIRST_HOLD: Final[dict[str, Phrase]] = {
    "special_price": Phrase.HOLD_SPECIAL_PRICE,
    "change_request": Phrase.HOLD_CHANGE_REQUEST,
    "review": Phrase.HOLD_REVIEW,
}
AGAIN: Final = (Phrase.HOLD_AGAIN, Phrase.HOLD_AGAIN_2)
FOLLOW_UP: Final = (
    'Our fixed message to the buyer is already written: "{line}" Do not repeat it. Write ONLY the ONE short '
    "follow-up question that comes after it: a question that fits this conversation and keeps it going while "
    "our team works on it, about how they use the product, their business or their next need. Never offer a "
    "sample or a lid; never promise anything; no price or amount."
)

# 19 Dec (Hamthan): once an order is locked, the AI's question looks for the buyer's NEXT order (a new deal)
FOLLOW_UP_MORE: Final = (
    'Our fixed message to the buyer is already written: "{line}" Do not repeat it. Write ONLY the ONE short '
    "follow-up question that comes after it: whether the buyer needs another product or size from us, as a "
    "separate new order, that fits what they buy and their business. Never suggest anything the buyer said "
    "they do not want, never offer a sample, never promise anything; no price or amount."
)


def holding_line(
    prompts: PromptStore, open_request: str | None, history: Sequence[BaseMessage], language: str, name: str
) -> str:
    """#113 rule 1 / rule 3: the full holding line once in this conversation, then the two shorter lines in
    turn, so the buyer never gets the same sentence twice in a row (word for word). The fixed sentence only:
    the AI's question follows it (#150), so an earlier hold is recognised by how the message starts."""
    first = FIRST_HOLD.get(open_request or "review", Phrase.HOLD_REVIEW)
    lines = [prompts.phrase(p, language).format(name=name) for p in (first, *AGAIN)]
    said = [m.text for m in history if isinstance(m, AIMessage)]
    held = sum(1 for c in said if any(c.startswith(line) for line in lines))
    if held == 0:
        return lines[0]
    return lines[1 + (held - 1) % len(AGAIN)]


def _the_question(text: str) -> str:
    """The last question of what the model wrote, never the words around it (27 Dec: they reached a buyer)."""
    asked = [p.strip() for p in pieces(text) if p.strip().endswith(QUESTION_MARKS)]
    return asked[-1].strip('"\u201c\u201d') if asked and len(asked[-1]) <= _QUESTION_CHARS else ""


async def with_question(
    models: ModelSet, ctx: AgentContext, buyer_text: str, line: str, how: str = FOLLOW_UP
) -> str:
    """#150 / #251: the fixed sentence, then ONE follow-up question the AI writes from the conversation (the
    caller's FAST tier, #326; the price guard allows no amount). A line that already asks something, such as
    an older staff edit that still ends with its fixed question, is sent as it is. `how`: what the question
    is about (FOLLOW_UP_MORE after a locked order: the buyer's next order)."""
    if any(mark in line for mark in QUESTION_MARKS):
        return line
    try:
        question = _the_question(await compose(models, ctx, buyer_text, how.format(line=line), ()))
    except Exception as exc:  # the fixed sentence carries the message; a failed question never fails the turn
        log.warning(
            "deal.follow_up_failed",
            error=type(exc).__name__,
            cause="ai_follow_up_failed",
            fix=FIXES["ai_follow_up_failed"],
        )
        question = ""
    if ctx.log.blocked or not any(mark in question for mark in QUESTION_MARKS):
        question = next_question(ctx.deal, ctx.channel, ctx.prompts, ctx.language, lately=ctx.asked_lately)
    log.info("deal.follow_up", **content(question=question))
    return f"{line.rstrip()} {question}"
