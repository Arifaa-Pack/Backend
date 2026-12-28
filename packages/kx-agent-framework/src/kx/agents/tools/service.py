"""Agent tools: thin async wrappers over the injected `CrmGateway` and the KB.

Every tool takes the deal from `ToolRuntime.context` (never from model arguments) and returns only
`kx.core.contracts` DTOs, which by construction carry no cost, markup, margin range or floor.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Final

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import buyer_zone, in_the_right_year
from kx.agents.runtime.next_step import ask_before_link, channel_chosen, only_what_was_said, stored
from kx.agents.runtime.order_summary import Summary
from kx.agents.tools.choice import nothing_left, only_chosen
from kx.agents.tools.enquiries import (
    SAY_FIGURES,
    keep_the_rest,
    line_words,
    refusal,
    save_all,
    save_line,
)
from kx.agents.tools.order_change import as_meant, change_quotation, quotation_out
from kx.agents.tools.site import WEB_TOOLS, describe_variants
from kx.agents.tracing.service import current_trail
from kx.core.contact_text import bad_detail, check_email
from kx.core.contracts import (
    ChangeField,
    ChangeType,
    ContactOutcome,
    ContactPatch,
    ContactView,
    DealStage,
    OtherDeal,
    RequirementPatch,
)
from kx.core.errors import DomainError, NotFound, RuleViolation
from kx.core.identity import try_normalise_phone
from kx.core.logging import content, get_logger
from kx.core.optout import StopMatch, where_said

Runtime = ToolRuntime[AgentContext]
log = get_logger(__name__)
WEBSITE_CHANNELS: Final = frozenset({"web_chat", "web_voice"})
# live test 2 Dec (Claude): with the product and quantity known but the exact catalogue item not matched, the
# AI asked the buyer for "a photo or a link"; the item is ours to match (or the salesperson's), never theirs
_PRODUCT_DETAILS: Final = (
    "\nOnly the exact catalogue items are missing, which is our job, never the buyer's: first call "
    "product_variants for the product (find_products gives its id) and save each item with "
    "update_requirement, product_sku = its item code, then try_qualify again. Only if product_variants lists "
    "no item that fits, or says the sales team prices it, call try_qualify with accept_basic=true and then "
    "request_quote: the salesperson matches and prices it by hand. Never ask the buyer for a code, a photo "
    "or a link."
)
# §13: before the first quotation these wishes are the requirement itself, not a change to a quotation
_REQUIREMENT_TYPES: Final[frozenset[str]] = frozenset({"product", "spec", "quantity", "delivery"})
_BEFORE_QUOTE: Final = frozenset({DealStage.NEW, DealStage.QUALIFIED})
_NO_FOLLOW_UPS: Final = frozenset({DealStage.READY_TO_CLOSE, DealStage.WON, DealStage.LOST})
_LINK_DETAIL_WORDS: Final = {"name": "their name", "contact": "a phone number or an email"}


@tool
async def get_deal_context(runtime: Runtime) -> str:
    """The current enquiry: its reference ID, stage, requirements, missing fields, latest quote and the prices
    you may state."""
    ctx = runtime.context
    fresh = await ctx.gateway.deal_context(ctx.deal_id)
    data = fresh.model_dump(
        mode="json",
        exclude={
            "deal_id": True,
            "number": True,
            "contact": {"contact_id", "email_ref", "phone_ref", "whatsapp_ref", "guest", "records"},
        },
    )
    # 28 Dec (fix.md 27): always with its number; when to say it (#367 / #374) is in the facts of the turn
    return json.dumps({"enquiry_reference_id": fresh.number, **data}, ensure_ascii=False)


def _settled(ctx: AgentContext, patch: RequirementPatch, words: str) -> RequirementPatch:
    """The line as the buyer means it: its delivery date in the right year, and "deliver" with a city."""
    dated = {"needed_by": in_the_right_year(patch.needed_by, words, ctx.deal)}
    return as_meant(ctx, patch.model_copy(update=dated))


@tool
async def update_requirement(
    requirement: RequirementPatch, runtime: Runtime, all_enquiries: bool = False, sure: bool = False
) -> str:
    """Save what the buyer said about a product, its quantity, application or delivery (country, city, date,
    collect or deliver). application: what they pack, serve or sell with it ("biryani takeaway"), saved with
    the line also when they said it before they named a product, so nobody asks for it again. Save a quantity
    exactly as they said it: the product's units (or rolls) in `units` (6 units = 6 units of 1*1000 PCS);
    pieces, kg or cartons in `quantity` with that `unit`. The answer gives
    the figures we have now: say those. A city they name means that we deliver there; "I'll collect it" is
    delivery_terms collect, without a city; when they name two cities, save neither and ask which one it is.
    One line per product (#115): pass the line's requirement_id when the
    buyer talks about a product already here. A buyer who corrects the product ("actually 45 cm") is still on
    the same enquiry: its requirement_id and corrects=true. Another product they want as well is its own
    enquiry (open_new_deal; several at once: save_products), even when they ask to keep it here; only the
    matching lid of a product here stays: then set same_deal (19 Dec). all_enquiries=true: the delivery place,
    date or way they gave is for all the products they asked about. Once the buyer has our quotation, save
    here every new quantity, date or place, collecting instead of delivery, and another product instead of
    the quoted one (corrects=true with its product_sku), also while our team decides something else: the
    answer tells you what to say. sure=true only when they clearly ask to change an order they had confirmed
    already, never for a question or a maybe."""
    ctx = runtime.context
    requirement, which = await only_chosen(ctx, requirement, runtime.state)  # #380
    if which is not None and nothing_left(requirement):
        return which
    if which is not None and any(r.product_sku for r in ctx.deal.requirements):
        # 27 Dec: "5 units please" to two products we offered went to the product they already had
        return (
            f"{which} Nothing else was saved either: save what they said together with the one they choose."
        )
    try:
        words = _buyer_words(runtime)
        requirement = _settled(ctx, requirement, words)
        if (told := await change_quotation(ctx, requirement, words, sure=sure)) is not None:
            return told
        saved = await save_line(ctx, requirement, all_enquiries=all_enquiries)
    except RuleViolation as exc:
        if (told := refusal(exc)) is None:
            raise
        return told
    return f"{saved} {which}" if which is not None else saved


@tool
async def save_products(products: list[RequirementPatch], runtime: Runtime) -> str:
    """The buyer named TWO OR MORE different products, in one message or as a list: save them all now, each as
    its own enquiry with its own enquiry reference ID. One entry per product, with its own quantity exactly
    as the buyer said it; repeat the delivery place, date and collect / deliver on every entry when they are
    the same for all. The matching lid of a product comes right after it, with same_deal=true. Never add a
    product the buyer did not name. For one product use update_requirement or open_new_deal."""
    ctx = runtime.context
    chosen, asks = [], []
    for product in products:
        kept, which = await only_chosen(ctx, product, runtime.state)  # #380
        if which is not None:
            asks.append(which)
        if which is None or kept.product_text is not None:
            chosen.append(_settled(ctx, kept, _buyer_words(runtime)))
    return " ".join((await save_all(ctx, chosen) if chosen else "nothing was saved.", *asks))


async def _move_to(ctx: AgentContext, deal_id: uuid.UUID) -> None:
    """The conversation goes on about this enquiry; a summary that was due belongs to the one before it."""
    ctx.deal = await ctx.gateway.deal_context(deal_id)
    ctx.log.moved_to = deal_id
    ctx.log.show_order, ctx.log.order_line, ctx.log.order_values = None, None, ()


@tool
async def show_order(runtime: Runtime) -> str:
    """The buyer asks what we have down for them ("what did we agree?", "give me an overview", "what do you
    have so far?"). Our system writes the whole order under your reply, as it is saved: never write it
    yourself."""
    ctx = runtime.context
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    if ctx.deal.order is None or not ctx.deal.order.lines:
        return (
            "nothing to show yet: this enquiry has no product. Say in one sentence what they told you so far"
        )
    now = Summary.of(ctx.prompts, ctx.language, ctx.deal, ctx.channel).now()
    ctx.log.show_order = ctx.log.show_order or "overview"
    ctx.log.order_line = ctx.log.order_line or now
    others = "; ".join(f"{d.number}: {d.products}" for d in ctx.deal.other_open_deals)
    more = (
        f" They also have: {others}; say so in one sentence when they ask about everything." if others else ""
    )
    return (
        "the whole order goes under your reply now, with what our team still decides. Write ONLY one short, "
        f'friendly line above it, for example "{now}" List nothing and state no price.{more}'
    )


@tool
async def open_new_deal(requirement: RequirementPatch, runtime: Runtime, separate_order: bool = False) -> str:
    """The buyer asks for one more product (not the matching lid of a product on this enquiry, and not a
    correction of it) or a separate new order: open a new enquiry for it, with this product as its first line
    (#115: one per product, each with its own quotation; 19 Dec: also when the buyer asks to keep them
    together). The conversation then continues on the new enquiry. Pass on the delivery place, date and
    collect / deliver they already gave, unless this product goes elsewhere. Set separate_order only when the
    buyer says this is a separate order (another branch, project or delivery) for a product they already
    asked about (#223); when that is unclear, ask them one short question first."""
    ctx = runtime.context
    requirement, which = await only_chosen(ctx, requirement, runtime.state)  # #380
    if which is not None and requirement.product_text is None:
        return f"not opened. {which}"
    requirement = _settled(ctx, requirement, _buyer_words(runtime))
    known = {d.number for d in ctx.deal.other_open_deals}

    async def opened_for(patch: RequirementPatch) -> uuid.UUID:
        return await ctx.gateway.open_deal(ctx.deal_id, patch, ctx.spec.role, separate_order=separate_order)

    opened, questions = await keep_the_rest(ctx, opened_for, requirement)
    if opened is None:
        return " ".join(("not opened.", *questions))
    if opened == ctx.deal_id:  # 4 Dec: the product is already on this deal (never a duplicate deal)
        return (
            "not opened: this product is already on this enquiry; save its details with update_requirement "
            "and its requirement_id"
        )
    await _move_to(ctx, opened)
    if ctx.deal.number in known:
        return (
            f"this product already has its own enquiry {ctx.deal.number}: moved to it (no new one); carry on "
            "with its details"
        )
    on_file = "; ".join(line_words(r) for r in ctx.deal.requirements)
    tell = (
        "Tell the buyer, in one short phrase, that this product has its own enquiry reference ID "
        f"{ctx.deal.number}."
        if ctx.reference_due
        else "Do not give its enquiry reference ID yet; it is too early in the chat."
    )
    return " ".join(
        (
            f"opened enquiry {ctx.deal.number} for this product and moved to it. On file now: {on_file}. "
            f"{SAY_FIGURES} {tell} Then carry on with its details.",
            *questions,
            *((which,) if which is not None else ()),
        )
    )


@tool
async def shipping_cartons(
    requirement_id: uuid.UUID,
    runtime: Runtime,
    units_per_carton: int | None = None,
    buyer_chose: bool = False,
    confirmed: bool = False,
) -> str:
    """Only after the units are agreed, or when the buyer asks how the order will be packed: the shipping
    cartons for one requirement line, counted in the item's units (#284: for example 20 units a carton).
    Without units_per_carton you get the product's usual carton size if we have one. Otherwise suggest a
    sensible number of units per carton yourself from search_knowledge, the product specialist and your
    knowledge of aluminium packaging (always as a suggestion) and call again with it. buyer_chose=true when
    the buyer named the size; confirmed=true once the buyer agreed. The backend counts the cartons: never work
    them out yourself."""
    ctx = runtime.context
    try:
        plan = await ctx.gateway.plan_cartons(
            ctx.deal_id,
            requirement_id,
            Decimal(units_per_carton) if units_per_carton else None,
            confirmed=confirmed,
            source="buyer" if buyer_chose else "ai_suggestion",
            actor=ctx.spec.role,
        )
    except RuleViolation as exc:
        return f"not planned: {exc.detail}"
    except NotFound:
        return "not planned: that requirement_id is not on this deal"
    if plan is None:
        return (
            "no carton size on file for this product: suggest how many units go in one shipping carton, "
            "from search_knowledge, the product specialist or your packaging knowledge, say it is a "
            "suggestion, and call shipping_cartons again with units_per_carton"
        )
    said = (
        "confirmed"
        if plan.status == "confirmed"
        else "suggested; ask the buyer to confirm it or give their own"
    )
    if plan.units is not None and plan.units_per_carton is not None:
        what = (
            f"{plan.cartons:,} cartons of {plan.units_per_carton.normalize():,f} units for "
            f"{plan.units.normalize():,f} units ({plan.pieces.normalize():,f} pieces)"
        )
    else:
        what = f"{plan.cartons:,} cartons of {plan.pieces_per_carton:,} pieces for {plan.pieces:,f} pieces"
    return f"{what} ({said}). Tell the buyer these exact figures; they may ask for another carton size."


@tool
async def offer_telegram_link(runtime: Runtime) -> str:
    """Website chat only: the buyer wants to continue on Telegram (or to get the quotation there). Gives a
    link for the buyer to tap: it opens our Telegram bot and joins their Telegram to this conversation. When
    we still have to ask for their name or a phone or email first, the answer says so."""
    ctx = runtime.context
    url = ctx.channel_links.telegram_url(ctx.deal_id) if ctx.channel_links is not None else None
    if ctx.channel not in WEBSITE_CHANNELS or url is None:
        return "Telegram is not available here: offer WhatsApp or email instead."
    # 28 Dec (Hamthan, fix.md 25): only who is moving to Telegram is asked for, never the product or the
    # quantity, and the system asks: the AI said it had asked visitors nobody had asked
    ctx.log.link_held = ask_before_link(await ctx.gateway.deal_context(ctx.deal_id), ctx.link_asked)
    if ctx.log.link_held:
        what = " and ".join(_LINK_DETAIL_WORDS[d] for d in ctx.log.link_held)
        return (
            f"The link comes right after one question: we still need {what}. The system puts that question "
            "under your reply. Say yes to Telegram in a few warm words; ask nothing and do not mention a "
            "link. When they answer, also when they would rather not say, save what they gave with "
            "set_contact and call offer_telegram_link again."
        )
    return (
        f"Give the buyer this link exactly, on its own line: {url}\nSay that tapping it opens our "
        "Telegram, that this enquiry goes on there and that the link works for 24 hours. Add one short line "
        "that whoever opens the link can see this enquiry, so share it only with people who may (26 Dec, "
        "#365). Never change the link."
    )


@tool
async def offer_whatsapp_link(runtime: Runtime) -> str:
    """Website chat only: the buyer chose WhatsApp (to continue there, or for the quotation). Gives a link for
    the buyer to tap: it opens WhatsApp with a short message to send us, which proves their number (#165)."""
    ctx = runtime.context
    url = ctx.channel_links.whatsapp_url(ctx.deal_id) if ctx.channel_links is not None else None
    if ctx.channel not in WEBSITE_CHANNELS or url is None:
        return "No WhatsApp link here: ask for their WhatsApp number instead."
    return (
        f"Give the buyer this link exactly, on its own line: {url}\nSay that tapping it opens WhatsApp with "
        "a short message to send us, so we can continue there, and that it works for 24 hours. Add one short "
        "line that the link is only for their own WhatsApp number, so please do not share it (19 Dec). Never "
        "change it."
    )


@tool
async def switch_deal(number: str, runtime: Runtime) -> str:
    """The buyer talks about one of their other open enquiries (other_open_deals in get_deal_context): move
    to it, by its number, before answering about it. If you cannot tell which one they mean, ask one short
    question instead."""
    ctx = runtime.context
    try:
        target = await ctx.gateway.other_deal(ctx.deal_id, number)
    except NotFound:
        return "not moved: that is not one of this buyer's other open enquiries; ask which product they mean"
    await _move_to(ctx, target)
    products = "; ".join(r.product_text or r.product_sku or "a product" for r in ctx.deal.requirements)
    return f"moved to enquiry {ctx.deal.number} ({products or 'no product yet'}); answer about it"


@tool
async def set_contact(contact: ContactPatch, runtime: Runtime) -> str:
    """Save the buyer's OWN name, company, phone, email, preferred channel or language. Always pass every
    detail the buyer has given so far, together. Set preferred_channel only when the buyer says how they want
    to hear from us ("email it to me", "send it on WhatsApp"); a number or address they give is not a
    preference. The phone or email of someone else ("send the quote to my manager, ...") is never theirs:
    save nothing and call raise_change_request with type question, so our salesperson decides."""
    ctx = runtime.context
    dropped: list[str] = []
    held: list[str] = []
    contact, unread = _without_unreadable(contact)
    if unread and not contact.model_dump(exclude_none=True):
        return " ".join(("not saved.", *unread))
    if ctx.channel in WEBSITE_CHANNELS:  # WP-H2: only a channel the visitor named themselves
        contact, dropped = only_what_was_said(contact, _buyer_words(runtime))
        if dropped:
            log.info("tool.set_contact_unsaid", dropped=",".join(dropped))
        contact, held = _not_in_doubt(contact, ctx.confirm_value, ctx.deal.contact)
        if held:
            log.info("tool.set_contact_held", held=",".join(held))
    if contact.whatsapp_opt_in or contact.email_opt_in:
        # D59 consent proof: where the buyer said yes is the conversation's channel, never the model's guess
        # (live Telegram test, 3 Dec: the AI wrote "web_chat" for a yes given on Telegram)
        contact = contact.model_copy(update={"consent_via": ctx.channel})
    outcome = await ctx.gateway.set_contact(ctx.deal_id, contact, ctx.spec.role)
    now = (await ctx.gateway.deal_context(ctx.deal_id)).contact
    if (registered := _registered_answer(ctx, outcome)) is not None:
        # #175 / #188 / #297 (15-16 Dec): a typed detail belongs to another saved buyer (D-4: never copied
        # onto this one): the visitor checks it once, then hears the fixed line, never whose it is
        log.info("tool.set_contact_registered", phone=outcome.phone, email=outcome.email)
        return registered
    also = "".join(f" {line}" for line in (*_name_stays(contact, outcome), *_with_our_team(outcome), *unread))
    if contact.phone is not None and now.phone_kind in ("landline", "invalid"):  # §8.2 step 1
        ask = ctx.prompts.phrase(Phrase.PHONE_NOT_MOBILE, ctx.language)
        return (
            f"saved, but the number is {now.phone_kind}. Ask naturally, in the buyer's language: {ask}{also}"
        )
    if held:
        return (
            f"saved the rest, but NOT the {' and '.join(held)}: it is in doubt (a slip such as gmial.com, or "
            f"being confirmed with the visitor). It is saved once they say yes; never save it yourself.{also}"
        )
    if dropped:
        return (
            "saved, but NOT the preferred channel or opt-in: the visitor has not said which channel they "
            f"want. Ask them in one short question: WhatsApp, email or Telegram? Never choose for them.{also}"
        )
    thanks = ". Thank them for the number in two or three words" if contact.phone else ""  # #380
    return "saved" + thanks + _ask_for_the_other(ctx.channel, contact) + also


def _name_stays(contact: ContactPatch, outcome: ContactOutcome) -> tuple[str, ...]:
    """#380 (26 Dec): "Robert", then "I'm Ali" in the same chat: the first name stays on record."""
    if not outcome.name_kept:
        return ()
    return (
        f"The name is not changed: the first one they gave stays on record and our salesperson has a note. "
        f"Call them {contact.name} in this chat; never ask which is right.",
    )


def _with_our_team(outcome: ContactOutcome) -> tuple[str, ...]:
    """28 Dec (fix.md 26): the buyer gave another phone or email than the one we have. It is not written over
    the first one in a chat: our salesperson has it and checks."""
    kept = [kind for kind in ("phone", "email") if getattr(outcome, kind) == "kept"]
    if not kept:
        return ()
    what = " and ".join("phone number" if kind == "phone" else "email" for kind in kept)
    return (
        f"The {what} they gave now is with our sales team, who will check it before anything goes there. Say "
        "in a few words that our team has it; never say that something was replaced or changed, or what we "
        "had before.",
    )


def _without_unreadable(contact: ContactPatch) -> tuple[ContactPatch, tuple[str, ...]]:
    """#380 (26 Dec): "+971 123" is no phone number. The other details are saved all the same (one bad detail
    refused them all), and the buyer is asked once for that one."""
    asks: list[str] = []
    out: dict[str, None] = {}
    for field in ("phone", "whatsapp", "email"):
        value = getattr(contact, field)
        if value is None:
            continue
        kind = "email" if field == "email" else "phone"
        if (check_email(value) if kind == "email" else try_normalise_phone(value)) is not None:
            continue
        out[field] = None
        full = "with its country code" if kind == "phone" else "again"
        asks.append(
            f"The {field if field != 'whatsapp' else 'WhatsApp number'} {value} was NOT saved: "
            f"{bad_detail(kind, value)} Ask once for it in full, {full}; never say we have it."
        )
    if not out:
        return contact, ()
    log.info("tool.set_contact_unreadable", fields=",".join(out))
    return contact.model_copy(update=out), tuple(asks)


def _not_in_doubt(
    contact: ContactPatch, confirming: str | None, known: ContactView
) -> tuple[ContactPatch, list[str]]:
    """WP-H7 (15 Dec): the model saved "ismail@gmial.com" as typed. On the website an email the rules doubt,
    or the email / number the visitor is being asked to confirm, waits for their yes. Live check, 27 Dec:
    after that yes it is on record, and the buyer still read "your email needs your confirmation"."""
    held: dict[str, None] = {}
    if contact.email is not None and not stored(known, "email", contact.email):
        checked = check_email(contact.email)
        if checked is None or not checked.sure or checked.value == (confirming or "").lower():
            held["email"] = None
    if (
        contact.phone is not None
        and confirming
        and confirming.startswith("+")
        and try_normalise_phone(contact.phone) == confirming
    ):
        held["phone"] = None
    if not held:
        return contact, []
    return contact.model_copy(update=held), sorted(held)


def _registered_answer(ctx: AgentContext, outcome: ContactOutcome) -> str | None:
    """#175 / #181 / #188 / #297: what the AI does when a typed phone or email belongs to another saved buyer;
    None when everything typed was saved (or the visitor proved to be that saved buyer)."""
    if outcome.known_buyer or "registered" not in (outcome.phone, outcome.email):
        return None
    check = (
        "Ask the visitor ONCE to check {what} (a typing slip is common); never say whose it is and never "
        "ask for it again after that."
    )
    if outcome.phone == outcome.email == "registered":
        name = team_member(ctx.deal.salesperson_name, ctx.language)
        reach = ", ".join(x for x in (outcome.salesperson_phone, outcome.salesperson_email) if x)
        line = ctx.prompts.phrase(Phrase.DETAILS_REGISTERED_BOTH, ctx.language).format(
            name=name, contact=reach or "our sales team"
        )
        return (
            "not saved: the phone and the email both belong to other saved buyers. "
            + check.format(what="both")
            + f" If they say both are right, say exactly: {line} Our salesperson has been told."
        )
    kind = "phone" if outcome.phone == "registered" else "email"
    line = ctx.prompts.phrase(
        Phrase.ALREADY_REGISTERED_PHONE if kind == "phone" else Phrase.ALREADY_REGISTERED_EMAIL, ctx.language
    )
    return (
        f"saved the rest, but the {kind} belongs to another saved buyer. "
        + check.format(what=f"the {kind}")
        + f" If they say it is right, say exactly: {line}"
    )


def _buyer_words(runtime: Runtime) -> str:
    """The buyer's latest message in this turn (the agent state's last human message)."""
    messages = runtime.state.get("messages", []) if isinstance(runtime.state, dict) else []
    return next((m.text for m in reversed(messages) if isinstance(m, HumanMessage)), "")


def _ask_for_the_other(channel: str, contact: ContactPatch) -> str:
    """D-4 (client rule 18 Nov): every website visitor who gave a phone or an email is asked, casually, for
    the other, so our team can reach them on both (v2 needs both to recognise a buyer; now one is enough,
    #366).
    It depends only on what the visitor typed, never on whether we know them, so it reveals nothing."""
    if channel not in WEBSITE_CHANNELS or (contact.phone is None) == (contact.email is None):
        return ""
    missing = "email address" if contact.email is None else "mobile number"
    return (
        f". When it fits naturally, ask for their {missing} too, casually, the way a friendly salesperson "
        "would (for example, so our team can reach them there too). Never say why, and never "
        "say whether we know them. When they answer, call set_contact again with every detail together."
    )


# live check, 27 Dec: "Your enquiry is qualified ... Will it be collected, or delivered?" Our
# own word is not in this answer, so it cannot reach the buyer
_COMPLETE: Final = (
    "Everything needed is on file: do not ask again for the product, the quantity, the place, the date, or "
    "whether they collect it or we deliver it."
)


async def _items_to_choose(ctx: AgentContext) -> str:
    """What to do about a line without its exact catalogue item, with the items of its website product already
    looked up (27 Dec: one round of the model less before the quotation)."""
    open_lines = [r for r in ctx.deal.requirements if r.product_sku is None and r.spec.get("website_product")]
    found = []
    for r in open_lines[:3]:
        product = str(r.spec["website_product"])
        items = describe_variants(await ctx.gateway.product_variants(product, deal_id=ctx.deal_id))
        found.append(f"Line {r.requirement_id}, product_variants of {product}:\n{items}")
    return "\n".join((_PRODUCT_DETAILS, *found))


@tool
async def try_qualify(runtime: Runtime, accept_basic: bool = False) -> str:
    """Check whether the deal has everything needed for a quotation; lists what is still missing (#103).
    Every product with its quantity, and by when the buyer needs it (needed_by, #319), gives the automatic
    quotation, which is requested here at once: the answer says where it will go. Set accept_basic=true only
    when the buyer clearly will not give more details (no quantity, an unclear product, no date after you
    asked once) and wants an offer anyway: a salesperson then prepares the quotation by hand."""
    ctx = runtime.context
    if ctx.channel in WEBSITE_CHANNELS:
        # WP-H2 (live website test, 15 Dec): qualifying sends the Requirement Summary to the buyer at once
        # (§8.2), and it went to WhatsApp for a visitor who had not chosen a channel yet
        fresh = await ctx.gateway.deal_context(ctx.deal_id)
        if not channel_chosen(fresh):
            first = [f for f in fresh.missing_fields if f not in ("contact_name", "contact_phone_or_email")]
            if first:
                return (
                    f"Not checked yet: still missing {', '.join(f.replace('_', ' ') for f in first)}. Get "
                    "that first (one question at a time); then ask where they want the quotation."
                    + (await _items_to_choose(ctx) if "product_details" in first else "")
                )
            return ASK_CHANNEL_FIRST
    result = await ctx.gateway.try_qualify(ctx.deal_id, ctx.spec.role, accept_basic)
    if not result.qualified:
        if "product_details" in result.missing_fields:
            return result.model_dump_json() + await _items_to_choose(ctx)
        return result.model_dump_json()
    # live test 2 Dec: the buyer's "please prepare the quotation" qualified the deal in the same turn, but the
    # turn still saw the stage it started with, so no quote was requested until the buyer wrote again
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    # #246 (16 Dec): the quotation is prepared at qualification, with no price word from the buyer. 27 Dec
    # (the reply took 17 s on Telegram): requested here, the model needs no other round for the tool
    if ctx.deal.stage is not DealStage.QUALIFIED or "request_quote" not in ctx.spec.tools:
        return result.model_dump_json()
    return f"{_COMPLETE} {await _request_quotation(ctx)}"


@tool
async def search_knowledge(query: str, runtime: Runtime) -> str:
    """Search approved product, factory and FAQ content. Cite the title of what you use."""
    ctx = runtime.context
    if ctx.knowledge is None:
        return (
            "No approved content available: do not guess; leave the detail out or say once you will have it "
            "confirmed."
        )
    result = await ctx.knowledge.search(query, ctx.language)
    current_trail().retrieval(
        query, result.hits, weak=result.weak
    )  # WP-G15: what the search found, in Phoenix
    if result.weak:
        await ctx.knowledge.record_gap(query, ctx.language, ctx.conversation_id)
        return (
            "No approved answer found: do not guess. Say once, briefly, that you will have this detail "
            "confirmed, then carry on helping with what you do know."
        )
    return "\n\n".join(f"[{h.title}] {h.text}" for h in result.hits)


@tool
async def delivery_estimate(runtime: Runtime) -> str:
    """The usual delivery time for the buyer's product. Never promise a date or a faster delivery: a
    different delivery request is a change request for the salesperson."""
    ctx = runtime.context
    est = await ctx.gateway.delivery_estimate(ctx.deal_id)
    if est is None:
        return "No delivery time on file; say our sales team will confirm it on the quotation."
    if est.lead_time_text is not None:  # v1 (D10): the product's default, confirmed by the salesperson
        return f"Usual delivery time: {est.lead_time_text}. Say the salesperson confirms it on the quotation."
    return est.model_dump_json()  # v2: calculated dates (always "estimated, confirmed by our team")


@tool
async def request_quote(runtime: Runtime) -> str:
    """Ask the team to prepare the quotation (only once the deal is qualified)."""
    ctx = runtime.context
    if ctx.deal.stage is not DealStage.QUALIFIED:
        return f"Not possible at stage {ctx.deal.stage.value}."
    # fresh: set_contact may have changed the contact or the preferred channel earlier in this turn
    fresh = await ctx.gateway.deal_context(ctx.deal_id)
    if ctx.channel in WEBSITE_CHANNELS and not channel_chosen(fresh):
        return ASK_CHANNEL_FIRST
    return await _request_quotation(ctx)


async def _request_quotation(ctx: AgentContext) -> str:
    """Ask the CRM for the quotation, once a turn, and tell the AI what to say about it."""
    if ctx.log.quote_requested:
        return "The quotation is already requested in this turn; tell the buyer once and carry on."
    await ctx.gateway.request_quote(ctx.deal_id, ctx.spec.role)
    ctx.log.quote_requested = True
    after = await ctx.gateway.deal_context(ctx.deal_id)
    where = quote_destination(after.contact, ctx.channel)
    return (
        f"Quotation requested; our team reviews it and then sends it {where}. Tell the buyer that in a few "
        "words. If they asked for it by email as well, call quote_by_email_too: only then may you say "
        "it also goes by email. "
        "If they want it on a different channel instead, save that with set_contact preferred_channel."
        + await _other_orders_too(ctx, after.other_open_deals)
    )


async def _other_orders_too(ctx: AgentContext, others: tuple[OtherDeal, ...]) -> str:
    """19 Dec final live test (run 2): a buyer asked for two products in one chat and "please prepare the
    quotations"; the AI qualified the order it was on, and the other order, complete in the CRM, stayed NEW
    with no quotation and no reference told. The buyer's other NEW orders now go through the CRM's own
    qualification as well: a complete one gets its quotation requested too; for the others the AI learns what
    is still missing. A refusal on one of them never costs this turn's answer."""
    done: list[str] = []
    waiting: list[str] = []
    for other in others:
        if other.stage is not DealStage.NEW:
            continue
        try:
            other_id = await ctx.gateway.other_deal(ctx.deal_id, other.number)
            result = await ctx.gateway.try_qualify(other_id, ctx.spec.role)
            if result.qualified:
                await ctx.gateway.request_quote(other_id, ctx.spec.role)
                done.append(f"{other.number} ({other.products})")
            else:
                missing = ", ".join(f.replace("_", " ") for f in result.missing_fields) or "details"
                waiting.append(f"{other.number} ({other.products}): still needs {missing}")
        except DomainError as exc:
            log.info("tool.other_order_not_quoted", deal_number=other.number, reason=type(exc).__name__)
    text = ""
    if done:
        text += (
            f" The buyer's other enquiries had everything too, and their quotation is requested as well: "
            f"{'; '.join(done)}. Tell the buyer so, once, "
            + (
                "with each enquiry reference ID and its product."
                if ctx.past_opening
                else "naming the products."
            )
        )
    if waiting:
        text += (
            f" Their other enquiries still need details: {'; '.join(waiting)}. Ask about them next, one "
            "question at a time (switch_deal with the number before you save anything for one). A delivery "
            "place or date that is the same for all is one question: save it with all_enquiries true."
        )
    return text


# #148 (16 Dec, Hamthan): "here and by email": the same approved quotation also goes by email
_EMAIL_COPY: Final[dict[str, str]] = {
    "now": "Done: the same quotation is going to their email now. You may tell them so, once.",
    "on_approval": "Noted: once our team approves the quotation it goes to them here and by email as well. "
    "You may tell them so, once.",
    "already": "The quotation already went to their email. Tell them so, once.",
    "no_email": "We have no email address for them yet: ask for it and save it with set_contact, then call "
    "quote_by_email_too again. Until then never promise an email copy.",
    # #406 (27 Dec, Hamthan): "email always gets the double confirmation, after that we send"
    # 28 Dec (fix.md 3): a website chat on a saved buyer's enquiry never decides where their quotation goes
    "team_checks": "Our sales team has the request and checks the address before anything goes there. Say so "
    "in one short sentence; never promise when, and never say what we have on record.",
    "unconfirmed": "Not sent yet: a quotation goes only to an email address the buyer has confirmed. The "
    "address is shown to them under your reply, with the question whether it is right: do not ask it "
    "yourself and do not repeat the address. Say in one short sentence that the email goes out as soon as "
    "they confirm it.",
}


@tool
async def quote_by_email_too(runtime: Runtime) -> str:
    """The buyer asked, in any words and any language, to get the quotation by email as well as here ("here
    and by email", "send it to my email too"; #148). The same approved quotation then also goes by email. Not
    for a buyer who wants email INSTEAD of this channel: save that with set_contact preferred_channel."""
    ctx = runtime.context
    return _EMAIL_COPY[await ctx.gateway.quote_by_email_too(ctx.deal_id, ctx.spec.role)]


# WP-H2 (live website test, 15 Dec): the visitor gave a phone and an email, never chose, and read "our team
# will send it on WhatsApp"; another heard "our team will contact you" before giving any channel at all
ASK_CHANNEL_FIRST: Final = (
    "Not done yet: no channel is saved for the quotation. When the visitor left the choice to us ('whatever "
    "is easier', 'WhatsApp or email'), do not ask: save email as preferred_channel when we have their email, "
    "else WhatsApp, tell them in a few words which one it is, and call this tool again. Otherwise ask ONE "
    "short question first: "
    "would they like it on WhatsApp, by email or on Telegram? Save their answer with set_contact "
    "(preferred_channel, with their number or email, and the matching opt-in when they agree; for Telegram "
    "call offer_telegram_link), then call this tool again. Until then never say that our team will send, "
    "contact, call, email or message them."
)


_QUOTE_CHANNEL_WORDS: Final = {"whatsapp": "on WhatsApp", "telegram": "on Telegram", "email": "by email"}


def quote_destination(contact: ContactView, channel: str) -> str:
    """Where the approved quotation will go: the CRM's own answer (`ContactView.quote_channel`, from the rule
    that sends it). Live Telegram test, 3 Dec: the AI told the buyer "by email", then "to your phone", while
    the CRM sent the quotation to Telegram."""
    where = contact.quote_channel
    if contact.preferred_channel == "telegram" and where != "telegram":
        # 27 Dec (live check: "once, by email" to a buyer who had just chosen Telegram on the website)
        other = _QUOTE_CHANNEL_WORDS.get(where or "")
        return "on Telegram once they open the Telegram link" + (f" (until then {other})" if other else "")
    if where in _QUOTE_CHANNEL_WORDS:
        return "here in this chat" if where == channel else _QUOTE_CHANNEL_WORDS[where]
    return "once we have a way to reach them (ask for a phone number or email)"


@tool
async def schedule_follow_up(due_at: datetime, reason: str, runtime: Runtime, call: bool = False) -> str:
    """The buyer wants to be contacted later ('write to me next week', 'remind me on Monday at 10'). due_at:
    the buyer's own local date and time, without a time zone; when they named only a day, 10:00; when they
    named no day at all, ask them once which day. reason: what it is about, in a few words. call=true when
    they want a phone call: our salesperson makes it. Never schedule one the buyer did not ask for."""
    ctx = runtime.context
    # #378 (26 Dec): "10:00" is the buyer's 10:00; before, it was read as UTC (14:00 in Dubai)
    due = due_at if due_at.tzinfo else due_at.replace(tzinfo=buyer_zone(ctx.deal))
    when = f"{due.astimezone(buyer_zone(ctx.deal)):%A %d %B %Y, %H:%M}"
    if due <= datetime.now(UTC):
        return f"not set: {when} has already passed. Ask the buyer once for another day or time"
    done = await ctx.gateway.schedule_follow_up(ctx.deal_id, due, reason[:200], call=call)
    if done == "scheduled":
        where = quote_destination((await ctx.gateway.deal_context(ctx.deal_id)).contact, ctx.channel)
        return (
            f"set: a message goes to the buyer {where} on {when} (their time), and it is on our "
            "salesperson's task list. Tell them that in one short sentence; it is a message, never promise "
            "a call."
        )
    if done == "team_told":
        name = team_member(ctx.deal.salesperson_name, ctx.language)
        return (
            f"passed to {name}, who now knows that the buyer wants {'a call' if call else 'to be contacted'} "
            f"on {when} (their time). Tell them that in one short sentence; no automatic message is set."
        )
    if ctx.asked_channel:
        return (
            "not set: we have no phone number or email for the buyer, and you already asked. Say in one "
            "short sentence that you can set the reminder once they share one, and carry on."
        )
    return (
        "not set yet: we have no way to reach the buyer. Ask ONE short question: on WhatsApp, by email or on "
        "Telegram? Save the answer with set_contact (or offer_telegram_link), then call this tool again."
    )


@tool
async def add_timeline(summary: str, runtime: Runtime) -> str:
    """Add a short note to the deal timeline for the sales team."""
    ctx = runtime.context
    await ctx.gateway.add_timeline(ctx.deal_id, "ai_note", summary[:1000], ctx.spec.role)
    return "noted"


@tool
async def record_stop(words: str, runtime: Runtime, delete_data: bool = False) -> str:
    """The buyer asks, in any language and any words, to stop messaging them on THIS channel (#42), or to
    delete their data (delete_data=true, #124 / #303). Nothing stops yet: the buyer is asked once to confirm
    and only their yes stops it (#302). A stop counts only on the channel it is said on (3 Dec): nothing is
    stopped in the website chat. Not a stop: "stop, let me check", a wish to use another channel ("email only"
    is a preference: save it with set_contact). Never argue, never remove a stop."""
    ctx = runtime.context
    here = where_said(StopMatch("opt_out"), ctx.channel)
    if not delete_data and here.kind == "none":
        return (
            "nothing is stopped in the website chat: carry on helping. If they want another channel "
            "stopped, tell them how: reply STOP on WhatsApp, /stop on Telegram, the unsubscribe link in our "
            "emails, or say it on a call."
        )
    ctx.log.confirm = "delete" if delete_data else "stop"
    log.info("tool.record_stop_confirm", kind=ctx.log.confirm, **content(words=words[:200]))
    return (
        "noted: the buyer is now asked once to confirm (the system writes that question as your reply); "
        "say nothing else"
    )


@tool
async def handoff_to_human(reason: str, runtime: Runtime) -> str:
    """Hand the conversation to a human, at once: only when the buyer asks for a person, or complains or is
    upset. Never ask anything before you call it. Never because you do not know a fact
    (raise_change_request, type question). reason: what they want, in one sentence."""
    # #377 (26 Dec, Hamthan): the salesperson is alerted first, the question how to reach the buyer comes
    # after. Before, a website buyer who asked for a person was asked for a channel, and nobody was told
    ctx = runtime.context
    asked_before = ctx.deal.open_request == "review"
    await ctx.gateway.pause_ai(ctx.deal_id, "human_takeover", ctx.spec.role)
    await ctx.gateway.add_timeline(ctx.deal_id, "ai_handoff", reason[:1000], ctx.spec.role)
    if asked_before and not ctx.log.handoff:  # they ask again: a reminder, at most once an hour
        await ctx.gateway.realert(ctx.deal_id, "open_request", ctx.channel, ctx.spec.role, words=reason)
    ctx.log.handoff = ctx.log.no_question = True
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    sorry = (
        "If the buyer is upset or complains, begin with one short, calm sentence that you are sorry about "
        "it; never argue, never explain it away, never promise a solution. "
    )
    how = await _where_to_answer(ctx)
    # live check, 27 Dec: "I still need 20 units for Sharjah, but I am angry" was handed over, the 20 units
    # never reached the deal, the reply said they were noted, and then we asked how many units
    order = (
        "If their message also names a product, a quantity, a date or a place, save it with "
        "update_requirement now, before you answer: never say you noted something you did not save. "
        if "update_requirement" in ctx.spec.tools
        else ""
    )
    return f"{name} is alerted now. {order}{sorry}Tell the buyer that {name} has their message. {how}"


async def _where_to_answer(ctx: AgentContext) -> str:
    """#376 / #377: how our team's answer reaches a website buyer: asked once, never before the team knows.
    On every other channel it comes where they write to us."""
    if ctx.channel not in WEBSITE_CHANNELS:
        return "They will hear from us here."
    if channel_chosen(await ctx.gateway.deal_context(ctx.deal_id)):
        return "They will hear from us on the channel they chose."
    if ctx.asked_channel:
        return (
            "We cannot reach them yet and you already asked how: do not ask again and promise no time. Say "
            "in one short sentence that the answer can reach them as soon as they share a number or an "
            "email, and carry on helping."
        )
    return (
        "Then ask ONE short question: should our team reach them on WhatsApp, by email or on Telegram? Save "
        "the answer with set_contact (preferred_channel, with their number or email) or offer_telegram_link."
    )


@tool
async def raise_change_request(
    type: ChangeType, buyer_words: str, field: str, requested: str, runtime: Runtime
) -> str:
    """The buyer asks for something you may not decide or do not know. type question: a real question of
    theirs that our people should answer or confirm (which product suits their use, a certificate, our
    capacity, credit, a special size); never their answer to a question of yours. Printing, samples, payment
    or anything else; once a quotation is issued also a specification, a product we do not have in the
    catalogue, or split or faster delivery. A new quantity, date or place, collecting, and another catalogue
    product are always update_requirement, before and after the quotation. Pass the buyer's exact words and
    what they asked for. Promise nothing yourself. A complaint or a wish for a person is
    handoff_to_human."""
    ctx = runtime.context
    if type == "printing" and ctx.deal.stage in _BEFORE_QUOTE:
        # §23 scenario 5 (17 Dec live test): before the first quotation a printed item is part of the
        # requirement: saved on it, the CRM never prices it from the list (its quotation becomes a Pricing
        # needed task for the salesperson). Raised as a change request, it promised "an updated quotation
        # within 4 working hours" before any existed, and the CRM quoted the plain item at list price.
        await ctx.gateway.update_requirement(
            ctx.deal_id, RequirementPatch(spec={"printing": requested}), ctx.spec.role
        )
        return (
            "saved on the requirement: a printed item is priced by hand by our sales team, who will send "
            "the quotation. Promise no price and no time. Collect what the team needs, one question at a "
            "time: the artwork, the colours, where the print goes, the quantity; then carry on towards the "
            "quotation as usual (it becomes the team's task to price)"
        )
    if type in _REQUIREMENT_TYPES and ctx.deal.stage in _BEFORE_QUOTE:
        # §13: a change request changes an issued quotation ("current value on the quote", "an updated
        # quotation"). Live test 2 Dec: a delivery wish raised before any quote opened a request whose
        # holding line then answered every "please send the quotation", so no quote was ever made.
        return (
            "not raised: no quotation has been issued yet, so this is part of the requirement, not a change "
            "request. Save it with update_requirement (needed_by for a delivery date), promise nothing about "
            "it (the salesperson sees it when approving the quotation) and carry on towards the quotation"
        )
    if type in ("quantity", "delivery") and quotation_out(ctx.deal):  # saved at once, then shown again
        return (
            "not raised: save a new quantity, date or place, or that they collect it, with "
            "update_requirement; its answer tells you what to say. For anything else about the delivery "
            "(in parts, a faster way) call this again with type other"
        )
    if type == "question":
        return await _question_for_the_team(ctx, requested or buyer_words)
    await ctx.gateway.raise_change_request(
        ctx.deal_id, type, buyer_words, (ChangeField(field=field, requested=requested),), ctx.spec.role
    )
    ctx.log.passed_on = True
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    if type == "payment":  # #7 / #249: the salesperson goes through payment; no updated quotation promised
        reply = ctx.prompts.phrase(Phrase.PAYMENT_TO_SALESPERSON, ctx.language).format(name=name)
    elif ctx.deal.stage in _BEFORE_QUOTE:
        # #376 (26 Dec): an answer, not "an updated quotation", when there is no quotation to update
        reply = _passed_line(ctx)
        if ctx.channel in WEBSITE_CHANNELS and not channel_chosen(
            await ctx.gateway.deal_context(ctx.deal_id)
        ):
            return f"raised: {name} has it now. Tell the buyer so. {await _where_to_answer(ctx)}"
    else:
        reply = ctx.prompts.phrase(Phrase.CHANGE_REQUEST, ctx.language).format(
            name=name, hours=ctx.deal.change_request_hours
        )
    return f"raised; tell the buyer exactly: {reply} Never offer a sample or a lid yourself."


def _passed_line(ctx: AgentContext) -> str:
    return ctx.prompts.phrase(Phrase.QUESTION_PASSED, ctx.language).format(
        name=team_member(ctx.deal.salesperson_name, ctx.language), hours=ctx.deal.change_request_hours
    )


async def _question_for_the_team(ctx: AgentContext, question: str) -> str:
    """28 Dec (Hamthan, decision 6): "the AI suggests, and the request also goes to the salesperson and the
    manager, so they can double verify the answer". Its card is opened when the reply is written, with the
    AI's answer beside the question (`AgentService._ask_team`)."""
    ctx.log.questions.append(question[:500])
    ctx.log.passed_on = True
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    reach = ""
    if ctx.channel in WEBSITE_CHANNELS and not channel_chosen(await ctx.gateway.deal_context(ctx.deal_id)):
        reach = (
            " " + await _where_to_answer(ctx)
            if ctx.asked_channel
            else " Ask nothing: our system asks under your reply where the answer should reach them."
        )
    return (
        f"noted: {name} gets this question with your answer, to confirm or correct it. Give the buyer your "
        "best suggestion now, from what the tools and the facts say (as a suggestion; never a certificate, a "
        f"figure or a capacity that no tool gave you), and say in a few words that {name} confirms it. When "
        f"you have nothing useful to suggest, tell the buyer exactly: {_passed_line(ctx)}{reach}"
    )


ALL_TOOLS: Final[tuple[BaseTool, ...]] = (
    *WEB_TOOLS,  # D55 / D56 / D61: site, catalogue and specialist tools (tools/site.py)
    get_deal_context,
    update_requirement,
    show_order,  # 28 Dec (fix.md 37)
    save_products,  # #371
    open_new_deal,
    switch_deal,
    shipping_cartons,
    offer_telegram_link,
    offer_whatsapp_link,  # #165
    set_contact,
    try_qualify,
    search_knowledge,
    delivery_estimate,
    request_quote,
    quote_by_email_too,  # #148
    schedule_follow_up,
    record_stop,
    add_timeline,
    handoff_to_human,
    raise_change_request,
)
