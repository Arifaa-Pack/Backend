"""WP-H3 (15 Dec): the next question when the AI cannot write one itself.

Live website test, 15 Dec (Hamthan): every model failed for a moment and the buyer read "Let me check with our
sales team." and nothing more, again and again; "there must always be a follow-up question, relevant to the
conversation". When no model can answer, nothing can write that question, so it comes from the deal: the
first thing the quotation still needs, in the order a salesperson asks it (product, quantity, a way to reach
the buyer, on the website where the quotation should go, the delivery place), else an offer to help further.
Fixed, editable texts (`kx.core.texts` "ai.next_*"): no model, no price, nothing to guard.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from kx.agents.roles.registry import Phrase, PromptStore
from kx.agents.site.models import ShowProduct, SiteAction, SiteContext
from kx.core.contracts import (
    ContactPatch,
    ContactView,
    DealContext,
    DealStage,
    RequirementView,
    SiteManifest,
)
from kx.core.identity import recipient_hash

WEBSITE_CHANNELS: Final = frozenset({"web_chat", "web_voice"})
_BEFORE_QUOTE: Final = frozenset({DealStage.NEW, DealStage.QUALIFIED})


def channel_chosen(deal: DealContext) -> bool:
    """The buyer told us where they want to hear from us (WhatsApp, email or Telegram), and we have that
    address. On the website nothing may be promised ("our team will send it to you") before this."""
    where = deal.contact.preferred_channel
    if where == "whatsapp":
        return deal.contact.has_phone
    if where == "email":
        return deal.contact.has_email
    return where == "telegram"


def _product(r: RequirementView) -> str | None:
    return r.product_text or r.product_sku


def next_question(
    deal: DealContext, channel: str, prompts: PromptStore, language: str, topic: str | None = None
) -> str:
    """One short question for the most useful thing still missing. `topic`: the product the visitor is
    looking at (or the AI just showed) when none is saved on the deal yet, so the question fits the chat."""
    lines = deal.requirements
    named = next((p for r in lines if (p := _product(r))), None) or topic
    if deal.stage in _BEFORE_QUOTE:
        if named is None:
            return prompts.phrase(Phrase.NEXT_PRODUCT, language)
        unsized = next((r for r in lines if r.quantity is None and r.units is None and _product(r)), None)
        if unsized is not None or not lines:  # not lines: only the topic is known
            what = _product(unsized) if unsized is not None else named
            return prompts.phrase(Phrase.NEXT_QUANTITY, language).format(product=what)
        if not (deal.contact.has_phone or deal.contact.has_email):
            return prompts.phrase(Phrase.NEXT_CONTACT, language)
        if channel in WEBSITE_CHANNELS and not channel_chosen(deal):
            return prompts.phrase(Phrase.NEXT_CHANNEL, language)
        if not any(r.delivery_country or r.delivery_city for r in lines):
            return prompts.phrase(Phrase.NEXT_DELIVERY, language)
    if named is not None:
        return prompts.phrase(Phrase.NEXT_MORE, language).format(product=named)
    return prompts.phrase(Phrase.NEXT_MORE_GENERAL, language)


def with_next_question(
    line: str,
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    *,
    topic: str | None = None,
) -> str:
    """A fixed line, then the next question: the chat never stops on the fixed line."""
    return f"{line.rstrip()} {next_question(deal, channel, prompts, language, topic)}"


def topic_of(
    manifest: SiteManifest | None, site: SiteContext | None, shown: Sequence[SiteAction]
) -> str | None:
    """The product the AI showed this turn, else the one the visitor has open: "Aluminium Foil (30 cm)"."""
    if manifest is None:
        return None
    pid = next((a.product_id for a in reversed(shown) if isinstance(a, ShowProduct)), None)
    if pid is None and site is not None:
        pid = site.product_id or site.quick_view_id
    product = next((p for p in manifest.products if p.id == pid), None) if pid else None
    if product is None:
        return None
    return product.name if product.ref in product.name else f"{product.name} ({product.ref})"


# WP-H2 (live website test, 15 Dec): the model, refused twice by request_quote, saved "email" and an email
# opt-in itself for a visitor who had only typed their addresses. A channel counts only when the visitor names
# it; an address they type is not a choice (so it is removed before the words are read).
_EMAIL_ADDRESS: Final = re.compile(r"\S+@\S+")
# "my email is ...", "my WhatsApp number: ..." give an address, they choose nothing
_GIVING_AN_ADDRESS: Final = re.compile(
    r"\b(?:my|our|the)\s+(?:e-?\s?mail|mail|whats\s?app|telegram|phone|mobile)"
    r"(?:\s+(?:address|id|number|no\.?|username))?\s*(?:is|:|=)",
    re.IGNORECASE,
)
CHANNEL_WORDS: Final[dict[str, re.Pattern[str]]] = {
    "whatsapp": re.compile(r"whats\s?app|\bwa\b|واتس|واتساب|व्हाट्सएप|வாட்ஸ்அப்", re.IGNORECASE),
    "email": re.compile(
        r"e-?\s?mail|\bmail\b|\bgmail\b|بريد|ايميل|إيميل|ईमेल|மின்னஞ்சல்|邮件|邮箱", re.IGNORECASE
    ),
    "telegram": re.compile(r"tele\s?gram|\btg\b|تيليجرام|تلغرام|تليجرام", re.IGNORECASE),
    "phone": re.compile(r"\bcall\b|phone call|ring me|اتصل|اتصال", re.IGNORECASE),
}


def said_channels(text: str) -> frozenset[str]:
    """The channels the visitor's own words name ("send it by email", "on WhatsApp please")."""
    words = _GIVING_AN_ADDRESS.sub(" ", _EMAIL_ADDRESS.sub(" ", text))
    return frozenset(c for c, pattern in CHANNEL_WORDS.items() if pattern.search(words))


def only_what_was_said(contact: ContactPatch, buyer_words: str) -> tuple[ContactPatch, list[str]]:
    """The website contact patch without a preferred channel or an opt-in the visitor did not name, and what
    was dropped (D59: consent is the visitor's own yes, never the model's guess)."""
    said = said_channels(buyer_words)
    update: dict[str, object] = {}
    if contact.preferred_channel is not None and contact.preferred_channel not in said:
        update["preferred_channel"] = None
    if contact.whatsapp_opt_in and "whatsapp" not in said:
        update["whatsapp_opt_in"] = None
    if contact.email_opt_in and "email" not in said:
        update["email_opt_in"] = None
    return (contact.model_copy(update=update) if update else contact), sorted(update)


def stored(contact: ContactView, kind: str, value: str) -> bool:
    """The CRM holds exactly this email / phone now (a hash, the AI never sees the stored address)."""
    ref = contact.email_ref if kind == "email" else contact.phone_ref
    try:
        return ref is not None and ref == recipient_hash("email" if kind == "email" else "phone", value)
    except ValueError:
        return False
