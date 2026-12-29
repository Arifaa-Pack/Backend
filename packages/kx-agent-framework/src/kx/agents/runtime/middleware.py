"""Agent middleware for the role-switching conversation agent.

RoleMiddleware: one compiled agent serves every conversation role; per model call it installs the
role's system prompt (static part cache-tagged for Anthropic prompt caching) plus the live deal facts,
and narrows the tool list to the role's subset.
ToolAuditMiddleware: denies tools outside the role (defence against hallucinated calls), turns CRM
rule refusals into tool errors the model can explain, and records every call (PII-masked).
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from langchain.agents.middleware import AgentMiddleware, AgentState, ModelRequest, ModelResponse
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

from kx.agents.roles.language import language_name
from kx.agents.roles.registry import CATALOGUE_TOOLS, SITE_TOOLS, SPECIALIST_TOOLS, Phrase
from kx.agents.runtime.context import AgentContext, ToolCallRecord
from kx.agents.runtime.next_step import (
    BEFORE_QUOTE,
    SENT_ON,
    WEBSITE_CHANNELS,
    channel_chosen,
    missing_words,
    quote_destination,
    still_open,
)
from kx.agents.runtime.order_summary import in_words
from kx.core.causes import FIXES
from kx.core.contracts import AllowedPrice, DealContext, DealStage, OtherDeal, QuoteView, RequirementView
from kx.core.dates import full_date
from kx.core.errors import DomainError
from kx.core.logging import content, get_logger, mask_pii
from kx.core.money import grouped
from kx.core.price_guard import extract_prices
from kx.core.units import pack_of, per_words, quantity_words

_CHANNEL_STYLE = {
    "web_voice": "You are speaking aloud: two or three short sentences, no lists, no markdown.",
    "phone": "You are speaking aloud: two or three short sentences, no lists, no markdown.",
    "whatsapp": "WhatsApp: short paragraphs, no markdown tables.",
    # #116: sent without parse_mode, so markdown would show as stars and hashes
    "telegram": "Telegram: short paragraphs in plain text (no markdown, bold, tables or numbered lists).",
    "email": "Email: complete, polite, structured; no subject line.",
    # live test 20 Nov: the site shows plain text, so markdown arrived as stars and numbers
    "web_chat": "Website chat: concise and friendly, plain sentences (no markdown, bold or numbered lists).",
}


log = get_logger(__name__)

# 27 Dec (Hamthan: "add more emojis"): the rule in the long role prompt was followed in one reply of four; as
# the last line the model reads, in most (live check)
# 27 Dec (live check, on Telegram: "sent here in the chat, or by WhatsApp, email or Telegram?")
_ANY_CHANNEL: Final = "WhatsApp, email or Telegram"
_CHANNEL_CHOICE: Final = {
    "telegram": "here on Telegram, on WhatsApp or by email",
    "whatsapp": "here on WhatsApp, by email or on Telegram",
    "email": "here by email, on WhatsApp or on Telegram",
}
EMOJI_CHANNELS: Final = frozenset({"web_chat", "whatsapp", "telegram"})
EMOJI_REMINDER: Final = (
    "Write this reply in your own cheerful voice with one or two fitting emojis inside its sentences, never "
    "after a question and never a calendar; no emoji and no joke when the buyer is unhappy or complaining."
)
# #313 (16 Dec): the live line the website chat shows while a tool works (fixed, editable texts; no price)
STATUS_OF_TOOL: Final[dict[str, Phrase]] = {
    "find_products": Phrase.STATUS_LOOKING_UP,
    "product_variants": Phrase.STATUS_CHECKING,
    "shipping_cartons": Phrase.STATUS_CHECKING,
    "ask_product_specialist": Phrase.STATUS_DETAILS,
    "ask_manufacturing_specialist": Phrase.STATUS_DETAILS,
    "search_knowledge": Phrase.STATUS_DETAILS,
    "price_by_hand": Phrase.STATUS_QUOTE,
}
_STATUS_CHARS: Final = 40
WEBSITE_GUIDE: Final = (
    "You are on the company's website and can move the visitor's page: show_family, show_product, "
    "go_to_page, start_factory_tour, add_to_enquiry_list (#176: never a contact card or the enquiry form). "
    "Show what you talk about, once, and refer "
    "to it in a few words; never describe the page. Get product ids from find_products; never invent one. "
    # WP-H4 (live test 15 Dec): "can you go to that page", "show the product", "foils page can you navigate"
    # got words only, or "I can't open that page here"
    # #379 (26 Dec): only a product number moves the page before you; the rest is yours to understand
    "Whenever the visitor asks to see, open, show, go to or navigate to something (also 'that page' or 'it': "
    "the product or family you were just talking about), call the matching site tool in this turn, before "
    "you write: show_product for one product, show_family for a range, go_to_page for a page, "
    "start_factory_tour for the factory film. When the visitor names one of our product families, or you "
    "first talk about a product or a family, show it too. Go to a page only when they want that page: words "
    "such as 'about', 'home' or 'contact' inside a sentence on something else ('about my other order') are "
    "no such wish. Never say you cannot open or move pages. "
    # #296 (15 Dec): at most five products, then the page does the rest
    "Asked what we have in a family, say yes, give two short lines about that family, and name at most five "
    "of the products find_products returns (name and reference), the ones closest to the visitor's words "
    "(size, shape, use), never a price; then say the rest are on the page you opened and ask whether to "
    "narrow it down. "
    # WP-H2 (live website test, 15 Dec): the visitor typed their details in the chat and was sent to the
    # contact card and the enquiry desk to type them again
    "Visitors give their name, phone, email and wishes right here in the chat: save them at once with "
    "set_contact / update_requirement and never send them to the contact card, the enquiry form or the "
    "Contact page to type them again (only when they ask to go there). "
    "For a question that needs product and factory knowledge, ask both specialists at once. Give real help "
    "first, then ask for one missing detail at a time, in plain words and never as a list. We write on "
    # step 15 (17 Dec): this line still named the retired contact card tool and its ticks (#176)
    "WhatsApp or by email only with the visitor's own typed yes. "
    # live test 20 Nov: the model showed internal ids ("ac-83120") and repeated what a tool "came back" with
    "Call a product by its name and reference (the 8325 container), never by its website id. Never mention "
    "tools, searches or what a lookup returned."
)


def available_tools(ctx: AgentContext) -> frozenset[str]:
    """The role's tools this turn: the site tools only on the website with a site map, the catalogue only with
    a site map, the specialists only when the fast model is wired for them."""
    names = set(ctx.spec.tools)
    if ctx.channel not in WEBSITE_CHANNELS or ctx.manifest is None:
        names -= SITE_TOOLS
    if ctx.manifest is None:
        names -= CATALOGUE_TOOLS
    if ctx.specialist_model is None:
        names -= SPECIALIST_TOOLS
    return frozenset(names)


def _reach_line(ctx: AgentContext) -> str:
    """WP-H2 (live website test, 15 Dec): the AI said "our sales team will contact you" and "we'll send it on
    WhatsApp" before the visitor had said how to reach them. It is told, every turn, whether they have."""
    where = ctx.deal.contact.preferred_channel
    if ctx.deal.contact.guest:  # 28 Dec (fix.md 3): not a matter for this chat
        return "Our sales team knows where this buyer's quotation goes: never ask, and never say where."
    if channel_chosen(ctx.deal) and where is not None:
        return f"The visitor wants the quotation {SENT_ON.get(where, 'on ' + where)}."
    return (
        "The visitor has NOT yet said how they want to receive the quotation (WhatsApp, email or Telegram). "
        "Never say that our team will contact, call, email or message them, or that anything will be sent to "
        "them, until they have."
    )


