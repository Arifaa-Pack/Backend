"""Deal (negotiation) graph: read the buyer's message -> the CRM's verdict -> the reply -> guard.

#301 / #247 (16 Dec, Hamthan): after a quote every buyer message comes here and no word list decides what it
means. ONE model call on the SMART tier (#326: gemini-pro-latest on the test stack) reads the message with
the conversation's history: the intent (a counter-offer, an acceptance in any wording, a question about the
quotation, a change, a refusal, a closing, or anything else), the numbers the buyer wrote, the payment part,
and whether it is about a request our team is deciding. The FAST tier writes the reply: at most three model
calls a turn (the reading, the reply, the price second opinion).

The LLM never decides a price. It only (a) reads what the buyer asked for, which we cross-check against the
amounts actually present in the buyer's text, and (b) phrases a reply around the ONE price the CRM's
deterministic negotiation policy returned (§12.2).

The AI negotiates price only (§12, D12). Anything else the buyer asks to change (product, specification,
printing, a quantity outside the tiers, a place, samples, other) becomes a change request for the
salesperson with the fixed §13.1 sentence, never a promise (#250). A new quantity or delivery date is the
buyer's to give (#368, 26 Dec): the CRM notes it, the reply asks them once to confirm it, and their yes drafts
ONE revised quotation for the salesperson's approval. Payment goes to the salesperson too (§13
"Payment", D13), also when it comes with an agreement, which is still recorded (#249). A question that is not
about the quotation goes to the conversation agent, with its tools and approved content.

19 Dec (Hamthan, after his live test): the terms are confirmed twice. The buyer's first agreement only reads
the terms back (the CRM records it: `read_back_terms`); their yes to those terms drafts the final quote for
Approval 2 (`mark_agreed`, refused by the CRM without the read-back). From then on the order is locked: price
talk on it gets the fixed locked-order line (the salesperson's name and work phone) and a question about the
buyer's next order; anything else is answered as usual, so the chat never stops.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Final, Literal, TypedDict, get_args

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict, Field

from kx.agents.graphs.compose import compose
from kx.agents.graphs.hold import FOLLOW_UP, FOLLOW_UP_MORE, holding_line, with_question
from kx.agents.llm.flat import Day, Number, Quantity, Text, flat, one_of
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext, OfferMade
from kx.agents.runtime.middleware import in_the_right_year, today_fact
from kx.agents.tools.order_change import (
    Counted,
    figures,
    in_line_price,
    in_line_units,
    packs,
    read_back_heard,
    rolls_of,
)
from kx.core.causes import FIXES
from kx.core.contracts import (
    AllowedPrice,
    ChangeField,
    ChangeType,
    CounterVerdict,
    CounterVerdictKind,
    DealStage,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    QuoteView,
)
from kx.core.logging import content, get_logger
from kx.core.money import MONEY_PLACES, UNIT_PRICE_PLACES, display, plain, q
from kx.core.price_guard import extract_prices
from kx.core.units import per_words, quantity_words

log = get_logger(__name__)
_RULES = (
    "Never offer a longer delivery time as a concession. Never mention payment, an advance, credit or "
    "bank details. Do not mention any other price, and never repeat the buyer's own figure: it is not a "
    "price we offered (live test 17 Dec)."
)
# 27 Dec (the user: "a human salesperson mindset, engaging and flexible, never the team when the price is in
# range"). The craft of a good negotiator, for the words only: the CRM decides every price
_SELL: Final = (
    "You are the salesperson in this negotiation and you decide it yourself: never mention a team, a "
    "manager, "
    "an approval or a colleague. Sound like a person who enjoys the deal: warm, confident, a little playful, "
    "two or three short sentences. First show you heard them (their reason or wish, in your own words, never "
    "their figure), then give the price with ONE honest reason that is in the facts (the size, the quantity, "
    "made in our Ajman factory), then ONE question that moves to a yes. Never say no, can't or won't: say "
    "what "
    "is possible. Never call a price final, lowest, minimum or our limit, and never hint that more is "
    "possible. Never beg, never pressure."
)
_COUNTER_HOW: Final[dict[str, str]] = {
    "meet_halfway": "They are close, so make it easy to agree: ask whether you should prepare the final "
    "quotation at this price.",
    # 19 Dec (live test: "3 units (228 pcs)" from nowhere): the AI names no quantity
    "ask_for_quantity": "Their price is a stretch for this quality; say that lightly. Then ask what would "
    "help "
    "you do more for them: a larger quantity or regular orders. Name no quantity yourself: a quantity comes "
    "only from the buyer or from our quotation.",
    "ask_for_target": "They named no figure: ask which price they have in mind, or whether they could take a "
    "larger quantity or order today.",
}
# D67 (#9): how the offer names what the buyer gave for it (goodwill: nothing to name)
_TRADE: dict[str, str] = {
    "quantity_increase": " for the larger quantity",
    "repeat_order": " for regular orders",
    "firm_order": " for a firm order today",
    "other_pitch": ", in return for the commitment the buyer offered",
}
# §5 / §7A.1 (4 Dec audit): the price is countered and agreed only while the quote is discussed; after the
# final quote (READY_TO_CLOSE and later) reopening it is the salesperson's move
_DISCUSSED: Final = frozenset({DealStage.QUOTATION, DealStage.NEGOTIATION})
_HISTORY_TURNS: Final = 8  # #326: the reading carries only the facts it needs
_TURN_CHARS: Final = 400
_SUMMARY_CHARS: Final = 600
# 19 Dec (final live test, e03): "stop" is its own reading, so a request to stop messages is never read as a
# refusal of the quotation (which on a locked order got the locked-order line and no stop question, §8.1)
Intent = Literal["counter", "accept", "question", "change", "reject", "stop", "closing", "other"]
Status = Literal["ok", "handoff", "conversation", "held"]

_READ: Final = (
    "You read ONE message from a buyer who has our quotation, together with the conversation so far, and "
    "record what the buyer means. You never write to the buyer and never decide a price. Fill every field; "
    "one "
    'with nothing to record is "" (or none). Write numbers as digits.\n'
    "intent, the buyer's main point:\n"
    "- counter: the buyer wants a better price or deal: proposes a price or a target, finds the price too "
    "high, asks for a discount or our best price.\n"
    "- accept: the buyer agrees to the quotation or to our latest offer, in any wording or language. For a "
    "quotation of several lines, agreeing to the quotation agrees to all of its lines.\n"
    "- question: a question about the quotation as sent: its prices, total, quantities, validity, delivery "
    "time or Incoterm.\n"
    "- change: the buyer asks for something different from the quotation: another product or size, a "
    "specification, printing, a different quantity (also when they only ask what another quantity would "
    "cost), a delivery time, date, place or Incoterm, samples, documents or certificates, or a complaint.\n"
    "- reject: the buyer declines the quotation.\n"
    "- stop: the buyer asks us to stop messaging them (here or anywhere) or to delete their data, in any "
    "words or language. Not a stop: 'stop, let me check', or a wish to be contacted on another channel. "
    "A request to stop messages is stop, never reject.\n"
    "- closing: only thanks, a goodbye or 'I will get back to you', with nothing to answer.\n"
    "- other: anything else, such as a question about our products, factory or company.\n"
    "ask_unit_price: the price the buyer proposed for one unit or one piece, ONLY if they wrote that "
    "number, with or without a currency ('reduce it to 40000'), here or, when they now insist on it without "
    "writing it again ('no, that is my final price'), in an earlier message; price_per: 'unit' when that "
    "price is for one unit (one pack of the quoted pieces, the way our "
    "quotation prices it), 'piece' when it is for a single piece, 'kg' or 'roll' when it is for that; "
    "ask_total: the amount the buyer proposed for the whole order instead of a price per unit (for example "
    "'I can pay 18 for all of it'), ONLY if they wrote that number, and then ask_unit_price stays empty; "
    "ask_quantity: the quantity the buyer stated, as they wrote it, only if they stated one; quantity_in: "
    "'unit' when it counts units (packs), "
    "'piece' when it counts single pieces, 'kg', 'roll' or 'carton' when it counts those; none when our "
    "quotation counts kg and they give a bare number ('make it 60'). A quantity they put as a difference to "
    "our quotation ('5 more units', 'double it', 'half of that') is worked out from the quoted one: 12 units "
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
    "example 'in two weeks' or 'the end of January'); only if they named one.\n"
    "change_lines (only when our quotation has several lines): every line the buyer wants at another "
    "quantity, by its number in our quotation, each with its new quantity and quantity_in; 'both', 'all' "
    "and 'each' mean every line. ask_quantity then stays empty; use ask_quantity alone when they did not "
    "say which line.\n"
    "change_is_firm (a new quantity or date): true when the buyer tells us to make the change or orders that "
    "quantity ('make it 10 units', 'please change the delivery to 20 January', 'I will take 10'); false when "
    "they ask, wonder or compare ('what about 10?', 'could you do 10 units?').\n"
    "change_else (change only): anything else in THIS quotation they want changed besides the quantity and "
    'the date (a place, an Incoterm, a product, printing ...), in their words; "" when there is nothing '
    'else. A question, or anything about another enquiry, is no change of this quotation: "".\n'
    "other_question (change only): a question that comes with the change and is about something else "
    '(another enquiry, our products, certificates, where we deliver ...), in their words; "" when there is '
    "none. "
    'Asking whether the change is possible or what it costs is part of the change: "".\n'
    "payment: the part of the message about paying us (an advance or deposit, credit, a bank transfer or "
    'bank details, a letter of credit, cash, instalments, payment terms), copied in the buyer\'s words; "" '
    "when the message says nothing about payment. A message can agree AND speak about payment: then "
    "intent=accept and payment is set."
)
# #251: what "about the open request" means for each kind (the model reads it; no word list)
_OPEN_REQUEST: Final[dict[str, str]] = {
    "special_price": (
        "OPEN REQUEST: the buyer asked for a price only our manager can give, and the manager is deciding "
        "it. "
        "Set about_open_request=true when the message chases that answer or asks for that price again; false "
        "when the buyer now agrees to a price we gave or names another price, and for anything else, such as "
        "a product question, a change or payment."
    ),
    "change_request": (
        "OPEN REQUEST: the buyer asked for a change to the quotation and our salesperson is deciding it; a "
        "revised quotation follows. Set about_open_request=true when the message chases or repeats that "
        "change, or talks price (a new price, a counter-offer, a discount or an acceptance): the new price "
        "comes with the revised quotation. False for anything else."
    ),
    "review": (
        "OPEN REQUEST: our team is looking into something the buyer raised. Set about_open_request=true only "
        "when the message chases it; false for anything else: a price, a counter-offer and an agreement are "
        "answered as usual."
    ),
}
# 19 Dec: where the agreement stands (DealContext.agreement), for the reading
_AGREEMENT: Final[dict[str, str]] = {
    "to_confirm": (
        "WAITING FOR THE BUYER'S YES: the buyer agreed and we read the agreed terms back and asked them to "
        "confirm before our team prepares the final quotation. intent=accept when the buyer confirms those "
        "terms, in any wording or language; counter when they now want a better price; change when they want "
        "anything else different."
    ),
    "locked": (
        "LOCKED ORDER: the buyer already confirmed the terms and our salesperson has the order; we no longer "
        "discuss its price or terms. Read the intent as usual: counter when they still talk price, reject "
        "when they no longer want it, other for anything else (another product, tracking the order, our "
        "company)."
    ),
}
# #368 (26 Dec): the change we read back, and the revised quotation our salesperson is approving
_CHANGE_WAITS: Final = (
    "CHANGE WAITING FOR THE BUYER'S YES: we read this change to our quotation back to the buyer and asked "
    "whether to revise the quotation with it: {text}. change_answer=yes when this message agrees to it, in "
    "any wording or language (also when they ask us to go ahead with it or to send the new quotation), and "
    "then intent=change, never accept; change_answer=no when they no longer want it or want the quotation as "
    "we sent it; none when the message does not answer it. When they now name another quantity or date, read "
    "it in ask_quantity / change_lines / needed_by. When they want only a part of it ('no, only the lid'): "
    "intent=change, change_answer=no, change_is_firm=true, and give the part they do want there."
)
_REVISION_WAITS: Final = (
    "REVISED QUOTATION IN PREPARATION, with our salesperson for approval; the buyer gets it shortly with its "
    "price. It says: {text}. Read the intent as usual; another quantity or date than this is a change."
)
# how the FAST tier answers an intent that needs no CRM verdict
_HOW: Final[dict[str, str]] = {
    "counter": "The buyer wants a better price but named no figure for a quotation of several products: ask "
    "warmly which product and what price they have in mind. Offer no new price.",
    "question": "Answer the buyer's question about the quotation. When they ask about their price request "
    "and a newer quotation was sent, tell them its price exactly as listed under ALLOWED PRICES; never recap "
    "the earlier asks or offers (live test 17 Dec).",
    "reject": "The buyer declined: take it with grace, and ask the one thing that would make it work for "
    "them "
    "(the price, the quantity, the date or another product).",
    "closing": "Reply in one or two short, warm sentences: thank the buyer and say they can write any time.",
}


_Counted = Annotated[Counted | None, *one_of("unit", "piece", "kg", "roll", "carton")]


_OTHER_MONEY: Final = (
    "The buyer named a price in {theirs}. Our quotation is in {ours} and we quote in AED or US dollars only. "
    "Say so in a friendly way and ask which price they have in mind in {ours}. Never convert their figure "
    "yourself and never repeat it."
)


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
    # 19 Dec (live test: the buyer's target "18" never reached the CRM): a total for the whole order; the
    # graph turns it into a price per unit (`_from_total`), never the model
    ask_total: Number = Field(
        default=None, description="The amount the buyer proposed for the whole order, if written as a total"
    )
    ask_quantity: Number = Field(
        default=None, description="The quantity the buyer stated, if any, digits only"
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
    # #368 (26 Dec, Hamthan: "one new revision, after the customer confirms it, not on every mention"): the
    # change to the quantity or the date, read by meaning; the CRM decides what happens to the quotation
    needed_by: Day = Field(
        default=None, description="The date the buyer now wants the goods by (YYYY-MM-DD), if they named one"
    )
    change_lines: list[LineAsk] = Field(
        default_factory=list,
        description="Several lines only: every quotation line the buyer wants at another quantity",
    )
    change_is_firm: bool = Field(
        default=False,
        description="True when the buyer tells us to make this change of quantity or date, not when they ask",
    )
    change_else: Text = Field(
        default=None,
        description="intent=change only: what else they want changed in this quotation, never a question",
    )
    # 27 Dec (live check): it was answered from thin facts or not at all once the change drafted a revision
    other_question: Text = Field(
        default=None, description="intent=change only: a question about something else in the same message"
    )
    change_answer: Annotated[Literal["yes", "no"] | None, *one_of("yes", "no")] = Field(
        default=None, description="Only when the instructions name a change waiting for the buyer's yes"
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
        default=False, description="True only when the instructions name an open request and this is about it"
    )


class DealState(TypedDict, total=False):
    text: str
    history: list[BaseMessage]  # #247: the conversation so far, for the reading
    ask: dict[str, Any]
    worked_out: bool  # 27 Dec: a quantity the buyer did not write; read back before it changes anything
    other_money: str | None  # 27 Dec: the currency of a price that is not in our quotation's money
    verdict: dict[str, Any] | None
    change: dict[str, Any] | None  # #368: what the CRM did with a new quantity or date
    confirmed: bool  # 19 Dec: the buyer said yes to the terms we read back
    also_asked: str | None  # 27 Dec: the question that came with the change (GraphRunner answers it)
    reply: str
    status: Status  # "conversation": not about the quotation, the conversation agent answers (GraphRunner)


@dataclass(frozen=True, slots=True)
class _Reply:
    """One part of the reply. `fixed`: a fixed sentence, so the AI writes the question after it (#150)."""

    text: str
    status: Status = "ok"
    fixed: bool = False
    more: bool = False  # 19 Dec: the question after it asks about the buyer's next order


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


async def _reading(
    model: Runnable[LanguageModelInput, BuyerAsk],
    ctx: AgentContext,
    text: str,
    history: Sequence[BaseMessage],
) -> BuyerAsk:
    """The ONE reading of the message (#247). 27 Dec (real model, once in 19 readings): "change" with every
    other field left out. Our salesperson would get a card for a message the AI can read, so it is read once
    more; empty again, they get the buyer's words (§13)."""
    messages = [SystemMessage(_reading_prompt(ctx, history)), HumanMessage(text)]
    ask = await model.ainvoke(messages)
    if ask != BuyerAsk(intent="change"):
        return ask
    log.info("deal.read_again", reason="empty_change")
    return await model.ainvoke(messages)


def _worked_out(ask: BuyerAsk, text: str, ctx: AgentContext) -> bool:
    """A quantity the buyer did not write ("5 more units", "double it", "fifteen"): the model worked it out,
    so it is read back before it changes a quotation, as a price they never wrote is dropped (`_grounded`).
    The figures of our quotation and of the change we read back are known to both sides."""
    known = figures(f"{text}\n{ctx.deal.pending_change or ''}")
    if (quote := ctx.deal.latest_quote) is not None:
        known |= {ln.quantity for ln in quote.lines}
    named = [c.quantity for c in ask.change_lines]
    if not named and ask.ask_quantity is not None:
        named = [ask.ask_quantity]
    return any(quantity not in known for quantity in named)


def _kg_or_rolls(ask: BuyerAsk, ctx: AgentContext) -> bool:
    """#363 (27 Dec): a bare figure ("make it 60", "60 units") for foil quoted in kg that was asked for in
    rolls: read back in kg before it changes anything."""
    bare = (None, "unit")
    if ask.change_lines:
        return any(c.quantity_in in bare and rolls_of(ctx.deal, c.line) for c in ask.change_lines)
    return ask.ask_quantity is not None and ask.quantity_in in bare and bool(rolls_of(ctx.deal, None))


def _in_line_unit(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """#362 (26 Dec, the units standard) / #363: the CRM judges a price per unit of the quotation line and a
    quantity in its units (`in_line_units`, `in_line_price`: exact Decimal, never the model). Several lines
    count each in its own unit; without a line, in the unit they all share, else as read (`_for_a_person`).
    What our own figures cannot turn into it goes to the salesperson in the buyer's words (§13)."""
    ask, deal = _of_the_only_line(ask, ctx), ctx.deal
    update: dict[str, Any] = {}
    if ask.ask_unit_price is not None:
        update["ask_unit_price"] = in_line_price(deal, ask.ask_unit_price, ask.price_per)
    if ask.ask_quantity is not None:
        update["ask_quantity"] = in_line_units(deal, None, ask.ask_quantity, ask.quantity_in)
    lines = [in_line_units(deal, c.line, c.quantity, c.quantity_in) for c in ask.change_lines]
    if None in update.values() or None in lines:
        return _in_their_words(ask)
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
    return ask.model_copy(update=update) if update else ask


def _in_their_words(ask: BuyerAsk) -> BuyerAsk:
    """ "5 cartons" of an item whose carton nobody counted yet, a price per roll without its weight: the whole
    message is a change request for the salesperson. A message that changes nothing is read as it is."""
    if ask.intent not in ("counter", "accept", "change") and ask.change_answer != "yes":
        return ask
    log.info("deal.count_not_known", quantity_in=ask.quantity_in, price_per=ask.price_per)
    counted = ask.ask_quantity is not None or bool(ask.change_lines)
    return BuyerAsk(
        intent="change",
        change_type="quantity" if counted else "other",
        change_field="quantity" if counted else "price",
        payment=ask.payment,
        about_open_request=ask.about_open_request,
    )


def _yes_to_the_change(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """27 Dec: "yes ok, go ahead" to the change we read back, filed as an agreement: it agrees to the change,
    never to the quotation the change replaces (the old terms were read back instead)."""
    if not ctx.deal.pending_change or ask.change_answer != "yes" or ask.intent not in ("accept", "change"):
        return ask
    ours = {ctx.deal.latest_offer}
    if (quote := ctx.deal.latest_quote) is not None:
        ours |= {ln.unit_price for ln in quote.lines}
    if ask.ask_unit_price is not None and ask.ask_unit_price not in ours:
        return ask  # another price in the same breath: the CRM judges it
    return ask.model_copy(update={"intent": "change", "ask_unit_price": None})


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


def _from_total(ask: BuyerAsk, ctx: AgentContext) -> BuyerAsk:
    """19 Dec (Hamthan's live test: "18" for the whole order never reached the ladder): a total the buyer
    wrote for a one-line quotation becomes the price per line unit the CRM's rules judge (#362: per unit):
    the total divided by the buyer's quantity, else the quoted quantity (exact Decimal, the unit-price
    places). Several lines: no split is guessed; the reading's intent is answered without a CRM verdict."""
    quote = ctx.deal.latest_quote
    if ask.ask_unit_price is not None or ask.ask_total is None or quote is None or len(quote.lines) != 1:
        return ask
    quantity = ask.ask_quantity or quote.lines[0].quantity
    if not quantity or quantity <= 0:
        return ask
    log.info("deal.total_to_unit_price", quantity=str(quantity), **content(ask_total=ask.ask_total))
    return ask.model_copy(update={"ask_unit_price": q(ask.ask_total / quantity, UNIT_PRICE_PLACES)})


def _qty_words(quantity: Decimal, unit: str, pieces_per_unit: int) -> str:
    """ "6 units (6,000 pcs)" for a line in units (#362), else "6,000 pcs" or "7.5 kg"."""
    return quantity_words(quantity, pieces_per_unit, unit)


def _normalised(ask: BuyerAsk, text: str) -> BuyerAsk:
    """A payment the model filed as a change is the message's payment part (#249), not a quotation change."""
    if ask.intent != "change" or ask.change_type != "payment":
        return ask
    words = ask.payment or ask.requested or text
    return ask.model_copy(update={"intent": "other", "payment": words, "change_type": None})


def _transcript(history: Sequence[BaseMessage]) -> str:
    """The last turns as plain lines, oldest first (#247: the reading sees the history). Plain text, not chat
    messages: some models refuse a history that starts with our own message."""
    rows: list[str] = []
    for m in list(history)[-_HISTORY_TURNS:]:
        if isinstance(m, HumanMessage | AIMessage) and m.text.strip():
            who = "Us" if isinstance(m, AIMessage) else "Buyer"
            rows.append(f"{who}: {m.text.strip()[:_TURN_CHARS]}")
    return "\n".join(rows)


def _quote_facts(ctx: AgentContext) -> str:
    """What the buyer was quoted, as the buyer saw it: never a cost, a minimum or a ladder step."""
    d = ctx.deal
    out = [today_fact(d), f"Deal currency: {d.currency}."]
    if (quote := d.latest_quote) is not None:
        lines = "; ".join(  # #362: a line in units names its pieces and is priced per unit
            f"{n}. {ln.description}: {_qty_words(ln.quantity, ln.unit, ln.pieces_per_unit)}{_rolls(ctx, n)} "
            f"at {quote.currency} {plain(ln.unit_price)} {per_words(ln.pieces_per_unit, ln.unit)}"
            for n, ln in enumerate(quote.lines, start=1)
        )
        out.append(f"Our quotation has {len(quote.lines)} line(s): {lines}.")
        if quote.delivery_time_text:
            out.append(f"Its delivery time: {quote.delivery_time_text}.")
        if quote.freight is not None:  # #322: priced by our salesperson, never by the AI
            freight = f"{quote.currency} {plain(quote.freight)}"
            out.append(f"Freight, a separate line priced by our salesperson: {freight}.")
    if d.allowed_prices:
        seen = "; ".join(f"{p.currency} {plain(p.amount)} ({p.label})" for p in d.allowed_prices)
        out.append(f"Amounts the buyer has seen from us: {seen}.")
    return " ".join(out)


def _rolls(ctx: AgentContext, line_no: int) -> str:
    """ " (50 rolls)" beside the kg of a foil line, so "5 rolls more" can be worked out."""
    rolls = rolls_of(ctx.deal, line_no)
    return "" if rolls is None else f" ({quantity_words(rolls, 1, 'rolls')})"


def _reading_prompt(ctx: AgentContext, history: Sequence[BaseMessage]) -> str:
    parts = [_READ, _quote_facts(ctx)]
    if ctx.deal.agreement is not None or _locked(ctx):
        parts.append(_AGREEMENT[ctx.deal.agreement or "locked"])
    if ctx.deal.open_request is not None:
        parts.append(_OPEN_REQUEST[ctx.deal.open_request])
    if ctx.deal.pending_change:
        parts.append(_CHANGE_WAITS.format(text=ctx.deal.pending_change))
    if ctx.deal.revision_waiting:
        parts.append(_REVISION_WAITS.format(text=ctx.deal.revision_waiting))
    if ctx.summary:
        parts.append(f"Earlier in this conversation: {ctx.summary[:_SUMMARY_CHARS]}")
    if turns := _transcript(history):
        parts.append(f"The conversation so far, oldest first:\n{turns}")
    return "\n\n".join(parts)


def _locked(ctx: AgentContext) -> bool:
    """19 Dec: the order is locked (the final quote waits for Approval 2 or was approved). §5 / §7A.1 (4 Dec
    audit): the price is countered and agreed only while the quote is discussed."""
    return ctx.deal.agreement == "locked" or ctx.deal.stage not in _DISCUSSED


def _confirming(ctx: AgentContext, ask: BuyerAsk) -> bool:
    """19 Dec: the buyer says yes to the terms we read back: the same price and quantity, or none named
    (27 Dec: "yes, but make it 120 units" locked the order at 100)."""
    return (
        ctx.deal.agreement == "to_confirm"
        and ask.intent == "accept"
        and ask.ask_unit_price in (None, ctx.deal.latest_offer)
        and (ask.ask_quantity is None or ask.ask_quantity in _agreed(ctx))
    )


def _agreed(ctx: AgentContext) -> set[Decimal]:
    """The quantity of the terms we read back: what our newest offer was made for, else the quotation's (of
    several lines, any of theirs)."""
    quote = ctx.deal.latest_quote
    quoted = {ln.quantity for ln in quote.lines} if quote is not None else set()
    if (offered := ctx.deal.latest_offer_quantity) is None:
        return quoted
    return quoted | {offered} if len(quoted) > 1 else {offered}


def _on_hold(ctx: AgentContext, ask: BuyerAsk) -> bool:
    """#251: our team is deciding a request on this deal and the reading says this message is about it. 27 Dec
    (live test: "agree, finalize it" got a holding line): an agreement, or a price of theirs, is held only
    while a changed quotation is prepared; the CRM answers the rest."""
    if ctx.deal.open_request is None or not ask.about_open_request or ask.intent == "stop":
        return False
    return ctx.deal.open_request == "change_request" or ask.intent not in ("accept", "counter")


def _order_change(ctx: AgentContext, ask: BuyerAsk) -> OrderChange | None:
    """#368: the change of quantity or date this message makes to the quotation the buyer has, or None. A yes
    to the change we read back carries nothing new; an agreement to a smaller quantity or another date is not
    an agreement to the quotation as it is; a larger quantity in the same price tier stays a trade (§12.2)."""
    if _for_a_person(ctx, ask):
        return None
    if ctx.deal.pending_change and ask.change_answer == "yes" and ask.ask_unit_price is None:
        return _named(ask, firm=True)
    named = ask.ask_quantity is not None or ask.needed_by is not None or bool(ask.change_lines)
    if not named or ask.intent in ("question", "reject", "stop", "closing", "other"):
        return None
    quote = ctx.deal.latest_quote
    with_price = ask.intent == "counter" and ask.ask_unit_price is not None
    if with_price and ask.needed_by is None and not ask.change_lines:
        return None if quote is not None else _named(ask)
    if ask.intent == "accept":
        if quote is not None and ask.needed_by is None and not _but_another_quantity(ctx, quote, ask):
            return None  # the CRM judges the price and the larger quantity together
        return _named(ask, firm=True)
    return _named(ask)


def _but_another_quantity(ctx: AgentContext, quote: QuoteView, ask: BuyerAsk) -> bool:
    """ "OK, but ..." with another quantity than quoted (or than the terms we read back): a smaller one on a
    quotation of one line (a larger one is a trade), any other one on a quotation of several."""
    if len(quote.lines) == 1:
        ours = min(_agreed(ctx)) if ctx.deal.agreement == "to_confirm" else quote.lines[0].quantity
        return ask.ask_quantity is not None and ask.ask_quantity < ours
    if ask.change_lines:
        return True  # the CRM knows when these are the quoted quantities
    return ask.ask_quantity is not None and ask.ask_quantity not in {ln.quantity for ln in quote.lines}


def _for_a_person(ctx: AgentContext, ask: BuyerAsk) -> bool:
    """A quantity no revision may be made from: a line taken out ("no lids"), or pieces for lines whose units
    hold different pieces when the buyer named none (20,000 pcs must never become 20,000 units). The
    salesperson gets the buyer's words as a change request (§13)."""
    if any(c.quantity <= 0 or c.line < 1 for c in ask.change_lines):
        return True
    if ask.ask_quantity is None or ask.change_lines:
        return False
    return ask.ask_quantity <= 0 or (ask.quantity_in == "piece" and len(set(packs(ctx.deal))) > 1)


def _as_they_know_it(ctx: AgentContext, change: OrderChange, state: DealState) -> OrderChange:
    """27 Dec: a figure they did not write is no clear order, and naming a change once more is no yes to a
    question that never reached them."""
    if state.get("worked_out"):
        change = change.model_copy(update={"confirmed": False})
    waits = ctx.deal.pending_change
    if waits and not change.confirmed and not read_back_heard(waits, state.get("history") or []):
        change = change.model_copy(update={"first_mention": True})
    return change


def _with_price(ctx: AgentContext, ask: BuyerAsk) -> bool:
    """A price and a new date in one counter-offer: the CRM judges the price first."""
    return ask.intent == "counter" and ask.ask_unit_price is not None and ctx.deal.latest_quote is not None


async def _also_change(
    ctx: AgentContext, text: str, change: OrderChange, v: CounterVerdict
) -> OrderChangeResult | None:
    """#368: the date that came with a price. Their price is ours too (accept), or its quantity was already
    revised: the revision takes the date as well; a counter-offer: price and date are asked in one question.
    None while a person decides the price."""
    if v.kind not in (CounterVerdictKind.ACCEPT, CounterVerdictKind.COUNTER, CounterVerdictKind.REQUOTE):
        return None
    settled = v.kind is CounterVerdictKind.ACCEPT or (v.change is not None and v.change.kind == "revision")
    change = change.model_copy(update={"confirmed": settled})
    result = await _changed(ctx, change, text)
    return None if result.kind == "same" else result


async def _changed(ctx: AgentContext, change: OrderChange, text: str) -> OrderChangeResult:
    """The CRM's answer to a change; one that needs the buyer's yes is said in every case (`read_back`)."""
    result = await ctx.gateway.change_order(ctx.deal_id, change, text, ctx.spec.role)
    ctx.log.read_back = result.text if result.kind == "ask" else None
    return result


def _named(ask: BuyerAsk, *, firm: bool = False) -> OrderChange:
    """What the message names, for the CRM; after a "no" to what we read back it is all they want."""
    return OrderChange(
        quantity=None if ask.change_lines else ask.ask_quantity,
        lines=tuple(LineQuantity(line_no=c.line, quantity=c.quantity) for c in ask.change_lines),
        needed_by=ask.needed_by,
        confirmed=firm or ask.change_is_firm,
        instead=ask.change_answer == "no",
    )


def _several_lines(ctx: AgentContext) -> bool:
    quote = ctx.deal.latest_quote
    return quote is None or len(quote.lines) != 1


async def _change_request(
    ctx: AgentContext, text: str, type: ChangeType, field: str, requested: str
) -> _Reply:
    """§13.1 / #250: the salesperson gets the card; the buyer the fixed acknowledgement (no price, no
    promise), with the AI's question after it."""
    await ctx.gateway.raise_change_request(
        ctx.deal_id, type, text, (ChangeField(field=field, requested=requested[:500]),), ctx.spec.role
    )
    ctx.log.passed_on = True
    return _Reply(_change_line(ctx, type), fixed=True)


def _change_line(ctx: AgentContext, type: ChangeType = "other") -> str:
    """#376 (26 Dec): a question gets an answer, only a change gets an updated quotation."""
    line = Phrase.QUESTION_PASSED if type == "question" else Phrase.CHANGE_REQUEST
    return ctx.prompts.phrase(line, ctx.language).format(
        name=team_member(ctx.deal.salesperson_name, ctx.language), hours=ctx.deal.change_request_hours
    )


async def _by_change(
    models: ModelSet, ctx: AgentContext, text: str, ask: BuyerAsk, r: OrderChangeResult
) -> _Reply:
    """#368: the answer to a new quantity or date. The question is asked once, only when the buyer has not
    told us clearly; a confirmed change gets the fixed line, and nothing about a price before the salesperson
    approved it (§12.2 rule 5)."""
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    if r.kind == "revision":
        fixed = ctx.prompts.phrase(Phrase.REVISED_QUOTE, ctx.language).format(name=name)
        return _Reply(await _and_the_rest(ctx, text, ask, fixed), fixed=True)
    if r.kind == "person":  # the CRM raised the card with the buyer's words
        return _Reply(_change_line(ctx), fixed=True)
    if r.kind == "bad_date":
        how = (
            f"The delivery date the buyer named ({r.text}) has already passed. Say so politely and ask ONE "
            "question: by which date they need the order. Promise no date."
        )
    elif r.kind == "same":
        how = (
            f"The buyer's quotation already says this: {r.text}. Tell them so in one short sentence and ask "
            "whether they would like to go ahead with it. State no new amount."
        )
    else:
        how = (
            f"The buyer asks about a change to their quotation: {r.text}. Read exactly this change back in "
            "one sentence, then ask ONE short yes / no question: whether we should revise the quotation with "
            f"it. If the quantity changes, say {name} sends the revised quotation with its price. State no "
            "price and no total, promise no delivery date, and ask nothing else."
        )
    if ask.other_question:
        how += (
            f' Do not answer their question "{ask.other_question[:300]}": a colleague does, in this message.'
        )
    reply = await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices)
    return _Reply(await _and_the_rest(ctx, text, ask, reply))


async def _and_the_rest(ctx: AgentContext, text: str, ask: BuyerAsk, reply: str) -> str:
    """The same message also asks for something only the salesperson decides (a place, printing ...): it goes
    to them as a card, and the buyer hears that too."""
    if ask.intent != "change" or not ask.change_else:
        return reply
    kind: ChangeType = "other" if ask.change_type in (None, "quantity") else ask.change_type
    card = await _change_request(ctx, text, kind, ask.change_field or kind, ask.change_else)
    return f"{card.text} {reply}"


def _asks_more(ask: BuyerAsk, state: DealState) -> bool:
    """27 Dec: "no, keep 100 units, but can you do AED 115?" got only the "no" answered: the CRM's offer never
    reached the buyer, nor did a question, an agreement, a stop or another change in the same message."""
    if state.get("verdict") is not None or state.get("confirmed"):
        return True
    if ask.intent == "change":
        return bool(ask.change_else) or ask.change_type not in (None, "quantity", "delivery")
    return ask.intent in ("counter", "accept", "question", "stop")


async def _keep_as_sent(ctx: AgentContext) -> None:
    """#368: no to the change we read back: the quotation stays as we sent it."""
    await ctx.gateway.drop_change(ctx.deal_id, ctx.spec.role)
    ctx.deal = ctx.deal.model_copy(update={"pending_change": None})


async def _drop(models: ModelSet, ctx: AgentContext, text: str) -> _Reply:
    """The message says only that "no"."""
    how = (
        "The buyer does not want the change: their quotation stays as we sent it. Confirm that in one short "
        "sentence and ask whether they would like to go ahead with it."
    )
    return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices))


