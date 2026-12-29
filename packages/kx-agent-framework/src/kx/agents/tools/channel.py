"""Only the buyer's own words change where we write to them (28 Dec, Hamthan, fix.md 46).

One channel per buyer, for all their deals, and the latest word counts. The AI passes every detail it has
with each save, the channel too, so an older chat could bring back a choice the buyer had left behind. A save
that would change a channel they chose is therefore checked: the FAST model reads their latest message once
and says whether they choose one there (no word list, #301).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, Final

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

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


__all__ = ["CHANNEL_READ", "ChannelChoice", "channel_said", "only_their_choice"]