def _site_lines(ctx: AgentContext) -> list[str]:
    if ctx.channel not in WEBSITE_CHANNELS:
        return []
    lines = [ctx.site.summary()] if ctx.site is not None else []
    lines.append(_reach_line(ctx))
    if ctx.manifest is not None:
        lines.append(WEBSITE_GUIDE)
    if ctx.log.site_actions:
        shown = ", ".join(
            f"{a.type} {a.resolved.path_en if a.resolved else ''}".strip() for a in ctx.log.site_actions
        )
        lines.append(f"Already on the visitor's screen this turn: {shown}. Do not show it again.")
    return lines


def _known_contact(d: DealContext) -> str:
    """ "name, phone and email": what the deal already has (never the values themselves)."""
    have = [
        k
        for k, on in (
            ("name", d.contact.name),
            ("phone", d.contact.has_phone),
            ("email", d.contact.has_email),
        )
        if on
    ]
    return " and ".join(", ".join(have).rsplit(", ", 1)) if have else ""


def _qty(quantity: Decimal | None) -> str:
    if quantity is None:
        return "?"
    whole = quantity == quantity.to_integral_value()
    return f"{quantity.to_integral_value():,}" if whole else f"{quantity.normalize():,f}"


def line_figures(r: RequirementView) -> str:
    """#372 (26 Dec): the quantity as the CRM counts it, ready to be said: "20 units (20,000 pcs)", foil by
    weight "7.5 kg" (27 Dec, Hamthan: kg only, never rolls), else the pieces. Empty while there is none."""
    if r.quantity is None:
        return ""
    amount = f"{_qty(r.quantity)} {r.unit}"
    if r.units is None or r.unit == "kg":
        return amount
    return f"{_qty(r.units)} {'unit' if r.units == 1 else 'units'} ({amount})"