async def _payment(ctx: AgentContext, text: str, ask: BuyerAsk) -> str | None:
    """#249 / §13 "Payment" (D13, #7): the payment part of a message goes to the salesperson as a card, also
    when the same message agrees to the quotation (the agreement is still recorded); the buyer is told who
    goes through it, never promised an updated quotation. None when the reading found no payment part."""
    if not ask.payment:
        return None
    fields = (ChangeField(field="payment_terms", requested=ask.payment[:500]),)
    await ctx.gateway.raise_change_request(ctx.deal_id, "payment", text, fields, ctx.spec.role)
    ctx.log.passed_on = True
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    return ctx.prompts.phrase(Phrase.PAYMENT_TO_SALESPERSON, ctx.language).format(name=name)


def _confirm_terms(
    ctx: AgentContext, v: CounterVerdict, ask: BuyerAsk
) -> tuple[str, tuple[AllowedPrice, ...], str]:
    """§14.2: confirm back product, quantity, unit price, total, delivery time and Incoterm. The agreed total
    is the CRM's price x the agreed quantity (exact Decimal), the only new amount allowed. The last part is
    the terms alone, for the fixed read-back."""
    assert v.offer_unit_price is not None
    quote = ctx.deal.latest_quote
    line = quote.lines[0] if quote and quote.lines else None
    # the CRM's quantity (the final quote's), never the buyer's words alone (4 Dec audit, §12.3)
    qty = v.quantity or ask.ask_quantity or (line.quantity if line else None)
    parts = [f"unit price {_offer_words(v)}"]
    agreed: tuple[AllowedPrice, ...] = ()
    if qty is not None:
        total = q(v.offer_unit_price * qty, MONEY_PLACES)  # #362: units x the price per unit
        agreed = (AllowedPrice(amount=total, currency=v.currency, label="agreed total before VAT"),)
        per = line.pieces_per_unit if line else (v.pieces_per_unit or 1)
        words = _qty_words(qty, line.unit if line else "pcs", per)
        parts.insert(0, words + (f" of {line.description}" if line else ""))
        # live Telegram test, 3 Dec: "Total: AED 1,500.00" next to a quotation of AED 1,575.00 (VAT included)
        # read as two different prices; the price times the quantity is the amount before VAT
        parts.append(f"total before VAT {v.currency} {display(total, v.currency):,} (say 'before VAT')")
    if quote and quote.delivery_time_text:
        parts.append(f"delivery {quote.delivery_time_text}")
    if quote and quote.incoterm:
        parts.append(_incoterm_words(ctx, quote.incoterm))
    terms = "; ".join(parts)
    how = (
        "Read back exactly these agreed terms: " + terms + ". Then ask the buyer to confirm them "
        "with a clear yes, so you can prepare the final quotation. Be glad about the deal in a few words. "
        "Never mention the team, an approval or payment."
    )
    return how, agreed, terms.replace(" (say 'before VAT')", "").replace(" (name no freight amount)", "")


