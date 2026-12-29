"""26 Dec (Hamthan): saving what the buyer wants, one enquiry per product.

* #371: several products named together are saved at once, each as its own enquiry;
* #372: after a save the AI gets the CRM's own figures ("3 units (1,200 pcs)"), so it never works one out;
* #373: a date that has passed, or cartons nobody can count, never cost the rest of the save: the AI asks
  once;
* #374: to the buyer the number is their "enquiry reference ID", never an order number ("it really confuses
  the users"), and there is none to tell before a product is saved (#367); 27 Dec: not in the first replies
  of a chat either (`AgentContext.reference_due`).
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Final

from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import line_figures, line_name, unit_words
from kx.agents.tools.saved import items_to_match, what_it_started
from kx.agents.tools.site import num
from kx.core.contracts import DealContext, DealStage, RequirementPatch, RequirementView
from kx.core.dates import full_date
from kx.core.errors import DomainError, RuleViolation
from kx.core.logging import get_logger

log = get_logger(__name__)

MAX_PRODUCTS: Final = 12  # one message; a longer list goes in a second call
NOT_QUOTED: Final = frozenset({DealStage.NEW, DealStage.QUALIFIED})
SAY_FIGURES: Final = "Say exactly these figures, never a sum of your own."
_PIECES: Final = frozenset({"pcs", "pc", "piece", "pieces"})
_ROLLS: Final = frozenset({"roll", "rolls"})
# 27 Dec (Hamthan: foil in kg only; live check: "15 rolls noted" while the exact foil was still open)
_SOLD_IN_KG: Final = (  # 28 Dec (fix.md 43): cling film is sold by the kg like foil
    " If this is aluminium foil or cling film: we sell it by weight. Never say rolls to the buyer; say so in "
    "a few words and make how many kg they need your one question."
)
# what the CRM refuses without costing the rest: the fields left out, and what the AI asks instead
_LEFT_OUT: Final[dict[str, tuple[str, ...]]] = {
    "past_date": ("needed_by",),
    "carton_unknown": ("quantity", "unit", "units"),
}
_SHARED: Final = ("delivery_country", "delivery_city", "needed_by", "delivery_terms")
_ONLY_WHERE: Final = {"requirement_id", "same_deal", "corrects"}  # say which line, not what to save on it


def product_named(deal: DealContext) -> bool:
    """#367: an enquiry exists for the buyer once it names a product."""
    return any(r.product_sku or r.product_text for r in deal.requirements)


def line_words(line: RequirementView) -> str:
    """ "8325 container: 3 units (1,200 pcs)": one line as it is on file now, ready to be said; without a
    quantity, how the item is counted (28 Dec, fix.md 43)."""
    figures = line_figures(line) or ", ".join(x for x in ("no quantity yet", unit_words(line)) if x)
    if line.quantity is not None and line.product_sku is None:
        figures += " (as the buyer said it)"  # counted in the item's units once the item is matched
    return f"{line_name(line) or 'a product'}: {figures}"