def unit_words(r: RequirementView) -> str:
    """What one unit of the item on this line is, also before a quantity is known. 28 Dec (fix.md 43): nothing
    said that the cling film is sold by the kg, so the AI told the buyer "one unit is 1,000 pieces". Empty
    while the exact item is not matched."""
    pack = pack_of(r.unit_label)
    if r.unit == "kg":
        roll = pack[0] if pack is not None else r.quantity / r.units if r.units and r.quantity else Decimal(1)
        if roll == 1:
            return "sold by the kg: 1 unit is 1 kg"
        return f"sold by weight (for a buyer who counts in rolls: 1 roll = {_qty(roll)} kg; say kg)"
    holds = Decimal(r.pieces_per_unit) if r.pieces_per_unit > 1 or pack is None else pack[0]
    if holds > 1:  # #331 (16 Dec): the size after the quantity
        size = f"{_qty(holds)} {r.unit}"
        return f"1 unit = {size if r.unit_label is None else f'{r.unit_label} ({size})'}"
    return "sold by the piece" if r.product_sku is not None and r.unit == "pcs" else ""


def line_name(r: RequirementView) -> str | None:
    """What the line is called, with our item's own name when it differs. Live check, 27 Dec: "5 units of the
    8325 container with its lid" was noted, and the order and the quotation held the container only."""
    said = r.product_text or r.product_sku
    if r.item_name is None or r.item_name.casefold() == (said or "").casefold():
        return said
    return f"{said} (our item, and nothing else: {r.item_name})"


def _line_fact(r: RequirementView) -> str:
    """One requirement line as the AI sees it: in the buyer's units first (4 Dec; #362, 26 Dec: units are
    what pricing counts), the pieces after, and the shipping cartons once planned."""
    qty = ", ".join(x for x in (line_figures(r) or f"? {r.unit}", unit_words(r)) if x)
    if r.cartons and r.carton_units:  # #284: shipping cartons counted in units
        cartons = f" Shipping: {r.cartons:,} cartons of {_qty(r.carton_units)} units ({r.carton_plan})."
    elif r.cartons and r.carton_pcs:
        cartons = f" Shipping: {r.cartons:,} cartons of {r.carton_pcs:,} pieces ({r.carton_plan})."
    else:
        cartons = ""
    # #238 / #322 (16 Dec): the date the buyer needs it and how it reaches them, so neither is asked again;
    # #375 (live check, 27 Dec: "which city?" to a buyer who had said Sharjah): the city, what they use it
    # for and the details they gave are said here too
    when = f" Needed by {full_date(r.needed_by)}." if r.needed_by else ""  # 28 Dec: the day in full (31)
    terms = _TERMS.get(r.delivery_terms or "", "")
    where = ", ".join(p for p in (r.delivery_city, r.delivery_country) if p) or "?"
    use = f" Used for: {r.application}." if r.application else ""
    details = "; ".join(f"{k} {v}" for k, v in r.spec.items() if v is not None)
    said = f" Details they gave: {details}." if details else ""
    return (
        f"Requirement line {r.requirement_id}: {line_name(r) or '?'}, qty {qty}, "
        f"to {where}.{when}{terms}{use}{said}{cartons}"
    )


