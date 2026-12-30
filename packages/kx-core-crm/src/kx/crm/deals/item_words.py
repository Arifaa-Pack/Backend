"""Which catalogue item the words of an order line name (30 Dec, live check with the real AI).

The website shows one product, "Aluminium Container & Lid (8325)"; our catalogue has two items for it, the
container and the lid, each with its own price. The AI had to pick the item in a second step, and that went
wrong both ways: "12 units of the 8325 container" was saved as the 8325 LID, and in another chat nothing was
picked, so a complete order waited for our salesperson. When the words fit exactly one of our items, the CRM
takes it. When they fit none or several ("8325", "the 8325 with its lid", "8325 with my logo"), nothing is
guessed: the AI looks at the items, and the buyer or our salesperson decides.

A container and its lid are two lines of one enquiry: "15 containers and 15 of its lid" saved the lid over the
container, and one of the two was gone (`together`, `left_over`).

These are the names of our own catalogue compared with the line's words, never a word list that decides what a
buyer means (#301).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.units import pack_of
from kx.crm.catalogue import api as catalogue
from kx.crm.models import Product, WebsiteProduct

_MODEL_NO: Final = re.compile(r"(?<![\d.,])\d{3,}(?![\d.,]*\d)")  # 8325, never 5,000 or 0.750
_MODEL_FROM: Final = 1000  # 83185 is a model number; 45 (cm) and 750 (ml) are sizes
_NUMBER: Final = re.compile(r"\d+(?:\.\d+)?")
_NUMBER_SIGN: Final = re.compile(r"\bno\.?\s*(?=\d)")  # "model no. 8325"
# how many they want, never which one it is
_COUNT: Final = re.compile(
    r"(?<![\w.])\d[\d,.]*\s*-?\s*(?:pcs|pieces?|units?|rolls?|cartons?|packs?|packets?|boxes)\b"
)
_WEIGHT: Final = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*kgs?\b")
# a size of the item, never how many: "foil 47 cm", "tray 30x40". We have no such size when no name has it
_SIZE: Final = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:cms?|mm|ml|l|lt|ltrs?|lit(?:re|er)s?|inch(?:es)?|in)\b"
    r"|(\d+(?:\.\d+)?)\s*[x*]\s*(\d+(?:\.\d+)?)"
)
_WORD: Final = re.compile(r"[a-z]{2,}")
_LETTER: Final = re.compile(r"\b[a-z]\b")  # the L of "83120 L"
_BRACKETS: Final = re.compile(r"\([^()]*\)")
_SPELLED: Final = {"aluminum": "aluminium", "alu": "aluminium", "con": "container"}  # as the ERP writes them
_FILLERS: Final = frozenset(
    {"the", "of", "for", "our", "your", "model", "ref", "pcs", "units", "unit", "matching", "its", "own"}
    | {"fitting", "only", "kg", "roll"}
)
_LINKING: Final = frozenset({"with", "and", "plus"})
_RETAIL: Final = "self"  # `website_products.range` of the self-service packs


def words_of(text: str | None) -> frozenset[str]:
    """The words that name a product, one spelling and the singular of each: "8325 Containers" is
    {container}."""
    out = set()
    for word in _WORD.findall(_NUMBER_SIGN.sub(" ", (text or "").casefold())):
        one = word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        out.add(_SPELLED.get(one, one))
    return frozenset(out - _FILLERS)


def _numbers(*texts: str | None) -> frozenset[Decimal]:
    return frozenset(Decimal(n) for t in texts if t for n in _NUMBER.findall(t))


def _models(text: str | None) -> frozenset[Decimal]:
    return frozenset(n for n in _numbers(text) if n >= _MODEL_FROM)


def _lid_not_container(words: Collection[str]) -> bool:
    return "lid" in words and "container" not in words


def meant(text: str | None) -> str:
    """The line without brackets that only explain it: "8325 lid (matching lid of the 8325 container)" is
    "8325 lid". "8325 container (container and lid)" and "Container (8325)" stay as they are."""
    said = text or ""
    outside, inside = _BRACKETS.sub(" ", said), words_of(" ".join(_BRACKETS.findall(said)))
    own = words_of(outside)
    says_whose = frozenset({"container"}) if _lid_not_container(own) else frozenset()
    explained = own and own <= inside <= own | says_whose
    return outside if explained and _NUMBER.search(outside) else said


# ---------------------------------------------------------------- the words of a line against one item
@dataclass(frozen=True, slots=True)
class _Said:
    """A line taken apart: its words, single letters ("83120 L" is another container than "83120"), the
    numbers that say which one it is (`sizes`: those that can be nothing else), and a weight that may be the
    roll's or how much they want."""

    words: frozenset[str]
    letters: frozenset[str]
    numbers: frozenset[Decimal]
    sizes: frozenset[Decimal]
    weights: frozenset[Decimal]
    bare: bool  # a number and nothing else

    @classmethod
    def of(cls, text: str | None) -> _Said:
        said = _COUNT.sub(" ", _NUMBER_SIGN.sub(" ", (text or "").casefold()))
        weights = frozenset(Decimal(n) for n in _WEIGHT.findall(said))
        said = _WEIGHT.sub(" ", said)
        letters = frozenset(_LETTER.findall(said)) - {"a", "x"}
        sizes = frozenset(Decimal(n) for found in _SIZE.findall(said) for n in found if n)
        bare = not any(c.isalpha() for c in said)
        return cls(words_of(said), letters, _numbers(said), sizes, weights, bare)

    def must_have(self, sold: Collection[Decimal]) -> frozenset[Decimal]:
        """The numbers a name has to have: the sizes, the model numbers, and those we have in a name
        (`sold`). Another one is how many they want ("50 aluminium trays")."""
        return self.sizes | {n for n in self.numbers if n in sold or n >= _MODEL_FROM}