def _incoterm_words(ctx: AgentContext, incoterm: str) -> str:
    """19 Dec (live test: "EXW terms" to a buyer who wants it delivered to Chennai): an ex-works price is the
    price at our Ajman factory; when the buyer asked for delivery, the read-back says our salesperson arranges
    it and quotes it (#322: the AI never prices freight)."""
    if incoterm.upper() != "EXW":
        return f"Incoterm {incoterm}"
    lines = ctx.deal.requirements
    place = next((p for r in lines if (p := r.delivery_city or r.delivery_country)), None)
    wants_delivery = any(r.delivery_terms == "deliver" for r in lines) or (
        place is not None and not any(r.delivery_terms == "collect" for r in lines)
    )
    if not wants_delivery:
        return "price ex-works our Ajman factory (EXW), collected by the buyer"
    to = f" to {place}" if place else ""
    return (
        f"price ex-works our Ajman factory (EXW); the delivery{to} is arranged and quoted by our salesperson "
        "(name no freight amount)"
    )


def _offer_price(v: CounterVerdict) -> AllowedPrice:
    """#151 / #362 (26 Dec): the CRM's offer is already per unit of the line (in fils), the way its ladder
    counts it; the AI states exactly that figure."""
    assert v.offer_unit_price is not None
    label = f"offer {per_words(v.pieces_per_unit or 1, v.unit)}"
    return AllowedPrice(amount=v.offer_unit_price, currency=v.currency, label=label)


