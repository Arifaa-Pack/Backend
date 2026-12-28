"""#375 (26 Dec, Hamthan): a reply never ends with a question our last three replies already asked.

"No repeated questions or follow-ups", but also "a relevant question as a follow-up as much as possible, it
engages the users". Live test 23 Dec: "Which container would you like?" came six times in one chat, in other
words each time, whatever the buyer said. The prompt lists our last questions (`deal_facts`); this check runs
on the finished reply, whichever model wrote it: questions that share words are read once by the FAST model,
which also writes another question that fits. That question passes the same checks as any reply; when it does
not, the next thing the quotation needs is asked instead, else the reply ends without a question.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from typing import Final

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kx.agents.guard import claims, specs
from kx.agents.guard.service import PriceGuard
from kx.agents.guard.text import pieces
from kx.agents.llm.service import ModelRouter
from kx.agents.roles.language import detect_script_language, language_name
from kx.agents.roles.registry import ModelTier
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import (
    QUESTION_MARKS,
    SENTENCE_END,
    likeness,
    new_question,
    questions_in,
    without_last_emojis,
)
from kx.agents.runtime.runs import UsageMeter
from kx.core.causes import FIXES
from kx.core.logging import content, get_logger

log = get_logger(__name__)

SAME: Final = 0.9  # word for word the same question: no model needed to see it
_FIGURES: Final = re.compile(r"\d+")
SHARES_WORDS: Final = 0.4  # below it two questions have too little in common to ask the same thing
READ_SECONDS: Final = 4.0  # the buyer is waiting: a slower reading keeps the reply as it is
MAX_CHARS: Final = 240
_SPOKEN: Final = frozenset({"web_voice", "phone"})  # no extra model call while the buyer listens
QUESTION_READ: Final = (
    "You check the closing question of a sales assistant's reply to a buyer. The assistant's last messages "
    "asked these questions:\n{asked}\nSet same=true when the closing question asks for the same thing as one "
    "of them, also in other words. Then write in `other` ONE different short question in {language}, which "
    "fits what the buyer just said and keeps them interested. Good topics, first the ones still open for "
    "their quotation: {open}; else how they will use the product, its packing, or another size or product "
    "they may need. Never ask anything the assistant already asked. Never a price, amount, discount, sample, "
    "lid or payment, and never a promise. Leave `other` empty when nothing fits. When the closing question "
    "is new, set same=false and leave `other` empty. A question that asks the buyer to confirm another "
    "quantity, date or detail than before is new."
)


class QuestionRead(BaseModel):
    """The one FAST reading of a reply's closing question."""

    same: bool = Field(description="true: it asks for the same thing as one of the earlier questions")
    other: str = Field(default="", description="only when same: ONE other short question, else empty")


def without_closing_question(text: str) -> str:
    """The reply without its closing question sentence, when it has other sentences: another question (a
    contact in doubt, the contact check, a new one instead of a repeated one) is then its one question."""
    head = without_last_emojis(text)
    said = [p for p in SENTENCE_END.split(head) if p.strip()]
    if len(said) > 1 and said[-1].rstrip().endswith(QUESTION_MARKS):
        return head[: head.rfind(said[-1])].rstrip()
    return text.rstrip()


def without_questions(text: str) -> str:
    """The reply without any question of its own: the system asks this turn's one question in fixed words."""
    kept = [p for p in pieces(text) if not without_last_emojis(p).endswith(QUESTION_MARKS)]
    return "".join(kept).strip()


async def with_fresh_question(
    models: ModelRouter, ctx: AgentContext, buyer_text: str, reply: str, still_open: Sequence[str]
) -> str:
    """The reply with its closing question replaced (or dropped) when our last replies asked it already.
    `still_open`: the fixed questions that make sense now, the most useful first."""
    asked = ctx.asked_lately
    closing = questions_in(reply)[-1:] if without_last_emojis(reply).endswith(QUESTION_MARKS) else []
    if not asked or not closing:
        return reply
    question = closing[0]
    if max(likeness(question, a) for a in asked) < SHARES_WORDS:
        return reply
    read = None
    if ctx.channel not in _SPOKEN:
        said_now = (
            f"Buyer: {buyer_text.strip()[:600]}\nReply: {reply.strip()[:900]}\nClosing question: {question}"
        )
        read = await _read(models, ctx, said_now, still_open)
    if not _word_for_word(question, asked) and not (read is not None and read.same):
        return reply
    said = (*asked, question)
    other = read.other.strip() if read is not None else ""
    same_script = detect_script_language(other) == detect_script_language(question)
    fits = same_script and _may_be_sent(ctx, other, f"{buyer_text}\n{reply}")
    if not fits or new_question([other], said) is None:
        other = new_question(still_open, said) or ""
    head = without_closing_question(reply)
    log.info("turn.repeated_question", replaced=bool(other), **content(question=question, instead=other))
    if head == reply.rstrip():  # the reply was only that question: never go quiet
        return other or reply
    return f"{head} {other}".rstrip()


def _word_for_word(question: str, asked: Sequence[str]) -> bool:
    """The very question we asked before ("... revise it to 25 units?" after "... to 20 units?" is not)."""
    figures = _FIGURES.findall(question)
    return any(likeness(question, a) >= SAME and _FIGURES.findall(a) == figures for a in asked)


async def _read(
    models: ModelRouter, ctx: AgentContext, said_now: str, still_open: Sequence[str]
) -> QuestionRead | None:
    prompt = QUESTION_READ.format(
        asked="\n".join(f"- {q}" for q in ctx.asked_lately),
        language=language_name(ctx.language),
        open=" / ".join(still_open) or "nothing",
    )
    try:
        async with asyncio.timeout(READ_SECONDS):
            read = await (
                models.for_tier(ModelTier.FAST)
                .structured(QuestionRead)
                .ainvoke(
                    [SystemMessage(prompt), HumanMessage(said_now)],
                    {"callbacks": [UsageMeter(ctx.log)], "run_name": "question_read"},
                )
            )
        return QuestionRead.model_validate(read)
    except Exception as exc:  # the buyer still gets the reply as the model wrote it
        log.warning(
            "turn.question_read_failed",
            error=type(exc).__name__,
            cause="question_read_failed",
            fix=FIXES["question_read_failed"],
        )
        return None


def _may_be_sent(ctx: AgentContext, question: str, facts: str) -> bool:
    """A question the model wrote after the guards ran passes the same checks, or it is not used: one short
    question, no amount, no cost talk, no certificate or size nobody named."""
    if not question.endswith(QUESTION_MARKS) or len(question) > MAX_CHARS or len(questions_in(question)) != 1:
        return False
    amounts, disclosure = PriceGuard.for_context(ctx, ()).violations(question)
    if amounts or disclosure:
        return False
    return not claims.unsupported(question, facts.lower()) and not specs.unsupported(question, facts)


__all__ = ["QuestionRead", "with_fresh_question", "without_closing_question", "without_questions"]