@dataclass(frozen=True, slots=True)
class _Shelf:
    """What we sell and what the website shows, read once for a line."""

    items: Sequence[Product]
    pages: Mapping[str, WebsiteProduct]
    numbers: frozenset[Decimal]  # every number of a name: 45 (cm), 750 (ml), 8325

    def page_of(self, product: Product) -> WebsiteProduct | None:
        return self.pages.get((product.website_id or product.sku).casefold())

    def items_of(self, page: WebsiteProduct) -> list[Product]:
        return [p for p in self.items if (p.website_id or "").casefold() == page.cms_id.casefold()]


async def _shelf(session: AsyncSession) -> _Shelf:
    stmt = select(Product).where(Product.sellable, Product.is_active, Product.deleted_at.is_(None))
    items = (await session.execute(stmt)).scalars().all()
    pages = {w.cms_id.casefold(): w for w in (await session.execute(select(WebsiteProduct))).scalars()}
    named = (*(p.name for p in items), *(t for w in pages.values() for t in (w.name, w.ref)))
    return _Shelf(items, pages, _numbers(*named))


def _fits(said: _Said, product: Product, shelf: _Shelf) -> bool:
    """The words name this item. A lid needs its word, and a container never covers a lid they name; a pot has
    its lid in the website's name alone."""
    page, own = shelf.page_of(product), words_of(product.name)
    if ("lid" in own) != ("lid" in said.words) and ("lid" in own or "container" in own):
        return False
    if _lid_not_container(own) and "container" in said.words:  # both of them are asked for
        return False
    texts = [product.name, product.brand]
    if page is not None:
        texts += [page.name, page.ref, "retail" if page.range == _RETAIL else None]
    whole = " ".join(t for t in texts if t).casefold()
    known = said.words <= words_of(whole) and said.letters <= frozenset(_LETTER.findall(whole))
    return known and bool(said.words & own) and said.must_have(shelf.numbers) <= _numbers(whole)