def _offer_words(v: CounterVerdict) -> str:
    """#151 / #282 / #362: an offer is stated per unit with the pieces beside ("AED 54.00 per unit of 500
    pcs"), never as a piece price with five decimals; an item sold by the piece keeps its piece price, foil
    its price per kg (#363)."""
    assert v.offer_unit_price is not None
    return f"{v.currency} {plain(v.offer_unit_price)} {per_words(v.pieces_per_unit or 1, v.unit)}"


def _confirm_items(ctx: AgentContext) -> str:
    """#248: a quotation of several lines agreed in words: every line is confirmed back without a new amount
    (the agreed total comes with the final quotation the CRM drafts for Approval 2, §14.3)."""
    quote = ctx.deal.latest_quote
    lines = quote.lines if quote else ()
    items = "; ".join(
        f"{_qty_words(ln.quantity, ln.unit, ln.pieces_per_unit)} of {ln.description}" for ln in lines
    )
    head = f"Read back the agreed items: {items}. " if items else ""
    return (
        f"{head}Ask the buyer to confirm them with a clear yes; the final quotation with the agreed prices "
        "and total follows. State no new amount. Never mention the team, an approval or payment."
    )


def _items(ctx: AgentContext) -> str:
    """What the buyer ordered, as the locked-order line names it ("20,000 pcs of 8325 container")."""
    quote = ctx.deal.latest_quote
    if quote is not None and quote.lines:
        return "; ".join(
            f"{_qty_words(ln.quantity, ln.unit, ln.pieces_per_unit)} of {ln.description}"
            for ln in quote.lines
        )
    return "; ".join(r.product_text or r.product_sku or "" for r in ctx.deal.requirements) or ctx.deal.number


