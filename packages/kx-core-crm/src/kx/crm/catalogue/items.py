"""WP-D12 (#80, #91, #92, #109): the pure rules about an ERP item, shared by the import and the variants.

An ERP item is PartNo + Brand + Unit. Its Unit says what one ERP unit holds (`1*1000 PCS` = a carton of 1,000
pieces, `1*1.500 KG` = a 1.5 kg roll, `KILO GRAM` = one kg), which turns the ERP stock into the pieces or kg a
buyer orders, and the cost per pack into a cost per piece. ARF is Arifa's own brand; for cutlery the ERP keeps
the colour (BLACK, CLEAR, WHITE) in Brand.
"""

from __future__ import annotations

import hashlib
import re
from decimal import Decimal
from typing import Final

OWN_BRAND: Final = "ARF"
COLOURS: Final = frozenset({"BLACK", "CLEAR", "WHITE"})
MAX_CODE: Final = 64
# #80: packing material (outer cartons, inners, cores, labels, stickers), raw material (board, BOPP, glue,
# lubricants, shrink film, plugs, master batch, the RM foil coils) and scrap are kept but never sold
NOT_FOR_SALE_WORDS: Final = (
    "OUTER CTN",
    "INNER",
    "CORE",
    "LABEL",
    "STICKER",
    "BOARD",
    "BOPP",
    "GLUE",
    "LUBRICANTS",
    "SHRINK FILM",
    "PLUG",
    "MASTER BATCH",
    "SCRAP",
    "RM",
)
RETAIL_WORDS: Final = frozenset({"RETAIL", "RET"})  # #92: retail packs say so in the PartNo or description
RETAIL_PACK_MAX: Final = 20  # pieces: a smaller pack is a retail pack (the trade packs hold 50 or more)
_NOT_FOR_SALE_PART: Final = re.compile(r"PM|RM")
_WORD: Final = re.compile(r"[A-Z0-9.]+")
# a letter must not touch the unit word: "1*1.300KG" is kg, "24*50PCS" pieces, "KILO GRAM" kg
_MEASURES: Final = (
    (re.compile(r"(?<![A-Z])(PCS|PIECES?|PC|NOS)(?![A-Z])"), "pcs"),
    (re.compile(r"(?<![A-Z])(KGS?|KILO ?GRAMS?|KILOS?)(?![A-Z])"), "kg"),
    (re.compile(r"(?<![A-Z])(CARTONS?|CTN)(?![A-Z])"), "carton"),
    (re.compile(r"(?<![A-Z])(PACKETS?|PKT)(?![A-Z])"), "packet"),
    (re.compile(r"(?<![A-Z])ROLLS?(?![A-Z])"), "roll"),
)
_PACK: Final = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[*X]\s*(\d+(?:\.\d+)?)\s*(PCS|PIECES|PC|KGS?)(?![A-Z])")


def norm(text: object) -> str:
    """Upper case, one space between words: the ERP writes the same item the same way, give or take spaces."""
    return " ".join(str(text or "").split()).upper()


def words(text: str) -> list[str]:
    """The upper-case words of a description or part number ("-RM", "CON/LID" and "1*500" split cleanly)."""
    return _WORD.findall(text.upper())


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def item_code(part_no: str, brand: str | None, unit: str) -> str:
    """A readable CRM code for an ERP item (#80: PartNo + Brand + Unit); a short hash when longer than 64."""
    raw = f"{part_no} {brand or ''} {unit}".upper().replace("*", "X")
    code = re.sub(r"[^A-Z0-9.]+", "-", raw).strip("-")
    if len(code) <= MAX_CODE:
        return code
    return f"{code[: MAX_CODE - 9].rstrip('-')}-{digest(raw)}"


def measure(unit: str) -> str:
    """The base unit a buyer orders in (pcs, kg, carton, packet, roll); pcs when the ERP says nothing."""
    u = unit.upper()
    for pattern, name in _MEASURES:
        if pattern.search(u):
            return name
    return "pcs"