def refusal(exc: RuleViolation) -> str | None:
    """What the AI does next when the CRM refused a save; None when it is nothing the AI can act on."""
    reason = exc.extra.get("reason")
    if reason == "which_line":
        if (line := exc.extra.get("requirement_id")) is not None:  # 4 Dec: several open deals
            return (
                f"not saved: {exc.detail}. If the buyer means this enquiry's product, call "
                f"update_requirement again with requirement_id {line}; if they mean a product of another "
                "enquiry (other_open_deals), call switch_deal with its number first; if you cannot tell, ask "
                "the buyer one short question"
            )
        return "not saved: ask the buyer which product this is for, then save it with its requirement_id"
    if reason == "no_product":  # 28 Dec (fix.md 47): "Quantity: 200 pcs" with no product was saved
        return (
            "not saved: this enquiry has no product yet, so nobody would know what this is for. When the "
            "buyer named the product earlier in this conversation, save both together now: "
            "update_requirement with product_text in their own words and what they just said. When it is "
            "about a product of another of their enquiries (other_open_deals), call switch_deal with its "
            "number first. Otherwise ask one short question: which product is it for?"
        )
    if reason == "other_deal":  # 4 Dec: the product already has its own deal
        return (
            f"not saved: this product is already on the buyer's enquiry {exc.extra.get('deal_number')}. "
            "Call switch_deal with that number, then save it there"
        )
    if reason == "new_product":  # #115 (one deal per product), #370 (26 Dec: a correction)
        return (
            "not saved: this is another product than the one on this enquiry. If the buyer corrects it (they "
            "want one product and now name the right one), call update_requirement again with its "
            "requirement_id and corrects true. If they want it as well, call open_new_deal, even when they "
            "ask to keep the two together; only the matching lid of a product here is saved with same_deal "
            "true and no requirement_id. When you cannot tell a correction from a second product, ask the "
            "buyer one short question"
        )
    if reason == "other_item":  # 30 Dec (live check): the lid was saved for "8325 container"
        return (
            f"not saved: {exc.detail}. Save the line again with that item code, and never add a product the "
            "buyer did not ask for; a lid they do ask for goes beside it with same_deal true"
        )
    if reason == "quote_sent":  # #370: the buyer has our quotation for the first product
        return (
            "not saved: the buyer already has our quotation, so another product is for our salesperson: call "
            "raise_change_request with type product and the buyer's own words"
        )
    return None


def _question(exc: RuleViolation, patch: RequirementPatch) -> str:
    if exc.extra.get("reason") == "past_date":
        return (
            f"The delivery date was not saved ({exc.detail}): tell the buyer it has passed and ask once "
            "which date they mean."
        )
    cartons = f"{num(patch.quantity)} cartons" if patch.quantity is not None else "cartons"
    what = patch.product_text or "this product"
    return (
        f"The quantity ({cartons}) was not saved: we have no carton size on file for {what}. "
        f"{_count_question(patch.quantity, exc)}; never guess what a carton holds."
    )


def _count_question(cartons: Decimal | None, exc: RuleViolation) -> str:
    """27 Dec (live check: "5 cartons" of an item sold in units of 1,000 pieces): a yes / no question with the
    figures is easier to answer than "how many units?", which the buyer has just answered."""
    per = exc.extra.get("pieces_per_unit")
    if exc.extra.get("unit") == "kg":
        return "Ask once how many kg they need"
    if isinstance(per, int) and per > 1 and cartons is not None and cartons == cartons.to_integral_value():
        return f"Ask once whether they mean {num(cartons)} units ({num(cartons * per)} pcs)"
    return "Ask once how many units or pieces they need"


async def keep_the_rest(
    ctx: AgentContext, save: Callable[[RequirementPatch], Awaitable[uuid.UUID]], patch: RequirementPatch
) -> tuple[uuid.UUID | None, tuple[str, ...]]:
    """#372 / #373: save `patch`; a past date or cartons nobody can count are left out, and the AI is told
    what to ask, once. Returns the deal it was saved on (None: nothing else was said) and those questions."""
    questions: list[str] = []
    while True:
        try:
            return await save(patch), tuple(questions)
        except RuleViolation as exc:
            fields = _LEFT_OUT.get(str(exc.extra.get("reason")), ())
            if not any(getattr(patch, f) is not None for f in fields):
                raise
            questions.append(_question(exc, patch))
            ctx.log.ask_again = True  # the buyer answered, and the answer cannot be used
            patch = patch.model_copy(update=dict.fromkeys(fields))
            if not patch.model_dump(exclude_none=True, exclude=_ONLY_WHERE):
                return None, tuple(questions)


async def _save_on(ctx: AgentContext, deal_id: uuid.UUID, patch: RequirementPatch) -> uuid.UUID:
    await ctx.gateway.update_requirement(deal_id, patch, ctx.spec.role)
    return deal_id


