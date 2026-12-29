"""What our team decided, told to the buyer by the AI at once (28 Dec, Hamthan, decisions 5 and 6; fix.md 4,
15).

A quantity request was declined and the AI was told only that "a request" was: it wrote that the price of 300
was refused, the price guard blocked that because of the 300, and the buyer read "Our team will confirm
pricing shortly". Here the AI gets exactly what was asked and what was decided, and our own editable words for
the same message go out when its own are refused twice. It asks a question only where the message needs its
answer: our price, after a decision about the price (29).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from kx.agents.roles.registry import Phrase, PromptStore, team_member
from kx.agents.runtime.order_summary import Summary
from kx.core.contracts import DealContext, OrderLineView
from kx.core.event_payloads import ChangeRequestClosed, SpecialPriceSet
from kx.core.money import grouped
from kx.core.units import per_words, quantity_words

_REASON_CHARS: Final = 500
_ANSWER_CHARS: Final = 1000
_ENDS: Final = (".", "!", "?", "\u061f", "\u3002", "\u0964")

# #376 (26 Dec): the salesperson answered what the AI did not know
ANSWERED: Final = (
    'The buyer asked us: "{question}". The answer of {name}: "{answer}". Tell the buyer that answer in one '
    "or two short, friendly sentences in your own words: change no fact, add no fact, promise nothing more. "
    "Never a price or a discount. Ask nothing."
)
# decision 6: "they check the AI's answer or give the right one"
CONFIRMED: Final = (
    'The buyer asked us: "{question}", and you suggested: "{answer}". {name} has checked that, and it is '
    "right. Tell the buyer so in ONE short, friendly sentence that names the point in a few words. Do not "
    "repeat the whole answer, add no fact and no price. Ask nothing."
)
# §13.4 / #123: the reason is passed on politely
DECLINED: Final = (
    'Our sales team looked at what the buyer asked for and cannot do it. They asked for: "{what}". The '
    'reason: "{reason}". Tell the buyer politely and briefly, in your own words, exactly what is not '
    "possible and why. It is about this and nothing else: never say that a price was refused. Do not "
    "apologise at length and do not push. Say that everything else stays as it was{quotation}. Never offer a "
    "price, a discount, a delivery date or anything the team did not approve. Ask nothing."
)
_STILL_ORDER: Final = ", and that they can still order on the quotation they have"
# decision 5: "the AI tells the buyer at once and repeats our last valid offer"
PRICE_DECLINED: Final = (
    'The buyer asked for a special price, and our manager cannot give it. The reason: "{reason}". Tell them '
    "kindly in one short sentence, with that reason and never with the figure they named. {then} Never offer "
    "any other price, a discount, a delivery date or a payment term."
)
_OFFER_STANDS: Final = (
    "Then say warmly that our offer stands, exactly: {offer}, with one honest good thing about the product "
    "from the conversation if there is one, and ask whether they would like to go ahead at this price. Never "
    "call it final or our lowest."
)
_NO_PRICE_YET: Final = (
    "Then say that {name} will send them our price for {amount}. State no price. Ask nothing."
)
# #156 (4 Dec): straight to the buyer, with no salesperson approval; the price guard checks the reply
SPECIAL_PRICE: Final = (
    "Good news for the buyer: our manager has approved a special price of {offer} for their request. Tell "
    "the buyer this price clearly and warmly, in your own words, and ask whether they would like to go ahead "
    "with it, so that we can prepare the final quotation. State only this price; never offer any other "
    "price, discount, delivery date or payment term."
)


@dataclass(frozen=True, slots=True)
class News:
    """`say`: what the AI is told to write; `safe`: our own words for it; `asks`: the question in it belongs
    to the message, so it is not weighed against what the order still needs."""

    say: str
    safe: str
    asks: bool = False


def closed(p: ChangeRequestClosed, deal: DealContext, prompts: PromptStore, channel: str) -> News | None:
    """A request our team answered or declined; None when the buyer hears it another way (a new quotation, the
    salesperson told them)."""
    if p.status == "declined":
        return (
            _price_declined(p, deal, prompts, channel) if p.type == "price" else _declined(p, deal, prompts)
        )
    return None if p.answer is None else _answered(p, deal, prompts, p.answer)


def _answered(p: ChangeRequestClosed, deal: DealContext, prompts: PromptStore, answer: str) -> News:
    language = deal.contact.language
    name = team_member(deal.salesperson_name, language)
    say = (CONFIRMED if p.confirmed else ANSWERED).format(
        question=(p.question or p.what)[:_REASON_CHARS], answer=answer[:_ANSWER_CHARS], name=name
    )
    key = Phrase.TEAM_CONFIRMED if p.confirmed else Phrase.TEAM_ANSWER
    safe = prompts.phrase(key, language).format_map({"name": name, "answer": _sentence(answer)})
    return News(say, safe)


def _declined(p: ChangeRequestClosed, deal: DealContext, prompts: PromptStore) -> News:
    reason, what = _reason(p), p.what[:_REASON_CHARS] or "their last request"
    say = DECLINED.format(what=what, reason=reason, quotation=_STILL_ORDER if deal.latest_quote else "")
    return News(
        say, prompts.phrase(Phrase.CHANGE_DECLINED, deal.contact.language).format(what=what, reason=reason)
    )


def _price_declined(p: ChangeRequestClosed, deal: DealContext, prompts: PromptStore, channel: str) -> News:
    language, reason = deal.contact.language, _reason(p)
    summary = Summary.of(prompts, language, deal, channel)
    refused = prompts.phrase(Phrase.PRICE_DECLINED, language).format(reason=reason)
    # the price is negotiated on the first product
    line = deal.order.lines[0] if deal.order is not None and deal.order.lines else None
    if line is not None and line.unit_price is not None:
        say = _OFFER_STANDS.format(offer=_price_words(line, deal.currency))
        ours = prompts.phrase(Phrase.PRICE_STANDS, language).format(
            price=summary.price_for(line, deal.currency)
        )
        question = prompts.phrase(Phrase.OFFER_QUESTION, language)
        return News(PRICE_DECLINED.format(reason=reason, then=say), f"{refused} {ours} {question}", asks=True)
    amount = "their order"
    if line is not None and line.quantity is not None:
        amount = quantity_words(line.quantity, line.pieces_per_unit, line.unit)
    say = _NO_PRICE_YET.format(name=team_member(deal.salesperson_name, language), amount=amount)
    safe = f"{refused} {summary.named(Phrase.CHANGE_TO_PERSON, deal)}"
    return News(PRICE_DECLINED.format(reason=reason, then=say), safe)


def special_price(p: SpecialPriceSet, deal: DealContext, prompts: PromptStore, channel: str) -> News:
    """The manager (or the MD) gave the price they asked for, or another one."""
    line = OrderLineView(
        description="",
        quantity=p.quantity,
        unit=p.unit,
        pieces_per_unit=p.pieces_per_unit,
        unit_price=p.unit_price,
    )
    language = deal.contact.language
    summary = Summary.of(prompts, language, deal, channel)
    priced = summary.price(line, p.currency) if p.quantity is None else summary.price_for(line, p.currency)
    safe = prompts.phrase(Phrase.SPECIAL_PRICE, language).format(price=priced)
    question = prompts.phrase(Phrase.OFFER_QUESTION, language)
    return News(SPECIAL_PRICE.format(offer=_price_words(line, p.currency)), f"{safe} {question}", asks=True)


def _price_words(line: OrderLineView, currency: str) -> str:
    """ "AED 322.50 per kg for 60 kg", for the AI."""
    assert line.unit_price is not None
    price = f"{currency} {grouped(line.unit_price)} {per_words(line.pieces_per_unit, line.unit)}"
    if line.quantity is None:
        return price
    return f"{price} for {quantity_words(line.quantity, line.pieces_per_unit, line.unit)}"


def _reason(p: ChangeRequestClosed) -> str:
    return _sentence((p.decline_reason or "it is not possible this time")[:_REASON_CHARS])


def _sentence(text: str) -> str:
    said = " ".join(text.split())
    return said if said.endswith(_ENDS) else f"{said}."
