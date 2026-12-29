"""What our own system did with a save, told to the AI in the same answer (28 Dec, Hamthan, fix.md 45).

The CRM moves a deal to Qualified at the save that completes it, and prepares its quotation. The AI does not
ask for that any more: it hears here that everything is on file and where the quotation goes, which of the
buyer's other enquiries the same detail completed (a name belongs to all of them), and what the rest wait for.
It only reports an order that cannot be completed (`price_by_hand`): nobody else can read that in a chat.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from langchain.tools import ToolRuntime, tool

from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import (
    BEFORE_QUOTE,
    WEBSITE_CHANNELS,
    channel_chosen,
    missing_words,
    quote_destination,
)
from kx.agents.tools.site import describe_variants
from kx.core.contracts import DealContext, DealStage, OtherDeal

# live check, 27 Dec: "Your enquiry is qualified ... Will it be collected, or delivered?" Our own word is
# not in this answer, so it cannot reach the buyer
_COMPLETE: Final = (
    "Everything needed is on file: do not ask again for the product, the quantity, the place, the date, or "
    "whether they collect it or we deliver it."
)
# live test 2 Dec (Claude): with the product and quantity known but the exact catalogue item not matched, the
# AI asked the buyer for "a photo or a link"; the item is ours to match (or the salesperson's), never theirs
_OUR_JOB: Final = (
    "Which exact catalogue item it is stays open, and that is our job, never the buyer's: take it from the "
    "items below, or from product_variants (find_products gives the product id), and save it with "
    "update_requirement, product_sku = its item code. Only when none of them fits, or the sales team prices "
    "it, call price_by_hand once the other details are in: our salesperson matches and prices it. Never ask "
    "the buyer for a code, a photo or a link."
)
# WP-H2 (live website test, 15 Dec): the visitor gave a phone and an email, never chose, and read "our team
# will send it on WhatsApp"; another heard "our team will contact you" before giving any channel at all
ASK_CHANNEL_FIRST: Final = (
    "Not passed on yet: no channel is saved for the quotation. When the visitor left the choice to us "
    "('whatever is easier', 'WhatsApp or email'), do not ask: save email as preferred_channel when we have "
    "their email, else WhatsApp, tell them in a few words which one it is, and call this tool again. "
    "Otherwise ask ONE short question first: would they like it on WhatsApp, by email or on Telegram? Save "
    "their answer with set_contact (preferred_channel, with their number or email, and the matching opt-in "
    "when they agree; for Telegram call offer_telegram_link), then call this tool again. Until then never "
    "say that our team will send, contact, call, email or message them."
)


# ---------------------------------------------------------------- after a save
def _stages(deal: DealContext) -> dict[str, DealStage]:
    return {deal.number: deal.stage, **{o.number: o.stage for o in deal.other_open_deals}}


def what_it_started(ctx: AgentContext, before: DealContext, *, new_too: bool = True) -> str:
    """The enquiries this save completed. `before`: the deal as it was; `ctx.deal` is as it is now.
    `new_too=False`: an enquiry we did not see before may be an old one of a buyer we only now recognised."""
    was = _stages(before)
    unseen = DealStage.NEW if new_too else None
    moved = {
        n
        for n, s in _stages(ctx.deal).items()
        if s is DealStage.QUALIFIED and was.get(n, unseen) is DealStage.NEW
    }
    if not moved:
        return ""
    ctx.log.quote_requested = True
    others = ctx.deal.other_open_deals
    here = ctx.deal.number in moved
    said = [_prepared(ctx)] if here else []
    if done := [o for o in others if o.number in moved]:
        said.append(_others_done(ctx, done, too=here))
    if here and (waiting := [o for o in others if o.stage is DealStage.NEW and o.missing]):
        said.append(_others_waiting(waiting))
    return " ".join(said)


def _prepared(ctx: AgentContext) -> str:
    where = quote_destination(ctx.deal.contact, ctx.channel)
    return (
        f"{_COMPLETE} Our team prepares and reviews the quotation now, and then it goes out {where}. Tell "
        "the buyer that in a few words. If they asked for it by email as well, call quote_by_email_too: only "
        "then may you say it also goes by email. If they want it on a different channel instead, save that "
        "with set_contact preferred_channel."
    )


def _others_done(ctx: AgentContext, done: Iterable[OtherDeal], *, too: bool) -> str:
    """19 Dec final live test (run 2): a buyer asked for two products in one chat and "please prepare the
    quotations"; the other order, complete in the CRM, stayed NEW and no reference was told."""
    names = "; ".join(f"{o.number} ({o.products})" for o in done)
    how = "with each enquiry reference ID and its product." if ctx.past_opening else "naming the products."
    first = "The buyer's other enquiries are" if too else "With this, the buyer's other enquiries are"
    return (
        f"{first} complete as well, and their quotations are being prepared too: {names}. Tell the buyer so, "
        f"once, {how}"
    )