# ---------------------------------------------------------------- one product
async def save_line(ctx: AgentContext, patch: RequirementPatch, *, all_enquiries: bool = False) -> str:
    """Save on the enquiry the conversation is on, and tell the AI what is on file now."""
    before = ctx.deal
    saved, questions = await keep_the_rest(ctx, partial(_save_on, ctx, ctx.deal_id), patch)
    if saved is None:
        return " ".join(("not saved.", *questions))
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    text = _on_file(before, ctx.deal, patch)
    if product_named(ctx.deal) and not product_named(before):  # 19 Dec, #374: the buyer hears it once
        text += (
            f" This is the buyer's enquiry {ctx.deal.number}: tell them this enquiry reference ID with the "
            "product in one short phrase, once."
            if ctx.reference_due
            else " Do not give an enquiry reference ID yet; it is too early in the chat."
        )
    if all_enquiries and (others := await _same_for_all(ctx, patch, questions)):
        text += f" Also saved on their other enquiries: {', '.join(others)}. Never ask it again for them."
        ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    return "\n".join(x for x in (" ".join((text, *questions)), await went_on(ctx, before)) if x)


async def went_on(ctx: AgentContext, before: DealContext) -> str:
    """What our system did with the save (`what_it_started`), or what the AI has to match before it can."""
    if started := what_it_started(ctx, before):
        return started
    touched = _changed(before, ctx.deal)
    only_that = tuple(ctx.deal.missing_fields) == ("product_details",)
    return await items_to_match(ctx) if only_that or any(r.product_sku is None for r in touched) else ""


def _on_file(before: DealContext, after: DealContext, patch: RequirementPatch) -> str:
    """The lines this save changed, as the CRM counts them now."""
    changed = _changed(before, after)
    text = "saved." if not changed else f"saved. On file now: {'; '.join(line_words(r) for r in changed)}."
    if (day := _new_date(before, after)) is not None:  # 28 Dec (fix.md 31): 9 January was "next Saturday"
        text += f' Needed by {full_date(day)}: say the date in full, never "next Saturday".'
    if any((r.unit or "").casefold() in _ROLLS for r in changed):
        text += _SOLD_IN_KG
    elif any(r.quantity is not None for r in changed):
        text += f" {SAY_FIGURES}"
    if len(changed) == 1 and _rounded_up(patch, changed[0]):
        text += " We sell whole units, so the part unit was rounded up: say so in a few words."
    return text


def _changed(before: DealContext, after: DealContext) -> list[RequirementView]:
    was = {r.requirement_id: r for r in before.requirements}
    return [
        r
        for r in after.requirements
        if (old := was.get(r.requirement_id)) is None
        or (old.product_sku, old.product_text, old.quantity, old.unit, old.units)
        != (r.product_sku, r.product_text, r.quantity, r.unit, r.units)
    ]


def _new_date(before: DealContext, after: DealContext) -> date | None:
    known = {r.needed_by for r in before.requirements}
    return next((r.needed_by for r in after.requirements if r.needed_by not in known), None)


def _rounded_up(patch: RequirementPatch, line: RequirementView) -> bool:
    """#362: 5.5 units are quoted as 6, and 1,100 pieces of 400 as 3 units: the buyer is told why."""
    if line.units is None or line.unit == "kg":
        return False
    if patch.units is not None:
        return patch.units != line.units
    in_pieces = patch.quantity is not None and (patch.unit or "").casefold() in _PIECES
    return in_pieces and patch.quantity != line.quantity


async def _same_for_all(ctx: AgentContext, patch: RequirementPatch, questions: Sequence[str]) -> list[str]:
    """#371: a delivery place, date or way that is the same for all the products a buyer named, on their other
    enquiries that have no quotation yet, so it is asked once, not once per product."""
    shared = patch.model_dump(include=set(_SHARED), exclude_none=True)
    if questions:  # the date had passed: it is on no enquiry
        shared.pop("needed_by", None)
    if not shared:
        return []
    done: list[str] = []
    for other in ctx.deal.other_open_deals:
        if other.stage not in NOT_QUOTED:
            continue
        try:
            other_id = await ctx.gateway.other_deal(ctx.deal_id, other.number)
            for line in (await ctx.gateway.deal_context(other_id)).requirements:
                await _save_on(ctx, other_id, RequirementPatch(requirement_id=line.requirement_id, **shared))
        except DomainError as exc:  # this enquiry is saved already: the AI only hears which others are
            log.info("tool.same_for_all_refused", deal_number=other.number, reason=type(exc).__name__)
            continue
        done.append(other.number)
    return done


