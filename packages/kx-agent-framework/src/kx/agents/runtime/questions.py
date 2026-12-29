"""The question at the end of a reply is checked before the buyer reads it (28 Dec, Hamthan, fix.md 14, 29).

"A follow-up question only when it is relevant to the conversation." The AI writes its question from the facts
(`deal_facts`), and still asked for a city it had, for "units" of foil, or whether the pots are needed "in
batches". A question that asks for something the order still needs stays as it is (`next_step.needed`); every
other one is read once by the FAST model. What we know already, what we just asked and what the buyer never
raised goes, and the next thing the order needs is asked instead, in our own fixed words, or nothing. A buyer
who is saying goodbye is asked nothing (#309: the AI reads that, no word list).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from typing import Final, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kx.agents.llm.service import ModelRouter
from kx.agents.roles.registry import ModelTier, Phrase
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import (
    QUESTION_MARKS,
    SENTENCE_END,
    Needed,
    alike,
    detail_of,
    likeness,
    questions_in,
    to_ask,
    without_last_emojis,
)
from kx.agents.runtime.order_summary import in_words
from kx.agents.runtime.runs import UsageMeter
from kx.core.causes import FIXES
from kx.core.contracts import DealContext
from kx.core.logging import content, get_logger
from kx.core.visible_text import pieces

log = get_logger(__name__)

SAME: Final = 0.9  # word for word the same question: no model needed to see it
_REPEATS: Final = 0.6  # two sentences of ours share so many words that the second one says the first again
_FIGURES: Final = re.compile(r"\d+")
_NOT_KG: Final = re.compile(r"\b(?:units?|rolls?|pieces?|pcs)\b", re.IGNORECASE)
_KG: Final = re.compile(r"\bkgs?\b|\bkilos?\b", re.IGNORECASE)
READ_SECONDS: Final = 4.0  # the buyer is waiting: a slower reading keeps the reply as it is
SPOKEN: Final = frozenset({"web_voice", "phone"})  # no extra model call while the buyer listens
_BUYER_CHARS: Final = 600
_REPLY_CHARS: Final = 900

Verdict = Literal["closing", "known", "needed", "repeated", "helps", "not_raised"]
QUESTION_READ: Final = (
    "You check ONE question of a sales assistant to a buyer, before it is sent. The assistant asks only what "
    "the order still needs, or what helps the buyer with something they raised themselves.\n"
    "KNOWN ABOUT THE ORDER AND THE BUYER: {known}.\n"
    "STILL OPEN FOR THE ORDER: {open}.\n"
    "THE ASSISTANT'S LAST QUESTIONS: {asked}.\n"
    "THE CHAT BEFORE THIS MESSAGE, oldest first:\n{chat}\n\n"
    "Give the FIRST verdict that fits the question:\n"
    "- closing: with this message the buyer ends the conversation for now (thanks, a goodbye, nothing more "
    "needed at the moment), so nothing should be asked.\n"
    "- known: what we know, or what the buyer wrote, already answers it; or it counts aluminium foil or "
    "another product sold in kg in units, rolls or pieces.\n"
    "- needed: it asks for something that is still open for the order, also when we asked for it before and "
    "the buyer did not answer.\n"
    "- repeated: the last questions asked the same thing, also in other words. Confirming another quantity, "
    "date or detail than before is not a repetition.\n"
    "- helps: the buyer is still choosing a product or a size and this helps them choose; or they raised "
    "this very point; or it checks what they just said; or it offers the matching lid of the container they "
    "just chose; or it asks whether to do something they want.\n"
    "- not_raised: everything else, such as a split delivery, a sample, their business, how they will use a "
    "product they have chosen, how much they use in a week, or another product they may need."
)
_KEEP: Final = frozenset({"needed", "helps"})
_ASK_NOTHING: Final = frozenset({"closing", "known"})  # our own next question then stays away too

TEAM_READ: Final = (
    'Our reply to a buyer leaves something to our team: "{promise}". Read the chat and the buyer\'s last '
    "message, in any language.\n"
    "asked=true when that message holds a question, a wish or a problem of theirs which our reply leaves to "
    "our team.\n"
    "asked=false when it only answers our own question ('per day 5 kg I guess'), gives a detail of their "
    "order, agrees, thanks us or chats, or when our sentence is about something they did not ask for "
    "(certificates, when they asked for a size): our team has nothing to answer then.\n"
    "THE CHAT BEFORE IT, oldest first:\n{chat}"
)


class QuestionRead(BaseModel):
    """The one FAST reading of a question we want to ask."""

    verdict: Verdict = Field(description="The first verdict of the list that fits the question")


class TeamRead(BaseModel):
    """28 Dec (fix.md 7): is there really something for our team to answer?"""

    asked: bool = Field(description="true: the buyer's message leaves our team something to answer")


def without_closing_question(text: str) -> str:
    """The reply without its closing question sentence, when it has other sentences: another question (a
    contact in doubt, the contact check, where to send an answer) is then its one question."""
    head = without_last_emojis(text)
    said = [p for p in SENTENCE_END.split(head) if p.strip()]
    if len(said) > 1 and said[-1].rstrip().endswith(QUESTION_MARKS):
        return head[: head.rfind(said[-1])].rstrip()
    return text.rstrip()


def without_repeats(reply: str, line: str) -> str:
    """The reply without the sentences that say `line`, a sentence of ours beside it, once more. 30 Dec (live
    check): "Noted, Sophina: 60 kg instead of 40 kg. Noted, Sophina: 60 kg instead of 40 kg.", though the
    model is told that the line is there."""
    ours = [p for p in pieces(line) if p.strip()]
    return "".join(p for p in pieces(reply) if not any(likeness(p, o) >= _REPEATS for o in ours)).strip()


def without_questions(text: str) -> str:
    """The reply without any question of its own: the system asks this turn's one question in fixed words."""
    kept = [p for p in pieces(text) if not without_last_emojis(p).endswith(QUESTION_MARKS)]
    return "".join(kept).strip()


