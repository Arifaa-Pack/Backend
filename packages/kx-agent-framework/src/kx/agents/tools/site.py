"""D55 / D56 / D61: the tools that let the assistant move the website, answer from the catalogue, and ask its
two specialists, all inside one turn.

* **Site tools** (website channels only; `RoleMiddleware` hides them on WhatsApp, email and phone). The
  model chooses *what* to show; the backend checks it against the site manifest (`kx.agents.site.actions`)
  and sends it to the browser at once (`AgentContext.on_action`), so the page moves while the reply is still
  being written. An action the instant resolver already sent this turn is not sent again (same intent id).
* **Catalogue tools.** `find_products` searches the site manifest (ids, names, references, families, packing;
  never a price). `product_variants` asks the CRM for a product's sellable items (D61): packing, measure,
  availability as a word and the quantities where better pricing starts, never an amount.
* **Specialists** (D56). One assistant speaks for the turn; for a question that needs product or factory
  knowledge it asks `ask_product_specialist` / `ask_manufacturing_specialist`: a fast-model call that sees
  only approved facts (knowledge base, manifest, variants) and answers the assistant, not the buyer. The
  model may call both at once (the tool node runs them in parallel). Their cost is metered on the same run,
  and their words reach the buyer only through the assistant's reply, which the price guard checks.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Final, Literal

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import HumanMessage, SystemMessage

from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.runs import UsageMeter
from kx.agents.site.actions import resolve_action
from kx.agents.site.models import (
    AddToEnquiry,
    AskContact,
    EnquiryFill,
    FactoryTour,
    FillEnquiry,
    Navigate,
    ShowFamily,
    ShowProduct,
    SiteAction,
)
from kx.core.contracts import ManifestProduct, SiteManifest, VariantView
from kx.core.units import pack_of

Runtime = ToolRuntime[AgentContext]

_MAX_FOUND: Final = 8
_WORD: Final = re.compile(r"[\w؀-ۿ]+")
# #91: never a stock level: "available" lets the AI say only that Arifa can supply it; "unknown" says nothing
_AVAILABILITY: Final = {"in_stock": "available", "made_to_order": "made to order", "unknown": ""}


async def _show(ctx: AgentContext, action: SiteAction) -> str:
    if ctx.manifest is None:
        return "The website map is not available right now: answer in words only."
    checked = resolve_action(action, ctx.manifest, ctx.site)
    if checked is None:
        return "The website has no such page, section or product. Do not mention one; answer in words."
    if any(a.id == checked.id for a in ctx.log.site_actions):
        return "Already on the visitor's screen: do not move the page again."
    ctx.log.site_actions.append(checked)
    if ctx.on_action is not None:
        await ctx.on_action(checked)
    where = checked.resolved.path_en if checked.resolved else checked.type
    return f"Shown on the website ({where}). Refer to it in one short phrase, do not describe the page."


@tool
async def show_family(family: str, runtime: Runtime) -> str:
    """Open a product family in the website catalogue (family ids: containers, foil, platters, cups-trays,
    pots, microwave, cutlery, cling-film)."""
    return await _show(runtime.context, ShowFamily(family=family))


@tool
async def show_product(product_id: str, runtime: Runtime) -> str:
    """Open one product on the website (an id from find_products, e.g. ac-8325)."""
    return await _show(runtime.context, ShowProduct(product_id=product_id))


@tool
async def go_to_page(page: str, runtime: Runtime, section: str | None = None) -> str:
    """Go to a website page (home, products, about, quality, clients, contact), optionally to one section."""
    return await _show(runtime.context, Navigate(page=page, section=section))


@tool
async def start_factory_tour(runtime: Runtime, chapter: str | None = None) -> str:
    """Play the factory film, optionally from a chapter (e.g. forming, lids, foil, quality, warehouse)."""
    return await _show(runtime.context, FactoryTour(chapter=chapter))


@tool
async def add_to_enquiry_list(product_ids: list[str], runtime: Runtime) -> str:
    """Add products the visitor wants to their enquiry list on the website (ids from find_products)."""
    return await _show(runtime.context, AddToEnquiry(product_ids=product_ids[:10]))


@tool
async def fill_enquiry_desk(fill: EnquiryFill, runtime: Runtime) -> str:
    """Pre-fill the enquiry form on the Contact page with what the visitor told you (their words; never a
    price). The visitor checks it and presses send."""
    return await _show(runtime.context, FillEnquiry(fill=fill))


@tool
async def ask_for_contact(runtime: Runtime) -> str:
    """Show the contact card in the chat (name, phone, email, with WhatsApp and email ticks). Use it once the
    visitor has had something useful from you and wants a quotation, details or a call. Not when they have
    already given a phone or email: they never type their details twice."""
    ctx = runtime.context
    contact = (await ctx.gateway.deal_context(ctx.deal_id)).contact
    if contact.has_phone or contact.has_email:
        # WP-H2 (live website test, 15 Dec): the visitor typed name, email and phone in the chat and was still
        # told, three times, to fill in the contact card
        return (
            "Not shown: we already have their details from the chat. Never ask them to fill in the card or "
            "the enquiry form; carry on in the chat."
        )
    result = await _show(ctx, AskContact())
    if result.startswith("Shown"):
        return (
            "The contact card is in the chat. Ask in one friendly sentence for their name and phone or "
            "email: they can type them right here in the chat or use the card. Never press; never ask twice."
        )
    return result


def _score(words: set[str], product: ManifestProduct, family_words: set[str]) -> int:
    """A word in the product's own name, reference or packing counts twice a word of its family's names and
    synonyms. Live Telegram test, 3 Dec: "foil" is a synonym of the containers ("foil container"), so every
    container tied with the foil rolls and the rolls fell off the list; the buyer asking for foil got
    containers."""
    text = f"{product.id} {product.ref} {product.catalogue_code or ''} {product.name} {product.packing or ''}"
    own = {w.lower() for w in _WORD.findall(text)}
    return 2 * len(words & own) + len(words & family_words)


def _family_id(manifest: SiteManifest, asked: str | None) -> str | None:
    """The family by its id or by its name. 30 Dec (live check): "Aluminium Pots", as our own answer lists it,
    found nothing, and the AI searched three times in one reply. None: no such family, search all of them."""
    said = (asked or "").strip().casefold()
    names = (
        (f.id, {f.id.casefold(), f.name.casefold(), *map(str.casefold, f.names.values())})
        for f in manifest.families
    )
    return next((key for key, known in names if said in known), None)


def find_in_manifest(
    manifest: SiteManifest, query: str, family: str | None = None
) -> list[tuple[ManifestProduct, int]]:
    """The products that fit the visitor's words best (pure; used by the tool and the specialists)."""
    family = _family_id(manifest, family)
    words = {w.lower() for w in _WORD.findall(query)}
    fam_words: dict[str, set[str]] = {}
    for f in manifest.families:
        bag = {w.lower() for w in _WORD.findall(f"{f.id} {f.name} " + " ".join(f.names.values()))}
        for syn in f.synonyms.values():
            bag |= {w.lower() for s in syn for w in _WORD.findall(s)}
        fam_words[f.id] = bag
    scored = [
        (p, _score(words, p, fam_words.get(p.family, set())))
        for p in manifest.products
        if family is None or p.family == family
    ]
    scored = [x for x in scored if x[1] > 0] or ([(p, 0) for p, _ in scored] if family else [])
    scored.sort(key=lambda x: (-x[1], x[0].range != "trade", x[0].id))
    return scored[:_MAX_FOUND]


