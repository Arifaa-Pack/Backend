"""27 Dec (Hamthan): a staff answer that names an item we do not sell is blocked until the item is in the
catalogue. The AI passed such an answer on ("30CMINNER-01-ALFAS-PIECES", a packing part of the ERP list), and
the buyer asked to buy it.

Only item codes are read here: a word that mixes letters and digits ("8325R"), or a number beside a word like
"item" or "container" ("the 83190 container"). Sizes, quantities, dates, document numbers and standards are
not codes. It checks what our own staff write, never a buyer's message (#301)."""

from __future__ import annotations

import re
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import RuleViolation
from kx.crm.models import Product, WebsiteProduct

_WORD: Final = re.compile(r"[A-Za-z0-9]+(?:[-/._][A-Za-z0-9]+)*")
_LINK: Final = re.compile(r"https?://\S+|www\.\S+|\S+@\S+")
# a document of ours, a standard, a date: letters with digits, and no item
_NOT_ITEMS: Final = re.compile(
    r"(?:[DQO]|SO|PO|INV|AWB|BL)-?\d{4}-.*|(?:ISO|EN|DIN|ASTM|BS|EU|EC|GSO|FDA|HACCP|FSSC|HS)[-_]?\d.*"
    r"|\d{1,2}[-/.]?(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]*(?:[-/.]?\d{2,4})?",
    re.IGNORECASE,
)
_SIZE: Final = re.compile(
    r"\d+(?:[.x]\d+)*(?:MM|CM|M|ML|L|LTR|CC|G|GM|GR|GSM|KG|KGS|MIC|MICRON|MICRONS|OZ|INCH|IN|FT|PC|PCS|PIECES?|UNITS?"
    r"|ROLLS?|CARTONS?|CTNS?|BOX|BOXES|PACKS?|PLY|DAYS?|HOURS?|HRS?|WEEKS?|MONTHS?|AED|USD|K|X|ST|ND|RD|TH|AM|PM)?",
    re.IGNORECASE,
)
_COUNTED: Final = frozenset({"PIECE", "PIECES", "PCS", "PC", "UNIT", "UNITS", "PACK", "PLY", "DAY", "YEAR"})
_NUMBER_OF_ITEM: Final = re.compile(
    r"\b(?:item|code|model|ref|reference|sku|product)\s*(?:no\.?|number|code)?\s*[:#]?\s*(\d{4,6})\b"
    r"|\b(\d{4,6})\s+(?:container|lid|tray|cup|bowl|roll|box|bag|foil)\b",
    re.IGNORECASE,
)


def item_codes(text: str) -> tuple[str, ...]:
    """The item codes a staff text names, as written, each once."""
    text = _LINK.sub(" ", text)
    found = [a or b for a, b in _NUMBER_OF_ITEM.findall(text)]
    for word in _WORD.findall(text):
        if _NOT_ITEMS.fullmatch(word):
            continue
        parts = [p for p in re.split(r"[-/._]", word) if p.upper() not in _COUNTED]
        if len(parts) == 1 or any(_SIZE.fullmatch(p) and not p.isdigit() for p in parts):
            parts = [p for p in parts if not _SIZE.fullmatch(p)]
        code = "".join(parts)
        if len(code) >= 4 and sum(c.isdigit() for c in code) >= 3 and any(c.isalpha() for c in code):
            found.append(word)
    return tuple(dict.fromkeys(found))


def _key(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


async def ensure_in_catalogue(session: AsyncSession, text: str) -> None:
    """Refuse a text for the buyer that names an item we do not sell (422 `not_in_catalogue`)."""
    codes = item_codes(text)
    if not codes:
        return
    names: list[str] = []
    for column, table in (
        (Product.sku, Product),
        (Product.erp_part_no, Product),
        (Product.cms_product_id, Product),
        (WebsiteProduct.ref, WebsiteProduct),
        (WebsiteProduct.cms_id, WebsiteProduct),
    ):
        plain = func.regexp_replace(func.upper(column), "[^A-Z0-9]", "", "g")
        stmt = select(plain).where(column.is_not(None))
        if table is Product:
            stmt = stmt.where(Product.sellable, Product.is_active, Product.deleted_at.is_(None))
        else:
            stmt = stmt.where(WebsiteProduct.published)
        names += (await session.scalars(stmt)).all()
    # "the 8325 container" is the 8325-01 of the catalogue; "8325R" is the item with that whole code
    unknown = [c for c in codes if not any(_same(_key(c), name) for name in names)]
    if unknown:
        listed = ", ".join(unknown)
        raise RuleViolation(
            f"{listed} is not for sale in the catalogue, so the buyer cannot order it. Add it under "
            "Catalogue > Products first, or name another item. To say that we do not have it, use Decline",
            reason="not_in_catalogue",
            fields=unknown,
        )


def _same(code: str, name: str) -> bool:
    return code == name or (code.isdigit() and name.removeprefix("AC").startswith(code))
