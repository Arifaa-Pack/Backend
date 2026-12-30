"""What the buyer changes once they have our quotation, and how its lines count.

28 Dec (Hamthan, fix.md 28): "if the buyer changes any field, the AI updates it and shows the full summary
again." The deal graph reads most changes itself (`graphs/deal.py`); a conversation role saves one with
`update_requirement`, another product too, and it follows the same rule here (it replaces #368, a yes / no
question about the change alone). The CRM decides what the change means (`CrmGateway.change_order`); the
system writes the summary under the reply, and the tool only tells the AI what to say above it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from typing import Final, Literal

from pydantic import TypeAdapter

from kx.agents.roles.registry import Phrase
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import at_our_factory
from kx.agents.runtime.order_summary import Summary, new_values
from kx.core.contracts import (
    Changed,
    DealContext,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    OrderLineView,
    QuoteLineView,
    RequirementPatch,
    RequirementView,
)
from kx.core.errors import RuleViolation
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
# what `change_order` saves; everything else of the line is saved as usual
_OF_THE_ORDER: Final[dict[str, None]] = dict.fromkeys(
    ("quantity", "unit", "units", "needed_by", "delivery_city", "delivery_country", "delivery_terms")
)
_NOT_THE_PRODUCT: Final[dict[str, None]] = dict.fromkeys(("product_sku", "product_text", "corrects"))
_CHANGES: Final = TypeAdapter(tuple[Changed, ...])


def _lines(deal: DealContext) -> Sequence[OrderLineView | QuoteLineView | RequirementView]:
    """What a quantity or price of the buyer is about: the order as it is discussed now, else our quotation,
    else the enquiry."""
    if deal.order is not None and deal.order.kind == "final" and deal.order.lines:
        return deal.order.lines
    return deal.latest_quote.lines if deal.latest_quote is not None else deal.requirements


def packs(deal: DealContext) -> list[int]:
    """The pieces in one unit of each line of the order (1: counted in pieces or kg)."""
    return [ln.pieces_per_unit or 1 for ln in _lines(deal)]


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
    lines = _lines(deal)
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


def in_line_price(
    deal: DealContext, price: Decimal, per: Counted | None, line_no: int | None = None
) -> Decimal | None:
    """The price the buyer named, for what the quotation line prices: a price per piece x its pieces, a price
    per roll of foil as one per kg. None: our figures do not say it. `line_no`: the line it is for. 29 Dec:
    without it "0.08 per piece for the containers" beside lids of another pack was judged as AED 0.08 for a
    unit of 1,000; when nobody knows the line yet, the figure waits as it was written."""
    line = _line(deal, line_no)
    if per in (None, "unit"):
        return price
    if line.measure == "kg" and line.per <= 1:
        return price if per == "kg" else line.per_kg(price)
    return None if per == "kg" else price * line.per


def quotation_out(deal: DealContext) -> bool:
    """The buyer has our quotation (or its revision waits) and it is still being discussed."""
    if deal.agreement == "locked":
        return False
    return deal.stage is DealStage.NEGOTIATION or (
        deal.stage is DealStage.QUOTATION
        and (deal.latest_quote is not None or deal.revision_waiting is not None)
    )


def as_meant(ctx: AgentContext, patch: RequirementPatch) -> RequirementPatch:
    """28 Dec (fix.md 42): a place to send it to means that we deliver, and who collects needs no city. Only
    "Ajman", where our factory is, can mean both: that is asked once."""
    if patch.delivery_terms == "collect":
        return patch.model_copy(update={"delivery_city": None, "delivery_country": None})
    if patch.delivery_city is None or patch.delivery_terms is not None:
        return patch
    if at_our_factory(patch.delivery_city) and Phrase.NEXT_AJMAN not in ctx.asked_once:
        return patch
    return patch.model_copy(update={"delivery_terms": "deliver"})


def _line_no(deal: DealContext, patch: RequirementPatch) -> int | None:
    """Which line of this deal the change is about, counted from 1; None = not said, or another product."""
    sku = (patch.product_sku or "").casefold()
    for n, line in enumerate(deal.requirements, start=1):
        if patch.requirement_id == line.requirement_id:
            return n
        if patch.requirement_id is None and sku and sku == (line.product_sku or "").casefold():
            return n
    names_product = bool(patch.requirement_id or patch.product_sku or patch.product_text)
    return 1 if len(deal.requirements) == 1 and (patch.corrects or not names_product) else None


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
    many = {"piece": "pieces", "roll": "rolls", "unit": "units"}
    ours = "units" if line.per > 1 else many.get(line.measure, line.measure)
    return (
        f"not saved: our quotation counts this product in {ours}, and our figures do not say what one roll "
        f"or carton of it holds. Ask the buyer how many {ours} they need, then save that"
    )


def _change(
    deal: DealContext, patch: RequirementPatch, line_no: int | None, quantity: Decimal | None, *, sure: bool
) -> OrderChange:
    named = line_no is not None and quantity is not None and len(deal.requirements) > 1
    return OrderChange(
        quantity=None if named else quantity,
        lines=(LineQuantity(line_no=line_no or 1, quantity=quantity),) if named and quantity else (),
        needed_by=patch.needed_by,
        city=patch.delivery_city,
        country=patch.delivery_country,
        collect=None if patch.delivery_terms is None else patch.delivery_terms == "collect",
        product_sku=patch.product_sku if patch.corrects else None,
        product_line=line_no if patch.corrects else None,
        confirmed=sure,
    )


async def change_quotation(
    ctx: AgentContext, patch: RequirementPatch, words: str, *, sure: bool = False
) -> str | None:
    """What the AI does next with a change to the quotation the buyer has (a quantity, a date, the place, how
    they get it, another product instead), or None when this is no such change (nothing sent yet, a product
    they want as well, only other details): the tool saves it as usual. `sure`: they clearly asked to change
    an order they had confirmed."""
    deal = ctx.deal
    closed = deal.agreement == "locked" or deal.stage is DealStage.READY_TO_CLOSE
    if not (closed or quotation_out(deal)):
        return None
    line_no = _line_no(deal, patch)
    if line_no is None and not patch.corrects and (patch.product_sku or patch.product_text):
        return None  # a product they want as well: its own enquiry (open_new_deal)
    if patch.corrects and patch.product_sku is None:
        return (
            "not saved: find the exact item first (product_variants), then save it with its product_sku and "
            "corrects true. When no item fits, call raise_change_request with type product"
        )
    counts = patch.quantity is not None or patch.units is not None
    if line_no is None and (counts or patch.corrects):
        ctx.log.ask_again = True
        return "not saved: ask the buyer which product they mean, then pass its requirement_id"
    if patch.corrects and patch.quantity is not None:  # their pieces fill the units of the new product
        result = await _save(ctx, _change(deal, patch, line_no, None, sure=sure), words)
        if result.kind in _ASKS:
            return _next_step(ctx, result)
        _in_this_turn(ctx, result.changed)
        patch, deal = patch.model_copy(update=_NOT_THE_PRODUCT), ctx.deal
    quantity = _line_quantity(deal, patch, line_no) if counts and line_no is not None else None
    if quantity is None and counts and line_no is not None:
        ctx.log.ask_again = True
        return _ask_in_ours(deal, line_no)
    change = _change(deal, patch, line_no, quantity, sure=sure)
    if change == OrderChange(confirmed=sure):
        return None
    await _save_the_rest(ctx, patch)
    return _next_step(ctx, await _save(ctx, change, words))


async def _save(ctx: AgentContext, change: OrderChange, words: str) -> OrderChangeResult:
    result = await ctx.gateway.change_order(ctx.deal_id, change, words, ctx.spec.role)
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    log.info("tool.quotation_change", outcome=result.kind)
    return result


async def _save_the_rest(ctx: AgentContext, patch: RequirementPatch) -> None:
    """What they told us beside it (what they pack in it ...)."""
    rest = patch.model_copy(update=_OF_THE_ORDER | (_NOT_THE_PRODUCT if patch.corrects else {}))
    if not rest.model_dump(exclude_none=True, exclude={"requirement_id", "product_sku", "product_text"}):
        return
    try:
        await ctx.gateway.update_requirement(ctx.deal_id, rest, ctx.spec.role)
    except RuleViolation as exc:  # the change itself is saved all the same
        log.info("tool.detail_not_saved", reason=exc.extra.get("reason"))


def _in_this_turn(ctx: AgentContext, changed: Sequence[Changed]) -> tuple[Changed, ...]:
    """Everything the buyer's message changed on this order so far: the AI saves one line per call (live
    check, 27 Dec: of "15 units for both" only the line saved last was said)."""
    key = str(ctx.deal_id)
    saved = _CHANGES.validate_json(ctx.log.order_changes.get(key, "[]"))
    by_field = {(c.field, c.line_no): c for c in saved}
    for c in changed:
        first = by_field.get((c.field, c.line_no))
        by_field[c.field, c.line_no] = c if first is None else c.model_copy(update={"was": first.was})
    ctx.log.order_changes[key] = _CHANGES.dump_json(tuple(by_field.values())).decode()
    return tuple(by_field.values())


def _next_step(ctx: AgentContext, result: OrderChangeResult) -> str:
    log_, key, order = ctx.log, str(ctx.deal_id), ctx.deal.order
    if result.kind == "same" and key in log_.order_change_told:  # saved twice in one turn
        return log_.order_change_told[key]
    summary = Summary.of(ctx.prompts, ctx.language, ctx.deal, ctx.channel)
    if result.kind in ("bad_date", "which_line", "locked"):
        log_.ask_again = True  # its question needs an answer
        return _ASKS[result.kind].format(text=result.text)
    if result.kind == "same":
        return f"nothing to change: their order already says this ({result.text}). Tell the buyer so"
    changes = _in_this_turn(ctx, result.changed)
    log_.order_values = new_values(changes)
    if result.kind == "summary" and order is not None and order.complete:
        log_.show_order, log_.order_line = "confirm", summary.changed(changes, order)
        told = _SUMMARY_BELOW.format(line=log_.order_line)
    else:
        log_.show_order = None
        log_.order_line = summary.told(result.model_copy(update={"changed": changes}), ctx.deal)
        told = f"saved; tell the buyer exactly: {log_.order_line} State no price and promise nothing else."
    log_.order_change_told[key] = told
    return told


_SUMMARY_BELOW: Final = (
    "saved. Our system shows the buyer the whole order under your reply and asks for their yes. After the "
    "answer to anything else they asked, write ONE short line that names exactly what changed, with every "
    "new "
    'value as it is written here: "{line}" List nothing, state no price and no total, ask nothing, and never '
    "say that a quotation is being prepared or sent: it waits for their yes."
)
_ASKS: Final[dict[str, str]] = {
    "bad_date": "not saved: {text} has already passed. Ask the buyer once by which date they need it",
    "which_line": "not saved: ask the buyer in one short question which product they mean: {text}. Then pass "
    "its requirement_id",
    "locked": "not changed: the buyer confirmed this order already ({text}) and our salesperson has it. Say "
    "that it stands as they confirmed it, and ask ONE clear yes / no question: whether you should change it "
    "to exactly what they mention. After their yes save it again with sure true. State no price",
}
