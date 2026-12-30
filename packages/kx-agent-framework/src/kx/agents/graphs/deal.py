"""Deal (negotiation) graph: read the buyer's message -> what the CRM does with it -> the reply.

#301 / #247 (16 Dec, Hamthan): after a quote every buyer message comes here and no word list decides what it
means. ONE call on the SMART tier reads it with the conversation (`reading.py`); the FAST tier writes the
reply: at most three model calls a turn (the reading, the reply, the price second opinion). The LLM never
decides a price: it phrases a reply around the ONE price the CRM's negotiation policy returned (§12.2).

28 Dec (Hamthan, fix.md 28): "if the buyer changes any field, the AI updates it and shows the full summary
again. This repeats until the buyer says yes."

1. A new quantity, date or place is saved at once (`change_order`), also while a request is open, and the
   whole order is shown again in its fixed layout. The system writes that layout under this reply
   (`RunLog.show_order`, `runtime/order_summary.py`); the AI writes only the line above it. Another product
   needs the catalogue, so the conversation agent takes it (`tools/order_change.py`), with the same summary.
2. An agreement, also "send the final quotation" (35), shows the summary; their clear yes to the latest one
   makes the final quotation (`mark_agreed`). From then on the order is locked: only a clear request to
   change it opens it again, and price talk is the salesperson's.
3. What our price list does not cover, and every other change (printing, samples, an Incoterm), is the
   salesperson's (§13.1, #250); a price below the minimum is the manager's. The buyer hears what we noted and
   what our team checks, never a promise.
4. Payment goes to the salesperson too (§13, D13), also beside an agreement, which still counts (#249). What
   is not about the quotation goes to the conversation agent, with its tools and approved content.

`evaluate` does everything the message does in the CRM (`Did`); `respond` only writes about it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Final, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, ConfigDict

from kx.agents.graphs.compose import compose
from kx.agents.graphs.hold import holding_line
from kx.agents.graphs.reading import (
    BuyerAsk,
    LineAsk,
    Reading,
    locked,
    one_line,
    our_price,
    read_message,
    transcript,
)
from kx.agents.guard import delivery, lids
from kx.agents.guard.claims import without_unnamed
from kx.agents.guard.promises import left_to_team, names_quotation
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext, OfferMade
from kx.agents.runtime.middleware import order_facts
from kx.agents.runtime.next_step import at_our_factory
from kx.agents.runtime.order_summary import Summary, figures, names_all, new_values, without_code
from kx.agents.runtime.questions import without_repeats
from kx.agents.runtime.tidy import not_the_best
from kx.core.causes import FIXES
from kx.core.contact_text import in_country
from kx.core.contracts import (
    AllowedPrice,
    ChangeField,
    ChangeType,
    CounterVerdict,
    CounterVerdictKind,
    LineQuantity,
    OrderChange,
    OrderChangeResult,
    OrderLineView,
)
from kx.core.errors import RuleViolation
from kx.core.logging import content, get_logger
from kx.core.money import grouped, plain
from kx.core.price_guard import extract_prices
from kx.core.units import measure_word, per_words, quantity_words
from kx.core.visible_text import pieces

__all__ = ["BuyerAsk", "DealState", "LineAsk", "build_deal_graph"]

log = get_logger(__name__)
_K = CounterVerdictKind
_WORDS: Final = re.compile(r"\w+")
_NO_SPACES: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")  # a script that writes no spaces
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
    "is possible. Never call a price best, final, lowest, minimum or our limit, and never hint that more is "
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
    # 30 Dec (live check): "why 305, I asked for 300", seconds after our manager's answer
    "manager_price_stands": "They come back to the price they named, which we have just looked at for them. "
    "Say warmly that we looked at their wish and that this is what we can do for their quantity (when the "
    "chat gives a reason for it, say that reason again in other words), and ask whether you should prepare "
    "the final quotation at this price.",
    # 30 Dec (live check): a second message written before our offer had arrived
    "offer_not_read": "They wrote this before they had read our offer. React warmly to what they tell you, "
    "in a few words, then say our price for them once more and ask whether you should prepare the final "
    "quotation at this price.",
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
# how the FAST tier answers an intent that needs no CRM verdict
_HOW: Final[dict[str, str]] = {
    "counter": "The buyer wants a better price but named no figure for a quotation of several products: ask "
    "warmly which product and what price they have in mind. Offer no new price.",
    "question": "Answer the buyer's question about the quotation from the facts. When they ask about their "
    "price request and a newer quotation was sent, tell them its price exactly as listed under ALLOWED "
    "PRICES; never recap the earlier asks or offers (live test 17 Dec). Say that a quotation or the final "
    "quotation was sent only when the facts say so; when it was not, say what is still needed for it.",
    "reject": "The buyer declined: take it with grace, and ask the one thing that would make it work for "
    "them "
    "(the price, the quantity, the date or another product).",
    "closing": "Reply in one or two short, warm sentences: thank the buyer and say they can write any time. "
    "Ask nothing.",
}
_OTHER_MONEY: Final = (
    "The buyer named a price in {theirs}. Our quotation is in {ours} and we quote in AED or US dollars only. "
    "Say so in a friendly way and ask which price they have in mind in {ours}. Never convert their figure "
    "yourself and never repeat it."
)
# 28 Dec (fix.md 28): "one fixed summary layout, filled by the system. The AI writes only the friendly first
# line". It says what changed (29: the buyer read "with this change" and not which date we had saved)
_FIRST_LINE: Final = (
    "Our system puts the full summary of the buyer's order{ask} right below your words. Write ONLY the one "
    'or two short, warm sentences that stand above it, as we would say: "{line}" {say} State no price and no '
    "total, list nothing, ask nothing, and never mention a system, a team or an approval."
)
_SAY_AGREED: Final = "Be glad about the deal in a few words."
_SAY_CHANGED: Final = (
    "Name exactly what changed, with every new value as it is written here, a date with its day, month and "
    'year, never "next Saturday".'
)
_MOST_LINE_CHARS: Final = 320
_SAYS_SOMETHING: Final = 6  # letters: "Hi!" beside the payment words says nothing else
_SAME_QUESTION: Final = 0.6  # a sentence with more of its words in the question is that question
_BAD_DATE: Final = (
    "The delivery date the buyer named ({text}) has already passed. Say so politely and ask ONE question: by "
    "which date they need the order. Promise no date."
)
_WHICH_LINE: Final = (
    "The order has several products: {text}. The buyer named a quantity or a product without saying which of "
    "these it is for. Ask ONE short question: which one they mean. Name the products shortly, without their "
    "codes. State no amount."
)
_STILL_LOCKED: Final = (
    "The buyer confirmed their order already ({text}) and our salesperson has it. They wonder about a "
    "change, and nothing is changed yet. In one or two short sentences say that the order stands as they "
    "confirmed it, and ask ONE clear yes / no question: whether you should change it to exactly what they "
    "mention. State no price."
)
_WHICH_PRICE: Final = (
    "The order has several products: {text}. The buyer named a price without saying which of these it is "
    "for. Ask ONE short question: which one they mean. Name the products shortly, without their codes. State "
    "no amount of money and do not repeat theirs."
)
_WHICH_PLACE: Final = (
    'The buyer named more than one place to deliver to ("{text}"). Ask ONE short question: which of them it '
    "is, naming both. Ask nothing else."
)
_WHICH_QUANTITY: Final = (
    "The buyer wants another quantity and did not say which one, or for which product ({text}). Ask ONE "
    "short question for it. State no amount."
)
_SAME: Final = (
    "The buyer's order already says this: {text}. Tell them so in one short, friendly sentence. State no "
    "amount of money and ask nothing."
)
_EXPIRED: Final = (
    "The validity of our quotation has ended. Say so kindly in one or two short sentences: we are preparing "
    "a new quotation at today's prices, and {name} sends it to them shortly. State no price, promise no "
    "price and ask nothing."
)
_PRICED_NEXT: Final = (
    'Our message begins with "{noted}": do not repeat it, go on from there with the price for it.'
)
_DATE_TOO: Final = " Say as well that the date they named ({text}) has passed, and ask by when they need it."

Status = Literal["ok", "handoff", "conversation"]
Step = Literal[
    "conversation",  # not about the quotation, or another product: the conversation agent (GraphRunner)
    "hold",  # it only chases what our team is deciding
    "overview",
    "answer",
    "changed",
    "price",
    "confirm",  # they agree: the summary, and the question for a clear yes
    "agreed",  # that clear yes: the final quotation is being made
    "kept",  # they take the change back
    "locked",
    "still_locked",  # they only wonder about a change of an order they confirmed
    "revision",  # the revised quotation waits for our salesperson's approval
    "requoted",  # our quotation had expired
    "card",  # only a person decides it: their card is open
    "other_money",
    "which_place",
    "which_city",
    "ajman",
    "which_quantity",
    "which_price",  # a quotation of several products, and a price for one of them
]
_REFUSED: Final[dict[str, Step]] = {  # what the CRM's refusal of a price or a yes means for the reply
    "revision_waiting": "revision",
    "order_locked": "locked",
    "stage": "locked",
    "no_quotation": "conversation",
    "terms_not_read_back": "confirm",  # the order changed after we showed it: shown again
    "order_not_ready": "confirm",
}


class Did(BaseModel):
    """What the message did in the CRM. `change`: what the quantity, date or place they named did to the
    order; `lines`: our fixed lines for what went to a person."""

    model_config = ConfigDict(frozen=True)

    step: Step
    verdict: CounterVerdict | None = None
    change: OrderChangeResult | None = None
    lines: tuple[str, ...] = ()


class DealState(TypedDict, total=False):
    text: str
    history: list[BaseMessage]  # #247: the conversation so far, for the reading
    read: dict[str, Any]  # `Reading`
    did: dict[str, Any]  # `Did`
    also_asked: str | None  # 27 Dec: the question that came with it (GraphRunner answers it)
    beside: str  # 29 Dec: our lines that go out with the conversation agent's answer (GraphRunner)
    reply: str
    status: Status


# ---------------------------------------------------------------------- what the message does in the CRM
async def _act(ctx: AgentContext, text: str, read: Reading) -> Did:
    ask, passed_on = read.ask, ctx.log.passed_on
    payment = await _payment(ctx, text, ask)
    did = await _done(ctx, text, read)
    if payment is None:
        return did
    if did.step == "conversation":
        if _only_payment(ask, text):
            return did.model_copy(update={"step": "card", "lines": (*did.lines, payment)})
        if not did.lines:  # the card is about the payment: what the agent leaves to our team needs its own
            ctx.log.passed_on = passed_on
    return did.model_copy(update={"lines": (*did.lines, payment)})


def _letters(words: Sequence[str]) -> int:
    return sum(len(w) * (4 if _NO_SPACES.search(w) else 1) for w in words)


def _only_payment(ask: BuyerAsk, text: str) -> bool:
    """The message says nothing but how to pay, so our line about it is the whole answer. 29 Dec: that line
    was the answer to every message with a payment part in it: "stop messaging me, I can't pay an advance"
    got no stop question, and "do you have a lid for it? And can we pay by LC?" nothing about the lid."""
    if ask.intent != "other" or ask.other_question or ask.keep_as_sent:
        return False
    paid = set(_WORDS.findall((ask.payment or "").casefold()))
    for sentence in pieces(text):
        words = _WORDS.findall(sentence.casefold())
        rest = _letters([w for w in words if w not in paid])
        if rest >= _SAYS_SOMETHING and rest * 2 > _letters(words):
            return False
    return True


async def _done(ctx: AgentContext, text: str, read: Reading) -> Did:
    ask = read.ask
    if ask.intent in ("stop", "other"):  # a stop: the conversation agent asks the one question (#302)
        if ask.keep_as_sent:  # "no, leave it, and stop messaging me": both count
            await ctx.gateway.drop_change(ctx.deal_id, ctx.spec.role)
        return Did(step="conversation")
    if _only_chases(ctx, read):
        await _remind(ctx, text)
        return Did(step="hold")
    if ask.intent == "overview":
        return Did(step="overview")
    if ask.intent in ("question", "closing"):
        return Did(step="answer")
    if ask.intent == "change" and ask.change_type == "product":
        return Did(step="conversation")
    return await (_locked_order if locked(ctx) else _open_order)(ctx, text, read)


def _only_chases(ctx: AgentContext, read: Reading) -> bool:
    """#251: our team is deciding a request and this message only asks for the answer. 28 Dec (fix.md 34):
    never a message that says anything more; its new quantity, date and place were thrown away."""
    ask = read.ask
    if ctx.deal.open_request is None or not ask.about_open_request:
        return False
    priced = ask.ask_unit_price is not None or ask.ask_total is not None
    more = ask.names_change or ask.keep_as_sent or ask.change_else or ask.other_question
    return not (priced or more or read.by_hand) and ask.intent not in ("accept", "overview", "reject")


async def _remind(ctx: AgentContext, text: str) -> None:
    """#113 rule 1: whoever decides is reminded with the buyer's words (at most once an hour)."""
    try:
        await ctx.gateway.realert(ctx.deal_id, "open_request", ctx.channel, ctx.spec.role, words=text)
    except Exception as exc:  # the buyer still gets the holding line; a failed reminder never fails the turn
        log.warning(
            "deal.realert_failed",
            error=type(exc).__name__,
            cause="realert_failed",
            fix=FIXES["realert_failed"],
        )
    log.info("deal.held", open_request=ctx.deal.open_request)