def _lock_line(ctx: AgentContext) -> str:
    """19 Dec (Hamthan, Q1): the order reference and what it is, locked at the agreed terms, the salesperson
    who has it and, when the CRM has one, their work phone for anything urgent."""
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    line = ctx.prompts.phrase(Phrase.ORDER_LOCKED, ctx.language).format(
        reference=ctx.deal.number, items=_items(ctx), name=name
    )
    if ctx.deal.salesperson_phone:
        urgent = ctx.prompts.phrase(Phrase.ORDER_LOCKED_URGENT, ctx.language)
        line = f"{line} {urgent.format(name=name, phone=ctx.deal.salesperson_phone)}"
    return line


async def _locked_order(ctx: AgentContext, text: str, ask: BuyerAsk) -> _Reply:
    """19 Dec: price talk on a locked order. A counter or a refusal is the salesperson's to decide, so it
    goes to them as a change request card with the buyer's words (§5 / §7A.1: never a ladder step or a second
    final quote); an agreement is already recorded. The buyer gets the locked-order line, then the AI's
    question about their next order (a new deal)."""
    if ask.intent in ("counter", "reject"):
        field = "price" if ask.intent == "counter" else "order"
        await ctx.gateway.raise_change_request(
            ctx.deal_id, "other", text, (ChangeField(field=field, requested=text[:500]),), ctx.spec.role
        )
        ctx.log.passed_on = True
    log.info("deal.locked_order", intent=ask.intent)
    return _Reply(_lock_line(ctx), fixed=True, more=True)


