"""#368 (26 Dec, Hamthan): a new quantity or delivery date once the buyer has our quotation.

"No new revision on every mention: one new revision, after the customer confirms it in the chat." The deal
graph reads most of these itself (`graphs/deal.py`); a conversation role that saves one with
`update_requirement` follows the same rule here. The CRM decides (`CrmGateway.change_order`); the tool only
tells the AI what to say.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Final, Literal

from langchain_core.messages import AIMessage, BaseMessage

from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext
from kx.core.contracts import (
    DealContext,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    RequirementPatch,
    RequirementView,
)
from kx.core.logging import get_logger
from kx.core.money import CENT, UNIT_PRICE_PLACES, q
from kx.core.units import measure_word

log = get_logger(__name__)
Counted = Literal["unit", "piece", "kg", "roll", "carton"]  # what a quantity the buyer gave counts
_COUNTED: Final[dict[Counted, frozenset[str]]] = {  # how `RequirementPatch.unit` says it
    "unit": frozenset({"unit", "units"}),
    "piece": frozenset({"pcs", "pc", "piece", "pieces"}),
    "kg": frozenset({"kg", "kgs"}),
    "roll": frozenset({"roll", "rolls"}),
    "carton": frozenset({"carton", "cartons"}),
}
_FIGURE: Final = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
_READ_LATELY: Final = 3  # our last messages in which the buyer can have read a question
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


@dataclass(frozen=True, slots=True)
class _Line:
    """How one quotation line counts: `per` pieces in its unit (1: `measure` itself, a piece, a kg or a
    roll), and the enquiry line it was quoted from."""

    per: int
    measure: str
    want: RequirementView | None

    def kg_of(self, rolls: Decimal) -> Decimal | None:
        """What so many rolls of foil weigh, from the enquiry's own figures ("50 rolls, 75 kg")."""
        want = self.want
        if self.measure != "kg" or want is None or measure_word(want.unit) != "kg":
            return None
        return q(rolls * want.quantity / want.units, CENT) if want.quantity and want.units else None

    def per_kg(self, price: Decimal) -> Decimal | None:
        """A price per roll as a price per kg."""
        if self.kg_of(Decimal(1)) is None or self.want is None:
            return None
        return q(price * (self.want.units or 0) / (self.want.quantity or 1), UNIT_PRICE_PLACES)


def _line(deal: DealContext, line_no: int | None) -> _Line:
    """The line a message is about; none named: the only one, else what all of them have in common."""
    lines = deal.latest_quote.lines if deal.latest_quote is not None else deal.requirements
    number = 1 if line_no is None and len(lines) == 1 else line_no
    if number is None or not 1 <= number <= len(lines):
        measures = {measure_word(ln.unit) for ln in lines}
        return _Line(pieces_per_unit(deal, None), measures.pop() if len(measures) == 1 else "", None)
    line = lines[number - 1]
    want = deal.requirements[number - 1] if len(lines) == len(deal.requirements) else None
    return _Line(line.pieces_per_unit or 1, measure_word(line.unit), want)


def rolls_of(deal: DealContext, line_no: int | None) -> Decimal | None:
    """The rolls behind a line quoted in kg, when the enquiry counted them (#363)."""
    line = _line(deal, line_no)
    return line.want.units if line.want is not None and line.kg_of(Decimal(1)) is not None else None


def in_line_units(
    deal: DealContext, line_no: int | None, quantity: Decimal, counted: Counted | None
) -> Decimal | None:
    """The buyer's quantity as the quotation line counts it: pieces become the units that hold them (#362),
    rolls of foil the kg they weigh (#363), cartons the units in them. None: our figures do not say what one
    roll or carton holds, so nobody guesses it (27 Dec: "60 rolls" was taken as 60 kg)."""
    line = _line(deal, line_no)
    if counted is None:
        return quantity
    if counted == "carton":
        held = line.want.carton_units if line.want is not None else None
        if held is None:
            return None
        quantity, counted = quantity * held, "roll" if line.measure == "kg" else "unit"
    if line.per > 1:
        if counted == "kg":
            return None
        return quantity if counted == "unit" else whole_units(quantity, line.per)
    if line.measure == "kg":  # 27 Dec: foil is sold by the kg only, so its "unit" is a kg
        return quantity if counted in ("kg", "unit") else line.kg_of(quantity)
    if counted == "kg":
        return None
    if counted == "unit" and line.want is not None:  # quoted in pieces before the units standard
        return quantity * (line.want.pieces_per_unit or 1)
    return quantity


