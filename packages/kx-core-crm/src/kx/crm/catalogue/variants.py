"""D61 / WP-D12: website products and their sellable variants (the ERP items).

A website product (`ac-8325`, "Aluminium Container & Lid") is what a buyer browses. What Arifa sells, prices
and stocks are ERP items: "8325 ALUMINIUM CONTAINER" 1*1000 PCS, "8325 LID" 1*1000 PCS, "45 CM ALUMINIUM
FOIL" in ARF and NJM rolls, retail packs. Each ERP item is a CRM product linked to its website product
(`products.cms_product_id`), so the AI can explain the variants and the quote carries the exact item (a
container with its lid is two quote lines).

Linking is automatic where it is safe (#92): the model number is the key between ERP and website. An ERP item
is linked to a website product when every one of the product's words is in the item's description (its
reference, or the editors' own `erp_match` words; "500 cc" on the website is "500ML" in the ERP), the item is
of the product's family, its colour fits (cutlery keeps the colour in the ERP Brand) and the trade / retail
range agrees (a retail pack says RETAIL in its description or PartNo). The client's own link rules
(`erp_link_rules`, #110) come first and may carry a warning ("link to confirm"). An item two website products
fit equally is left unlinked for the admin or the manager to decide; they can always set or change a link.

What the AI sees is `VariantView`: one line per item (Arifa's own brand standing for the same item in other
brands, #109), stock as a word only (#91: enough for the buyer's quantity, or made to order), price tiers as
the quantities where a better price starts, never an amount.
"""

from __future__ import annotations

import itertools
import re
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import Availability, VariantView
from kx.core.event_payloads import ProductPublished
from kx.crm._shared.journal import Actor, record
from kx.crm.catalogue.items import (
    COLOURS,
    OWN_BRAND,
    colour_of,
    in_base_units,
    is_retail,
    pack_size,
    unit_of,
)
from kx.crm.models import DealRequirement, ErpLinkRule, Product, StockItem, WebsiteProduct
from kx.crm.pricing import api as pricing

# Words an ERP description uses for each website family (an item must name its family to be linked)
FAMILY_WORDS: Final[dict[str, tuple[str, ...]]] = {
    "containers": ("CONTAINER", "CON", "LID"),
    "foil": ("FOIL",),
    "platters": ("PLATTER",),
    "cups-trays": ("CUP", "TRAY"),
    "pots": ("POT",),
    "microwave": ("PLA", "PLASTIC", "MICROWAVE", "MWB", "MWC"),
    "cutlery": ("SPOON", "FORK", "KNIFE", "KNIEF", "CUTLERY"),
    "cling-film": ("FILM", "CLING"),
}
RETAIL_WORD: Final = "RETAIL"
UNITS: Final = frozenset({"CM", "MM", "M", "ML", "L", "LTR", "G", "GM", "GSM", "KG", "MIC", "OZ"})
_CC: Final = re.compile(r"(?<=\d)\s*CC(?![A-Z])")


def _cc(text: str) -> str:
    """#92: the website writes "500 cc", the ERP "500ML": the same measure."""
    return _CC.sub("ML", text.upper())


def tokens(text: str) -> list[str]:
    """Upper-case words; "30 CM" also reads as "30CM" and "1*1000" as "1X1000" (descriptions write both)."""
    t = _cc(text).replace("*", "X")
    words = re.findall(r"[A-Z0-9.]+", t)
    joined = [a + b for a, b in itertools.pairwise(words) if a.replace(".", "").isdigit() and b.isalpha()]
    return words + joined