async def _confirmed(models: ModelSet, ctx: AgentContext, text: str) -> _Reply:
    """19 Dec: the buyer said yes to the terms we read back: the CRM drafts the final quote for Approval 2 and
    the order is locked. The reply thanks them, gives the enquiry reference ID (#374) and asks about their
    next order."""
    await ctx.gateway.mark_agreed(ctx.deal_id, ctx.spec.role)
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    how = (
        "The buyer has just confirmed the agreed terms. Thank them warmly in one or two short sentences: the "
        f"final quotation is being prepared and {name} sends it to them shortly; their enquiry reference "
        "ID is "
        f"{ctx.deal.number}. State no amount. Do not mention payment. Then ask ONE short question: whether "
        "they need another product or size from us, as a separate new order."
    )
    return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices))


def _logged(verdict: CounterVerdict) -> CounterVerdict:
    """WP-G4b: the CRM's answer to the counter (accept / counter / requote / manager / change request);
    the offer it allows only locally. The minimum price and the ladder never reach the AI, nor this line."""
    log.info(
        "deal.verdict",
        kind=str(verdict.kind),
        reason=verdict.reason,
        traded_for=verdict.traded_for,
        **content(offer_unit_price=verdict.offer_unit_price),
    )
    return verdict


async def _hold(models: ModelSet, ctx: AgentContext, text: str, history: Sequence[BaseMessage]) -> DealState:
    """#251 / #113 rule 1: while our team decides the open request, a message about it gets the fixed holding
    line (it names the request: the new price comes with the team's answer) and the AI's question; the
    salesperson is reminded (at most once an hour). No CRM verdict, no price."""
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    line = holding_line(ctx.prompts, ctx.deal.open_request, history, ctx.language, name)
    try:
        await ctx.gateway.realert(ctx.deal_id, "open_request", ctx.channel, ctx.spec.role)
    except Exception as exc:  # the buyer still gets the holding line; a failed reminder never fails the turn
        log.warning(
            "deal.realert_failed",
            error=type(exc).__name__,
            cause="realert_failed",
            fix=FIXES["realert_failed"],
        )
    log.info("deal.held", open_request=ctx.deal.open_request)
    return {"reply": await with_question(models, ctx, text, line), "status": "ok"}