async def _open_order(ctx: AgentContext, text: str, read: Reading) -> Did:
    """The quotation is still discussed: save what they change, answer the price, take the agreement."""
    ask = read.ask
    # agreeing to the quotation takes all of its prices, also where they had asked for another one
    ours = (ask.takes_our_price or ask.intent == "accept") and our_price(ctx, ask.ask_unit_price)
    waits = ctx.deal.order is not None and bool(ctx.deal.order.waiting)
    if ours and waits and await ctx.gateway.take_our_price(ctx.deal_id, ctx.spec.role):
        await _refresh(ctx)
    lines = await _cards(ctx, text, read)
    if ask.keep_as_sent:
        await ctx.gateway.drop_change(ctx.deal_id, ctx.spec.role)
        await _refresh(ctx)
    priced = _asks_a_price(ctx, read)
    change = await _save(ctx, text, read, firm=ask.intent == "accept" or ask.change_is_firm, priced=priced)
    did = Did(step="changed", change=change, lines=lines)
    if change is not None and change.kind == "which_line":
        return did
    if priced:
        return await _priced(ctx, text, read, did)
    if (step := _place_question(ctx, ask)) is not None and not lines:
        return did.model_copy(update={"step": step})
    if change is not None and change.kind != "same":
        return did
    if ask.intent == "accept" and read.by_hand is None:
        return await _agree(ctx, text, read, did)
    return did.model_copy(update={"step": _without_a_change(read, did)})