def in_line_price(deal: DealContext, price: Decimal, per: Counted | None) -> Decimal | None:
    """The price the buyer named, for what the quotation line prices: a price per piece x its pieces, a price
    per roll of foil as one per kg. None: our figures do not say it."""
    line = _line(deal, None)
    if per in (None, "unit"):
        return price
    if line.measure == "kg" and line.per <= 1:
        return price if per == "kg" else line.per_kg(price)
    return None if per == "kg" else price * line.per


def figures(text: str) -> set[Decimal]:
    """The numbers written in a text ("60,000" is one)."""
    return {Decimal(m.group().replace(",", "")) for m in _FIGURE.finditer(text)}


def read_back_heard(change: str | None, before: Sequence[BaseMessage]) -> bool:
    """One of our last messages carries every new figure of the change that waits for the buyer's yes.
    `before`: the chat before their latest message; only what reached them is in it. 27 Dec: a reply that came
    too late left them with a safe line, and asking the same thing again counted as their yes."""
    if not change:
        return False
    said = [figures(m.text) for m in before if isinstance(m, AIMessage)][-_READ_LATELY:]
    return any(all(_said_in(part, numbers) for part in change.split("; ")) for numbers in said)


def _said_in(part: str, numbers: set[Decimal]) -> bool:
    """ "120 units (60,000 pcs) of 8325 instead of 100 units ...": 120 or 60,000; a date: its day."""
    new = part.split(" instead of ", 1)[0].split(" of ", 1)[0]
    if new == part:  # "delivery by 20 January 2027"
        new = new.removeprefix("delivery by ").split(" ", 1)[0]
    return bool(figures(new) & numbers)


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
    """The quantity the AI saves, in the quotation line's own units (`in_line_units`)."""
    if patch.units is not None:
        return in_line_units(deal, line_no, patch.units, "unit")
    assert patch.quantity is not None
    word = (patch.unit or "").casefold()
    counted = next((c for c, words in _COUNTED.items() if word in words), None)
    return in_line_units(deal, line_no, patch.quantity, counted)


def _ask_in_ours(deal: DealContext, line_no: int) -> str:
    line = _line(deal, line_no)
    ours = "units" if line.per > 1 else {"piece": "pieces", "roll": "rolls"}.get(line.measure, line.measure)
    return (
        f"not saved: our quotation counts this product in {ours}, and our figures do not say what one roll "
        f"or carton of it holds. Ask the buyer how many {ours} they need, then save that"
    )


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


async def change_quotation(
    ctx: AgentContext, patch: RequirementPatch, words: str, before: Sequence[BaseMessage] = ()
) -> str | None:
    """What the AI does next with a new quantity or date for the quotation the buyer has, or None when this
    is no such change (nothing sent yet, another product, only other details): the tool saves it as usual.
    `before`: the chat before the buyer's latest message."""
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
    quantity = _line_quantity(deal, patch, line_no) if line_no is not None and asks_quantity else None
    if quantity is None and line_no is not None and asks_quantity:
        ctx.log.ask_again = True
        return _ask_in_ours(deal, line_no)
    key = str(ctx.deal_id)
    saved = ctx.log.order_changes.get(key)
    so_far = (
        OrderChange(first_mention=not read_back_heard(deal.pending_change, before))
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
    ctx.log.read_back = result.text if result.kind == "ask" else None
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