async def right_question(  # noqa: PLR0917 - the reply with everything it is judged by
    models: ModelRouter,
    ctx: AgentContext,
    deal: DealContext,
    buyer_text: str,
    reply: str,
    open_: Sequence[Needed],
    *,
    summary: str | None = None,
) -> tuple[str, str | None]:
    """The reply with the question it may ask, and the question the system asks after it (None: nothing
    more). `deal`: as it is now; `open_`: what the order still needs. `summary`: the question of the order
    summary, when that waits for the buyer's yes: it comes when nothing else is asked, and the caller shows
    the whole summary with it."""
    asks = questions_in(reply)
    if not asks:
        ours = _ours(open_, deal, ctx.asked_lately, ctx.asked_twice)
        question = summary if ours is None else ours.question
        if question is None:
            return reply, None
        verdict = await _read(models, ctx, deal, _said_now(buyer_text, reply, question), open_)
        return reply, None if verdict in _ASK_NOTHING else question
    question = asks[-1]
    if (in_kg := _foil_in_kg(question, open_)) is not None:
        return _without(reply, question), in_kg.question
    verdict = await _verdict(models, ctx, deal, buyer_text, reply, question, open_)
    if verdict in _KEEP:
        return reply, None
    ours = _ours(open_, deal, (*ctx.asked_lately, question), (*ctx.asked_twice, question))
    instead = None if verdict == "closing" else summary if ours is None else ours.question
    head = _without(reply, question)
    log.info("turn.question_replaced", verdict=verdict, **content(question=question, instead=instead))
    if not head and instead is None:  # the reply was only that question: never go quiet
        return reply, None
    return head, instead


def _ours(
    open_: Sequence[Needed], deal: DealContext, lately: Sequence[str], twice: Sequence[str]
) -> Needed | None:
    """The question the system would ask. 29 Dec (live check): "do you have a bottle for vodka?" went to our
    team, and the same reply went on with "Which of our products are you looking for?": while our team owes
    the buyer an answer, that one is not ours to ask (the AI may still help them choose)."""
    team_owes = any(q.answer is None for q in deal.team_questions)
    return to_ask([n for n in open_ if not (team_owes and n.phrase is Phrase.NEXT_PRODUCT)], lately, twice)


async def _verdict(  # noqa: PLR0917
    models: ModelRouter,
    ctx: AgentContext,
    deal: DealContext,
    buyer_text: str,
    reply: str,
    question: str,
    open_: Sequence[Needed],
) -> Verdict:
    """What our own checks see for sure, else the reading."""
    detail = detail_of(question)
    still_open = any(detail is n.detail or alike(question, n.question) for n in open_)
    pressing = any(alike(question, q) for q in ctx.asked_twice)
    if still_open and not pressing:
        return "needed"
    choosing = any(n.phrase is Phrase.NEXT_PRODUCT for n in open_)
    if choosing and not any(alike(question, q) for q in ctx.asked_lately):
        return "helps"  # no product yet: a new question helps to find it
    word_for_word = _word_for_word(question, ctx.asked_lately)
    if ctx.channel in SPOKEN:
        return "repeated" if word_for_word else "helps"
    read = await _read(models, ctx, deal, _said_now(buyer_text, reply, question), open_)
    if read is None:  # a failed reading keeps the AI's question, but never the very same one
        return "repeated" if word_for_word else "helps"
    return "repeated" if read == "needed" and pressing else read


