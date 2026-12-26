"""D57 layer 1: the instant resolver. No model, well under 50 ms: when a visitor writes a product number,
the page opens that product at once, while the agent is still writing its answer. The website runs the same
rule on its side (layer 0) from the same manifest and the same test vectors
(`docs/handoff/vectors/site-nav.json`).

#379 (26 Dec, Hamthan's pick): **only product numbers move the page instantly.** Everything else ("show me
foil", "where are your certificates", the factory film) is the agent's to understand; it moves the page with
its own site tools a little later (layer 2). Before, words inside a sentence moved it too: "about my other
order" opened the About page in the middle of an enquiry. A wrong move is worse than a late one.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from kx.agents.site.actions import resolve_action
from kx.agents.site.models import ShowFamily, ShowProduct, SiteAction, SiteContext
from kx.core.contracts import ManifestProduct, SiteManifest

_SELF_WORDS: Final = ("self range", "retail", "pack of", "packet", "تجزئة", "عبوة")
_TRADE_WORDS: Final = ("trade", "carton", "bulk", "wholesale", "كرتون", "جملة")
# a product number ("8325", "AC-1") and the one or two letters that may end it ("8389 LS", "83185-N")
_CODE: Final = re.compile(
    r"(?<![\w-])([a-z]{1,4}-?\d{1,6}|\d{3,6})(?:[\s-]?([a-z]{1,2}))?(?![\w-])", re.IGNORECASE
)
# some references are only a size ("500 cc", "30 cm"): never read as a product number
_SIZE: Final = re.compile(r"\d+\s*(?:cc|cm|mm|ml|kg)")
_CONTACT_DETAILS: Final = re.compile(r"@|\+?\d[\d\s().-]{6,}\d")  # an email or a phone number


@dataclass(frozen=True, slots=True)
class Match:
    action: SiteAction
    why: str


def normalise(text: str) -> str:
    """Lower case, no diacritics or tatweel, one Arabic alef / ya / ta marbuta form, single spaces."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")  # Arabic harakat and other marks
    t = t.replace("ـ", "")
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", t)).strip()


def _has(text: str, phrase: str) -> bool:
    p = normalise(phrase)
    if p.isascii():
        return re.search(rf"(?<!\w){re.escape(p)}(?:s|es)?(?!\w)", text) is not None
    return p in text  # Arabic: no reliable word boundaries


def _key(reference: str) -> str:
    return re.sub(r"[\s-]", "", reference.lower())


def _numbers(p: ManifestProduct) -> tuple[set[str], set[str]]:
    """What a buyer may call this product: its full references ("8389ls") and the number they begin with
    ("8389")."""
    names = [n for n in (p.ref, p.id, p.catalogue_code) if n and not _SIZE.fullmatch(n.lower())]
    starts = [m.group(1) for n in names if (m := _CODE.fullmatch(n.lower())) is not None]
    return {_key(n) for n in names}, {_key(n) for n in starts}


def _products_by_code(manifest: SiteManifest, text: str) -> list[ManifestProduct]:
    """The full reference counts first: "8389 LS" is that one product (#380: it opened the retail pack called
    "8389"). A number several references begin with ("8389") means all of them: the agent asks which."""
    numbers = [(p, *_numbers(p)) for p in manifest.products]
    found: dict[str, ManifestProduct] = {}
    for m in _CODE.finditer(text):
        code, full = _key(m.group(1)), _key(m.group(0))
        hits = [p for p, whole, _ in numbers if full in whole] if m.group(2) else []
        hits = hits or [p for p, whole, starts in numbers if code in whole | starts]
        found |= {p.id: p for p in hits}
    return list(found.values())


def _narrow(found: list[ManifestProduct], text: str, context: SiteContext | None) -> list[ManifestProduct]:
    """Two products can share a reference (the trade carton AC-2 and the self-range pack ARF-8342)."""
    if len(found) <= 1:
        return found
    wants_self = any(_has(text, w) for w in _SELF_WORDS)
    wants_trade = any(_has(text, w) for w in _TRADE_WORDS)
    by_range = found
    if wants_self != wants_trade:  # only when the visitor said which one
        by_range = [p for p in found if (p.range == "self") == wants_self]
        if len(by_range) == 1:
            return by_range
    if context and context.family:
        in_family = [p for p in (by_range or found) if p.family == context.family]
        if len(in_family) == 1:
            return in_family
    return by_range or found


def instant_actions(text: str, manifest: SiteManifest, context: SiteContext | None = None) -> list[Match]:
    """At most one action, for a product number in the visitor's words (empty = leave it to the agent). A
    message with a phone number or an email is the visitor answering a question, never a request to move."""
    if _CONTACT_DETAILS.search(text):
        return []
    t = normalise(text)
    found = _narrow(_products_by_code(manifest, t), t, context)
    if len(found) == 1:
        return _done(
            ShowProduct(product_id=found[0].id, layer="instant"), manifest, context, "product number"
        )
    if found and len({p.family for p in found}) == 1:  # several products share it: the agent asks which
        return _done(ShowFamily(family=found[0].family, layer="instant"), manifest, context, "shared number")
    return []


def _done(action: SiteAction, manifest: SiteManifest, context: SiteContext | None, why: str) -> list[Match]:
    resolved = resolve_action(action, manifest, context)
    return [Match(resolved, why)] if resolved is not None else []