def order_facts(d: DealContext) -> str:
    """What the deal itself says and a reply may state: the buyer's products and quantities (the lines, the
    quotation and, 28 Dec, the order as it is discussed now: "60 kg" was refused, fix.md 7), and what our
    sales team answered."""
    lines = [_line_fact(r) for r in d.requirements]
    if d.order is not None:
        lines.append(in_words(d.order, prices=False))
    if d.latest_quote is not None:
        lines += [f"{ln.description}: {_qty(ln.quantity)} {ln.unit}" for ln in d.latest_quote.lines]
    lines += [q.answer for q in d.team_questions if q.answer is not None]  # #376: our team's own words
    return "\n".join(lines)


_TERMS: Final = {
    "collect": " The buyer collects it from our Ajman factory.",
    "deliver": " The buyer wants it delivered or shipped (our sales team adds the freight).",
}


def buyer_zone(d: DealContext) -> ZoneInfo:
    """Where the buyer's clock is; an unknown zone: the factory's."""
    try:
        return ZoneInfo(d.contact.timezone)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo("Asia/Dubai")


def in_the_right_year(day: date | None, words: str, d: DealContext) -> date | None:
    """ "18 January" said on 27 December is next month. Live check, 27 Dec: the model saved it as this year's
    January, and the buyer read that their date is behind us. A year the buyer wrote stays as it is."""
    today = datetime.now(buyer_zone(d)).date()
    if day is None or day >= today or day.year != today.year or str(day.year) in words:
        return day
    leap = (day.month, day.day) == (2, 29)
    return day.replace(year=day.year + 1, day=28 if leap else day.day)


def today_fact(d: DealContext) -> str:
    """#238: today's date where the buyer is, so "within 3 weeks" becomes the right day (needed_by); the time
    too (#378), for "write to me in two hours"."""
    now = datetime.now(buyer_zone(d))
    return f"Today is {now:%A} {now.date().isoformat()}, {now:%H:%M} (the buyer's time)."


def team_facts(d: DealContext) -> list[str]:
    """#376 (26 Dec): the buyer's questions our team has, and the salesperson's answers (facts to repeat)."""
    lines = []
    for q in d.team_questions:
        if q.answer is not None:
            lines.append(f'Our sales team answered the buyer about "{q.asked}": {q.answer}')
        else:
            lines.append(
                f'With our sales team, not answered yet: "{q.asked}". Never raise it again; when the buyer '
                "asks about it, say our team is on it, and go on with everything else."
            )
    return lines


def _enquiry_fact(ctx: AgentContext) -> str:
    """#367 / #374 (26 Dec, Hamthan: "give no number until something is saved"; the buyer hears "enquiry
    reference ID", never "order number"). 27 Dec: only after the first messages, and once. 28 Dec (fix.md 27:
    "I don't see D-2026-00091", on that very enquiry): the AI always knows the number of its own enquiry."""
    d = ctx.deal
    fact = f"This enquiry's reference ID: {d.number}."
    if not any(r.product_sku or r.product_text for r in d.requirements):
        return (
            f"{fact} It is new and no product is saved yet, so do not offer the number; but when the buyer "
            f"names it, also in short ({_short_number(d.number)}), they mean this very enquiry: say yes and "
            "go on with it. When they name a product, or named one earlier in this conversation, save it at "
            "once with update_requirement in their own words, before you ask for its size or quantity."
        )
    if ctx.told_reference:
        return f"{fact} The buyer has it already: repeat it only when they ask."
    if ctx.reference_due:
        return (
            f"{fact} The buyer does not have it yet: tell it in this reply with its product, briefly, once."
        )
    return f"{fact} It is too early in the chat to give it: tell it now only when they ask for it."


def _short_number(number: str) -> str:
    """ "D-2026-00091" as buyers type it: 091 or 91."""
    digits = number.rsplit("-", 1)[-1]
    return " or ".join(dict.fromkeys((digits[-3:], digits.lstrip("0") or digits)))


def _whose_chat(ctx: AgentContext) -> list[str]:
    """28 Dec (fix.md 1 and 3): what the AI must keep to itself about who is writing."""
    lines = []
    if ctx.deal.contact.guest:
        lines.append(
            "This enquiry is on the record of a buyer we already have: their contact details are known. "
            "Never ask for a name, phone, email or company, and never say or hint what we have on record, "
            "that they are known to us, or that they have other enquiries."
        )
    if ctx.ask_known:
        lines.append(
            "Welcome the buyer in one short line and say in a few words what you go on with here. Ask "
            "nothing: the system puts our one question for this turn under your reply (whether they have "
            "ordered with us before). Never say or hint that this account, a name or an earlier enquiry is "
            "known to us."
        )
    return lines