async def _one_of(
    session: AsyncSession, said: _Said, items: Sequence[Product], shelf: _Shelf
) -> Product | None:
    """The one item the words fit; of several packings the one whose weight they say ("the 2 kg roll"); one
    item in several brands counts as one."""
    fits = [p for p in items if _fits(said, p, shelf)]
    if len(fits) > 1 and said.weights:
        packs = {p.id: pack[0] for p in fits if (pack := pack_of(p.erp_packing)) and pack[1] == "kg"}
        fits = [p for p in fits if packs.get(p.id) in said.weights] or fits
    return fits[0] if len(fits) == 1 else await catalogue.one_item(session, fits)


async def items_of(session: AsyncSession, cms_id: str) -> Sequence[Product]:
    """What a website product is sold as."""
    stmt = select(Product).where(Product.of_website_product(cms_id), Product.sellable, Product.is_active)
    return (await session.execute(stmt)).scalars().all()


async def item_named(session: AsyncSession, cms_id: str, text: str | None) -> Product | None:
    """The one item of this website product that the words name."""
    said = _Said.of(meant(text))
    if not said.words:
        return None
    return await _one_of(session, said, await items_of(session, cms_id), await _shelf(session))


async def still_fits(session: AsyncSession, product: Product, text: str | None) -> bool:
    """The item a line has already is one the words may mean."""
    said = _Said.of(meant(text))
    return not said.words or _fits(said, product, await _shelf(session))


async def from_words(session: AsyncSession, text: str | None) -> tuple[Product | None, WebsiteProduct | None]:
    """(item, website product) of a line said in words: "8325 container" by the model number, a reference of
    our website; "30 cm foil njm" by all of its words and sizes. (None, None) when a word is unknown there."""
    said, shelf = _Said.of(meant(text)), await _shelf(session)
    models = set(_MODEL_NO.findall(_COUNT.sub(" ", meant(text).casefold())))
    page = _of_reference(shelf, models.pop(), said) if len(models) == 1 else None
    items = shelf.items_of(page) if page is not None else []
    if said.bare:  # "14082": there is one item of it
        return (items[0] if len(items) == 1 else None), page
    item = await _one_of(session, said, items, shelf) if said.words else None
    item = item or await _of_all(session, said, shelf)
    if item is not None:
        return item, shelf.page_of(item)
    if page is None or not said.words <= _names_there(page, items):
        return None, None
    return None, page


def _names_there(page: WebsiteProduct | None, items: Sequence[Product]) -> frozenset[str]:
    names = words_of(page.name if page is not None else None)
    return names.union(*(words_of(p.name) | words_of(p.brand) for p in items))


def _of_reference(shelf: _Shelf, number: str, said: _Said) -> WebsiteProduct | None:
    """The product our website shows under this number. Its retail pack only when they ask for retail: the
    trade 8389 comes as E, R and LS, and "8389 container" was taken for the retail set of ten."""
    found = [w for w in shelf.pages.values() if (w.ref or "").casefold() == number]
    kinds = ("trade", _RETAIL) if "retail" in said.words else ("trade",)
    return next((w for kind in kinds for w in sorted(found, key=lambda w: w.cms_id) if w.range == kind), None)


async def _of_all(session: AsyncSession, said: _Said, shelf: _Shelf) -> Product | None:
    """The one thing we sell that the line names. Nothing when the words fit another product of the website as
    well ("30 cm foil": the standard one or the Blue Line?), and never a retail pack nobody asked for."""
    if not said.words or (len(said.words) == 1 and not any(n >= _MODEL_FROM for n in said.numbers)):
        return None  # "foil", "lid"

    def asked_for(page: WebsiteProduct | None) -> bool:
        return page is None or page.range != _RETAIL or "retail" in said.words

    items = [p for p in shelf.items if asked_for(shelf.page_of(p))]
    if (item := await _one_of(session, said, items, shelf)) is None:
        return None
    shown = {page.cms_id for p in items if (page := shelf.page_of(p)) is not None}
    for page in shelf.pages.values():
        named = said.words <= words_of(f"{page.name} {page.ref}")
        sized = said.must_have(shelf.numbers) <= _numbers(page.name, page.ref)
        if page.cms_id not in shown and asked_for(page) and named and sized:
            return None
    return item


