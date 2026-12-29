"""What ONE buyer message means once they have our quotation (#247, #301): the reading of the deal graph.

One model call on the SMART tier (#326) reads the message with the conversation's history: the intent (a
counter-offer, an agreement in any wording, an overview, a question, a change, a refusal, a closing or
anything else), the figures, date and place the buyer named, the payment part, and whether it only chases a
request our team is deciding. No word list decides what a buyer means.

The model decides nothing and never counts: what it read is checked here against the buyer's own words, and
turned into the quotation's own units and money with exact figures (`Reading`).

28 Dec (Hamthan, fix.md 13, 16, 31, 34, 35, 37, 42): a new quantity, date or place is read in every message,
also while a request is open; "send the final quotation" is an agreement; "what did we agree?" asks for the
overview; a difference ("5 more") counts from what is discussed now, not from the quotation.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Any, Final, Literal, get_args

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel, ConfigDict, Field

from kx.agents.llm.flat import Day, Number, Quantity, Text, flat, one_of
from kx.agents.roles.registry import Phrase
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import in_the_right_year, today_fact
from kx.agents.runtime.next_step import at_our_factory
from kx.agents.runtime.order_summary import figures, in_words
from kx.agents.tools.order_change import Counted, in_line_price, in_line_units, packs, rolls_of
from kx.core.contact_text import country_code
from kx.core.contracts import ChangeType, DealStage
from kx.core.logging import content, get_logger
from kx.core.money import UNIT_PRICE_PLACES, plain, q
from kx.core.price_guard import extract_prices, only_money
from kx.core.units import counted_in, per_words, quantity_words

log = get_logger(__name__)
# §5 / §7A.1 (4 Dec audit): the price is countered and agreed only while the quote is discussed; after the
# final quote (READY_TO_CLOSE and later) only a clear change of the order opens it again (28 Dec)
DISCUSSED: Final = frozenset({DealStage.QUOTATION, DealStage.NEGOTIATION})
_HISTORY_TURNS: Final = 8  # #326: the reading carries only the facts it needs
_TURN_CHARS: Final = 700  # a whole order summary of ours fits
_SUMMARY_CHARS: Final = 600
_NUMBER: Final = re.compile(r"\d[\d,]*(?:\.\d+)?")
# 19 Dec (final live test, e03): "stop" is its own reading, so a request to stop messages is never read as a
# refusal of the quotation (which on a locked order got the locked-order line and no stop question, §8.1)
Intent = Literal["counter", "accept", "overview", "question", "change", "reject", "stop", "closing", "other"]

READ: Final = (
    "You read ONE message from a buyer who has our quotation, together with the conversation so far, and "
    "record what the buyer means. You never write to the buyer and never decide a price. Fill every field; "
    "one "
    'with nothing to record is "" (or none). Write numbers as digits.\n'
    "intent, the buyer's main point:\n"
    "- counter: the buyer wants a better price or deal: proposes a price or a target, finds the price too "
    "high, asks for a discount or our best price, or asks why our price is not the one they asked for.\n"
    "- accept: the buyer agrees to the quotation or to our latest offer, in any wording or language; also "
    "when they ask us to send or prepare the final quotation or to go ahead with the order. For a "
    "quotation of several lines, agreeing to the quotation agrees to all of its lines.\n"
    "- overview: the buyer asks to see their whole order or all its details together ('give me an "
    "overview', 'what did we agree so far?').\n"
    "- question: a question about the quotation: its prices, total, quantities, validity, delivery time or "
    "Incoterm, or whether we have sent it.\n"
    "- change: the buyer wants something different from what is discussed now: another product or size, a "
    "specification, printing, a different quantity (also when they only ask what another quantity would "
    "cost), a delivery date, time or place, collecting it instead of delivery, an Incoterm, samples, "
    "documents or certificates; or a complaint. A quantity, a date or a place they give as the answer to "
    "our question is a change too.\n"
    "- reject: the buyer declines the quotation.\n"
    "- stop: the buyer asks us to stop messaging them (here or anywhere) or to delete their data, in any "
    "words or language. Not a stop: 'stop, let me check', or a wish to be contacted on another channel. "
    "A request to stop messages is stop, never reject.\n"
    "- closing: only thanks, a goodbye or 'I will get back to you', with nothing to answer.\n"
    "- other: anything else, such as a question about our products, factory or company.\n"
    "ask_unit_price: the price the buyer proposed for one unit or one piece, ONLY if they wrote that "
    "number, with or without a currency ('reduce it to 40000'), here or, when they now insist on it without "
    "writing it again ('no, that is my final price') or answer our question which product it is for, in an "
    "earlier message; price_per: 'unit' when that "
    "price is for one unit (one pack of the quoted pieces, the way our "
    "quotation prices it), 'piece' when it is for a single piece, 'kg' or 'roll' when it is for that; "
    "price_line (only when our quotation has several lines and they proposed a price): the number of the "
    "line in our quotation that price is for, from this message or from what was just discussed; empty when "
    "it is not clear which one; "
    "ask_total: the amount the buyer proposed for the whole order instead of a price per unit (for example "
    "'I can pay 18 for all of it'), ONLY if they wrote that number, and then ask_unit_price stays empty; "
    "ask_quantity: the quantity the buyer wants to order, as they wrote it, only if they stated one, never "
    "a price ('can you do 21?', when our price is 25, asks for a price of 21, not for 21 units) and never "
    "what they use, pack or sell in a day, a week or a month; quantity_in: "
    "'unit' when it counts units (packs), "
    "'piece' when it counts single pieces, 'kg', 'roll' or 'carton' when it counts those; none when our "
    "quotation counts kg and they give a bare number ('make it 60'). A quantity they put as a difference "
    "('5 more units', 'double it', 'half of that') is worked out from the quantity discussed now: 12 units "
    "and '5 more' is 17. "
    "basis (counter only): what the buyer "
    "clearly commits to in return besides a bigger quantity: repeat_order (regular or repeat orders), "
    "firm_order (a firm "
    "order now or today), other_pitch (another concrete commitment, such as a long-term supply or a "
    "reference); otherwise none.\n"
    "change_type, change_field and requested (change only): the kind (product, spec, printing, quantity, "
    "delivery, samples or other), the field (e.g. delivery_time, product, printing, incoterm) and what the "
    "buyer asked for.\n"
    "needed_by: the date the buyer now wants the goods by, as YYYY-MM-DD, worked out from today's date (for "
    "example 'in two weeks', 'next week Saturday' or 'the end of January'); only if they named one.\n"
    "to_city and to_country: the ONE city or town they want it delivered to, in English letters, and its "
    "country as two letters (AE, IN ...), also when the country is clear from the city. how_delivered: "
    "'collect' when they will collect it from our factory, 'deliver' when they want it delivered or shipped "
    "(a place to deliver to says so too), else none; when they answer only 'Ajman' it is none, because our "
    "factory is there too. place_unclear: true when they name two or more places and it is not clear which "
    "one they mean ('dubai abudhabi'); to_city then stays empty and requested holds their words.\n"
    "change_lines (only when our quotation has several lines): every line the buyer wants at another "
    "quantity, by its number in our quotation, each with its new quantity and quantity_in; 'both', 'all' "
    "and 'each' mean every line. ask_quantity then stays empty; use ask_quantity alone when they did not "
    "say which line.\n"
    "change_is_firm (a new quantity, date or place): true when the buyer tells us to make the change or "
    "orders that "
    "quantity ('make it 10 units', 'please change the delivery to 20 January', 'I will take 10'); false when "
    "they ask, wonder or compare ('what about 10?', 'could you do 10 units?').\n"
    "change_else (change only): anything else in THIS quotation they want changed besides the quantity, the "
    "date and the place or collecting (an Incoterm, a product, printing ...), in their words; "
    '"" when there is nothing '
    'else. A question, or anything about another enquiry, is no change of this quotation: "".\n'
    "other_question: a question that comes with a change, an agreement or a price and is about something "
    "else "
    '(another enquiry, our products, certificates, where we deliver ...), in their words; "" when there is '
    "none. "
    'Asking whether the change is possible or what it costs is part of the change: "".\n'
    "keep_as_sent: true when the buyer takes back a change we discussed and wants the quotation as we sent "
    "it ('no, keep it as it was'), with intent=change; a part they still want ('no, only the lid') goes in "
    "the fields above.\n"
    "takes_our_price: true when the buyer gives up a price or a discount they asked for before and goes on "
    "with ours ('ok, at your price', 'forget the price'), whatever else the message says.\n"
    "payment: the part of the message about paying us (an advance or deposit, credit, a bank transfer or "
    'bank details, a letter of credit, cash, instalments, payment terms), copied in the buyer\'s words; "" '
    "when the message says nothing about payment. A message can agree AND speak about payment: then "
    "intent=accept and payment is set."
)
# #251: what "about the open request" means for each kind (the model reads it; no word list). 28 Dec (fix.md
# 34: "10 pots i need", "murzuk city" and a question got only the waiting line): only a message that does
# nothing but chase our answer
_CHASES: Final = (
    " Set about_open_request=true only when the message does nothing but chase that answer or say the same "
    "again; false when it says or asks anything more: a quantity, a date, a place, a price, a question, an "
    "agreement."
)
OPEN_REQUEST: Final[dict[str, str]] = {
    "special_price": (
        "OPEN REQUEST: the buyer asked for a price only our manager can give, and the manager is deciding "
        "it." + _CHASES + " intent=accept only when they clearly take the price we offered or quoted; a "
        "plain 'ok' or 'thanks' is closing. Asking why our price is not the one they named is counter, with "
        "their figure in ask_unit_price."
    ),
    "change_request": (
        "OPEN REQUEST: the buyer asked for a change to the quotation and our salesperson is deciding it."
        + _CHASES
    ),
    "review": "OPEN REQUEST: our team is looking into something the buyer raised." + _CHASES,
}
# 19 Dec: where the agreement stands (DealContext.agreement), for the reading. 28 Dec: "only a clear yes to
# the latest summary"
AGREEMENT: Final[dict[str, str]] = {
    "to_confirm": (
        "WAITING FOR THE BUYER'S YES: we showed the buyer the whole order as it is discussed now and asked "
        "for a clear yes, so the final quotation can be made. intent=accept when they confirm it, in any "
        "wording or language ('yes', 'ok', 'confirmed', 'go ahead'). Hesitation, 'let me check' or only "
        "thanks is closing. A quantity, date or place that differs from the order is change, also beside a "
        "yes; another price is counter."
    ),
    "locked": (
        "LOCKED ORDER: the buyer already confirmed this order and our salesperson has it; we no longer "
        "discuss its price. Read the intent as usual: counter when they still talk price, change when they "
        "want the order different (change_is_firm only when they clearly ask us to change it), reject when "
        "they no longer want it, other for anything else (another product, tracking the order, our company)."
    ),
}
# #368 (26 Dec): the revised quotation our salesperson is approving
_REVISION_WAITS: Final = (
    "REVISED QUOTATION IN PREPARATION, with our salesperson for approval; the buyer gets it shortly with its "
    "price. It says: {text}. Read the intent as usual; another quantity or date than this is a change."
)


_Counted = Annotated[Counted | None, *one_of("unit", "piece", "kg", "roll", "carton")]


class LineAsk(BaseModel):
    """One line of a quotation with several, and the quantity the buyer now wants on it (#368)."""

    model_config = ConfigDict(json_schema_extra=flat)

    line: int = Field(description="The line's number in our quotation")
    quantity: Quantity = Field(description="The new quantity of this line, digits only")
    quantity_in: _Counted = Field(
        default=None,
        description="'unit' when quantity counts units (packs), 'piece' for single pieces, 'kg', 'roll' or "
        "'carton' when it counts those",
    )


class BuyerAsk(BaseModel):
    """The ONE model reading of a buyer message after a quote (#247, #301). 27 Dec: every field is a plain
    required one for the model ("" or "none" when there is nothing), so Claude accepts it (`llm/flat.py`)."""

    model_config = ConfigDict(json_schema_extra=flat)

    intent: Intent
    ask_unit_price: Number = Field(
        default=None,
        description="The price the buyer proposed for one unit or one piece (see price_per), digits only",
    )
    # #362 (26 Dec, the units standard): what the price and the quantity count, as the buyer wrote them; the
    # graph turns both into the quotation line's own unit (`_in_line_unit`), never the model
    price_per: Annotated[
        Literal["unit", "piece", "kg", "roll"] | None, *one_of("unit", "piece", "kg", "roll")
    ] = Field(
        default=None,
        description="'unit' when ask_unit_price is for one unit (pack), 'piece' for one piece, 'kg', 'roll'",
    )
    # 29 Dec: a price for the second product was judged as one for the first
    price_line: Number = Field(
        default=None,
        description="Several lines only: the number of the quotation line ask_unit_price is for, if clear",
    )
    # 19 Dec (live test: the buyer's target "18" never reached the CRM): a total for the whole order; the
    # graph turns it into a price per unit (`_from_total`), never the model
    ask_total: Number = Field(
        default=None, description="The amount the buyer proposed for the whole order, if written as a total"
    )
    ask_quantity: Number = Field(
        default=None, description="The quantity the buyer wants to order, if any, digits only"
    )
    quantity_in: _Counted = Field(
        default=None,
        description="'unit' when ask_quantity counts units (packs), 'piece' for single pieces, 'kg', 'roll' "
        "or 'carton' when it counts those",
    )
    currency: Text = Field(
        default=None, description="The currency the buyer wrote their price in, as a 3-letter code"
    )
    change_type: Annotated[ChangeType | None, *one_of(*get_args(ChangeType))] = Field(
        default=None, description="intent=change only"
    )
    change_field: Text = Field(
        default=None, description="intent=change only: e.g. delivery_time, product, printing, incoterm"
    )
    requested: Text = Field(default=None, description="intent=change only: what the buyer asked for")
    needed_by: Day = Field(
        default=None, description="The date the buyer now wants the goods by (YYYY-MM-DD), if they named one"
    )
    # 28 Dec (fix.md 34, 42): the place is saved like the quantity and the date
    to_city: Text = Field(
        default=None, description="The one city or town to deliver to, in English letters, if they named one"
    )
    to_country: Text = Field(default=None, description="Its country as two letters: AE, IN, SA ...")
    how_delivered: Annotated[Literal["collect", "deliver"] | None, *one_of("collect", "deliver")] = Field(
        default=None, description="'collect' from our factory, or 'deliver' to them; none when not said"
    )
    place_unclear: bool = Field(
        default=False, description="True when they named two or more places and not which one they mean"
    )
    change_lines: list[LineAsk] = Field(
        default_factory=list,
        description="Several lines only: every quotation line the buyer wants at another quantity",
    )
    change_is_firm: bool = Field(
        default=False,
        description="True when the buyer tells us to make this change of quantity, date or place, not when "
        "they ask",
    )
    change_else: Text = Field(
        default=None,
        description="intent=change only: what else they want changed in this quotation, never a question",
    )
    # 27 Dec (live check): it was answered from thin facts or not at all beside a change; 28 Dec: also beside
    # an agreement or a price
    other_question: Text = Field(
        default=None, description="A question about something else in the same message, in their words"
    )
    keep_as_sent: bool = Field(
        default=False, description="True when they take a change back and want the quotation as we sent it"
    )
    # 30 Dec (live check): "ok i take it at your price" still waited for our team to decide the buyer's price
    takes_our_price: bool = Field(
        default=False, description="True when they give up the price they asked for and go on with ours"
    )
    # D67 (#9): what the buyer gives in return besides more quantity; the CRM moves further for it
    basis: Literal["none", "repeat_order", "firm_order", "other_pitch"] = Field(
        default="none",
        description=(
            "intent=counter only: what the buyer offers in return, besides a bigger quantity: regular or "
            "repeat orders (repeat_order), a firm order now or today (firm_order), another concrete "
            "commitment "
            "such as a long-term supply or a reference (other_pitch); none when they only ask for less"
        ),
    )
    # #249: the payment part, for the salesperson; an agreement in the same message is still recorded
    payment: Text = Field(default=None, description="The part of the message about payment, in their words")
    # #251: the message is about the request our team is deciding (only when the instructions name one)
    about_open_request: bool = Field(
        default=False, description="True only when the instructions name an open request and this chases it"
    )

    @property
    def names_quantity(self) -> bool:
        return self.ask_quantity is not None or bool(self.change_lines)

    @property
    def names_place(self) -> bool:
        return bool(self.to_city or self.to_country or self.how_delivered or self.place_unclear)

    @property
    def names_change(self) -> bool:
        """A quantity, a date or a place: what the system saves itself."""
        return self.names_quantity or self.needed_by is not None or self.names_place


class Reading(BaseModel):
    """The message as the CRM can use it. `worked_out`: a quantity the buyer did not write themselves.
    `other_money`: the currency of a price that is not in our quotation's money. `by_hand`: a figure our own
    numbers cannot turn into the quotation's units, so our salesperson gets the buyer's words.
    `rounded_from`: they counted pieces, and we sell whole units."""

    model_config = ConfigDict(frozen=True)

    ask: BuyerAsk
    worked_out: bool = False
    other_money: str | None = None
    by_hand: Literal["quantity", "price"] | None = None
    # 30 Dec: the pieces they named, when these do not fill whole units ("10 pots" of a unit of 76)
    rounded_from: Decimal | None = None


async def read_message(
    model: Runnable[LanguageModelInput, BuyerAsk],
    ctx: AgentContext,
    text: str,
    history: Sequence[BaseMessage],
) -> Reading:
    """The ONE reading of the message (#247). 27 Dec (real model, once in 19 readings): "change" with every
    other field left out. Our salesperson would get a card for a message the AI can read, so it is read once
    more; empty again, they get the buyer's words (§13)."""
    messages = [SystemMessage(_prompt(ctx, history)), HumanMessage(text)]
    ask = await model.ainvoke(messages)
    if ask == BuyerAsk(intent="change"):
        log.info("deal.read_again", reason="empty_change")
        ask = await model.ainvoke(messages)
    read = settled(ask, text, ctx, history)
    _log_ask(read)
    return read


def _log_ask(read: Reading) -> None:
    """WP-G4b (8 Dec): what the AI read from the buyer (the price asked only locally, KX_LOG_CONTENT)."""
    ask = read.ask
    log.info(
        "deal.ask",
        intent=ask.intent,
        quantity=str(ask.ask_quantity) if ask.ask_quantity is not None else None,
        lines={c.line: str(c.quantity) for c in ask.change_lines} or None,
        price_line=None if ask.price_line is None else str(ask.price_line),
        basis=ask.basis,
        change_type=ask.change_type,
        payment=ask.payment is not None,
        about_open_request=ask.about_open_request,
        needed_by=None if ask.needed_by is None else ask.needed_by.isoformat(),
        place=ask.to_city or ask.to_country,
        how_delivered=ask.how_delivered,
        place_unclear=ask.place_unclear,
        change_is_firm=ask.change_is_firm,
        worked_out=read.worked_out,
        by_hand=read.by_hand,
        other_question=ask.other_question is not None,
        keep_as_sent=ask.keep_as_sent,
        takes_our_price=ask.takes_our_price,
        **content(ask_unit_price=ask.ask_unit_price),
    )


def settled(raw: BuyerAsk, text: str, ctx: AgentContext, history: Sequence[BaseMessage] = ()) -> Reading:
    """The model's reading checked against what the buyer wrote, in the quotation's own units and money."""
    worked_out = _worked_out(raw, text, ctx, history) or _kg_or_rolls(raw, ctx)
    ask = _said_beside(_normalised(_grounded(raw, text, ctx.deal.currency, history), text), text, ctx)
    if (money := _other_money(ask, text, ctx)) is not None:
        ask = ask.model_copy(update={"ask_unit_price": None, "ask_total": None})
    named = _one_meaning(_of_the_only_line(ask, ctx), text)
    ask, by_hand = _in_line_unit(named, ctx)
    pieces = named.ask_quantity if named.quantity_in == "piece" else None
    ask = _said_again(ask, ctx)
    if by_hand is None:
        ask = _from_total(ask, ctx)
        by_hand = "quantity" if _for_a_person(ctx, ask) else None
    if by_hand is not None:  # the rest of the message still counts: a date, a place
        ask = _without_figures(ask)
    ask = _placed(ask, ctx)
    ask = ask.model_copy(update={"needed_by": in_the_right_year(ask.needed_by, text, ctx.deal)})
    lines = ctx.deal.order.lines if ctx.deal.order is not None else ()
    per = lines[0].pieces_per_unit if len(lines) == 1 else 1
    rounded = pieces if pieces is not None and per > 1 and pieces % per else None
    return Reading(ask=ask, worked_out=worked_out, other_money=money, by_hand=by_hand, rounded_from=rounded)


def _grounded(ask: BuyerAsk, text: str, currency: str, before: Sequence[BaseMessage] = ()) -> BuyerAsk:
    """Drop an extracted price or total the buyer never wrote (LLM hallucination would otherwise reach the
    CRM). 27 Dec (live test: "reduce the price into 40000" was dropped, so the deal went to the team): a plain
    number counts, and so does one of their earlier messages when they insist on it."""
    if ask.ask_unit_price is None and ask.ask_total is None:
        return ask
    theirs = "\n".join([text, *(m.text for m in before if isinstance(m, HumanMessage))])
    written = {m.amount for m in extract_prices(theirs, default_currency=currency) if not m.is_percentage}
    written |= figures(theirs)
    update: dict[str, Any] = {}
    if ask.ask_unit_price is not None and ask.ask_unit_price not in written:
        update["ask_unit_price"] = None
    if ask.ask_total is not None and ask.ask_total not in written:
        update["ask_total"] = None
    return ask.model_copy(update=update) if update else ask


def _one_meaning(ask: BuyerAsk, text: str) -> BuyerAsk:
    """28 Dec (fix.md 41: "For those 21 units" to a buyer who asked for a price of 21): a number the buyer
    wrote once is their price or their quantity, never both, and what is written as money is no quantity. In
    doubt it is the price: our team reads a price, a wrong quantity changes the order."""
    price, quantity = (
        ask.ask_unit_price if ask.ask_unit_price is not None else ask.ask_total,
        ask.ask_quantity,
    )
    if quantity is None:
        return ask
    once = sum(1 for n in _NUMBER.findall(text) if Decimal(n.replace(",", "")) == quantity) == 1
    if price == quantity and once and quantity in counted_in(text):  # "could you do 21 units?"
        return ask.model_copy(update={"ask_unit_price": None, "ask_total": None})
    if (price == quantity and once) or quantity in only_money(text):
        log.info("deal.price_is_no_quantity", **content(price=quantity))
        return ask.model_copy(update={"ask_quantity": None, "quantity_in": None})
    return ask


def _other_money(ask: BuyerAsk, text: str, ctx: AgentContext) -> str | None:
    """27 Dec: we quote in AED or US dollars, and the buyer named their price in another currency than the
    quotation's ("1400 inr"). It is never compared with our price as if it were the same money."""
    priced = ask.ask_unit_price if ask.ask_unit_price is not None else ask.ask_total
    if priced is None:
        return None
    ours = ctx.deal.currency
    for m in extract_prices(text, default_currency=ours):
        if m.amount == priced and m.currency not in (None, ours):
            return m.currency
    return None


def _worked_out(ask: BuyerAsk, text: str, ctx: AgentContext, before: Sequence[BaseMessage]) -> bool:
    """A quantity the buyer did not write ("5 more units", "double it", "fifteen"): the model worked it out,
    so on an order they agreed to already it is no clear request to change it. The figures of our quotation
    and of the order as it is discussed now are known to both sides; 29 Dec: and those of our last message
    ("yes" to "Shall I change it to 105 units?" got the same question again, without end)."""
    known = figures(text)
    if (ours := next((m.text for m in reversed(before) if isinstance(m, AIMessage)), None)) is not None:
        known |= figures(ours) - only_money(ours)
    if (quote := ctx.deal.latest_quote) is not None:
        known |= {ln.quantity for ln in quote.lines}
    if (order := ctx.deal.order) is not None:
        known |= {ln.quantity for ln in order.lines if ln.quantity is not None}
    named = [c.quantity for c in ask.change_lines]
    if not named and ask.ask_quantity is not None:
        named = [ask.ask_quantity]
    return any(quantity not in known for quantity in named)


def _kg_or_rolls(ask: BuyerAsk, ctx: AgentContext) -> bool:
    """#363 (27 Dec): a bare figure ("make it 60", "60 units") for foil quoted in kg that was asked for in
    rolls: the kg are ours, not their words."""
    bare = (None, "unit")
    if ask.change_lines:
        return any(c.quantity_in in bare and rolls_of(ctx.deal, c.line) for c in ask.change_lines)
    return ask.ask_quantity is not None and ask.quantity_in in bare and bool(rolls_of(ctx.deal, None))


def _in_line_unit(ask: BuyerAsk, ctx: AgentContext) -> tuple[BuyerAsk, Literal["quantity", "price"] | None]:
    """#362 (26 Dec, the units standard) / #363: the CRM judges a price per unit of the quotation line and a
    quantity in its units (`in_line_units`, `in_line_price`: exact Decimal, never the model). Several lines
    count each in its own unit; without a line, in the unit they all share, else as read (`_for_a_person`).
    What our own figures cannot turn into it ("5 cartons" of an item whose carton nobody counted, a price per
    roll without its weight) goes to the salesperson in the buyer's words (§13)."""
    deal = ctx.deal
    update: dict[str, Any] = {}
    if ask.ask_unit_price is not None:
        line_no = None if ask.price_line is None else int(ask.price_line)
        update["ask_unit_price"] = in_line_price(deal, ask.ask_unit_price, ask.price_per, line_no)
    if ask.ask_quantity is not None:
        update["ask_quantity"] = in_line_units(deal, None, ask.ask_quantity, ask.quantity_in)
    lines = [in_line_units(deal, c.line, c.quantity, c.quantity_in) for c in ask.change_lines]
    if None in update.values() or None in lines:
        if ask.intent not in ("counter", "accept", "change"):
            return ask, None  # a message that changes nothing is read as it is
        log.info("deal.count_not_known", quantity_in=ask.quantity_in, price_per=ask.price_per)
        return ask, "quantity" if ask.names_quantity else "price"
    update = {key: value for key, value in update.items() if value != getattr(ask, key)}
    if "ask_quantity" in update:
        update["quantity_in"] = "unit"
    if any(line.quantity != quantity for line, quantity in zip(ask.change_lines, lines, strict=True)):
        update["change_lines"] = [
            line.model_copy(update={"quantity": quantity, "quantity_in": "unit"})
            for line, quantity in zip(ask.change_lines, lines, strict=True)
        ]
    if update:
        log.info("deal.ask_in_units", converted=sorted(update))
    return (ask.model_copy(update=update) if update else ask), None


def _without_figures(ask: BuyerAsk) -> BuyerAsk:
    return ask.model_copy(
        update={
            "ask_unit_price": None,
            "ask_total": None,
            "ask_quantity": None,
            "quantity_in": None,
            "change_lines": [],
        }
    )


def _of_the_only_line(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """A quotation of one line has none to choose from: its new quantity is the message's quantity, however
    the model filled the form (the CRM weighs it with the price, §12.2)."""
    if not ask.change_lines or len(packs(ctx.deal)) != 1:
        return ask
    only = ask.change_lines[0]
    if ask.ask_quantity is not None:
        return ask.model_copy(update={"change_lines": []})
    update: dict[str, Any] = {
        "ask_quantity": only.quantity,
        "quantity_in": only.quantity_in,
        "change_lines": [],
    }
    return ask.model_copy(update=update)


def _said_again(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """ "Ok for 12 units each": a quantity that every line has already changes nothing, so nobody has to ask
    which line it is for."""
    lines = () if ctx.deal.order is None else ctx.deal.order.lines
    if ask.ask_quantity is None or len(lines) < 2 or any(ln.quantity != ask.ask_quantity for ln in lines):
        return ask
    return ask.model_copy(update={"ask_quantity": None, "quantity_in": None})


def _from_total(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """19 Dec (Hamthan's live test: "18" for the whole order never reached the ladder): a total the buyer
    wrote for a one-line quotation becomes the price per line unit the CRM's rules judge (#362: per unit):
    the total divided by the buyer's quantity, else the quantity discussed now (exact Decimal, the unit-price
    places). Several lines: no split is guessed; the reading's intent is answered without a CRM verdict."""
    quote = ctx.deal.latest_quote
    if ask.ask_unit_price is not None or ask.ask_total is None or quote is None or len(quote.lines) != 1:
        return ask
    quantity = ask.ask_quantity or ctx.deal.latest_offer_quantity or quote.lines[0].quantity
    if not quantity or quantity <= 0:
        return ask
    log.info("deal.total_to_unit_price", quantity=str(quantity), **content(ask_total=ask.ask_total))
    return ask.model_copy(update={"ask_unit_price": q(ask.ask_total / quantity, UNIT_PRICE_PLACES)})


def _for_a_person(ctx: AgentContext, ask: BuyerAsk) -> bool:
    """A quantity the system may not take: a line taken out ("no lids"), or pieces for lines whose units hold
    different pieces when the buyer named none (20,000 pcs must never become 20,000 units). The salesperson
    gets the buyer's words as a change request (§13)."""
    if ask.intent not in ("counter", "accept", "change"):
        return False
    if any(c.quantity <= 0 or c.line < 1 for c in ask.change_lines):
        return True
    if ask.ask_quantity is None or ask.change_lines:
        return False
    return ask.ask_quantity <= 0 or (ask.quantity_in == "piece" and len(set(packs(ctx.deal))) > 1)


def _placed(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """28 Dec (fix.md 42): one place or none, its country as two letters, and a place to send it to means
    delivery. Only "Ajman", where our factory is, can mean both: that is asked once, not taken."""
    if ask.place_unclear:
        return ask.model_copy(update={"to_city": None, "to_country": None, "how_delivered": None})
    if ask.how_delivered == "collect":
        return ask.model_copy(update={"to_city": None, "to_country": None})
    update: dict[str, Any] = {}
    if ask.to_country is not None:
        update["to_country"] = country_code(ask.to_country)
    there = ask.to_city or update.get("to_country")
    if there and ask.how_delivered is None and not (at_our_factory(ask.to_city) and _can_mean_both(ctx)):
        update["how_delivered"] = "deliver"
    return ask.model_copy(update=update) if update else ask


def _can_mean_both(ctx: AgentContext) -> bool:
    """We neither know that they want it delivered, nor asked already."""
    delivered = ctx.deal.order is not None and ctx.deal.order.collect is False
    return not delivered and Phrase.NEXT_AJMAN not in ctx.asked_once


def _normalised(ask: BuyerAsk, text: str) -> BuyerAsk:
    """A payment the model filed as a change is the message's payment part (#249), not a quotation change."""
    if ask.intent != "change" or ask.change_type != "payment":
        return ask
    words = ask.payment or ask.requested or text
    if ask.names_change or ask.change_else:
        return ask.model_copy(update={"payment": words, "change_type": None})
    return ask.model_copy(update={"intent": "other", "payment": words, "change_type": None})


def _said_beside(ask: BuyerAsk, text: str, ctx: AgentContext) -> BuyerAsk:
    """They take a change back, or tell us a new one, and say something else in the same breath ("no, leave
    it. When do you deliver?", 29 Dec: "Is VAT included? Make it 120 units please."): both count. A stop stays
    a stop (§8.1)."""
    back = ask.keep_as_sent and ask.intent in ("question", "closing", "overview", "other")
    if not back and not _tells_a_change(ask, ctx):
        return ask
    asked = ask.other_question or (text if ask.intent in ("question", "other") else None)
    return ask.model_copy(update={"intent": "change", "other_question": asked})


def _tells_a_change(ask: BuyerAsk, ctx: AgentContext) -> bool:
    """fix.md 34: a new quantity, date or place is always saved, also when the message was read as a question,
    a thank-you or an overview. Only when they tell us so, or give the date or place the order still waits
    for: "is that enough for 500 boxes?" changes nothing. Never from "other": that may be another product."""
    if ask.intent not in ("question", "closing", "overview") or not ask.names_change:
        return False
    if ask.change_is_firm:
        return True
    order = ctx.deal.order
    if order is None:
        return False
    no_place = order.city is None and not order.collect
    return (ask.needed_by is not None and order.needed_by is None) or (bool(ask.to_city) and no_place)


# ---------------------------------------------------------------------- what the model reads it with
def locked(ctx: AgentContext) -> bool:
    """19 Dec: the order is locked (the final quote waits for Approval 2 or was approved). §5 / §7A.1 (4 Dec
    audit): the price is countered and agreed only while the quote is discussed."""
    return ctx.deal.agreement == "locked" or ctx.deal.stage not in DISCUSSED


def transcript(history: Sequence[BaseMessage]) -> str:
    """The last turns as plain lines, oldest first (#247: the reading sees the history). Plain text, not chat
    messages: some models refuse a history that starts with our own message."""
    rows: list[str] = []
    for m in list(history)[-_HISTORY_TURNS:]:
        if isinstance(m, HumanMessage | AIMessage) and m.text.strip():
            who = "Us" if isinstance(m, AIMessage) else "Buyer"
            rows.append(f"{who}: {m.text.strip()[:_TURN_CHARS]}")
    return "\n".join(rows)


def _prompt(ctx: AgentContext, history: Sequence[BaseMessage]) -> str:
    parts = [READ, _quote_facts(ctx)]
    if ctx.deal.agreement is not None or locked(ctx):
        parts.append(AGREEMENT[ctx.deal.agreement or "locked"])
    if ctx.deal.open_request is not None:
        parts.append(OPEN_REQUEST[ctx.deal.open_request])
    if ctx.deal.revision_waiting:
        parts.append(_REVISION_WAITS.format(text=ctx.deal.revision_waiting))
    if ctx.summary:
        parts.append(f"Earlier in this conversation: {ctx.summary[:_SUMMARY_CHARS]}")
    if turns := transcript(history):
        parts.append(f"The conversation so far, oldest first:\n{turns}")
    return "\n\n".join(parts)


def _quote_facts(ctx: AgentContext) -> str:
    """What the buyer was quoted, as the buyer saw it: never a cost, a minimum or a ladder step."""
    d = ctx.deal
    out = [today_fact(d), f"Deal currency: {d.currency}."]
    if (quote := d.latest_quote) is not None:
        lines = "; ".join(  # #362: a line in units names its pieces and is priced per unit
            f"{n}. {ln.description}: {quantity_words(ln.quantity, ln.pieces_per_unit, ln.unit)}"
            f"{_rolls(ctx, n)} "
            f"at {quote.currency} {plain(ln.unit_price)} {per_words(ln.pieces_per_unit, ln.unit)}"
            for n, ln in enumerate(quote.lines, start=1)
        )
        out.append(f"Our quotation has {len(quote.lines)} line(s): {lines}.")
        if quote.delivery_time_text:
            out.append(f"Its delivery time: {quote.delivery_time_text}.")
        if quote.freight is not None:  # #322: priced by our salesperson, never by the AI
            freight = f"{quote.currency} {plain(quote.freight)}"
            out.append(f"Freight, a separate line priced by our salesperson: {freight}.")
    if d.order is not None and d.order.kind == "final":
        out.append(f"DISCUSSED NOW (it replaces the quotation where it differs): {in_words(d.order)}.")
    if d.allowed_prices:
        seen = "; ".join(f"{p.currency} {plain(p.amount)} ({p.label})" for p in d.allowed_prices)
        out.append(f"Amounts the buyer has seen from us: {seen}.")
    return " ".join(out)


def _rolls(ctx: AgentContext, line_no: int) -> str:
    """ " (50 rolls)" beside the kg of a foil line, so "5 rolls more" can be worked out."""
    rolls = rolls_of(ctx.deal, line_no)
    return "" if rolls is None else f" ({quantity_words(rolls, 1, 'rolls')})"


def one_line(ctx: AgentContext) -> bool:
    quote = ctx.deal.latest_quote
    return quote is not None and len(quote.lines) == 1


def our_price(ctx: AgentContext, price: Decimal | None) -> bool:
    """None, or a price the buyer has from us for this order: naming it agrees to it."""
    if price is None or price == ctx.deal.latest_offer:
        return True
    order = ctx.deal.order
    return order is not None and any(price == ln.unit_price for ln in order.lines)