def _being_prepared(ctx: AgentContext) -> str:
    """28 Dec (fix.md 45): the CRM moves a deal by itself, perhaps before this turn (a detail read from the
    visitor's message, the Telegram link, a colleague): every turn says that the quotation is on its way."""
    if ctx.deal.stage is not DealStage.QUALIFIED:
        return ""
    return (
        "Our team is preparing the quotation of this enquiry; once it is approved it goes out "
        f"{quote_destination(ctx.deal.contact, ctx.channel)}. Tell the buyer so once, if they do not know it "
        "yet; there is nothing to request."
    )


def _state(other: OtherDeal) -> str:
    """Where another enquiry of the buyer stands: what it still needs, or that its quotation is coming."""
    if other.stage is DealStage.QUALIFIED:
        return "; its quotation is being prepared"
    return f"; still needs {missing_words(other.missing)}" if other.missing else ""


def _salesperson_fact(d: DealContext) -> str:
    """27 Dec (Hamthan): the work number whenever talking to a person would help the buyer; the CRM holds no
    other number of the salesperson."""
    if not d.salesperson_name:
        return ""
    if not d.salesperson_phone:
        return f"The buyer's salesperson: {d.salesperson_name}. No work number on file: never give one."
    return (
        f"The buyer's salesperson: {d.salesperson_name}, work number {d.salesperson_phone}. Give it whenever "
        "talking to a person would help the buyer; otherwise do not mention it."
    )


def _quoted(quote: QuoteView, *, prices: bool) -> str:
    """The quotation the buyer has, as they read it."""
    said = []
    for n, ln in enumerate(quote.lines, start=1):
        per = per_words(ln.pieces_per_unit, ln.unit)
        price = f" at {quote.currency} {grouped(ln.unit_price)} {per}" if prices else ""
        amount = quantity_words(ln.quantity, ln.pieces_per_unit, ln.unit)
        said.append(f"{n}. {amount} of {ln.description}{price}")
    if quote.vat_rate is not None:  # 30 Dec (live check): "is VAT included?" went to our salesperson
        rate = f"{quote.vat_rate.normalize():f}"
        said.append(
            f"its prices are without VAT, and {rate}% VAT is added in its total"
            if quote.vat_rate
            else "no VAT is charged on it (an export)"
        )
    if quote.delivery_time_text:
        said.append(f"delivery time: {quote.delivery_time_text}")
    if quote.valid_until is not None:
        said.append(f"valid until {full_date(quote.valid_until)}")
    return f"THE QUOTATION THE BUYER HAS ({quote.quote_number}): {'; '.join(said)}."


def _final_quotation(d: DealContext, who: str) -> str:
    """28 Dec (fix.md 35): "Yes, the quotation has been sent", about a final quotation nobody had made."""
    if d.stage is DealStage.READY_TO_CLOSE:
        if d.latest_quote is not None and d.latest_quote.status == "sent":
            return "The FINAL quotation was sent to the buyer."
        return "The FINAL quotation is approved and on its way to the buyer; they do not have it yet."
    if d.agreement == "locked":
        return (
            f"The buyer said yes to this order: the FINAL quotation is with {who} for approval and is NOT "
            "sent yet."
        )
    if d.order is not None and d.order.waiting:  # 30 Dec (live check): "a clear yes to the summary below"
        return (
            f"There is NO final quotation yet, and nothing for the buyer to confirm now: {who} first decides "
            f"{'; '.join(d.order.waiting)}, and then sends an updated quotation. Say so when it fits; never "
            "ask for a yes, never point to a summary, and never say that our price holds for the change."
        )
    asked = "We showed the buyer the whole order and asked for a clear yes. " if d.agreement else ""
    return (
        f"{asked}There is NO final quotation yet: never say that it was sent or is being made. It is made "
        "once the buyer says a clear yes to the summary of the order, which our system shows them."
    )