# ---------------------------------------------------------------- what the AI picked, and how the line reads
async def another_one(session: AsyncSession, product: Product, text: str | None) -> Product | None:
    """The sibling the line's words name when they name nothing of the picked item: the lid was picked for
    "8325 takeaway container". None: the pick may be right."""
    website, words = product.website_id, words_of(meant(text))
    if website is None or not words or words & words_of(product.name):
        return None
    fits = [p for p in await items_of(session, website) if words & words_of(p.name)]
    return fits[0] if fits else None


def not_it(product: Product, text: str | None) -> bool:
    """The line is a lid and the item a container, or the other way round: the website's 8576 has only its
    container linked, and "8576 lid" was saved as that container."""
    said, own = words_of(meant(text)), words_of(product.name)
    if "container" in own and "lid" not in own:
        return _lid_not_container(said)
    return _lid_not_container(own) and "container" in said and "lid" not in said


async def says_more(session: AsyncSession, product: Product, text: str | None) -> bool:
    """The line names another item too: "Aluminium Container & Lid (8325)", the website's name for both, on a
    line that is the container alone. The buyer read it as a container with its lid. A line with a word that
    is not ours ("with my logo") keeps the buyer's words."""
    if (website := product.website_id) is None:
        return False
    items = await items_of(session, website)
    others = [words_of(p.name) for p in items if p.id != product.id]
    said = words_of(text)
    more = (said - words_of(product.name) - words_of(product.brand)) & frozenset[str]().union(*others)
    page = await session.get(WebsiteProduct, website)
    return bool(more) and said - _LINKING <= _names_there(page, items)


# ---------------------------------------------------------------- a container and its lid
def is_lid(product: Product) -> bool:
    return _lid_not_container(words_of(product.name))  # a retail "CONTAINER / LID" is a set


def together(one: Product, other: Product) -> bool:
    """A container and its lid: two items of one website product, or of one model number (the lid of our 8576
    fits the 8582 too, so no page has it)."""
    if is_lid(one) == is_lid(other):
        return False
    container = other if is_lid(one) else one
    if "container" not in words_of(container.name):
        return False
    page = one.website_id is not None and one.website_id == other.website_id
    return page or bool(_models(one.name) & _models(other.name))


def same_half(one: str | None, other: str | None, *, lid: bool) -> bool:
    """Two texts for one line, when the AI saves the other half of a product beside it (`lid`: one of the two
    lines is known to be the lid)."""
    a, b = (one or "").strip().casefold(), (other or "").strip().casefold()
    if a and a == b:
        return True
    words, theirs = words_of(meant(a)), words_of(meant(b))
    return bool(words) and (words == theirs or (lid and _lid_not_container(words | theirs)))


async def left_over(
    session: AsyncSession, cms_id: str, taken: Collection[object], text: str | None
) -> Product | None:
    """The one item of a website product that has no line yet, for the line that says `text`: the lid has a
    line of its own, so "Aluminium Container & Lid (8325)" is the container. None when several are left, or
    when the line says something else or more than our names do ("8325 container with my logo")."""
    items = await items_of(session, cms_id)
    left = [p for p in items if p.id not in taken]
    halves = any(p.id in taken and any(together(p, q) for q in left) for p in items)
    item = left[0] if len(left) == 1 else await catalogue.one_item(session, left)
    if item is None or not halves or not_it(item, text):
        return None
    words = words_of(meant(text))
    page = await session.get(WebsiteProduct, cms_id)
    readable = bool(words) or not any(c.isalpha() for c in text or "")  # not a wish in Arabic letters
    return item if readable and words - _LINKING <= _names_there(page, items) else None