def _line(p: ManifestProduct) -> str:
    bits = [p.id, p.name, f"ref {p.ref}", p.family]
    if p.packing:
        bits.append(p.packing)
    bits.append("retail pack" if p.range == "self" else "trade")
    if p.specs:  # #87: the approved specifications, the only ones the AI may state
        bits.append("; ".join(f"{k.replace('_', ' ')} {v}" for k, v in p.specs.items()))
    return " | ".join(bits)


@tool
async def find_products(query: str, runtime: Runtime, family: str | None = None) -> str:
    """Search the website catalogue by the visitor's words (name, reference, size, family). Returns product
    ids to show, with name, reference, family, packing and the approved specifications (state no other size,
    capacity or dimension). Never prices."""
    ctx = runtime.context
    if ctx.manifest is None:
        return "The catalogue is not available right now; use search_knowledge."
    found = find_in_manifest(ctx.manifest, query, family)
    if not found:
        return no_match(ctx.manifest)
    return "\n".join(_line(p) for p, _ in found)


def no_match(manifest: SiteManifest) -> str:
    """Live Telegram test, 3 Dec: for "list the products" the AI searched "packaging", got "no product
    matches" and told the buyer "I couldn't find a match for the general word 'packaging'". A general word
    gets Arifa's range instead, to offer like a salesperson would."""
    families = ", ".join(f.name for f in manifest.families)
    return (
        f"No single product matches those words. Arifa makes: {families}. Tell the buyer briefly what "
        "Arifa makes (from this list) and ask which one they need. Never say that you searched or that "
        "nothing matched."
    )