async def _by_verdict(
    models: ModelSet,
    ctx: AgentContext,
    text: str,
    ask: BuyerAsk,
    v: CounterVerdict,
    *,
    also: OrderChangeResult | None = None,
) -> _Reply:
    """`also` (#368): the date that came with the price, asked in the same question."""
    if v.kind is CounterVerdictKind.CHANGE_REQUEST:  # quantity outside the tiers, or a custom item (D8)
        quote = ctx.deal.latest_quote
        line = quote.lines[0] if quote and len(quote.lines) == 1 else None
        per, unit = (line.pieces_per_unit, line.unit) if line else (1, "pcs")
        qty = _qty_words(ask.ask_quantity, unit, per) if ask.ask_quantity is not None else text
        kind: ChangeType = "quantity" if v.reason == "quantity_outside_tiers" else "other"
        return await _change_request(ctx, text, kind, "quantity" if kind == "quantity" else "price", qty)
    if v.kind is CounterVerdictKind.REQUOTE:  # §12.2 rule 5: no new price until the salesperson approves
        return await _by_change(models, ctx, text, ask, v.change or OrderChangeResult(kind="revision"))
    if v.kind is CounterVerdictKind.NEEDS_MANAGER and v.reason == "open_request":
        return _Reply("", "held")  # the manager is still deciding that price (`_hold`)
    if v.kind is CounterVerdictKind.NEEDS_MANAGER or v.offer_unit_price is None:
        ctx.log.handoff = True  # the CRM paused the AI and alerted the salesperson when it returned this
        return _Reply(ctx.prompts.phrase(Phrase.MANAGER_60, ctx.language), "handoff", fixed=True)
    offer = _offer_price(v)
    allowed = (offer, *ctx.deal.allowed_prices)  # the prices they already have from us may be named too
    if v.kind is CounterVerdictKind.ACCEPT:  # 19 Dec: read the terms back; the buyer's yes drafts the final
        await ctx.gateway.read_back_terms(ctx.deal_id, ctx.spec.role)
        safe = None
        if _several_lines(ctx):  # #248: every line is agreed; the final quotation carries the total
            how = _confirm_items(ctx)
        else:
            how, agreed, terms = _confirm_terms(ctx, v, ask)
            allowed = (*allowed, *agreed)
            safe = ctx.prompts.phrase(Phrase.TERMS_CONFIRM, ctx.language).format(terms=terms)
        return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", allowed, safe=safe))
    said = _offer_made(v).line(ctx.prompts, ctx.language)
    ask_next = _COUNTER_HOW.get(v.reason, _COUNTER_HOW["meet_halfway"])
    if also is not None and also.kind == "ask":
        ask_next = (
            f"The buyer also asks for this change to the quotation: {also.text}. Read it back and ask "
            "ONE yes / no question: whether we should revise their quotation with this price and this "
            "change. Promise no delivery date."
        )
    trade = _TRADE.get(v.traded_for or "", "")
    stands = v.traded_for is None  # the price they already have from us: no new move
    how = "Our price stays exactly" if stands else "Offer exactly"
    offer_text = f"{how} {_offer_words(v)}{trade}."
    safe = f"{said} {ctx.prompts.phrase(Phrase.OFFER_QUESTION, ctx.language)}"
    reply = await compose(models, ctx, text, f"{offer_text} {ask_next} {_SELL} {_RULES}", allowed, safe=safe)
    if not _says_offer(reply, v):
        # #243 (17 Dec live test): the CRM recorded this offer, so the buyer must read it before they can
        # accept it ("your last offer"); the fixed words go first when the model's reply left it out
        log.warning("deal.offer_not_said", cause="offer_not_in_reply", fix=FIXES["offer_not_in_reply"])
        reply = f"{said} {reply}"
    return _Reply(reply)


def _offer_made(v: CounterVerdict) -> OfferMade:
    """The CRM's counter-offer as the buyer is told it: per unit with its pieces, else per piece or kg."""
    assert v.offer_unit_price is not None
    return OfferMade(v.offer_unit_price, v.currency, v.pieces_per_unit or 1, v.unit)


def _says_offer(reply: str, v: CounterVerdict) -> bool:
    """The reply states the offer, in any script the price guard reads."""
    said = {m.amount for m in extract_prices(reply, default_currency=v.currency)}
    return v.offer_unit_price in said


async def _by_intent(models: ModelSet, ctx: AgentContext, text: str, ask: BuyerAsk) -> _Reply:
    """No CRM verdict: an agreement to a quotation of several lines, a change, a counter with no figure, a
    question, a refusal, a closing, or something for the conversation agent."""
    if ask.intent == "accept":  # #248: agreed in any wording; 19 Dec: every line is read back first
        await ctx.gateway.read_back_terms(ctx.deal_id, ctx.spec.role)
        how = _confirm_items(ctx)
        return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices))
    if ask.intent == "change":  # #250: read by meaning; the salesperson decides
        kind, field = ask.change_type or "other", ask.change_field or "other"
        return await _change_request(ctx, text, kind, field, ask.requested or text)
    if ask.intent in ("other", "stop"):  # a stop: the conversation agent asks the one question (#302)
        return _Reply("", "conversation")
    how = _HOW[ask.intent]
    return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices))


async def _answer(models: ModelSet, ctx: AgentContext, text: str, ask: BuyerAsk, state: DealState) -> _Reply:
    """The main part of the reply: a locked order (19 Dec), a new quantity or date (#368), the buyer's yes to
    the terms read back, the CRM's verdict on a price, or the reading's intent."""
    if _locked(ctx) and ask.intent in ("counter", "accept", "reject"):
        return await _locked_order(ctx, text, ask)
    if (raw := state.get("change")) is not None:
        change = OrderChangeResult.model_validate(raw)
        verdict = state.get("verdict")
        v = CounterVerdict.model_validate(verdict) if verdict is not None else None
        if v is not None and v.kind is CounterVerdictKind.COUNTER:
            return await _by_verdict(models, ctx, text, ask, v, also=change)
        return await _by_change(models, ctx, text, ask, change)
    if ctx.deal.pending_change and ask.change_answer == "no":
        await _keep_as_sent(ctx)
        if not _asks_more(ask, state):
            return await _drop(models, ctx, text)
    if ctx.deal.revision_waiting and ask.intent in ("counter", "accept"):
        name = team_member(ctx.deal.salesperson_name, ctx.language)
        return _Reply(ctx.prompts.phrase(Phrase.REVISION_WAITING, ctx.language).format(name=name), fixed=True)
    if state.get("confirmed"):
        return await _confirmed(models, ctx, text)
    if (verdict := state.get("verdict")) is not None:
        return await _by_verdict(models, ctx, text, ask, CounterVerdict.model_validate(verdict))
    if (money := state.get("other_money")) is not None and ask.intent == "counter":
        how = _OTHER_MONEY.format(theirs=money, ours=ctx.deal.currency)
        return _Reply(await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices))
    return await _by_intent(models, ctx, text, ask)


