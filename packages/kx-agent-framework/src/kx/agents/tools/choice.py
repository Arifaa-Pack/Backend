"""#380 (26 Dec, Hamthan): the AI never picks a product for the buyer.

Live test 23 Dec: the AI offered three containers and asked which one. The buyer wrote "999999999999 pieces",
and the AI went on with the first of the three (83120), as if they had chosen it. Now an item is saved only
when the buyer chose it: they wrote its number, it is on their enquiry list or the page they are looking at,
or it was the only one we offered; else the FAST model reads the chat once and says whether they chose it.
Whatever else they said (the quantity, the place, the date) is saved all the same, and the AI asks which one.
"""

from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import Sequence
from typing import Any, Final

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, Field

from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.runs import UsageMeter
from kx.core.causes import FIXES
from kx.core.contracts import RequirementPatch
from kx.core.logging import content, get_logger
from kx.core.units import COUNTED

log = get_logger(__name__)

READ_SECONDS: Final = 4.0
_NUMBER: Final = re.compile(r"\d{3,6}")  # "8325" in "8325-01", "AC-8325" and "8325 container"
# "1 unit is 400 pcs", "1,000 pieces", "500 ml" in our own message: a figure, not a product
_FIGURE: Final = re.compile(
    r"\d[\d,.]*\s*(?:pcs|pieces?|units?|rolls?|cartons?|kgs?|g|ml|cc|cm|mm|قطعة|وحدة)\b|\d{1,3}(?:,\d{3})+",
    re.IGNORECASE,
)
# 27 Dec: "1000 pieces" matched the packing in "83120-ARF-1X1000-PCS" and counted as the buyer's choice. How a
# unit is packed ("1*1000 PCS") and how many they want are no product numbers; a size ("750 ml") may be one
_PACKED: Final = re.compile(r"\d+(?:\.\d+)?\s*[x\u00d7*]\s*\d+(?:\.\d+)?", re.IGNORECASE)
_THOUSANDS: Final = re.compile(r"\d{1,3}(?:,\d{3})+")
_TURNS: Final = 6  # how much of the chat the reading sees
_ITEM: Final = re.compile(
    r"^- ([^;\n]+);[^\n]*item code (\S+)$", re.MULTILINE
)  # a line of `product_variants`
CHOICE_READ: Final = (
    "You read a chat between a sales assistant and a buyer. The assistant is about to save this product as "
    "the buyer's choice: {product}.{page} Set chosen=true only when the BUYER chose it: they named it, "
    "picked it from what we offered ('the first one', 'the bigger one', 'both'), agreed to it after we "
    "offered it, or described it so exactly that it can only be this one: a size of it that we have once, or "
    "'the plain one', 'standard', 'normal' for the item whose name adds nothing (no colour, no letter). Set "
    "chosen=false when they only "
    "said what they need it for, only gave a quantity, or we offered several and they did not say which."
)
ASK_WHICH: Final = (
    "The product {product} was NOT saved: the buyer has not chosen it. Never choose for them: tell them "
    "shortly which ones fit and ask which one they want (when only one fits, ask whether it is that one)."
)


class ProductChoice(BaseModel):
    """The FAST reading of a chat in which the buyer wrote no product number."""

    chosen: bool = Field(description="true only when the buyer chose exactly this product")


async def only_chosen(
    ctx: AgentContext, patch: RequirementPatch, state: Any
) -> tuple[RequirementPatch, str | None]:
    """The patch to save, and what the AI asks when it had picked the product itself. `state`: the graph's
    state (its messages are the chat, the buyer's latest message last)."""
    held = {x for r in ctx.deal.requirements for x in (r.product_sku, r.spec.get("website_product"))}
    if patch.product_sku is None or patch.product_sku in held:
        return patch, None  # nothing new: it is what they already have
    messages = state.get("messages", []) if isinstance(state, dict) else []
    if await _chosen(ctx, patch, messages):
        return patch, None
    name = patch.product_text or patch.product_sku
    log.info("tool.product_not_chosen", **content(product=name))
    own_words = patch.product_text if _is_said(patch.product_text, _said(messages)) else None
    kept = patch.model_copy(update={"product_sku": None, "product_text": own_words, "corrects": None})
    return kept, ASK_WHICH.format(product=name)


def nothing_left(patch: RequirementPatch) -> bool:
    """Only the product they had not chosen was in it."""
    return not patch.model_dump(exclude_none=True, exclude={"requirement_id", "same_deal", "corrects"})