def _without_a_change(read: Reading, did: Did) -> Step:
    if read.ask.keep_as_sent:
        return "kept"
    if did.lines:
        return "card"
    if read.other_money is not None:
        return "other_money"
    if did.change is not None:  # it is the same already
        return "changed"
    return "which_quantity" if read.ask.intent == "change" else "answer"


async def _locked_order(ctx: AgentContext, text: str, read: Reading) -> Did:
    """19 Dec / 28 Dec (decision 14): they confirmed this order, so it opens only when they clearly ask to
    change it. A counter or a refusal is the salesperson's to decide (§5 / §7A.1: never a ladder step on it),
    with the buyer's words."""
    ask = read.ask
    lines = await _cards(ctx, text, read)
    talks_price = ask.intent in ("counter", "reject")
    wish = _wish(ask, firm=ask.change_is_firm and not read.worked_out)
    if wish is not None:
        try:
            change = await _change_order(ctx, wish, text)
        except RuleViolation as exc:
            if exc.extra.get("reason") != "stage":
                raise
            await _card(ctx, text, "other", "order", text)
            return Did(step="locked")
        did = Did(step="still_locked" if change.kind == "locked" else "changed", change=change, lines=lines)
        if not locked(ctx) and _asks_a_price(ctx, read) and change.kind != "which_line":
            return await _priced(ctx, text, read, did)
        # 29 Dec: "110 per unit for the 100 units" got "your order already says 100 units", and nobody
        # heard of the price
        if not (locked(ctx) and talks_price):
            return did
        if change.kind != "same":
            await _card(ctx, text, "other", "price" if ask.intent == "counter" else "order", text)
            return did
    if talks_price:
        await _card(ctx, text, "other", "price" if ask.intent == "counter" else "order", text)
    elif lines:
        return Did(step="card", lines=lines)
    log.info("deal.locked_order", intent=ask.intent)
    return Did(step="locked")


