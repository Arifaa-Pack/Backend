"""Which catalogue item the words of an order line name (30 Dec, live check with the real AI).

The website shows one product, "Aluminium Container & Lid (8325)"; our catalogue has two items for it, the
container and the lid, each with its own price. The AI had to pick the item in a second step, and that went
wrong both ways: "12 units of the 8325 container" was saved as the 8325 LID, and in another chat nothing was
picked, so a complete order waited for our salesperson. When the words fit exactly one of our items, the CRM
takes it. When they fit none or several ("8325", "the 8325 with its lid", "8325 with my logo"), nothing is
guessed: the AI looks at the items, and the buyer or our salesperson decides.

These are the names of our own catalogue compared with the line's words, never a word list that decides what a
buyer means (#301).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.catalogue import api as catalogue
from kx.crm.models import Product, WebsiteProduct

_MODEL_NO: Final = re.compile(r"(?<![\d.,])\d{3,}(?![\d.,]*\d)")  # 8325, never 5,000 or 0.750
_WORD: Final = re.compile(r"[a-z]{2,}")
_SPELLED: Final = {"aluminum": "aluminium", "alu": "aluminium", "con": "container"}  # as the ERP writes them
_FILLERS: Final = frozenset({"the", "of", "for", "our", "your", "model", "ref", "no", "pcs", "units", "unit"})


def words_of(text: str | None) -> frozenset[str]:
    """The words that name a product, one spelling and the singular of each: "8325 Containers" is
    {container}."""
    out = set()
    for word in _WORD.findall((text or "").casefold()):
        one = word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        out.add(_SPELLED.get(one, one))
    return frozenset(out - _FILLERS)


async def items_of(session: AsyncSession, cms_id: str) -> Sequence[Product]:
    """What a website product is sold as."""
    stmt = select(Product).where(Product.of_website_product(cms_id), Product.sellable, Product.is_active)
    return (await session.execute(stmt)).scalars().all()


async def item_named(session: AsyncSession, cms_id: str, text: str | None) -> Product | None:
    """The one item of this website product whose name has every word of the line."""
    words, items = words_of(text), await items_of(session, cms_id)
    fits = [p for p in items if words <= words_of(p.name)]
    if not words or not fits:
        return None
    return fits[0] if len(fits) == 1 else await catalogue.one_item(session, fits)


async def from_words(session: AsyncSession, text: str | None) -> tuple[Product | None, WebsiteProduct | None]:
    """(item, website product) of a line said in words: "8325 container". The model number is a reference of
    our website, and no word is unknown there; else (None, None)."""
    numbers = set(_MODEL_NO.findall(text or ""))
    if len(numbers) != 1:
        return None, None
    ref = func.lower(WebsiteProduct.ref) == numbers.pop()
    stmt = select(WebsiteProduct).where(ref).order_by(WebsiteProduct.range.desc(), WebsiteProduct.cms_id)
    web = (await session.execute(stmt)).scalars().first()  # the trade product before its retail pack
    if web is None:
        return None, None
    known = words_of(web.name).union(*(words_of(p.name) for p in await items_of(session, web.cms_id)))
    if not words_of(text) <= known:
        return None, None
    return await item_named(session, web.cms_id, text), web


async def another_one(session: AsyncSession, product: Product, text: str | None) -> Product | None:
    """The sibling the line's words name when they name nothing of the picked item: the lid was picked for
    "8325 takeaway container". None: the pick may be right."""
    website, words = product.website_id, words_of(text)
    if website is None or not words or words & words_of(product.name):
        return None
    fits = [p for p in await items_of(session, website) if words & words_of(p.name)]
    return fits[0] if fits else None