def _one_line(ctx: AgentContext) -> bool:
    return ctx.deal.latest_quote is not None and len(ctx.deal.latest_quote.lines) == 1


async def _judge(
    ctx: AgentContext, text: str, ask: BuyerAsk, change: OrderChange | None, *, other_money: bool = False
) -> DealState:
    """The CRM's verdict on a price or an agreement; nothing while the quotation they have is being replaced
    (#368) or when no price is on the table."""
    if ctx.deal.revision_waiting:
        return {"verdict": None}
    if _confirming(ctx, ask):
        return {"verdict": None, "confirmed": True}
    if ask.intent not in ("counter", "accept"):
        return {"verdict": None}
    if ask.ask_unit_price is None and (ask.intent == "accept" or not _one_line(ctx) or other_money):
        return {"verdict": None}  # 27 Dec: a better price without a figure is the CRM's to answer too
    basis = None if ask.basis == "none" else ask.basis  # D67: the AI's judgement, the CRM's rules
    verdict = await ctx.gateway.evaluate_counter(
        ctx.deal_id,
        ask.ask_unit_price,
        ask.ask_quantity,
        ctx.channel,
        basis,
        change_confirmed=ask.change_is_firm,
    )
    if verdict.kind is CounterVerdictKind.COUNTER and verdict.offer_unit_price is not None:
        ctx.log.offer = _offer_made(verdict)  # #243: said in fixed words if the reply never comes
    out: DealState = {"verdict": _logged(verdict).model_dump(mode="json")}
    also = await _also_change(ctx, text, change, verdict) if change is not None else None
    if also is not None:
        out["change"] = also.model_dump(mode="json")
    return out


def _settled(
    raw: BuyerAsk, text: str, ctx: AgentContext, history: Sequence[BaseMessage]
) -> tuple[BuyerAsk, bool, str | None]:
    """The model's reading checked against what the buyer wrote and turned into the quotation's own units and
    money: the ask, whether a quantity was worked out, and the currency of a price in other money."""
    worked_out = _worked_out(raw, text, ctx) or _kg_or_rolls(raw, ctx)
    if worked_out:
        raw = raw.model_copy(update={"change_is_firm": False})
    ask = _normalised(_grounded(raw, text, ctx.deal.currency, history), text)
    if (money := _other_money(ask, text, ctx)) is not None:
        ask = ask.model_copy(update={"ask_unit_price": None, "ask_total": None})
    ask = _yes_to_the_change(_from_total(_in_line_unit(ask, ctx), ctx), ctx)
    ask = ask.model_copy(update={"needed_by": in_the_right_year(ask.needed_by, text, ctx.deal)})
    quote = ctx.deal.latest_quote
    if ask.intent == "accept" and ask.ask_unit_price is None and quote and len(quote.lines) == 1:
        # 19 Dec (live test, Q-2026-00003 v3): "ok" agrees to our LATEST offer, not the first quoted price
        price = ctx.deal.latest_offer or quote.lines[0].unit_price
        ask = ask.model_copy(update={"ask_unit_price": price})
    return ask, worked_out, money


def build_deal_graph(
    models: ModelSet, extractor: ModelSet | None = None
) -> CompiledStateGraph[DealState, AgentContext, DealState, DealState]:
    """`models` writes the replies (the FAST tier, #326); `extractor` makes the one reading of the buyer's
    message (the SMART tier); without it the same models do both."""
    extract_model = (extractor or models).structured(BuyerAsk)

    async def extract(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        text = state["text"]
        history = state.get("history") or []
        ctx.chat_so_far = _transcript(history)
        raw = await _reading(extract_model, ctx, text, history)
        ask, worked_out, money = _settled(raw, text, ctx, history)
        # WP-G4b (8 Dec): what the AI read from the buyer (the price asked only locally, KX_LOG_CONTENT)
        log.info(
            "deal.ask",
            intent=ask.intent,
            quantity=str(ask.ask_quantity) if ask.ask_quantity is not None else None,
            lines={c.line: str(c.quantity) for c in ask.change_lines} or None,
            basis=ask.basis,
            change_type=ask.change_type,
            payment=ask.payment is not None,
            about_open_request=ask.about_open_request,
            needed_by=None if ask.needed_by is None else ask.needed_by.isoformat(),
            change_is_firm=ask.change_is_firm,
            worked_out=worked_out,
            other_question=ask.other_question is not None,
            change_answer=ask.change_answer,
            **content(ask_unit_price=ask.ask_unit_price),
        )
        return {"ask": ask.model_dump(mode="json"), "worked_out": worked_out, "other_money": money}

    async def evaluate(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        ask = BuyerAsk.model_validate(state["ask"])
        if _locked(ctx) or _on_hold(ctx, ask):  # 19 Dec: no new round on a locked order
            return {"verdict": None}
        change = _order_change(ctx, ask)  # #368: one revision, after the buyer's yes
        if change is not None:
            change = _as_they_know_it(ctx, change, state)
        if change is not None and not _with_price(ctx, ask):
            result = await _changed(ctx, change, state["text"])
            if result.kind != "same" or ask.intent == "change":
                return {"verdict": None, "change": result.model_dump(mode="json")}
        return await _judge(ctx, state["text"], ask, change, other_money=bool(state.get("other_money")))

    async def respond(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        text = state["text"]
        ask = BuyerAsk.model_validate(state["ask"])
        if _on_hold(ctx, ask):
            return await _hold(models, ctx, text, state.get("history") or [])
        payment = await _payment(ctx, text, ask)
        part = await _answer(models, ctx, text, ask, state)
        if part.status == "held":
            return await _hold(models, ctx, text, state.get("history") or [])
        if part.status == "conversation" and payment is None:
            log.info("deal.to_conversation")  # #247: not about the quotation; the conversation agent answers
            return {"reply": "", "status": "conversation"}
        reply = " ".join(p for p in (part.text, payment) if p)
        change = state.get("change")
        if (
            change is not None
            and change["kind"] != "person"
            and ask.intent == "change"
            and ask.other_question
        ):
            return {"reply": reply, "status": "ok", "also_asked": ask.other_question}  # a card has it all
        if part.fixed or not part.text:  # only fixed lines: the AI writes the question after them (#150)
            reply = await with_question(models, ctx, text, reply, FOLLOW_UP_MORE if part.more else FOLLOW_UP)
        return {"reply": reply, "status": "handoff" if part.status == "handoff" else "ok"}

    g = StateGraph(DealState, context_schema=AgentContext)
    g.add_node("extract", extract)
    g.add_node("evaluate", evaluate)
    g.add_node("respond", respond)
    g.add_edge(START, "extract")
    g.add_edge("extract", "evaluate")
    g.add_edge("evaluate", "respond")
    g.add_edge("respond", END)
    return g.compile(name="deal")