async def _cards(ctx: AgentContext, text: str, read: Reading) -> tuple[str, ...]:
    """§13.1 / #250: what only a person decides goes to the salesperson as a card; our line for the buyer."""
    ask = read.ask
    if read.by_hand is not None:
        kind: ChangeType = "quantity" if read.by_hand == "quantity" else "other"
        await _card(ctx, text, kind, read.by_hand, text)
    elif ask.intent != "change":
        return ()
    elif ask.change_else:
        kind = "other" if ask.change_type in (None, "quantity", "delivery") else ask.change_type
        field = kind if kind == "other" else ask.change_field or kind
        await _card(ctx, text, kind, field, ask.change_else)
    elif ask.names_change or ask.keep_as_sent or ask.change_type == "quantity" or ask.ask_unit_price:
        return ()
    else:
        await _card(ctx, text, ask.change_type or "other", ask.change_field or "other", ask.requested or text)
    await _refresh(ctx)
    return (_change_line(ctx),)


async def _card(ctx: AgentContext, text: str, type: ChangeType, field: str, requested: str) -> None:
    fields = (ChangeField(field=field, requested=requested[:500]),)
    await ctx.gateway.raise_change_request(ctx.deal_id, type, text, fields, ctx.spec.role)
    ctx.log.passed_on = True


async def _payment(ctx: AgentContext, text: str, ask: BuyerAsk) -> str | None:
    """#249 / §13 "Payment" (D13, #7): the payment part of a message goes to the salesperson as a card, also
    when the same message agrees to the quotation (the agreement is still recorded); the buyer is told who
    goes through it, never promised an updated quotation. None when the reading found no payment part."""
    if not ask.payment:
        return None
    await _card(ctx, text, "payment", "payment_terms", ask.payment)
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    return ctx.prompts.phrase(Phrase.PAYMENT_TO_SALESPERSON, ctx.language).format(name=name)


def _asks_a_price(ctx: AgentContext, read: Reading) -> bool:
    """The CRM has to judge a price: they named another one than ours, or (27 Dec) want a better one without
    a figure. Of several products they first have to say which one."""
    ask = read.ask
    if read.by_hand is not None:
        return False
    if ask.ask_unit_price is not None:
        return ask.intent == "counter" or not our_price(ctx, ask.ask_unit_price)
    return ask.intent == "counter" and one_line(ctx) and read.other_money is None


def _place_question(ctx: AgentContext, ask: BuyerAsk) -> Step | None:
    """28 Dec (fix.md 42): the one question about the delivery an answer can leave open."""
    if ask.place_unclear:
        return "which_place"
    if at_our_factory(ask.to_city) and ask.how_delivered is None:
        return "ajman"
    order = ctx.deal.order
    no_city = order is not None and order.city is None
    return "which_city" if ask.how_delivered == "deliver" and no_city else None


async def _save(
    ctx: AgentContext, text: str, read: Reading, *, firm: bool, priced: bool
) -> OrderChangeResult | None:
    """The quantity, date and place this message names. A quantity that comes with a price is the CRM's to
    weigh together (§12.2), unless a revised quotation waits: then only the order can take it."""
    together = priced and one_line(ctx) and ctx.deal.revision_waiting is None
    wish = _wish(read.ask, firm=firm, quantity=not together)
    return None if wish is None else await _change_order(ctx, wish, text)


def _wish(ask: BuyerAsk, *, firm: bool, quantity: bool = True) -> OrderChange | None:
    asked_first = at_our_factory(ask.to_city) and ask.how_delivered is None  # collect there, or deliver?
    named = OrderChange(
        quantity=ask.ask_quantity if quantity and not ask.change_lines else None,
        lines=tuple(LineQuantity(line_no=c.line, quantity=c.quantity) for c in ask.change_lines),
        needed_by=ask.needed_by,
        city=None if asked_first else ask.to_city,
        country=None if asked_first else ask.to_country,
        collect=None if ask.how_delivered is None else ask.how_delivered == "collect",
        confirmed=firm,
    )
    return None if named == OrderChange(confirmed=firm) else named


async def _change_order(ctx: AgentContext, wish: OrderChange, text: str) -> OrderChangeResult:
    result = await ctx.gateway.change_order(ctx.deal_id, wish, text, ctx.spec.role)
    await _refresh(ctx)
    log.info("deal.order_change", outcome=result.kind)
    return result


async def _refresh(ctx: AgentContext) -> None:
    """One deal record for everything after this (fix.md 13): the reply, its price check and the summary."""
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)


async def _of_another_line(ctx: AgentContext, text: str, read: Reading, did: Did) -> Did | None:
    """29 Dec: the CRM negotiates the price of the quotation's first product. A price for another one was
    judged as if it were for the first ("300 for the lids"): our salesperson gets it in the buyer's words, and
    when it is not clear which product they mean, we ask. None: it is the first one's."""
    ask, order = read.ask, ctx.deal.order
    lines = () if order is None else order.lines
    if ask.ask_unit_price is None or len(lines) < 2:
        return None
    if ask.price_line is None:
        return did.model_copy(update={"step": "which_price"})
    if ask.price_line == (lines[0].line_no or 1):
        return None
    line = next((ln for n, ln in enumerate(lines, start=1) if (ln.line_no or n) == ask.price_line), None)
    # "the lids", the answer to our question, says no price: the card names it with the product
    asked = text if line is None else _price_of(ctx, ask.ask_unit_price, line)
    await _card(ctx, text, "other", "price", asked)
    await _refresh(ctx)
    log.info("deal.price_of_another_line", line=str(ask.price_line))
    said = _change_line(ctx)
    return did.model_copy(update={"step": "card", "lines": tuple(dict.fromkeys((*did.lines, said)))})


def _price_of(ctx: AgentContext, price: Decimal, line: OrderLineView) -> str:
    per = per_words(line.pieces_per_unit or 1, line.unit)
    return f"{ctx.deal.currency} {plain(price)} {per} for {without_code(line.description)}"