def unit_of(text: str | None) -> str | None:
    """The base unit a quantity is written in ("pieces", "PCS", "kgs", "kilogram" -> pcs or kg; carton,
    packet, roll); None when the words name no unit we know (such a quantity is never compared with stock)."""
    u = (text or "").upper()
    for pattern, name in _MEASURES:
        if pattern.search(u):
            return name
    return None


def pieces_per_pack(unit: str) -> int | None:
    """`4*50 PCS` -> 200 pieces in one ERP unit (#114: the quote rounds up to whole packs); None for kg or a
    plain unit."""
    m = _PACK.match(unit.upper())
    if m is None or not m.group(3).startswith("P"):
        return None
    pieces = Decimal(m.group(1)) * Decimal(m.group(2))
    return int(pieces) if pieces > 0 and pieces == pieces.to_integral_value() else None


def pack_size(unit: str | None) -> Decimal:
    """How many pieces or kg one ERP unit holds: `1*1000 PCS` -> 1000, `1*1.500 KG` -> 1.5; 1 when the ERP
    unit is itself the base unit (PIECES, KILO GRAM, CARTON, PACKET)."""
    m = _PACK.match((unit or "").upper())
    return Decimal(m.group(1)) * Decimal(m.group(2)) if m else Decimal(1)


def for_sale(part_no: str, description: str) -> bool:
    """#80: finished goods are for sale; packing material, raw material and scrap are kept but never sold."""
    if _NOT_FOR_SALE_PART.search(part_no.upper().replace(" ", "")):
        return False
    padded = f" {' '.join(words(description))} "
    return not any(f" {w} " in padded for w in NOT_FOR_SALE_WORDS)


def is_retail(part_no: str | None, description: str, unit: str | None = None) -> bool:
    """#92: a retail pack says RETAIL in its description, or RETAIL / RET in its PartNo (`500 ML RETAIL-01`,
    `25 ALU POT ROUND RET 5 PC`). WP-D12 interim (to confirm with Arifa): a pack of 20 pieces or fewer is a
    retail pack too: the ERP's `8342-3` "CONTAINER / LID" 1*10 PCS are the website's "Containers & Lid Pack"
    (sr-con-8342 ...), not a packing of the trade product."""
    if "RETAIL" in words(description) or RETAIL_WORDS & set(words(part_no or "")):
        return True
    pieces = pieces_per_pack(unit or "")
    return pieces is not None and pieces <= RETAIL_PACK_MAX


def colour_of(brand: str | None) -> str | None:
    """#92: for cutlery and plastics the ERP keeps the colour in Brand."""
    b = (brand or "").upper()
    return b if b in COLOURS else None


def brand_label(brand: str | None) -> str | None:
    """#109: the brand a quote line names (ARF, NJM, NESTO ...); None for a colour kept in Brand (it is part
    of the item's name instead) or no brand."""
    return brand if brand and colour_of(brand) is None else None


def item_name(description: str, brand: str | None) -> str:
    """The product name: the ERP description, with the colour when the ERP keeps it in Brand (cutlery)."""
    colour = colour_of(brand)
    return f"{description} {colour}" if colour and colour not in words(description) else description


def in_base_units(quantity: Decimal, erp_unit: str | None) -> Decimal:
    """ERP stock (packs, rolls, kg) in the pieces or kg a buyer orders (#91)."""
    return quantity * pack_size(erp_unit)


def per_base_unit(cost_per_erp_unit: Decimal, erp_unit: str | None) -> Decimal:
    """#112 / #114: the cost of one piece (or kg): the cost per pack divided by what the pack holds."""
    return cost_per_erp_unit / pack_size(erp_unit)


def website_key(code: str) -> str:
    """#173 / #205 (16 Dec): the website product id the CRM proposes for an item with no website product yet,
    made from its own code exactly as the CMS makes a product's id (lower case, words joined by '-'), so the
    CMS saves a draft product for it and the CRM links the item once the manager publishes it."""
    return re.sub(r"[^a-z0-9]+", "-", code.lower()).strip("-")[:120] or "product"