def num(value: Decimal) -> str:
    whole = value == value.to_integral_value()
    return f"{value.to_integral_value():,}" if whole else f"{value.normalize():,f}"


def unit_size(v: VariantView) -> Decimal:
    """Pieces (or kg) in one unit: the CRM's figure, else read from the packing text (`4*50 PCS` -> 200)."""
    if v.unit_size > 1 or (pack := pack_of(v.packing)) is None:
        return v.unit_size
    return pack[0]


def _unit_words(v: VariantView) -> str:
    """4 Dec (the owner): the item is sold in its ERP unit (column D of the stock list). `1*1000 PCS` is ONE
    unit of 1,000 pieces, never "a carton": cartons are only the shipping packing, agreed later. #363, 27 Dec
    (Hamthan): foil by weight (`1*1.500 KG`) is spoken in kg only and priced per kg; the roll's weight is only
    for a buyer who counts in rolls."""
    size = unit_size(v)
    if v.unit == "kg" and size != 1:
        return f"sold by weight, in kg (a buyer who counts in rolls: 1 roll = {num(size)} kg; you say kg)"
    if v.unit == "kg":  # 28 Dec (fix.md 43): "one unit is 1,000 pieces" was said of a film of 1*1.000 KG
        return f"sold by the kg ({v.packing or v.unit}): 1 unit is 1 kg"
    if size > 1:
        return f"sold by the unit: 1 unit = {v.packing} ({num(size)} {v.unit})"
    return f"sold by the piece ({v.packing or v.unit})"


def describe_variants(variants: tuple[VariantView, ...]) -> str:
    """What the AI may say about a product's sellable items (D61): never an amount."""
    if not variants:
        return (
            "No packings are listed for it yet: packing and availability come with the quotation; do not "
            "guess."
        )
    lines = []
    for v in variants:
        parts = [v.description, _unit_words(v)]
        if word := _AVAILABILITY.get(v.availability, ""):
            parts.append(word)
        size = Decimal(1) if v.unit == "kg" else unit_size(v)  # #363: a kg item is counted in kg
        if v.moq:  # #362 (26 Dec): the MOQ and the price breaks are in the item's units
            in_pieces = f" ({num(Decimal(v.moq) * size)} {v.unit})" if size > 1 else ""
            parts.append(f"minimum order {v.moq:,} {'units' if size > 1 else v.unit}{in_pieces}")
        if v.quantity_breaks:
            word = " units" if size > 1 else f" {v.unit}"
            parts.append("better pricing from " + ", ".join(f"{q:,.0f}{word}" for q in v.quantity_breaks))
        if not v.quotable:
            parts.append("the sales team prices it")
        parts.append(f"item code {v.sku}")
        lines.append("- " + "; ".join(parts))
    return "\n".join(lines) + (
        # live test 2 Dec: without the code the AI could save only the website product, which has several
        # items (the 8325 container and its lid), so the deal never reached the automatic quotation (D68 full)
        # 28 Dec (fix.md 43): no example with figures here, the AI told them to a buyer as this item's
        "\nTalk about quantity in the item's unit only: ask how many units they need and say what 1 unit is, "
        "as its line above gives it; for an item sold by weight or by the kg, ask how many kg. Save it with "
        "update_requirement exactly as the buyer said it: units = the number of units (or rolls); quantity "
        "with unit pcs, kg or cartons when they said pieces, kg or cartons (#372: the CRM counts it and its "
        "answer has the figures to say; never do the sum yourself). Never call a unit a carton "
        "and never bring up cartons yourself: cartons are only the shipping packing, after the units are "
        "agreed (shipping_cartons)."
        "\nSave each item the buyer asked for with update_requirement, product_sku = its item code (the code "
        "is for the tool only: never say it to the buyer). Never add an item the buyer did not agree to. "
        "When a container's matching lid is listed, it is an item of its own with its own price, never "
        "included with the container: ask whether to add it, at most twice in a conversation, "
        "never again after a no. Never state or estimate a price; the quotation "
        "has it. Never mention a stock level or a brand: say only that Arifa can supply it, or that it is "
        "made to order."
    )