async def _priced(ctx: AgentContext, text: str, read: Reading, did: Did) -> Did:
    """§12.2: the CRM's answer to the price they named, or to a wish for a better one."""
    if (elsewhere := await _of_another_line(ctx, text, read, did)) is not None:
        return elsewhere
    ask = read.ask
    quantity = ask.ask_quantity if one_line(ctx) else None
    basis = None if ask.basis == "none" else ask.basis  # D67: the AI's judgement, the CRM's rules
    try:
        verdict = await ctx.gateway.evaluate_counter(
            ctx.deal_id, ask.ask_unit_price, quantity, ctx.channel, basis, words=text, said_at=ctx.said_at
        )
    except RuleViolation as exc:
        return await _refused(ctx, text, read, did, exc)
    return await _judged(ctx, verdict, did)


async def _judged(ctx: AgentContext, verdict: CounterVerdict, did: Did) -> Did:
    await _refresh(ctx)
    if verdict.kind is _K.COUNTER and verdict.offer_unit_price is not None:
        ctx.log.offer = _offer_made(verdict)  # #243: said in fixed words if the reply never comes
    return did.model_copy(update={"step": "price", "verdict": _logged(verdict)})


async def _agree(ctx: AgentContext, text: str, read: Reading, did: Did) -> Did:
    """28 Dec: "only a clear yes to the latest summary" makes the final quotation. Before it, an agreement
    shows the summary; it is to our latest price, which also ends an open price request. 29 Dec: a yes to a
    quotation that has expired gets a new one; it showed the order without a price, and the yes was lost."""
    role = ctx.spec.role
    if ctx.deal.quote_expired:
        return await _requoted(ctx, text, read, did)
    try:
        if ctx.deal.agreement == "to_confirm":
            await ctx.gateway.mark_agreed(ctx.deal_id, role)
            await _refresh(ctx)
            return did.model_copy(update={"step": "agreed"})
        if ctx.deal.revision_waiting:
            return did.model_copy(update={"step": "revision"})
        ours = ctx.deal.latest_offer
        if ours is not None and (one_line(ctx) or ctx.deal.open_request == "special_price"):
            verdict = await ctx.gateway.evaluate_counter(ctx.deal_id, ours, None, ctx.channel, words=text)
            return await _judged(ctx, verdict, did)
    except RuleViolation as exc:
        return await _refused(ctx, text, read, did, exc)
    return did.model_copy(update={"step": "confirm"})


async def _refused(ctx: AgentContext, text: str, read: Reading, did: Did, exc: RuleViolation) -> Did:
    """The CRM did not take the price or the yes: the buyer hears why in the right words."""
    reason = str(exc.extra.get("reason") or "")
    log.info("deal.refused", reason=reason)
    await _refresh(ctx)
    if reason == "quote_expired":
        return await _requoted(ctx, text, read, did)
    step = _REFUSED.get(reason)
    if step is None:
        raise exc
    return did.model_copy(update={"step": step})


async def _requoted(ctx: AgentContext, text: str, read: Reading, did: Did) -> Did:
    """Our quotation has expired: a new one at today's prices, for approval, with what they change in it."""
    wish = _wish(read.ask, firm=True)
    if wish is not None and did.change is None:
        return did.model_copy(update={"change": await _change_order(ctx, wish, text)})
    await ctx.gateway.request_quote(ctx.deal_id, ctx.spec.role)
    await _refresh(ctx)
    return did.model_copy(update={"step": "requoted"})


def _logged(verdict: CounterVerdict) -> CounterVerdict:
    """WP-G4b: the CRM's answer to the counter (accept / counter / manager / change request); the offer it
    allows only locally. The minimum price and the ladder never reach the AI, nor this line."""
    log.info(
        "deal.verdict",
        kind=str(verdict.kind),
        reason=verdict.reason,
        traded_for=verdict.traded_for,
        **content(offer_unit_price=verdict.offer_unit_price),
    )
    return verdict