def _order_lines(d: DealContext, *, prices: bool) -> Iterator[str]:
    """28 Dec (fix.md 13, 35, 37): one record of the order for every agent and every reply. The AI went back
    from the 60 kg they were discussing to the quotation's 40."""
    order, who = d.order, d.salesperson_name or "our salesperson"
    if d.latest_quote is not None:
        yield _quoted(d.latest_quote, prices=prices)
        if d.latest_quote.status == "sent" and not d.revision_waiting:
            # 30 Dec (live check): "your quotation will reach you here once our team has prepared it"
            yield "They HAVE this quotation already: never say that it is being prepared or will still come."
    if order is None:
        return
    if order.kind == "first":
        if d.stage is DealStage.QUALIFIED:
            yield (
                f"The quotation is requested and {who} is preparing it: never offer to request it, never say "
                "that it was sent, and name no time for it."
            )
        if order.state == "shown":
            yield (
                "The buyer has the summary of this enquiry and we asked whether it is correct. When they say "
                f"so, thank them in one short line ({who} is preparing the quotation) and ask nothing."
            )
        return
    yield (
        "THE ORDER AS IT IS DISCUSSED NOW (it counts wherever the quotation, a note or an earlier message "
        f"says something else): {in_words(order, prices=prices)}."
    )
    if d.stage in (DealStage.QUOTATION, DealStage.NEGOTIATION, DealStage.READY_TO_CLOSE):
        yield _final_quotation(d, who)


def _request_lines(d: DealContext) -> Iterator[str]:
    """What our team is deciding, and what they answered."""
    if d.revision_waiting:
        yield (
            f"A REVISED QUOTATION is with {d.salesperson_name or 'our salesperson'} for approval "
            f"({d.revision_waiting}); the buyer gets it shortly, with its price. Until then offer no new "
            "price and promise no time; answer everything else as usual."
        )
    if d.quote_expired:
        yield (
            "OUR QUOTATION HAS EXPIRED: its last day has passed, so none of its prices counts any more; "
            "never repeat one. No new one is being prepared yet, so never say that it is: ask whether you "
            "should have a new quotation at today's prices prepared. Their yes starts it."
        )
    req = d.open_request
    if req == "review" and d.stage in BEFORE_QUOTE:
        req = None  # WP-H1: our own review (a failure, a guard), nothing the buyer waits on: never mentioned
    if req is not None:
        # 28 Dec (fix.md 34): a new quantity, date or place was held back with it, and lost
        yield (
            f"OPEN REQUEST ({req.replace('_', ' ')}): our team is deciding it. Never decide, state or "
            "negotiate a price or a discount on it, never repeat a figure the buyer named, and never raise "
            "it yourself. A new quantity, date or place is still saved with update_requirement; answer every "
            "other question."
        )
    yield from team_facts(d)


def _asking_lines(ctx: AgentContext, *, agent: bool) -> Iterator[str]:
    """28 Dec (Hamthan, fix.md 29): "ask only for something still missing that the order needs, even if it was
    asked before and not answered. If nothing is missing, ask nothing". `agent`: the AI ends its reply itself;
    a reply written to an instruction asks only what that says."""
    ours = bool(ctx.ask_known or ctx.confirm_question)  # this turn's one question is the system's
    if agent and ctx.deal.stage in BEFORE_QUOTE and "product_details" in ctx.deal.missing_fields:
        yield (
            "A product on this enquiry is not matched to a catalogue item yet: find it (find_products, "
            "product_variants) and save its product_sku once it is clear which one they mean; ask only what "
            "decides it. When no item of ours fits, call price_by_hand once the other details are in."
        )
    if agent and not ours:
        open_ = still_open(ctx)
        if open_:
            yield (
                f"STILL OPEN FOR THE ORDER, the most useful first: {'; '.join(n.words for n in open_)}. "
                "After your answer, ask for ONE of these (none when the buyer is closing the conversation)."
            )
        else:
            yield "STILL OPEN FOR THE ORDER: nothing. We have every detail we need: ask for none."
    if ctx.asked_lately:  # #375 (26 Dec, Hamthan: "no repeated questions")
        again = (
            "it is STILL OPEN or a tool's answer tells you to" if agent else "the INSTRUCTION tells you to"
        )
        yield (
            f"Your last messages asked these: {' | '.join(ctx.asked_lately)} Ask one of them again only when "
            f"{again}, in fresh words, and never the same one in three replies in a row."
        )
    if ctx.confirm_question:
        doubt = (
            "Never save that email or number yourself until they say yes."
            if ctx.confirm_value
            else "The number was not saved: never say that we have it."  # #380: "+971 123"
        )
        yield (
            "An email or number the visitor gave is in doubt. Make this your one question this turn, word "
            f'for word: "{ctx.confirm_question}" {doubt}'
        )