@tool
async def product_variants(product_id: str, runtime: Runtime) -> str:
    """The packings / sizes Arifa sells for a website product, with availability for the buyer's quantity
    (available, or made to order) and the quantities where better pricing starts. Never amounts."""
    ctx = runtime.context
    return describe_variants(await ctx.gateway.product_variants(product_id, deal_id=ctx.deal_id))


SPECIALIST_PROMPTS: Final[dict[str, str]] = {
    "product": (
        "You are Arifa Pack's product specialist. Answer the sales assistant's question about aluminium "
        "packaging (containers, lids, foil, trays, platters, pots, cutlery, cling film): sizes, "
        "capacities, packing, which product suits which food or use, oven / freezer / microwave "
        "suitability. Use ONLY the facts given. If they do not answer it, say 'not in our approved content'. "
        "Never a price, discount or delivery promise. Three short sentences at most, in English; the "
        "assistant translates."
    ),
    "manufacturing": (
        "You are Arifa Pack's manufacturing specialist. Answer the sales assistant's question about the "
        "factory: machines, processes, quality checks, certificates, capacity, custom printing. Use ONLY the "
        "facts given. If they do not answer it, say 'not in our approved content'. Never a price, a delivery "
        "date or a capacity promise beyond the facts. Three short sentences at most, in English."
    ),
}


async def _ask(ctx: AgentContext, kind: Literal["product", "manufacturing"], question: str) -> str:
    if ctx.specialist_model is None:
        return "No specialist available: use search_knowledge and find_products yourself."
    facts: list[str] = []
    if ctx.knowledge is not None:
        result = await ctx.knowledge.search(question, "en")
        facts += [f"[{h.title}] {h.text}" for h in result.hits[:4]] if not result.weak else []
    if kind == "product" and ctx.manifest is not None:
        found = find_in_manifest(ctx.manifest, question)[:4]
        facts += [_line(p) for p, _ in found]
        for p, _ in found[:2]:
            facts.append(
                f"Packings of {p.id}:\n"
                + describe_variants(await ctx.gateway.product_variants(p.id, deal_id=ctx.deal_id))
            )
    if not facts:
        return (
            "Not in our approved content: do not guess; leave it out or say once you will have it confirmed."
        )
    messages = [
        SystemMessage(SPECIALIST_PROMPTS[kind]),
        HumanMessage(f"Question: {question[:500]}\n\nApproved facts:\n" + "\n\n".join(facts)),
    ]
    reply = await ctx.specialist_model.runnable().ainvoke(
        messages, config={"callbacks": [UsageMeter(ctx.log)], "run_name": f"specialist_{kind}"}
    )
    text = reply.text if hasattr(reply, "text") else str(reply.content)
    return f"{kind} specialist (for you, not the buyer; check before you use it): {text.strip()[:1200]}"


@tool
async def ask_product_specialist(question: str, runtime: Runtime) -> str:
    """Ask the product specialist (sizes, capacities, packing, which product fits which food or use). Only
    about what the buyer asks in the message you answer now, never again about something you already answered
    in this conversation. You may ask both specialists at once for a mixed question."""
    return await _ask(runtime.context, "product", question)


@tool
async def ask_manufacturing_specialist(question: str, runtime: Runtime) -> str:
    """Ask the manufacturing specialist (machines, quality, certificates, capacity, printing)."""
    return await _ask(runtime.context, "manufacturing", question)


WEB_TOOLS: Final = (
    show_family,
    show_product,
    go_to_page,
    start_factory_tour,
    add_to_enquiry_list,
    fill_enquiry_desk,
    ask_for_contact,
    find_products,
    product_variants,
    ask_product_specialist,
    ask_manufacturing_specialist,
)