def key_terms(text: str) -> list[str]:
    """The words a description must contain: a number with its unit counts once, joined ("30 cm" -> 30CM)."""
    words = re.findall(r"[A-Z0-9.]+", _cc(text))
    out: list[str] = []
    i = 0
    while i < len(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if words[i].replace(".", "").isdigit() and nxt in UNITS:
            out.append(words[i] + nxt)
            i += 2
        else:
            out.append(words[i])
            i += 1
    return out


@dataclass(frozen=True, slots=True)
class Candidate:
    cms_id: str
    required: tuple[str, ...]  # every one must be in the description
    optional: tuple[str, ...]  # the more of these, the better the fit
    family: str | None
    retail: bool


def candidate(w: WebsiteProduct) -> Candidate:
    required = tuple(key_terms(" ".join(w.match_words) if w.match_words else w.ref or ""))
    optional = tuple(t for t in tokens(w.cms_id.replace("-", " ")) if t not in required and not t.isdigit())
    return Candidate(w.cms_id, required, optional, w.family, w.range == "self")


def fits(description: str, c: Candidate, *, retail: bool | None = None) -> float | None:
    """How well an ERP description fits a website product (None = it does not). `retail`: the item is a retail
    pack (from its PartNo too, #92); by default the description alone decides."""
    words = set(tokens(description))
    if not c.required or not set(c.required) <= words:
        return None
    family_words = FAMILY_WORDS.get(c.family or "", ())
    model_number = any(t.isdigit() and len(t) >= 4 for t in c.required)  # 8325, 14082: names one product
    if family_words and not model_number and not any(f in words for f in family_words):
        return None  # "30 CM" alone fits foil and cling film: the family word decides
    if ((RETAIL_WORD in words) if retail is None else retail) != c.retail:
        return None
    if _other_colour(words, c):
        return None
    if not c.optional:
        return 1.0
    family_ids = {f.upper() for f in FAMILY_WORDS} | {"CON", "SR", "AC", "AP", "MW", "CUT"}
    extra = [o for o in c.optional if o not in family_ids]
    return 1.0 if not extra else sum(o in words for o in extra) / len(extra)


def _other_colour(words: set[str], c: Candidate) -> bool:
    """WP-E11 / CRM-19b: a CLEAR container is never a variant of the BLACK one. When the item names a colour
    and the website product's words name a different one, they do not fit, whatever else matches (without
    this, a CLEAR item scored 0.0 against the only published BLACK product and was linked to it, so the
    link depended on the order the website products were published). A product without a colour word, or
    an item without one, is not affected: "PLASTIC TABLE SPOON HD" still fits all three spoons."""
    item_colours = COLOURS & words
    product_colours = COLOURS & set(c.optional)
    return bool(item_colours and product_colours and not item_colours & product_colours)


def best_match(
    description: str, candidates: Sequence[Candidate], *, retail: bool | None = None
) -> str | None:
    """The one website product an ERP item belongs to, or None (no fit, or a tie between two)."""
    scored = [(s, c.cms_id) for c in candidates if (s := fits(description, c, retail=retail)) is not None]
    if not scored:
        return None
    top = max(s for s, _ in scored)
    winners = [cid for s, cid in scored if s == top]
    return winners[0] if len(winners) == 1 else None


def item_text(p: Product) -> str:
    """What the matcher (and the AI) reads of an ERP item: its description, with the colour the ERP keeps in
    Brand for cutlery (#92)."""
    desc = p.erp_description or p.name
    colour = colour_of(p.brand)
    return f"{desc} {colour}" if colour and colour not in tokens(desc) else desc


async def remember_website_product(session: AsyncSession, p: ProductPublished) -> WebsiteProduct:
    """Keep what the CMS published, so later ERP imports can link their items to it."""
    row = await session.get(WebsiteProduct, p.cms_id)
    if row is None:
        row = WebsiteProduct(cms_id=p.cms_id, name=p.name)
        session.add(row)
    row.name, row.ref, row.family = p.name, p.ref, p.category_code
    row.range = p.range or "trade"
    row.match_words = list(p.match_words)
    row.published = p.published
    await session.flush()
    return row


@dataclass(frozen=True, slots=True)
class LinkDecision:
    """Where an ERP item goes: a website product (with the rule's warning, if any), or nowhere and why."""

    target: str | None
    warning: str | None = None
    ambiguous: bool = False  # two website products fit equally: a person chooses


def decide_link(
    product: Product, cands: Sequence[Candidate], rules: Mapping[str, ErpLinkRule], sites: Collection[str]
) -> LinkDecision:
    """The client's rule for the item's part number wins over the matcher (#110: `83120 L` is the 831120 page,
    not the 83120 the matcher would pick); a rule whose website product is not published links nothing."""
    rule = rules.get(product.erp_part_no or "")
    if rule is not None:
        return (
            LinkDecision(rule.cms_product_id, rule.warning)
            if rule.cms_product_id in sites
            else LinkDecision(None)
        )
    text = item_text(product)
    retail = is_retail(product.erp_part_no, product.erp_description or "", product.erp_packing)
    if (target := best_match(text, cands, retail=retail)) is not None:
        return LinkDecision(target)
    return LinkDecision(None, ambiguous=any(fits(text, c, retail=retail) is not None for c in cands))


@dataclass(slots=True)
class Links:
    """What `link_unlinked` did: linked items, and the for-sale items left for a person."""

    linked: int = 0
    ambiguous: list[Product] = field(default_factory=list)  # two website products fit equally
    missing: list[Product] = field(default_factory=list)  # no website product fits
    website_known: bool = True  # False: the CMS has published no product yet (nothing to link to)


async def link_unlinked(
    session: AsyncSession, only: Iterable[uuid.UUID] | None = None, *, actor: Actor | None = None
) -> Links:
    """Link sellable, unlinked ERP items to their website product: the client's link rules first (#110, with
    their warning), then the matcher. Each link is recorded (#105: who linked what, when)."""
    sites = {w.cms_id: w for w in (await session.execute(select(WebsiteProduct))).scalars()}
    if not sites:
        return Links(website_known=False)
    cands = [candidate(w) for w in sites.values()]
    rules = {r.part_no: r for r in (await session.execute(select(ErpLinkRule))).scalars()}
    q = select(Product).where(
        Product.cms_product_id.is_(None),
        Product.sellable.is_(True),
        Product.erp_description.is_not(None),
        Product.link_manual.is_(False),  # a person decided this item's link (or that it has none)
    )
    if only is not None:
        q = q.where(Product.id.in_(list(only)))
    out = Links()
    for product in (await session.execute(q.order_by(Product.sku).with_for_update())).scalars():
        decision = decide_link(product, cands, rules, sites.keys())
        if decision.target is not None:
            product.cms_product_id, product.link_warning = decision.target, decision.warning
            out.linked += 1
            await record(
                session,
                actor or Actor.system("catalogue_links"),
                "catalogue.variant_linked",
                "product",
                product.id,
                before={"cms_product_id": None},
                after={"cms_product_id": decision.target, "link_warning": decision.warning, "by": "import"},
            )
        elif decision.ambiguous:
            out.ambiguous.append(product)
        else:
            out.missing.append(product)
    await session.flush()
    return out


# ---------------------------------------------------------------- stock as a word (#91) and brands (#109)
def availability(free: Decimal | None, needed: Decimal | None) -> Availability:
    """#91: the buyer never hears a stock level. Enough free stock (in pieces or kg) for what the buyer wants,
    else for the item's MOQ -> "in_stock" (the AI only confirms Arifa can supply it); not enough -> "made to
    order" (the order goes ahead). "unknown" when the ERP never listed the item."""
    if free is None:
        return "unknown"
    if free <= 0:
        return "made_to_order"
    return "in_stock" if needed is None or free >= needed else "made_to_order"


async def free_stock(session: AsyncSession, products: Sequence[Product]) -> dict[uuid.UUID, Decimal]:
    """Each item's free stock in the pieces or kg a buyer orders (the ERP keeps packs: 1,441.4 cartons of
    1,000 = 1,441,400 pieces). Items with no stock row are absent."""
    if not products:
        return {}
    by_id = {p.id: p for p in products}
    rows = await session.execute(
        select(StockItem).where(StockItem.product_id.in_(list(by_id)), StockItem.item_type == "finished")
    )
    out: dict[uuid.UUID, Decimal] = {}
    for item in rows.scalars():
        assert item.product_id is not None  # the query filters on it
        free = max(item.quantity - item.reserved_quantity, Decimal(0))
        unit = item.unit if by_id[item.product_id].erp_part_no else None  # only ERP stock is kept in packs
        out[item.product_id] = out.get(item.product_id, Decimal(0)) + in_base_units(free, unit)
    return out


def _same_item(p: Product) -> tuple[str, str]:
    """#109: the same item in another brand has the same PartNo and Unit."""
    return (p.erp_part_no, p.erp_packing or "") if p.erp_part_no else (f"sku:{p.sku}", "")


def _main(items: Sequence[Product], stock: dict[uuid.UUID, Decimal]) -> Product:
    """Arifa's own item stands for the same item in other brands; else the one with the most free stock."""
    own = [p for p in items if p.brand == OWN_BRAND]
    if own:
        return own[0]
    return max(items, key=lambda p: (stock.get(p.id, Decimal(-1)), p.sku))


async def one_item(session: AsyncSession, products: Sequence[Product]) -> Product | None:
    """#109: when the products are one item in several brands (same PartNo and Unit), the one that stands for
    them (Arifa's own); the quote then picks the brand by stock. None for several different items."""
    if not products or len({_same_item(p) for p in products}) != 1:
        return None
    return _main(products, await free_stock(session, products))


def _quotable_for(p: Product, tiers: Sequence[pricing.PriceTier], quantity: Decimal) -> bool:
    """The item can be quoted for the quantity (in pieces or kg): at or above its MOQ, and its current price
    list has a tier for it (the same checks the quote makes). #362: the MOQ and the tiers count whole
    units."""
    if (
        p.moq is not None
        and pricing.quantity_in_unit(quantity, 1, pricing.pieces_per_unit_of(p.carton_qty)) < p.moq
    ):
        return False
    try:
        unit = tiers[0].pieces_per_unit if tiers else 1
        pricing.resolve_tier(tiers, pricing.quantity_in_unit(quantity, 1, unit))
    except LookupError:
        return False
    return True


def _in_whole_units(pieces: Decimal, carton_qty: int | None) -> Decimal:
    """The pieces of the whole units that hold `pieces` (#114 / #362: an item sold in units of 500 is sold
    500 at a time: 50,200 pcs needs 101 units = 50,500 pcs of stock)."""
    per = pricing.pieces_per_unit_of(carton_qty)
    return pricing.in_pieces(pricing.quantity_in_unit(pieces, 1, per), per)


async def offered_item(session: AsyncSession, product: Product, quantity: Decimal, now: datetime) -> Product:
    """#109 (1 Dec): ARF first. When Arifa's own item has not enough free stock for the quantity (in whole
    cartons), the same item (same PartNo and Unit) of another brand that has, and that can be quoted for the
    quantity (its MOQ and price list), is quoted instead (the quote line names its brand); when none has,
    Arifa's own (made to order). An item of another brand that someone chose stays. Arifa's own item taken off
    sale (or made inactive) counts as having no stock, so the brand for sale is quoted when it can be."""
    if product.brand != OWN_BRAND or product.erp_part_no is None:
        return product
    own_for_sale = product.sellable and product.is_active
    others = list(
        (
            await session.execute(
                select(Product)
                .where(
                    Product.erp_part_no == product.erp_part_no,
                    Product.erp_packing == product.erp_packing,
                    Product.id != product.id,
                    Product.sellable.is_(True),
                    Product.is_active.is_(True),
                    Product.is_quotable.is_(True),
                )
                .order_by(Product.sku)
            )
        ).scalars()
    )
    if not others:
        return product
    stock = await free_stock(session, [product, *others])
    if own_for_sale and stock.get(product.id, Decimal(0)) >= _in_whole_units(quantity, product.carton_qty):
        return product
    tiers = await pricing.current_tiers_many(session, [o.id for o in others], now)
    able = [
        o
        for o in others
        if stock.get(o.id, Decimal(0)) >= _in_whole_units(quantity, o.carton_qty)
        and _quotable_for(o, tiers.get(o.id, ()), quantity)
    ]
    return max(able, key=lambda o: (stock[o.id], o.sku)) if able else product


@dataclass(frozen=True, slots=True)
class Demand:
    """What the buyer asked for on a deal (#91): the item (None: the website product, or no product named
    yet), the quantity in pieces or kg (#362: a line kept in units is counted out here) and its unit (pcs,
    kg; None when the line has none)."""

    product_id: uuid.UUID | None
    quantity: Decimal
    unit: str | None = None


async def demand_for(
    session: AsyncSession, deal_id: uuid.UUID, website_product_id: str
) -> tuple[Demand, ...]:
    """#91: the deal's lines a website product's stock is checked against: a line for one of its items, a line
    for the website product itself, or a line with a quantity and no product named yet. A line for another
    product never counts."""
    rows = (
        await session.execute(
            select(
                DealRequirement.product_id,
                DealRequirement.quantity,
                DealRequirement.unit,
                DealRequirement.spec,
                DealRequirement.pieces_per_unit,
            )
            .add_columns(func.coalesce(Product.cms_product_id, Product.spec["_cms_proposed"].astext))
            .outerjoin(Product, Product.id == DealRequirement.product_id)
            .where(DealRequirement.deal_id == deal_id, DealRequirement.quantity.is_not(None))
            .order_by(DealRequirement.created_at, DealRequirement.id)
        )
    ).all()
    key = website_product_id.lower()
    out: list[Demand] = []
    for product_id, quantity, unit, spec, per, linked in rows:
        named = str((spec or {}).get("website_product") or "").lower()
        pieces = pricing.in_pieces(Decimal(quantity), per or 1)  # #362: a line in units, in pieces
        if product_id is not None:
            if (linked or "").lower() == key:
                out.append(Demand(product_id, pieces, unit))
        elif named in (key, ""):
            out.append(Demand(None, pieces, unit))
    return tuple(out)


def _same_unit(written: str | None, unit: str) -> bool:
    """#91: a quantity counts only in the item's own unit ("pieces", "PCS" are pcs; "kgs", "kilogram" are kg);
    a line with no unit is taken as the item's; a unit word we do not know never matches."""
    return not written or unit_of(written) == unit


def _needed(
    items: Sequence[Product], main: Product, demand: Sequence[Demand]
) -> tuple[Decimal, Product] | None:
    """#91: the quantity to check this item against, with the item it is for: the buyer's line for one of its
    brands (that brand, #109: an item someone chose stays), else the one line for the website product (or with
    no product named), else the item's MOQ; always in the item's own unit."""
    by_id = {p.id: p for p in items}
    for d in demand:
        if d.product_id is not None and d.product_id in by_id and _same_unit(d.unit, main.unit):
            return d.quantity, by_id[d.product_id]
    general = [d for d in demand if d.product_id is None and _same_unit(d.unit, main.unit)]
    if len(general) == 1:
        return general[0].quantity, main
    # #362: the MOQ is in units; the stock is checked in pieces
    moq = (
        pricing.in_pieces(Decimal(main.moq), pricing.pieces_per_unit_of(main.carton_qty))
        if main.moq
        else None
    )
    return (moq, main) if moq else None


async def variants_of(
    session: AsyncSession, website_product_id: str, *, demand: Sequence[Demand] = (), now: datetime
) -> tuple[VariantView, ...]:
    """The sellable variants of a website product, as the AI may describe them (no amounts, no stock level):
    one line per item, Arifa's own brand standing for the others (#109). Availability is checked for the
    buyer's quantity of that item (`demand`, #91), else its MOQ, against the brand the quote would take; the
    price breaks are those of that item's current price list (the ones the quote uses)."""
    products = list(
        (
            await session.execute(
                select(Product)
                .where(
                    Product.of_website_product(website_product_id),
                    Product.sellable.is_(True),
                    Product.is_active.is_(True),
                )
                .order_by(Product.erp_description, Product.sku)
            )
        ).scalars()
    )
    if not products:
        return ()
    stock = await free_stock(session, products)
    groups: dict[tuple[str, str], list[Product]] = {}
    for p in products:
        groups.setdefault(_same_item(p), []).append(p)
    out = []
    for items in groups.values():
        main = _main(items, stock)
        need = _needed(items, main, demand)
        if need is None:  # no quantity and no MOQ: any free stock of an item that could be quoted
            known = [stock[p.id] for p in items if p.id in stock and (p is main or p.is_quotable)]
            offered, word = main, availability(max(known) if known else None, None)
        else:
            needed, named = need
            offered = await offered_item(session, named, needed, now)  # the brand the quote would take
            if offered.id not in stock:  # another brand's item not on this page: its stock still counts
                stock |= await free_stock(session, [offered])
            word = availability(stock.get(offered.id), _in_whole_units(needed, offered.carton_qty))
        current = await pricing.current_tiers_many(session, [offered.id], now)
        steps = sorted({t.min_qty for t in current.get(offered.id, [])})
        out.append(
            VariantView(
                sku=main.sku,
                description=item_text(main),
                packing=main.erp_packing,
                unit=main.unit,
                unit_size=pack_size(main.erp_packing),
                availability=word,
                moq=main.moq,
                quantity_breaks=tuple(steps[1:]) if len(steps) > 1 else (),  # the first band is the base
                quotable=offered.is_quotable and bool(steps),
            )
        )
    return tuple(out)