def _memory_lines(ctx: AgentContext) -> Iterator[str]:
    """What was said before. 28 Dec (fix.md 31): our own notes said "next Saturday (likely 2 Jan)" while the
    deal had 9 January."""
    if ctx.summary:
        yield (
            "Earlier in this conversation (notes; for every date, quantity, place and price only the order "
            f"and the requirement lines above count): {ctx.summary}"
        )
    if ctx.other_channels:
        yield (
            "The same buyer on our other channels (use it when relevant; never ask again for what they "
            f"already told us there): {ctx.other_channels}"
        )


def _range_line(ctx: AgentContext) -> str:
    if ctx.manifest is None or not ctx.manifest.families:
        return ""
    # live Telegram test, 3 Dec: "list the products" got no list (the fast model searched nothing and
    # knew nothing of the range); the range comes from the CMS site map, never invented
    return (
        "ARIFA'S PRODUCT RANGE (when the buyer asks what we make or for a product list, name these "
        "plainly, then ask which one and how many): "
        + ", ".join(f.name for f in ctx.manifest.families)
        + ". These are families, not every product: before telling a buyer we do not make or sell "
        "something, search for it first (live test 17 Dec: both models told a buyer asking for plastic "
        "containers that we only make aluminium)."
    )


def deal_facts(ctx: AgentContext, allowed: Sequence[AllowedPrice] | None = None) -> str:
    """The per-turn, uncached part of the system prompt. `allowed` narrows the prices: a reply written to an
    instruction (the deal graph, a message of ours); None: the conversation agent."""
    d = ctx.deal
    prices = (d.allowed_prices if ctx.spec.may_quote_prices else ()) if allowed is None else tuple(allowed)
    lines = [
        f"{_enquiry_fact(ctx)} Stage {d.stage.value}. Reply ONLY in {language_name(ctx.language)}.",
        _CHANNEL_STYLE.get(ctx.channel, ""),
        today_fact(d),
        _salesperson_fact(d),
        *_whose_chat(ctx),
    ]
    if (known := _known_contact(d)) and not d.contact.guest:
        # WP-H2 (live website test, 15 Dec): the AI asked again for an email the visitor had given
        lines.append(f"We already have the buyer's {known}: never ask for it again.")
    # 4 Dec: the line ids and the buyer's other deals are in every turn (before, only get_deal_context had
    # them), so the AI names the line a quantity is for and moves to the right deal instead of overwriting
    lines.extend(_line_fact(r) for r in d.requirements)
    lines.extend(_order_lines(d, prices=bool(prices)))
    lines.append(_being_prepared(ctx))
    if ctx.channel not in WEBSITE_CHANNELS and d.stage in BEFORE_QUOTE and not channel_chosen(d):
        # 19 Dec (Hamthan: "the user says Telegram; if he isn't saying anything we have to ask in the follow
        # up questions about preferred channels, clearly"): writing here or tapping a link chooses nothing
        lines.append(
            "The buyer has NOT yet said where they want the quotation and our messages. Ask it clearly: "
            f"{_CHANNEL_CHOICE.get(ctx.channel, _ANY_CHANNEL)}? Save their answer with set_contact "
            "preferred_channel. When they leave the choice to us, choose this chat's own channel, save it "
            "and say so."
        )
    if d.other_open_deals:
        lines.append(
            "The buyer's OTHER open enquiries (one per product; call switch_deal with the number before you "
            "save or answer anything about one of them): "
            + "; ".join(f"{o.number} ({o.products}{_state(o)})" for o in d.other_open_deals)
            + "."
        )
    if prices:
        lines.append(
            "ALLOWED PRICES (state no other amount): "
            + "; ".join(f"{p.currency} {grouped(p.amount)} ({p.label})" for p in prices)
        )
    else:
        lines.append("ALLOWED PRICES: none. Do not state any price or amount.")
    if d.estimated_delivery:
        lines.append(
            "Estimated delivery (always say 'estimated, confirmed by our team'): "
            f"{full_date(d.estimated_delivery)}."
        )
    lines.extend(_memory_lines(ctx))
    lines.extend(_request_lines(d))
    if ctx.replied_before:
        lines.append(
            "You have already greeted this buyer: begin straight with the answer (no Hello, no welcome, no "
            "thanks for your patience). Say only once in a conversation that prices come on the quotation."
        )
    lines.append(_range_line(ctx))
    lines.extend(_site_lines(ctx))
    lines.extend(ctx.turn_notes)  # WP-H7: what the contact reader saved from the visitor's own words
    lines.extend(_asking_lines(ctx, agent=allowed is None))
    if ctx.channel in EMOJI_CHANNELS:
        lines.append(EMOJI_REMINDER)
    return "\n".join(x for x in lines if x)