def _others_waiting(waiting: Iterable[OtherDeal]) -> str:
    each = "; ".join(f"{o.number} ({o.products}): still needs {missing_words(o.missing)}" for o in waiting)
    return (
        f"Their other enquiries still need details: {each}. Ask about them next, one question at a time "
        "(switch_deal with the number before you save anything for one). A delivery place or date that is "
        "the same for all is one question: save it with all_enquiries true."
    )


async def items_to_match(ctx: AgentContext) -> str:
    """What to do about a line without its exact catalogue item, with the items of its website product looked
    up already (27 Dec: one round of the model less before the quotation). "" when every line has one."""
    if ctx.deal.stage not in BEFORE_QUOTE or "product_details" not in ctx.deal.missing_fields:
        return ""
    found = []
    open_lines = [r for r in ctx.deal.requirements if r.product_sku is None and r.spec.get("website_product")]
    for r in open_lines[:3]:
        product = str(r.spec["website_product"])
        items = describe_variants(await ctx.gateway.product_variants(product, deal_id=ctx.deal_id))
        found.append(f"Line {r.requirement_id}, product_variants of {product}:\n{items}")
    return "\n".join((_OUR_JOB, *found))


# ---------------------------------------------------------------- an order that cannot be completed
@tool
async def price_by_hand(why: str, runtime: ToolRuntime[AgentContext]) -> str:
    """Report an order that cannot be completed in this chat, so that our salesperson prices it by hand: a
    custom product or one of which product_variants has no item that fits, or a detail the buyer clearly will
    not give after you asked for it. why: that reason in one short English sentence for our salesperson ("a
    40 cm tray, not in our catalogue"; "does not want to say when they need it"). Save first what the buyer
    does tell you. Never for a complete order: our system prepares its quotation by itself, without a
    tool."""
    ctx = runtime.context
    before = ctx.deal
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    if ctx.deal.stage not in BEFORE_QUOTE:
        return (
            "not passed on: this enquiry has its quotation already. What you may not decide goes to our "
            "salesperson with raise_change_request."
        )
    if ctx.channel in WEBSITE_CHANNELS and not channel_chosen(ctx.deal) and not ctx.asked_channel:
        return ASK_CHANNEL_FIRST  # moving it sends the Requirement Summary to the buyer at once (§8.2)
    result = await ctx.gateway.price_by_hand(ctx.deal_id, why.strip(), ctx.spec.role)
    if not result.qualified:
        return (
            f"not passed on yet: our salesperson cannot answer without {missing_words(result.missing_fields)}"
            ". Ask for it first, one question at a time."
        )
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    if not result.missing_fields:
        return what_it_started(ctx, before) or (
            "nothing to report: the order is complete and our team prepares its quotation already. Do not "
            "say it again if the buyer knows."
        )
    ctx.log.quote_requested = True
    ctx.log.no_question = True  # 30 Dec (live check): "no date needed! ... By when do you need it?"
    where = quote_destination(ctx.deal.contact, ctx.channel)
    return (
        f"passed on: our salesperson prepares this quotation by hand, and then it goes out {where}. Tell the "
        "buyer so in a few words; promise no price and no time. Our salesperson sees what is missing "
        f"({missing_words(result.missing_fields)}): never press the buyer for what they did not want to "
        "give, and ask nothing now."
    )


__all__ = ["ASK_CHANNEL_FIRST", "items_to_match", "price_by_hand", "what_it_started"]