# ---------------------------------------------------------------- several products at once
async def _place(
    ctx: AgentContext, last: uuid.UUID, known: frozenset[str], patch: RequirementPatch
) -> uuid.UUID:
    """Save one of several products: the matching lid beside the product before it, the first product on the
    enquiry the buyer is on when that has none, any other on its own (new or existing) enquiry."""
    if patch.same_deal:
        return await _save_on(ctx, last, patch)
    if patch.requirement_id is not None or not product_named(ctx.deal):
        return await _save_on(ctx, ctx.deal_id, patch)
    opened = await ctx.gateway.open_deal(ctx.deal_id, patch, ctx.spec.role)
    deal = await ctx.gateway.deal_context(opened)
    if (opened == ctx.deal_id or deal.number in known) and deal.stage in NOT_QUOTED:
        return await _save_on(ctx, opened, patch)  # the product had its enquiry: its new details go there
    return opened


async def save_all(ctx: AgentContext, products: Sequence[RequirementPatch]) -> str:
    """#371 (26 Dec): before, only the first of several products named together was saved, the others were
    forgotten or landed on one deal. The conversation stays on the enquiry it was on."""
    before = ctx.deal
    known = {d.number: d.stage for d in ctx.deal.other_open_deals}
    last = ctx.deal_id
    saved: dict[uuid.UUID, None] = {}  # in the buyer's order
    open_points: list[str] = []
    for patch in products[:MAX_PRODUCTS]:
        name = patch.product_text or patch.product_sku or "a product"
        try:
            target, questions = await keep_the_rest(ctx, partial(_place, ctx, last, frozenset(known)), patch)
        except DomainError as exc:  # one product refused never costs the others
            why = refusal(exc) if isinstance(exc, RuleViolation) else None
            open_points.append(f"{name}: {why or f'not saved: {exc.detail}'}.")
            continue
        open_points.extend(questions)
        if target is None:
            continue
        last = target
        saved[target] = None
        if target == ctx.deal_id:
            ctx.deal = await ctx.gateway.deal_context(target)
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    lines, unknown = [], []
    for deal_id in saved:
        deal = await ctx.gateway.deal_context(deal_id)
        words = "; ".join(line_words(r) for r in deal.requirements)
        if deal.stage not in NOT_QUOTED:
            open_points.append(
                f"{words} already has its quotation on enquiry {deal.number}: nothing was changed there. If "
                "the buyer changes it, call switch_deal with that number first."
            )
            continue
        lines.append(f"- {deal.number}: {words}")
        unknown += [r.product_text or r.product_sku for r in deal.requirements if r.quantity is None]
    log.info("tool.products_saved", named=len(products), enquiries=len(lines), open_points=len(open_points))
    text = _all_saved(ctx, lines, [u for u in unknown if u], open_points, len(products))
    return "\n".join(x for x in (text, what_it_started(ctx, before)) if x)


def _all_saved(
    ctx: AgentContext, lines: Sequence[str], unknown: Sequence[str], open_points: Sequence[str], named: int
) -> str:
    if not lines:
        return " ".join(("nothing was saved.", *open_points))
    # 27 Dec: the reference IDs only after the first messages of a chat
    what = (
        "the product, its quantity and its enquiry reference ID"
        if ctx.past_opening
        else "the product and its quantity (keep the enquiry reference IDs for later in the chat)"
    )
    text = (
        "saved, each product as its own enquiry (its enquiry reference ID first):\n"
        + "\n".join(lines)
        + f"\nTell the buyer this as one short list: {what}. {SAY_FIGURES}"
    )
    if unknown:
        text += f" No quantity yet for {', '.join(unknown)}: ask for it."
    if open_points:
        text += " " + " ".join(open_points)
    if named > MAX_PRODUCTS:
        text += f" Only the first {MAX_PRODUCTS} products were saved: call save_products again with the rest."
    return (
        f"{text} Then ask ONE short question about what is still unclear or missing; none when nothing is. "
        f"You are still on enquiry {ctx.deal.number}: call switch_deal before you save anything about "
        "another one."
    )
