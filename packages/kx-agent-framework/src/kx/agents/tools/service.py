"""Agent tools: thin async wrappers over the injected `CrmGateway` and the KB.

Every tool takes the deal from `ToolRuntime.context` (never from model arguments) and returns only
`kx.core.contracts` DTOs, which by construction carry no cost, markup, margin range or floor.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import HumanMessage
from langchain_core.tools import BaseTool

from kx.agents.roles.registry import Phrase, team_member
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import channel_chosen, only_what_was_said
from kx.agents.tools.order_change import change_quotation, quotation_out
from kx.agents.tools.site import WEB_TOOLS
from kx.agents.tracing.service import current_trail
from kx.core.contact_text import check_email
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
_MAX_FOLLOW_UP: Final = timedelta(days=30)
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


@tool
async def get_deal_context(runtime: Runtime) -> str:
    """Current deal: stage, requirements, missing fields, latest quote and the prices you may state."""
    ctx = runtime.context
    fresh = await ctx.gateway.deal_context(ctx.deal_id)
    return fresh.model_dump_json(
        exclude={"deal_id": True, "contact": {"contact_id", "email_ref", "phone_ref"}}
    )


@tool
async def update_requirement(requirement: RequirementPatch, runtime: Runtime) -> str:
    """Save what the buyer said about product, quantity, application or delivery country/city. A quantity in
    the product's units goes in `units` (6 units = 6 units of 1*1000 PCS); `quantity` + `unit` only for pieces
    or kg the buyer named. One line
    per product (#115): pass the line's requirement_id when the buyer talks about a product already on the
    deal. A different product is its own deal (open_new_deal), even when the buyer asks to keep it here; only
    the matching lid of a product here stays: then set same_deal (19 Dec). Once the buyer has our quotation,
    a new quantity or delivery date is only noted here: the answer tells you what to ask or say (#368)."""
    ctx = runtime.context
    first = (requirement.product_sku or requirement.product_text) and not any(
        r.product_sku or r.product_text for r in ctx.deal.requirements
    )
    try:
        if (told := await change_quotation(ctx, requirement, _buyer_words(runtime))) is not None:
            return told
        await ctx.gateway.update_requirement(ctx.deal_id, requirement, ctx.spec.role)
    except RuleViolation as exc:
        reason = exc.extra.get("reason")
        if reason == "which_line":
            if (line := exc.extra.get("requirement_id")) is not None:  # 4 Dec: several open deals
                return (
                    f"not saved: {exc.detail}. If the buyer means this deal's product, call "
                    f"update_requirement again with requirement_id {line}; if they mean a product of "
                    "another deal (other_open_deals), call switch_deal with its number first; if you "
                    "cannot tell, ask the buyer one short question"
                )
            return "not saved: ask the buyer which product this is for, then save it with its requirement_id"
        if reason == "other_deal":  # 4 Dec: the product already has its own deal
            return (
                f"not saved: this product is already on the buyer's deal {exc.extra.get('deal_number')}. "
                "Call switch_deal with that number, then save it there"
            )
        if reason == "new_product":  # #115 (D6b): one deal per product
            return (
                "not saved: a different product is its own deal, and a line never changes to another "
                "product. Call open_new_deal with it, even if the buyer asked to keep it here; only when it "
                "is the matching lid of a product here, save it again with same_deal true and no "
                "requirement_id"
            )
        raise
    if first:  # 19 Dec: the order now has its product; the buyer hears its reference once
        return (
            f"saved. This is the buyer's order {ctx.deal.number}: tell them its order reference with the "
            "product in one short phrase, once"
        )
    return "saved"


@tool
async def open_new_deal(requirement: RequirementPatch, runtime: Runtime, separate_order: bool = False) -> str:
    """The buyer asks for a different product (not the matching lid of a product on this deal) or a separate
    new order: open a new deal for it, with this product as its first line (#115: one deal per product, each
    with its own quotation; 19 Dec: also when the buyer asks to keep them together). The conversation then
    continues on the new deal. Set separate_order only when the buyer says this is a separate order (another
    branch, project or delivery) for a product they already have a deal for (#223); when that is unclear, ask
    them one short question first."""
    ctx = runtime.context
    known = {d.number for d in ctx.deal.other_open_deals}
    opened = await ctx.gateway.open_deal(
        ctx.deal_id, requirement, ctx.spec.role, separate_order=separate_order
    )
    if opened == ctx.deal_id:  # 4 Dec: the product is already on this deal (never a duplicate deal)
        return (
            "not opened: this product is already on this deal; save its details with update_requirement "
            "and its requirement_id"
        )
    ctx.deal = await ctx.gateway.deal_context(opened)
    ctx.log.moved_to = opened
    if ctx.deal.number in known:
        return (
            f"this product already has its own deal {ctx.deal.number}: moved to it (no new deal); carry on "
            "with its details"
        )
    return (
        f"opened order {ctx.deal.number} for this product and moved to it: tell the buyer, in one short "
        f"phrase, that this product has its own order reference {ctx.deal.number}, then carry on with its "
        "details"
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
    link for the buyer to tap: it opens our Telegram bot and joins their Telegram to this conversation."""
    ctx = runtime.context
    url = ctx.channel_links.telegram_url(ctx.deal_id) if ctx.channel_links is not None else None
    if ctx.channel not in WEBSITE_CHANNELS or url is None:
        return "Telegram is not available here: offer WhatsApp or email instead."
    return (
        f"Give the buyer this link exactly, on its own line: {url}\nSay that tapping it opens our "
        "Telegram, shows their enquiries there (this one and their earlier ones) and lets them carry on, and "
        "that the link works for 24 hours. Add one short line that whoever opens the link can see these "
        "enquiries, so share it only with people who may (26 Dec, #365). Never change the link."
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
    """The buyer talks about one of their other open deals (other_open_deals in get_deal_context): move to
    that deal, by its number, before answering about it. If you cannot tell which deal they mean, ask one
    short question instead."""
    ctx = runtime.context
    try:
        target = await ctx.gateway.other_deal(ctx.deal_id, number)
    except NotFound:
        return "not moved: that is not one of this buyer's other open deals; ask which product they mean"
    ctx.deal = await ctx.gateway.deal_context(target)
    ctx.log.moved_to = target
    products = "; ".join(r.product_text or r.product_sku or "a product" for r in ctx.deal.requirements)
    return f"moved to deal {ctx.deal.number} ({products or 'no product yet'}); answer about it"


@tool
async def set_contact(contact: ContactPatch, runtime: Runtime) -> str:
    """Save the buyer's name, company, phone, email, preferred channel or language. Always pass every detail
    the buyer has given so far, together. Set preferred_channel only when the buyer says how they want to
    hear from us ("email it to me", "send it on WhatsApp"); a number or address they give is not a
    preference."""
    ctx = runtime.context
    dropped: list[str] = []
    held: list[str] = []
    if ctx.channel in WEBSITE_CHANNELS:  # WP-H2: only a channel the visitor named themselves
        contact, dropped = only_what_was_said(contact, _buyer_words(runtime))
        if dropped:
            log.info("tool.set_contact_unsaid", dropped=",".join(dropped))
        contact, held = _not_in_doubt(contact, ctx.confirm_value)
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
    if contact.phone is not None and now.phone_kind in ("landline", "invalid"):  # §8.2 step 1
        ask = ctx.prompts.phrase(Phrase.PHONE_NOT_MOBILE, ctx.language)
        return f"saved, but the number is {now.phone_kind}. Ask naturally, in the buyer's language: {ask}"
    if held:
        return (
            f"saved the rest, but NOT the {' and '.join(held)}: it is in doubt (a slip such as gmial.com, or "
            "being confirmed with the visitor). It is saved once they say yes; never save it yourself."
        )
    if dropped:
        return (
            "saved, but NOT the preferred channel or opt-in: the visitor has not said which channel they "
            "want. Ask them in one short question: WhatsApp, email or Telegram? Never choose for them."
        )
    return "saved" + _ask_for_the_other(ctx.channel, contact)


def _not_in_doubt(contact: ContactPatch, confirming: str | None) -> tuple[ContactPatch, list[str]]:
    """WP-H7 (15 Dec): the model saved "ismail@gmial.com" as typed. On the website an email the rules doubt,
    or the email / number the visitor is being asked to confirm, waits for their yes."""
    held: dict[str, None] = {}
    if contact.email is not None:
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
    """D-4 (client rule 18 Nov): a website visitor is linked to an existing buyer only when the phone AND the
    email both match. So every website visitor who gave one is asked, casually, for the other. It depends only
    on what the visitor typed, never on whether we know them, so the question reveals nothing."""
    if channel not in WEBSITE_CHANNELS or (contact.phone is None) == (contact.email is None):
        return ""
    missing = "email address" if contact.email is None else "mobile number"
    return (
        f". When it fits naturally, ask for their {missing} too, casually, the way a friendly salesperson "
        "would (for example, so our team can reach them there too). Never say why, and never "
        "say whether we know them. When they answer, call set_contact again with every detail together."
    )


@tool
async def try_qualify(runtime: Runtime, accept_basic: bool = False) -> str:
    """Check whether the deal has everything needed for a quotation; lists what is still missing (#103).
    Every product with its quantity, and by when the buyer needs it (needed_by, #319), gives the automatic
    quotation. Set accept_basic=true only when the buyer clearly will not give more details (no quantity, an
    unclear product, no date after you asked once) and wants an offer anyway: a salesperson then prepares the
    quotation by hand."""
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
                    + (_PRODUCT_DETAILS if "product_details" in first else "")
                )
            return ASK_CHANNEL_FIRST
    result = await ctx.gateway.try_qualify(ctx.deal_id, ctx.spec.role, accept_basic)
    if not result.qualified:
        if "product_details" in result.missing_fields:
            return result.model_dump_json() + _PRODUCT_DETAILS
        return result.model_dump_json()
    # live test 2 Dec: the buyer's "please prepare the quotation" qualified the deal in the same turn, but the
    # turn still saw the stage it started with, so no quote was requested until the buyer wrote again
    ctx.deal = await ctx.gateway.deal_context(ctx.deal_id)
    # #246 (16 Dec): the quotation is prepared at qualification, with no price word from the buyer
    return result.model_dump_json() + "\nQualified: call request_quote now."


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
    await ctx.gateway.request_quote(ctx.deal_id, ctx.spec.role)
    after = await ctx.gateway.deal_context(ctx.deal_id)
    where = quote_destination(after.contact, ctx.channel)
    return (
        f"Quotation requested; our team reviews it and then sends it once, {where}. Tell the buyer exactly "
        "that, once. If they asked for it by email as well, call quote_by_email_too: only then may you say "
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
            f" The buyer's other order(s) had everything too, and their quotation is requested as well: "
            f"{'; '.join(done)}. Tell the buyer each order reference with its product, once."
        )
    if waiting:
        text += (
            f" Their other order(s) still need details: {'; '.join(waiting)}. Ask about them next, one "
            "question at a time (switch_deal with the number before you save anything for one)."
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
    "Not done yet: the visitor has not told us where they want the quotation. Ask ONE short question first: "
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
    if where in _QUOTE_CHANNEL_WORDS:
        return "here in this chat" if where == channel else _QUOTE_CHANNEL_WORDS[where]
    return "once we have a way to reach them (ask for a phone number or email)"


@tool
async def schedule_follow_up(due_at: datetime, reason: str, runtime: Runtime) -> str:
    """Schedule a follow-up the buyer asked for (e.g. 'call me next week'). Max 30 days ahead."""
    now = datetime.now(UTC)
    due = due_at if due_at.tzinfo else due_at.replace(tzinfo=UTC)
    if not now < due <= now + _MAX_FOLLOW_UP:
        return "Choose a time within the next 30 days."
    ctx = runtime.context
    if ctx.deal.stage in _NO_FOLLOW_UPS:  # §16: none after the final quote (the salesperson is in touch)
        return "No automatic follow-ups at this stage: the salesperson is in touch with the buyer."
    await ctx.gateway.schedule_follow_up(ctx.deal_id, due, reason[:200])
    return "scheduled"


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
    """Hand the conversation to a human: only when the buyer asks for a person, or complains. Never because
    you are unsure of a fact (say you will have it checked and keep helping)."""
    ctx = runtime.context
    if ctx.channel in WEBSITE_CHANNELS and not channel_chosen(await ctx.gateway.deal_context(ctx.deal_id)):
        return ASK_CHANNEL_FIRST.replace(
            "where they want the quotation", "how our salesperson should reach them"
        )
    await ctx.gateway.pause_ai(ctx.deal_id, "human_takeover", ctx.spec.role)
    await ctx.gateway.add_timeline(ctx.deal_id, "ai_handoff", reason[:1000], ctx.spec.role)
    ctx.log.handoff = True
    return "handed over; tell the buyer a team member will reply shortly"


@tool
async def raise_change_request(
    type: ChangeType, buyer_words: str, field: str, requested: str, runtime: Runtime
) -> str:
    """The buyer asks for something you may not decide: printing, samples, payment or anything else
    (certificates, credit, complaints), or, once a quotation is issued, another product or size, a
    specification, a quantity change or faster or different delivery. Before the first quotation those last
    four are the requirement (update_requirement). A new quantity or an exact new delivery date is always
    update_requirement (#368). Pass the buyer's exact words and what they asked for. Promise nothing
    yourself."""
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
    if type == "quantity" and quotation_out(ctx.deal):  # #368: one revision, after the buyer's yes
        return (
            "not raised: save the new quantity with update_requirement (units); its answer tells you what to "
            "ask the buyer before our team revises the quotation"
        )
    await ctx.gateway.raise_change_request(
        ctx.deal_id, type, buyer_words, (ChangeField(field=field, requested=requested),), ctx.spec.role
    )
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    if type == "payment":  # #7 / #249: the salesperson goes through payment; no updated quotation promised
        reply = ctx.prompts.phrase(Phrase.PAYMENT_TO_SALESPERSON, ctx.language).format(name=name)
    else:
        reply = ctx.prompts.phrase(Phrase.CHANGE_REQUEST, ctx.language).format(
            name=name, hours=ctx.deal.change_request_hours
        )
    # #150 / #250 (16 Dec): the fixed sentence, then a question the AI writes (never a sample or lid offer)
    return (
        f"raised; tell the buyer exactly: {reply} Then ask ONE short follow-up question that fits the "
        "conversation; never offer a sample or a lid yourself."
    )


ALL_TOOLS: Final[tuple[BaseTool, ...]] = (
    *WEB_TOOLS,  # D55 / D56 / D61: site, catalogue and specialist tools (tools/site.py)
    get_deal_context,
    update_requirement,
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