async def _chosen(ctx: AgentContext, patch: RequirementPatch, messages: Sequence[BaseMessage]) -> bool:
    numbers = _product_numbers(f"{patch.product_sku} {patch.product_text or ''}")
    if numbers & (_product_numbers(_said(messages)) | _on_their_screen(ctx)):
        return True
    offered = _offered(messages)
    if numbers and numbers == numbers & offered and len(offered) == 1:
        return True  # we offered this one alone: "yes", "ok, 5 units"
    if ctx.specialist_model is None:  # no reading: refuse only what the chat itself shows
        return not (numbers & offered and len(offered) > 1)
    return await _read(ctx, patch, messages)


def _digits(text: str) -> str:
    """Arabic, Hindi or full-width digits as plain ones."""
    return "".join(str(unicodedata.digit(c, c)) if c.isdigit() else c for c in text)


def _numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(_digits(text)))


def _product_numbers(text: str) -> set[str]:
    """The numbers in a text without its packings and quantities."""
    return _numbers(_THOUSANDS.sub(" ", COUNTED.sub(" ", _PACKED.sub(" ", _digits(text)))))


def _said(messages: Sequence[BaseMessage]) -> str:
    return "\n".join(m.text for m in messages if isinstance(m, HumanMessage))


def _is_said(text: str | None, said: str) -> bool:
    words = {w for w in re.findall(r"\w+", (text or "").casefold()) if len(w) > 1}
    return bool(words) and words <= set(re.findall(r"\w+", said.casefold()))


def _offered(messages: Sequence[BaseMessage]) -> set[str]:
    """The product numbers in our last message to the buyer."""
    ours = next((m.text for m in reversed(messages) if isinstance(m, AIMessage) and m.text.strip()), "")
    return _numbers(_FIGURE.sub(" ", _digits(ours)))


def _on_their_screen(ctx: AgentContext) -> set[str]:
    if ctx.site is None:
        return set()
    seen = [ctx.site.product_id, ctx.site.quick_view_id, *ctx.site.enquiry_list]
    return _numbers(" ".join(i for i in seen if i))


def _called(ctx: AgentContext, sku: str, messages: Sequence[BaseMessage]) -> str:
    """The picked product by its name, with the items beside it. 30 Dec (live check): the reading saw only
    "34POT-01", so "standard round" was no choice of the plain round pot in four messages running, and the
    AI searched the catalogue again in each."""
    for m in reversed(messages):
        items = {code: name for name, code in _ITEM.findall(m.text)} if isinstance(m, ToolMessage) else {}
        if sku in items:
            others = ", ".join(name for code, name in items.items() if code != sku)
            beside = f"; this product also comes as: {others}" if others else ""
            return f"{items[sku]} (item {sku}{beside})"
    pages = ctx.manifest.products if ctx.manifest is not None else ()
    page = next((p for p in pages if p.id == sku), None)
    return f"(item {sku})" if page is None else f"{page.name}, {page.ref} (item {sku})"


async def _read(ctx: AgentContext, patch: RequirementPatch, messages: Sequence[BaseMessage]) -> bool:
    assert ctx.specialist_model is not None
    page = f" The visitor is on {ctx.site.summary()}." if ctx.site is not None else ""
    called = _called(ctx, patch.product_sku or "", messages)
    product = " ".join(x for x in (patch.product_text, called) if x)
    chat = [
        f"{'Buyer' if isinstance(m, HumanMessage) else 'Assistant'}: {m.text.strip()[:500]}"
        for m in messages
        if isinstance(m, HumanMessage | AIMessage) and m.text.strip()
    ][-_TURNS:]
    # 30 Dec (live check): "standard round" was the answer on the website; on Telegram the AI saved the plain
    # round pot, and it was refused because this chat did not show the choice
    earlier = [f"Earlier: {x}" for x in (ctx.other_channels, ctx.summary) if x]
    try:
        async with asyncio.timeout(READ_SECONDS):
            read = await ctx.specialist_model.structured(ProductChoice).ainvoke(
                [
                    SystemMessage(CHOICE_READ.format(product=product, page=page)),
                    HumanMessage("\n".join((*earlier, *chat))),
                ],
                {"callbacks": [UsageMeter(ctx.log)], "run_name": "product_choice_read"},
            )
        return ProductChoice.model_validate(read).chosen
    except Exception as exc:  # one more question to the buyer is better than the wrong product
        log.warning(
            "tool.product_choice_read_failed",
            error=type(exc).__name__,
            cause="product_choice_read_failed",
            fix=FIXES["product_choice_read_failed"],
        )
        return False
