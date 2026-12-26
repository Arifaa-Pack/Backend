"""#368 (26 Dec, Hamthan): a new quantity or delivery date once the buyer has our quotation.

"No new revision on every mention: one new revision, after the customer confirms it in the chat." The deal
graph reads most of these itself (`graphs/deal.py`); a conversation role that saves one with
`update_requirement` follows the same rule here. The CRM decides (`CrmGateway.change_order`); the tool only
tells the AI what to say.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal
from typing import Final

from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext
from kx.core.contracts import (
    DealContext,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    RequirementPatch,
)
from kx.core.logging import get_logger

log = get_logger(__name__)
_PIECES: Final = frozenset({"pcs", "pc", "piece", "pieces"})  # how `RequirementPatch.unit` says pieces
_MOVED: Final[dict[str, None]] = {"quantity": None, "unit": None, "units": None, "needed_by": None}


def packs(deal: DealContext) -> list[int]:
    """The pieces in one unit of each quotation line (1: counted in pieces or kg). While a revised quotation
    waits, the deal's own lines say it."""
    lines = deal.latest_quote.lines if deal.latest_quote is not None else deal.requirements
    return [ln.pieces_per_unit or 1 for ln in lines]


def pieces_per_unit(deal: DealContext, line_no: int | None) -> int:
    """The pieces in one unit of the line a message is about; no line named: what every line has in common,
    else 1 (the unit is not clear)."""
    sizes = packs(deal)
    if line_no is not None and 1 <= line_no <= len(sizes):
        return sizes[line_no - 1]
    return sizes[0] if len(set(sizes)) == 1 else 1


def whole_units(quantity: Decimal, per: int) -> Decimal:
    """Pieces become the whole units that hold them, rounded up as the CRM counts them (#362)."""
    return quantity if per <= 1 else (quantity / per).to_integral_value(rounding=ROUND_CEILING)


def quotation_out(deal: DealContext) -> bool:
    """The buyer has our quotation (or its revision waits) and it is still being discussed."""
    if deal.agreement == "locked":
        return False
    return deal.stage is DealStage.NEGOTIATION or (
        deal.stage is DealStage.QUOTATION
        and (deal.latest_quote is not None or deal.revision_waiting is not None)
    )


def _line_no(deal: DealContext, patch: RequirementPatch) -> int | None:
    """Which line of this deal the change is about, counted from 1; None = not said, or another product."""
    sku = (patch.product_sku or "").casefold()
    for n, line in enumerate(deal.requirements, start=1):
        if patch.requirement_id == line.requirement_id:
            return n
        if patch.requirement_id is None and sku and sku == (line.product_sku or "").casefold():
            return n
    names_product = bool(patch.requirement_id or patch.product_sku or patch.product_text)
    return 1 if len(deal.requirements) == 1 and not names_product else None


def _line_quantity(deal: DealContext, patch: RequirementPatch, line_no: int) -> Decimal | None:
    """The quantity in the quotation line's own units (#362): pieces become the whole units that hold them,
    rounded up as the CRM counts them; a line quoted in pieces before keeps pieces."""
    per = pieces_per_unit(deal, line_no)
    if patch.units is not None:
        return patch.units if per > 1 else patch.units * (deal.requirements[line_no - 1].pieces_per_unit or 1)
    if patch.quantity is None or (patch.unit or "").casefold() not in _PIECES:
        return patch.quantity
    return whole_units(patch.quantity, per)


def _added(
    so_far: OrderChange, line_no: int | None, quantity: Decimal | None, patch: RequirementPatch
) -> OrderChange:
    """Everything the buyer's message changes so far: the AI saves one line per call, and one yes answers
    for all of them (live check, 27 Dec: of "15 units for both" only the line saved last was revised)."""
    lines = {c.line_no: c for c in so_far.lines}
    if line_no is not None and quantity is not None:
        lines[line_no] = LineQuantity(line_no=line_no, quantity=quantity)
    return OrderChange(
        quantity=quantity if line_no is None and quantity is not None else so_far.quantity,
        lines=tuple(lines[n] for n in sorted(lines)),
        needed_by=patch.needed_by or so_far.needed_by,
        first_mention=so_far.first_mention,
    )


async def change_quotation(ctx: AgentContext, patch: RequirementPatch, words: str) -> str | None:
    """What the AI does next with a new quantity or date for the quotation the buyer has, or None when this
    is no such change (nothing sent yet, another product, only other details): the tool saves it as usual."""
    deal = ctx.deal
    if patch.corrects or (patch.quantity is None and patch.units is None and patch.needed_by is None):
        return None  # #370: a corrected product is refused by the CRM once the quotation went out
    if deal.agreement == "locked" or deal.stage is DealStage.READY_TO_CLOSE:
        return (
            "not saved: the buyer confirmed this order and our salesperson has it. Pass the change on with "
            "raise_change_request, in the buyer's own words, and promise nothing"
        )
    if not quotation_out(deal):
        return None
    line_no = _line_no(deal, patch)
    asks_quantity = patch.quantity is not None or patch.units is not None
    if line_no is None and (patch.product_sku or patch.product_text):
        return None  # another product: its own order (open_new_deal)
    if line_no is None and asks_quantity:
        ctx.log.ask_again = True
        return "not saved: ask the buyer which product the quantity is for, then pass its requirement_id"
    quantity = _line_quantity(deal, patch, line_no) if line_no is not None else None
    key = str(ctx.deal_id)
    saved = ctx.log.order_changes.get(key)
    so_far = (
        OrderChange(first_mention=deal.pending_change is None)
        if saved is None
        else OrderChange.model_validate_json(saved)
    )
    change = _added(so_far, line_no if len(deal.requirements) > 1 else None, quantity, patch)
    if saved == change.model_dump_json():  # saved twice in one turn
        return ctx.log.order_change_told.get(key) or "the same change is being saved: follow that answer"
    ctx.log.order_changes[key] = change.model_dump_json()
    result = await ctx.gateway.change_order(ctx.deal_id, change, words, ctx.spec.role)
    rest = patch.model_copy(update=_MOVED)
    if rest.model_dump(exclude_none=True, exclude={"requirement_id", "product_sku", "product_text"}):
        await ctx.gateway.update_requirement(ctx.deal_id, rest, ctx.spec.role)
    log.info("tool.quotation_change", outcome=result.kind)
    ctx.log.ask_again = result.kind in ("ask", "bad_date")  # its question needs an answer
    ctx.log.order_change_told[key] = _next_step(ctx, result)
    return ctx.log.order_change_told[key]


def _next_step(ctx: AgentContext, result: OrderChangeResult) -> str:
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    if result.kind == "revision":
        fixed = ctx.prompts.phrase(Phrase.REVISED_QUOTE, ctx.language).format(name=name)
        return f"noted on one revised quotation; tell the buyer exactly: {fixed} State no price."
    if result.kind == "person":
        fixed = ctx.prompts.phrase(Phrase.CHANGE_REQUEST, ctx.language).format(
            name=name, hours=ctx.deal.change_request_hours
        )
        return f"passed to our salesperson; tell the buyer exactly: {fixed} Promise nothing else."
    if result.kind == "bad_date":
        return f"not saved: {result.text} has already passed. Ask the buyer once by which date they need it"
    if result.kind == "same":
        return f"nothing to change: the quotation already says this ({result.text}). Tell the buyer so"
    return (
        f"not changed yet, the buyer has our quotation: read exactly this change back ({result.text}) and "
        "ask one short yes / no question: whether we should revise the quotation with it. State no price and "
        "promise no date; do not save it again until they answer"
    )