class RoleMiddleware(AgentMiddleware[AgentState[Any], AgentContext]):
    async def awrap_model_call(
        self,
        request: ModelRequest[AgentContext],
        handler: Callable[[ModelRequest[AgentContext]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        ctx = request.runtime.context
        static: dict[str, Any] = {
            "type": "text",
            "text": ctx.prompts.system_prompt(ctx.spec, ctx.language).text,
        }
        if isinstance(request.model, ChatAnthropic):
            static["cache_control"] = {"type": "ephemeral"}  # caches tools + role prompt across turns
        system = SystemMessage(content=[static, {"type": "text", "text": deal_facts(ctx)}])
        allowed = available_tools(ctx)
        tools = [t for t in request.tools if isinstance(t, dict) or t.name in allowed]
        return await handler(request.override(system_message=system, tools=tools))


class ToolAuditMiddleware(AgentMiddleware[AgentState[Any], AgentContext]):
    async def _say_status(self, ctx: AgentContext, tool: str, args: dict[str, Any]) -> None:
        """#313: one live line per kind of step and turn ("Looking up aluminium containers…"), shown by the
        website until the answer replaces it. A line that would carry a price, or no product name where it
        needs one, becomes the general "Checking the details for you…"; a lost line never fails the turn."""
        phrase = STATUS_OF_TOOL.get(tool)
        if ctx.on_status is None or phrase is None:
            return
        product = _status_product(ctx, args)
        if product is None and phrase in (Phrase.STATUS_LOOKING_UP, Phrase.STATUS_CHECKING):
            phrase = Phrase.STATUS_DETAILS
        if phrase.value in ctx.log.statuses:
            return
        ctx.log.statuses.append(phrase.value)
        text = ctx.prompts.phrase(phrase, ctx.language).format(product=product or "")
        try:
            await ctx.on_status(phrase.value, text)
        except Exception:
            log.warning(
                "turn.status_failed", tool=tool, cause="status_not_sent", fix=FIXES["status_not_sent"]
            )

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        ctx = cast("AgentContext", request.runtime.context)
        call = request.tool_call
        name, call_id = call["name"], call["id"] or ""
        args = {k: mask_pii(v) if isinstance(v, str) else v for k, v in call["args"].items()}
        started = time.perf_counter()

        def record(status: Any, summary: str) -> None:
            ms = int((time.perf_counter() - started) * 1000)
            ctx.log.tool_calls.append(ToolCallRecord(name, args, status, mask_pii(summary)[:500], ms))
            # WP-G4b (8 Dec): every tool the AI used, and what came back (the result text only locally)
            log.info(
                "tool.call",
                tool=name,
                status=status,
                ms=ms,
                args=",".join(sorted(args)) or None,
                **content(result=summary[:500]),
            )

        if name not in available_tools(ctx):
            record("denied", "tool not allowed for role")
            return ToolMessage(content=f"Tool {name} is not available.", tool_call_id=call_id, status="error")
        await self._say_status(ctx, name, args)
        try:
            result = await handler(request)
        except DomainError as exc:  # CRM refused (rule, conflict, not found): let the model explain
            record("error", exc.detail)
            return ToolMessage(content=f"Not possible: {exc.detail}", tool_call_id=call_id, status="error")
        if isinstance(result, ToolMessage):
            record("error" if result.status == "error" else "ok", result.text)
        else:
            record("ok", "command")
        return result


def _status_product(ctx: AgentContext, args: dict[str, Any]) -> str | None:
    """#313: the product a status line names: the site map's name for a product id, else the visitor's words
    the AI searched for; None when there is none, or when the words carry a price (never in a status line)."""
    pid = args.get("product_id")
    if isinstance(pid, str) and ctx.manifest is not None:
        name = next((p.name for p in ctx.manifest.products if p.id == pid), None)
        if name:
            return name[:_STATUS_CHARS]
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        return None
    words = query.strip()[:_STATUS_CHARS]
    return None if extract_prices(words, default_currency=ctx.deal.currency) else words