def _foil_in_kg(question: str, open_: Sequence[Needed]) -> Needed | None:
    """27 Dec: foil is counted in kg only; "How many units of foil?" becomes our own question in kg."""
    weighed = next((n for n in open_ if n.phrase is Phrase.NEXT_QUANTITY_KG), None)
    if weighed is None or detail_of(question) is not Phrase.NEXT_QUANTITY:
        return None
    return weighed if _NOT_KG.search(question) and not _KG.search(question) else None


def _word_for_word(question: str, asked: Sequence[str]) -> bool:
    """The very question we asked before ("... change it to 25 units?" after "... to 20 units?" is not)."""
    said = _FIGURES.findall(question)
    return any(likeness(question, a) >= SAME and _FIGURES.findall(a) == said for a in asked)


def _without(reply: str, question: str) -> str:
    """The reply without this one question."""
    at = reply.rfind(question)
    head, rest = reply[:at].rstrip(), reply[at + len(question) :]
    joint = "\n" if rest.startswith("\n") else " "
    return f"{head}{joint}{rest.strip()}".strip()


def _said_now(buyer_text: str, reply: str, question: str) -> str:
    return (
        f"Buyer: {buyer_text.strip()[:_BUYER_CHARS]}\nOur reply: {reply.strip()[:_REPLY_CHARS]}\n"
        f"The question to check: {question}"
    )


async def _read(
    models: ModelRouter, ctx: AgentContext, deal: DealContext, said_now: str, open_: Sequence[Needed]
) -> Verdict | None:
    """One FAST reading; None when it fails or takes too long."""
    prompt = QUESTION_READ.format(
        known=known_facts(deal),
        open="; ".join(n.words for n in open_) or "nothing",
        asked=" | ".join(ctx.asked_lately) or "none",
        chat=ctx.chat_so_far or "(nothing yet)",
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
        verdict = QuestionRead.model_validate(read).verdict
    except Exception as exc:  # the buyer still gets a reply
        log.warning(
            "turn.question_read_failed",
            error=type(exc).__name__,
            cause="question_read_failed",
            fix=FIXES["question_read_failed"],
        )
        return None
    log.info("turn.question_read", verdict=verdict)
    return verdict


def known_facts(deal: DealContext) -> str:
    """What we know, in words, for a reading: the order as it is discussed now and what we have of the
    buyer, never a price and never a contact detail itself."""
    out = [in_words(deal.order, prices=False)] if deal.order is not None else []
    out += [f"they use it for {r.application}" for r in deal.requirements if r.application]
    contact = deal.contact
    have = [
        words
        for words, known in (
            ("name", contact.guest or bool(contact.name)),
            ("phone number", contact.guest or contact.has_phone),
            ("email address", contact.guest or contact.has_email),
        )
        if known
    ]
    if have:
        out.append(f"we have their {', '.join(have)}")
    if contact.preferred_channel:
        out.append(f"the quotation goes to {contact.preferred_channel}")
    return "; ".join(out) or "nothing yet"


async def buyer_asked(models: ModelRouter, ctx: AgentContext, buyer_text: str, promise: str) -> bool:
    """28 Dec (fix.md 7: "per day 5kg ig", the answer to our own question, became a request for our team):
    whether the buyer's message really leaves our team something to answer. A failed reading, and a call,
    count as a question: nobody's question gets lost."""
    if ctx.channel in SPOKEN:
        return True
    prompt = TEAM_READ.format(promise=promise[:300], chat=ctx.chat_so_far or "(nothing yet)")
    try:
        async with asyncio.timeout(READ_SECONDS):
            read = await (
                models.for_tier(ModelTier.FAST)
                .structured(TeamRead)
                .ainvoke(
                    [SystemMessage(prompt), HumanMessage(buyer_text.strip()[:_BUYER_CHARS])],
                    {"callbacks": [UsageMeter(ctx.log)], "run_name": "team_read"},
                )
            )
        asked = TeamRead.model_validate(read).asked
    except Exception as exc:
        log.warning(
            "turn.team_read_failed",
            error=type(exc).__name__,
            cause="team_read_failed",
            fix=FIXES["team_read_failed"],
        )
        return True
    log.info("turn.team_read", asked=asked)
    return asked


__all__ = [
    "QuestionRead",
    "TeamRead",
    "buyer_asked",
    "known_facts",
    "right_question",
    "without_closing_question",
    "without_questions",
]
