"""Only the buyer's own words change where we write to them (28 Dec, Hamthan, fix.md 46).

One channel per buyer, for all their deals, and the latest word counts. The AI passes every detail it has
with each save, the channel too, so an older chat could bring back a choice the buyer had left behind. A save
that would change a channel they chose is therefore checked: the FAST model reads their latest message once
and says whether they choose one there (no word list, #301).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, Final, Literal

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kx.agents.llm.service import ModelSet
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import SENT_ON, WEBSITE_CHANNELS
from kx.agents.runtime.runs import UsageMeter
from kx.core.causes import FIXES
from kx.core.contracts import ContactPatch, ContactView
from kx.core.logging import get_logger

log = get_logger(__name__)

READ_SECONDS: Final = 4.0
_TURNS: Final = 4  # our question and their answer, with what led to it
_NAMES: Final = {"whatsapp": "WhatsApp", "email": "Email", "telegram": "Telegram"}
CHANNEL_READ: Final = (
    "You read a chat between a sales assistant and a buyer. Until now we write to this buyer {now}; the "
    "assistant is about to write to them {new} instead. Set chosen=true only when the buyer's LAST message "
    "says, in any words or language, that they want to hear from us {new} from now on, also as the short "
    "answer to our question. Set chosen=false when that message says nothing about it, only gives a name, a "
    "number or an address, says no to it, or asks for a copy {new} as well."
)


# 30 Dec (live check): "email me at ravi@..." and "ravi@..." after "WhatsApp, email or Telegram?" were now and
# then noted as an address only: the deal waited in New for a channel the buyer had already chosen
ANSWER_READ: Final = (
    "You read where a buyer wants our quotation and our messages. {asked} This chat is {here}. Answer with "
    "the channel the buyer's message below chooses, in any words or language.\n"
    "- When we asked where to send it, an email address alone means email and a phone number alone means "
    "WhatsApp.\n"
    "- this_chat: they want it here, where they are writing now.\n"
    "- none: the message does not say where. An address or a number they only introduce themselves with, "
    "without our question, chooses nothing, and neither does the address of somebody else."
)


class ChannelAnswer(BaseModel):
    """The FAST reading of the first choice of a channel."""

    channel: Literal["whatsapp", "email", "telegram", "this_chat", "none"] = Field(
        description="where the message says our quotation should go; none when it does not say"
    )


async def first_choice(model: ModelSet, ctx: AgentContext, question: str | None, text: str) -> str | None:
    """The channel this message chooses, for a buyer who has not chosen one yet; None: none, or the reading
    failed (the AI may still save it with its tool)."""
    asked = f'We just asked: "{question}"' if question else "We have not asked where to send them."
    here = f"on {_NAMES[ctx.channel]}" if ctx.channel in _NAMES else "on our website"
    try:
        async with asyncio.timeout(READ_SECONDS):
            read = await model.structured(ChannelAnswer).ainvoke(
                [SystemMessage(ANSWER_READ.format(asked=asked, here=here)), HumanMessage(text.strip()[:500])],
                {"callbacks": [UsageMeter(ctx.log)], "run_name": "channel_answer_read"},
            )
        chosen = ChannelAnswer.model_validate(read).channel
    except Exception as exc:
        log.warning(
            "turn.channel_answer_read_failed",
            error=type(exc).__name__,
            cause="channel_choice_read_failed",
            fix=FIXES["channel_choice_read_failed"],
        )
        return None
    log.info("turn.channel_answer_read", chosen=chosen, asked=question is not None)
    if chosen == "this_chat":
        return ctx.channel if ctx.channel in _NAMES else None
    return None if chosen == "none" else chosen


class ChannelChoice(BaseModel):
    """The FAST reading of the buyer's latest message."""

    chosen: bool = Field(description="true only when the buyer's last message chooses this channel")


async def only_their_choice(ctx: AgentContext, contact: ContactPatch, state: Any) -> ContactPatch:
    """The details to save, without a new channel the buyer does not ask for in this message. `state`: the
    graph's state (the chat, their latest message last)."""
    new, now = contact.preferred_channel, ctx.deal.contact.preferred_channel
    if new is None or now is None or new == now or ctx.specialist_model is None:
        return contact
    messages = state.get("messages", []) if isinstance(state, dict) else []
    if await _chosen(ctx, messages, new=new, now=now):
        return contact
    log.info("tool.channel_not_chosen", kept=now, sent=new)
    return contact.model_copy(update={"preferred_channel": None})


async def _chosen(ctx: AgentContext, messages: Sequence[BaseMessage], *, new: str, now: str) -> bool:
    assert ctx.specialist_model is not None
    chat = [
        f"{'Buyer' if isinstance(m, HumanMessage) else 'Assistant'}: {m.text.strip()[:500]}"
        for m in messages
        if isinstance(m, HumanMessage | AIMessage) and m.text.strip()
    ][-_TURNS:]
    prompt = CHANNEL_READ.format(new=_on(new), now=_on(now))
    try:
        async with asyncio.timeout(READ_SECONDS):
            read = await ctx.specialist_model.structured(ChannelChoice).ainvoke(
                [SystemMessage(prompt), HumanMessage("\n".join(chat))],
                {"callbacks": [UsageMeter(ctx.log)], "run_name": "channel_choice_read"},
            )
        return ChannelChoice.model_validate(read).chosen
    except Exception as exc:  # the AI read the choice itself: a buyer who asked for a change must get it
        log.warning(
            "tool.channel_choice_read_failed",
            error=type(exc).__name__,
            cause="channel_choice_read_failed",
            fix=FIXES["channel_choice_read_failed"],
        )
        return True


def _on(channel: str) -> str:
    return SENT_ON.get(channel, f"by {channel}")


def channel_said(ctx: AgentContext, before: ContactView, now: ContactView) -> str:
    """What the AI says about a channel chosen with this save, once ("Email it is. We will use email for all
    your enquiries."). A website chat on a saved buyer's enquiry decides nothing, so it hears nothing."""
    where = now.preferred_channel
    if now.guest or where not in SENT_ON or where == before.preferred_channel:
        return ""
    several = before.preferred_channel is not None or bool(ctx.deal.other_open_deals)
    everything = ", for all their enquiries" if several else ""
    said = (
        f" From now on we write to them {SENT_ON[where]}{everything}: say so once, in a few warm words "
        f'("{_NAMES[where]} it is!").'
    )
    if where == "telegram" and ctx.channel in WEBSITE_CHANNELS and now.quote_channel != "telegram":
        said += " Give them the link for it with offer_telegram_link."
    return said


__all__ = [
    "CHANNEL_READ",
    "ChannelAnswer",
    "ChannelChoice",
    "channel_said",
    "first_choice",
    "only_their_choice",
]