# ---------------------------------------------------------------------- the reply
class _Writer:
    """The words for what the message did. The AI writes with the facts as they are now."""

    def __init__(
        self,
        models: ModelSet,
        ctx: AgentContext,
        text: str,
        read: Reading,
        history: Sequence[BaseMessage],
        *,
        also: str | None = None,
    ) -> None:
        self.models, self.ctx, self.text, self.read = models, ctx, text, read
        self.also = also  # the question the conversation agent answers in this message
        self.said = [m.text for m in history if isinstance(m, AIMessage)]
        self.history = history
        self.summary = Summary.of(ctx.prompts, ctx.language, ctx.deal, ctx.channel)

    async def write(self, did: Did) -> str:
        match did.step:
            case "conversation" | "card":
                return self._noted(did.change)
            case "hold":
                return self._holding()
            case "overview":
                return self._shown(self.summary.now(), ask=self.ctx.deal.agreement == "to_confirm")
            case "kept":
                return self._shown(self.summary.kept())
            case "agreed":
                return self._thanks()
            case "changed" | "still_locked":
                return await self._changed(did)
            case "price":
                return await self._priced(did)
            case "confirm":
                return await self._terms(did)
            case "locked":
                self.ctx.log.no_question = True
                return _lock_line(self.ctx)
            case "revision":
                return self._after_noted(did.change, self._named(Phrase.REVISION_WAITING))
            case _:
                return self._after_noted(did.change, await self._asked(did))

    # ------------------------------------------------------------------ the order
    def _shown(self, line: str, *, ask: bool = True) -> str:
        """The whole order goes under this reply, and the question for a clear yes when nothing waits for our
        team (`AgentService._finished` puts it there, as the CRM has it at that moment)."""
        order = self.ctx.deal.order
        ready = order is not None and order.complete and not locked(self.ctx)
        self.ctx.log.show_order = "confirm" if ask and ready else "overview"
        self.ctx.log.order_line = line
        return line

    async def _terms(self, did: Did) -> str:
        """They agree: the agreed terms; or, while our team decides something first, the order as it stands
        and what it waits for (fix.md 35)."""
        order = self.ctx.deal.order
        if order is None or not order.complete:
            return self._shown(self.summary.now(), ask=False)
        changes = _said_changes(did)
        if not changes and (updated := self.summary.updated(order)):  # 30 Dec: our own words, no other
            return self._shown(updated)
        line = self.summary.changed(changes, order)  # nothing changed: "Great, Rohi! Here are the terms:"
        say = _SAY_CHANGED if changes else _SAY_AGREED
        return await self._first_line(self._shown(line), say, new_values(changes))

    async def _changed(self, did: Did) -> str:
        r, s = did.change, self.summary
        assert r is not None
        order = self.ctx.deal.order
        if r.kind == "summary" and not did.lines and order is not None and order.complete:
            line = s.changed(r.changed, order)
            if why := self._rounded(r.changed).strip():  # before "Here are the updated terms:"
                *said, last = pieces(line)
                return self._shown(f"{''.join(said).rstrip()} {why} {last}".strip())
            return await self._first_line(self._shown(line), _SAY_CHANGED, new_values(r.changed))
        if r.kind in ("summary", "noted", "revision", "person"):
            return f"{s.told(r, self.ctx.deal, waits=not did.lines)}{self._rounded(r.changed)}"
        if r.kind == "same":
            if order is not None and order.complete and order.state == "open" and not locked(self.ctx):
                return self._shown(s.now())
            self.ctx.log.no_question = True
            return await self._compose(_SAME.format(text=r.text))
        how = {"bad_date": _BAD_DATE, "which_line": _WHICH_LINE, "locked": _STILL_LOCKED}[r.kind]
        self.ctx.log.ask_again = True
        return await self._compose(how.format(text=r.text))

    async def _first_line(self, line: str, say: str, values: Sequence[str] = ()) -> str:
        """The AI's own words above the summary, when they name every new value; else our line."""
        self.ctx.log.order_values = tuple(values)
        asks = self.ctx.log.show_order == "confirm"
        how = _FIRST_LINE.format(ask=" and the question for their yes" if asks else "", line=line, say=say)
        how += self._not_answered_here()
        written = (await compose(self.models, self.ctx, self.text, how, (), safe=line)).strip()
        rows = [r for r in written.splitlines() if r.strip()]
        short = 0 < len(rows) <= 2 and len(written) <= _MOST_LINE_CHARS
        # 30 Dec (live check): "About VAT, rizwan will confirm ..." stood above the summary, beside the answer
        promised = left_to_team(written) or delivery.promises(
            written, delivery.Confirmed.of(self.ctx.deal, ())
        )
        # 30 Dec (live check): "Your final quotation is being prepared now", above our question
        early = asks and names_quotation(written)
        fits = short and names_all(written, values) and not lids.lid_claims(written, self.ctx.deal)
        return written if fits and not (promised or early or self._strays(written, line, values)) else line

    def _strays(self, written: str, line: str, values: Sequence[str]) -> bool:
        """A figure that is neither in our line, a new value nor a product's name: "your 10 aluminium pots"
        for 10 units of 76."""
        order = self.ctx.deal.order
        names = [ln.description for ln in order.lines] if order is not None else []
        return bool(figures(written) - figures(" ".join((line, *values, *names))))

    def _thanks(self) -> str:
        """After the clear yes: one fixed thank-you with the salesperson and the enquiry reference ID (#374),
        and no question."""
        deal = self.ctx.deal
        items = [ln.description for ln in deal.order.lines] if deal.order is not None else []
        self.ctx.log.no_question = True
        return self.summary.confirmed(items or [deal.number], deal.salesperson_name, deal.number)

    def _noted(self, r: OrderChangeResult | None) -> str:
        """What we saved, always with the full date (fix.md 29, 31); "" when nothing changed. A new price is
        said where it belongs, beside the offer or in the summary."""
        if r is None or r.kind not in ("summary", "noted", "revision", "person"):
            return ""
        noted = self.summary.noted([c for c in r.changed if c.field != "unit_price"], self.ctx.deal.order)
        return f"{noted}{self._rounded(r.changed)}"

    def _rounded(self, changed: Sequence[Any]) -> str:
        """30 Dec (live check: "10 pots" became "1 unit (76 pcs)" without a word): why the figure is ours."""
        order, pieces = self.ctx.deal.order, self.read.rounded_from
        if pieces is None or order is None or not any(c.field == "quantity" for c in changed):
            return ""
        line = order.lines[0]
        if line.quantity is None:
            return ""
        size, asked = (quantity_words(Decimal(n), 1, "pcs") for n in (line.pieces_per_unit, pieces))
        units = quantity_words(line.quantity, line.pieces_per_unit, line.unit)
        said = self.ctx.prompts.phrase(Phrase.QUANTITY_ROUNDED, self.ctx.language)
        return " " + said.format(size=size, asked=asked, units=units)

    def _after_noted(self, r: OrderChangeResult | None, line: str) -> str:
        noted = self._noted(r)
        return " ".join(p for p in (noted, without_repeats(line, noted)) if p)

    def _named(self, phrase: Phrase) -> str:
        return self.summary.named(phrase, self.ctx.deal)

    # ------------------------------------------------------------------ the price
    async def _priced(self, did: Did) -> str:
        v = did.verdict
        assert v is not None
        if v.kind is _K.ACCEPT:
            return await self._terms(did)
        if v.kind is _K.CHANGE_REQUEST:  # our price list does not cover it: the salesperson has the request
            if v.change is None:
                return self._after_noted(did.change, self._holding())
            return self._both_noted(did, self._named(Phrase.CHANGE_TO_PERSON))
        if v.kind is not _K.COUNTER or v.offer_unit_price is None:
            return self._both_noted(did, self._with_the_manager(v))
        return await self._offer(did, v)

    def _both_noted(self, did: Did, line: str) -> str:
        """The quantity that came with the price, and a date or place beside it."""
        v = did.verdict
        changes = (*(v.change.changed if v is not None and v.change else ()), *_said_changes(did))
        noted = self.summary.noted([c for c in changes if c.field != "unit_price"], self.ctx.deal.order)
        return " ".join(p for p in (noted, line) if p)

    def _with_the_manager(self, v: CounterVerdict) -> str:
        """A price only the manager gives. 28 Dec (fix.md 16: "why 301, I asked for 300" got only the waiting
        line): what they asked and what our price is, once for the same figures; then the holding lines."""
        ctx = self.ctx
        if v.reason != "open_request":
            ctx.log.handoff = True  # the CRM opened the request and alerted the manager
        asked = None if ctx.deal.order is None else self.summary.price_asked(ctx.deal.order)
        if asked is not None and not any(asked in said for said in self.said):
            return asked
        if v.reason == "open_request":
            return self._holding()
        return ctx.prompts.phrase(Phrase.MANAGER_60, ctx.language)

    async def _offer(self, did: Did, v: CounterVerdict) -> str:
        ctx = self.ctx
        ctx.log.ask_again = True  # the offer ends with its own question
        noted = self._both_noted(did, "")
        said = _offer_made(v).line(ctx.prompts, ctx.language)
        ask_next = _COUNTER_HOW.get(v.reason, _COUNTER_HOW["meet_halfway"])
        if noted:
            ask_next = f"{ask_next} {_PRICED_NEXT.format(noted=noted)}"
        if did.change is not None and did.change.kind == "bad_date":
            ask_next += _DATE_TOO.format(text=did.change.text)
        trade = _TRADE.get(v.traded_for or "", "")
        stands = v.traded_for is None  # the price they already have from us: no new move
        offer = f"{'Our price stays exactly' if stands else 'Offer exactly'} {_offer_words(v)}{trade}."
        safe = f"{said} {ctx.prompts.phrase(Phrase.OFFER_QUESTION, ctx.language)}"
        # the prices they already have from us may be named too
        allowed = (_offer_price(v), *ctx.deal.allowed_prices)
        reply = not_the_best(await self._compose(f"{offer} {ask_next} {_SELL}", allowed, safe=safe))
        if not _says_offer(reply, v):
            # #243 (17 Dec live test): the CRM recorded this offer, so the buyer must read it before they can
            # accept it ("your last offer"); the fixed words go first when the model's reply left it out
            log.warning("deal.offer_not_said", cause="offer_not_in_reply", fix=FIXES["offer_not_in_reply"])
            reply = f"{said} {reply}"
        return f"{noted} {without_repeats(reply, noted)}" if noted else reply

    # ------------------------------------------------------------------ everything else
    def _holding(self) -> str:
        ctx = self.ctx
        name = team_member(ctx.deal.salesperson_name, ctx.language)
        return holding_line(ctx.prompts, ctx.deal.open_request, self.history, ctx.language, name)

    async def _asked(self, did: Did) -> str:
        ctx, ask = self.ctx, self.read.ask
        answered = did.step == "answer"
        ctx.log.no_question = did.step == "requoted" or (answered and ask.intent == "closing")
        # every other step here is one question of ours, which the next message answers
        ctx.log.ask_again = not (ctx.log.no_question or (answered and ask.intent == "question"))
        if did.step == "ajman":
            return ctx.prompts.phrase(Phrase.NEXT_AJMAN, ctx.language)
        if did.step == "which_city":  # 30 Dec: "send to qatar" was asked for the city and the country
            where = ctx.deal.order.country if ctx.deal.order is not None else None
            if where is None:
                return ctx.prompts.phrase(Phrase.NEXT_CITY, ctx.language)
            asked = ctx.prompts.phrase(Phrase.NEXT_CITY_IN, ctx.language)
            return asked.format(country=in_country(where, ctx.language))
        if did.step == "which_place":
            safe = ctx.prompts.phrase(Phrase.NEXT_CITY, ctx.language)
            return await self._compose(
                _WHICH_PLACE.format(text=(ask.requested or self.text)[:200]), safe=safe
            )
        if did.step == "which_quantity":
            return await self._which_quantity()
        if did.step == "which_price":
            lines = () if ctx.deal.order is None else ctx.deal.order.lines
            items = "; ".join(without_code(ln.description) for ln in lines)
            return await self._compose(_WHICH_PRICE.format(text=items), ())
        if did.step == "requoted":
            name = team_member(ctx.deal.salesperson_name, ctx.language)
            safe = ctx.prompts.phrase(Phrase.QUOTE_IN_PREPARATION, ctx.language)
            return await self._compose(_EXPIRED.format(name=name), (), safe=safe)
        if did.step == "other_money":
            return await self._compose(
                _OTHER_MONEY.format(theirs=self.read.other_money, ours=ctx.deal.currency)
            )
        return await self._compose(_HOW[ask.intent])

    async def _which_quantity(self) -> str:
        """ "Another quantity", without saying which."""
        ctx, order = self.ctx, self.ctx.deal.order
        lines = () if order is None else order.lines
        if len(lines) != 1:
            items = "; ".join(without_code(ln.description) for ln in lines)
            return await self._compose(_WHICH_QUANTITY.format(text=items or "their order"))
        weighed = measure_word(lines[0].unit) == "kg" and lines[0].pieces_per_unit <= 1
        key = Phrase.NEXT_QUANTITY_KG if weighed else Phrase.NEXT_QUANTITY
        return ctx.prompts.phrase(key, ctx.language).format(product=without_code(lines[0].description))

    async def _compose(
        self, how: str, allowed: Sequence[AllowedPrice] | None = None, *, safe: str | None = None
    ) -> str:
        prices = self.ctx.deal.allowed_prices if allowed is None else allowed
        told = f"{how}{self._not_answered_here()} {_RULES}"
        return self._known_only(await compose(self.models, self.ctx, self.text, told, prices, safe=safe))

    def _known_only(self, said: str) -> str:
        """29 Dec: these replies are written without tools, and only their prices were checked. A certificate
        in them needs our own words as its source, a delivery day our salesperson's, as in the conversation
        agent's replies."""
        ctx = self.ctx
        ours = "\n".join((order_facts(ctx.deal), *self.said))
        said = without_unnamed(said, ours, self.text, ctx.language)
        if lids.lid_claims(said, ctx.deal):
            said = lids.without_lid_claims(said, ctx.deal, ctx.language)
        confirmed = delivery.Confirmed.of(ctx.deal, ())
        if delivery.promises(said, confirmed):
            said = delivery.without_promises(said, confirmed, ctx.language)
        return said

    def _not_answered_here(self) -> str:
        """The question that came with it is answered by the conversation agent (`GraphRunner`)."""
        if not self.also:
            return ""
        return f' Do not answer their question "{self.also[:300]}": the answer comes in this message too.'


