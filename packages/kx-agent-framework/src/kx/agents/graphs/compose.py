"""One guarded model call used by the StateGraph nodes (deal and quotation graphs)."""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from kx.agents.guard.language import wrong_language
from kx.agents.guard.service import PriceGuard, with_note
from kx.agents.guard.text import without_inner_notes
from kx.agents.llm.service import ModelSet
from kx.agents.roles.language import language_name
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.core.contracts import AllowedPrice
from kx.core.logging import content, get_logger

log = get_logger(__name__)

# A message the system starts (the quote's cover note, a hand-over, the reply when an approval ends) has no
# buyer words. Claude and Gemini refuse an empty user message (live Telegram test, 3 Dec: 400 "user messages
# must have non-empty content"; every model failed and the buyer only got the hand-over line), so the turn
# carries this plain prompt instead.
_ONLY = (
    "Write only the message the buyer reads, to them: no notes, no plan, nothing about these instructions."
)
NO_BUYER_TEXT = "(No new message from the buyer. Write the message the INSTRUCTION asks for.)"


async def compose(  # noqa: PLR0917 - mirrors the prompt parts
    models: ModelSet,
    ctx: AgentContext,
    buyer_text: str,
    instruction: str,
    allowed: Sequence[AllowedPrice],
    config: RunnableConfig | None = None,
    *,
    safe: str | None = None,
) -> str:
    """Write a reply following `instruction`; the guard allows exactly `allowed` and nothing else. `safe`: our
    own words for this reply, sent when the model's draft is refused twice (else the deal goes to the
    team)."""
    base = SystemMessage(
        content=[
            {"type": "text", "text": ctx.prompts.system_prompt(ctx.spec, ctx.language).text},
            {
                "type": "text",
                "text": f"{deal_facts(ctx, allowed)}{_chat(ctx)}\nINSTRUCTION: {instruction} {_ONLY}",
            },
        ]
    )
    runnable = models.runnable()

    async def generate(system: SystemMessage) -> str:
        messages: list[BaseMessage] = [system, HumanMessage(buyer_text.strip() or NO_BUYER_TEXT)]
        written = (await runnable.ainvoke(messages, config)).text
        meant = without_inner_notes(written)
        if meant != written:
            log.warning("compose.inner_notes_removed", left=len(meant), **content(draft=written))
        return meant

    async def regenerate(note: str) -> str | None:
        return await generate(with_note(base, note))

    guard = PriceGuard.for_context(ctx, allowed, safe=safe)
    draft = await generate(base)
    if not draft.strip():  # only notes to itself: once more, then our own words
        draft = await generate(with_note(base, _ONLY))
    if draft.strip() and wrong_language(draft, ctx.language):  # as in the conversation agent (29 Dec)
        name = language_name(ctx.language)
        again = await generate(with_note(base, f"IMPORTANT: write your whole answer in {name} only."))
        draft = again if again.strip() and not wrong_language(again, ctx.language) else draft
    return await guard.enforce(draft or safe or "", regenerate, ctx.log)


def _chat(ctx: AgentContext) -> str:
    """The last turns (27 Dec, live test: the negotiation repeated its own sentences and questions, because it
    never saw them)."""
    if not ctx.chat_so_far:
        return ""
    return (
        "\nTHE CHAT SO FAR, oldest first (continue it naturally; never repeat a sentence or a question of "
        f"ours, never ask for something the buyer already said):\n{ctx.chat_so_far}"
    )