def _also_asked(did: Did, ask: BuyerAsk, text: str) -> str | None:
    """The question the conversation agent answers beside our part. 29 Dec: also beside a question about the
    quotation ("Is VAT included? And do you have lids for it?"): nobody answered the second one. When the
    reading only repeats the one question they asked, there is no second one."""
    question = ask.other_question
    if question is None or did.step != "answer":
        return question
    words = set(_WORDS.findall(question.casefold()))
    for sentence in pieces(text):
        said = _WORDS.findall(sentence.casefold())
        if said and sum(w in words for w in said) <= len(said) * _SAME_QUESTION:
            return question
    return None


def _said_changes(did: Did) -> tuple[Any, ...]:
    r = did.change
    return r.changed if r is not None and r.kind in ("summary", "noted", "revision", "person") else ()


def _change_line(ctx: AgentContext) -> str:
    return ctx.prompts.phrase(Phrase.CHANGE_REQUEST, ctx.language).format(
        name=team_member(ctx.deal.salesperson_name, ctx.language), hours=ctx.deal.change_request_hours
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
    return f"{v.currency} {grouped(v.offer_unit_price)} {per_words(v.pieces_per_unit or 1, v.unit)}"


def _offer_made(v: CounterVerdict) -> OfferMade:
    """The CRM's counter-offer as the buyer is told it: per unit with its pieces, else per piece or kg."""
    assert v.offer_unit_price is not None
    return OfferMade(v.offer_unit_price, v.currency, v.pieces_per_unit or 1, v.unit)


def _says_offer(reply: str, v: CounterVerdict) -> bool:
    """The reply states the offer, in any script the price guard reads."""
    said = {m.amount for m in extract_prices(reply, default_currency=v.currency)}
    return v.offer_unit_price in said


def _items(ctx: AgentContext) -> str:
    """What the buyer ordered, as the locked-order line names it ("20,000 pcs of 8325 container")."""
    order, quote = ctx.deal.order, ctx.deal.latest_quote
    lines = order.lines if order is not None and order.lines else quote.lines if quote is not None else ()
    items = [
        f"{quantity_words(ln.quantity, ln.pieces_per_unit, ln.unit)} of {ln.description}"
        for ln in lines
        if ln.quantity is not None
    ]
    if items:
        return "; ".join(items)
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


def _joined(ctx: AgentContext, main: str, lines: Sequence[str]) -> str:
    """The parts of one message; above a summary its own line comes last."""
    parts = (*lines, main) if ctx.log.show_order is not None else (main, *lines)
    return " ".join(p for p in parts if p)


def build_deal_graph(
    models: ModelSet, extractor: ModelSet | None = None
) -> CompiledStateGraph[DealState, AgentContext, DealState, DealState]:
    """`models` writes the replies (the FAST tier, #326); `extractor` makes the one reading of the buyer's
    message (the SMART tier); without it the same models do both."""
    extract_model = (extractor or models).structured(BuyerAsk)

    async def extract(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        history = state.get("history") or []
        ctx.chat_so_far = transcript(history)
        read = await read_message(extract_model, ctx, state["text"], history)
        return {"read": read.model_dump(mode="json")}

    async def evaluate(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        did = await _act(runtime.context, state["text"], Reading.model_validate(state["read"]))
        log.info("deal.did", step=did.step, cards=len(did.lines))
        return {"did": did.model_dump(mode="json")}

    async def respond(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx, text = runtime.context, state["text"]
        read, did = Reading.model_validate(state["read"]), Did.model_validate(state["did"])
        if did.step == "conversation":
            log.info("deal.to_conversation", lines=len(did.lines))  # #247: the conversation agent answers
            return {"reply": "", "status": "conversation", "beside": " ".join(did.lines)}
        also = _also_asked(did, read.ask, text)
        writer = _Writer(models, ctx, text, read, state.get("history") or [], also=also)
        reply = _joined(ctx, await writer.write(did), did.lines)
        return {"reply": reply, "status": "handoff" if ctx.log.handoff else "ok", "also_asked": also}

    g = StateGraph(DealState, context_schema=AgentContext)
    g.add_node("extract", extract)
    g.add_node("evaluate", evaluate)
    g.add_node("respond", respond)
    g.add_edge(START, "extract")
    g.add_edge("extract", "evaluate")
    g.add_edge("evaluate", "respond")
    g.add_edge("respond", END)
    return g.compile(name="deal")
