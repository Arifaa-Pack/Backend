"""WP-H3 (15 Dec): the next question when the AI cannot write one itself.

Live website test, 15 Dec (Hamthan): every model failed for a moment and the buyer read "Let me check with our
sales team." and nothing more, again and again; "there must always be a follow-up question, relevant to the
conversation". When no model can answer, nothing can write that question, so it comes from the deal: the
first thing the quotation still needs, in the order a salesperson asks it (#184, 15 Dec, and 27 Dec: product
and quantity; what they use it for; the name once; where the quotation should go and that address; the
delivery place; then, once and optional, the needed-by date #238 and collect-or-deliver #322; on WhatsApp and
Telegram a missing email once after the Requirement Summary #298), else a suggestion of a product that goes
with it. A detail the conversation already asked is skipped (#183: asked at most once). Fixed, editable texts
(`kx.core.texts` "ai.next_*"): no model, no price, nothing to guard.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from difflib import SequenceMatcher
from typing import Final, NamedTuple

from kx.agents.roles.registry import Phrase, PromptStore
from kx.agents.runtime.context import LinkDetail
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
from kx.core.visible_text import EMOJI

WEBSITE_CHANNELS: Final = frozenset({"web_chat", "web_voice"})
BEFORE_QUOTE: Final = frozenset({DealStage.NEW, DealStage.QUALIFIED})
# #183: details the AI may ask again on the website while still unknown (the quotation cannot go anywhere
# without a channel); every other detail, and on a chat the channel too (19 Dec: the chat itself still
# reaches the buyer), is asked at most once in a conversation
REPEATABLE: Final = frozenset({"channel"})
# #298: on these channels a missing email is asked once, after the Requirement Summary was sent
_EMAIL_LATER: Final = frozenset({"whatsapp", "telegram"})


# ------------------------------------------------------------ #375 (26 Dec): never the same question twice
QUESTION_MARKS: Final = ("?", "\u061f", "\uff1f")
SENTENCE_END: Final = re.compile(r"(?<=[.!?\u061f\u3002\uff1f\u0964])\s+|\n+")
LATELY: Final = 3  # our last replies whose questions are not asked again
ALIKE: Final = 0.6  # two of our questions share so many words that the second one repeats the first
_WORDS: Final = re.compile(r"\w+")
_NO_SPACES: Final = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")  # a script without spaces: letter by letter


def without_last_emojis(text: str) -> str:
    """The text without the emojis at its end. Live check, 27 Dec: "Is this your email? \U0001f60a" was no
    question for the checks below, so the contact check came after it as a second question."""
    out = text.rstrip()
    while (last := next((m for m in EMOJI.finditer(out) if m.end() == len(out)), None)) is not None:
        out = out[: last.start()].rstrip()
    return out


def asks_to_confirm(reply: str, question: str, value: str | None) -> bool:
    """The reply asks the buyer to confirm this email or number: our fixed question, or the AI's own words
    with the value itself in a closing question."""
    text = reply.lower()
    if question.lower() in text:
        return True
    return bool(value) and str(value).lower() in text and without_last_emojis(reply).endswith(QUESTION_MARKS)


def questions_in(text: str) -> list[str]:
    """The question sentences of one of our own messages."""
    pieces = (without_last_emojis(p.strip()) for p in SENTENCE_END.split(text))
    return [p for p in pieces if p.endswith(QUESTION_MARKS)]


def lately_asked(said: Sequence[str]) -> tuple[str, ...]:
    """What our last replies in this conversation asked (`said`: our own messages, oldest first)."""
    return tuple(q for text in said[-LATELY:] for q in questions_in(text))


def _words(question: str) -> list[str]:
    out: list[str] = []
    for word in _WORDS.findall(question.casefold()):
        out.extend(word if _NO_SPACES.search(word) else [word])
    return out


def likeness(one: str, other: str) -> float:
    """0 to 1: how many words two of our questions share. A check on the AI's own replies in any language
    (#304), never on the buyer's words."""
    a, b = _words(one), _words(other)
    if not a or not b:
        return 0.0
    shared = 2 * len(set(a) & set(b)) / (len(set(a)) + len(set(b)))
    return max(shared, SequenceMatcher(None, a, b, autojunk=False).ratio())


def new_question(questions: Sequence[str], lately: Sequence[str]) -> str | None:
    """The first question our last replies did not ask; None when each one was."""
    return next((q for q in questions if all(likeness(q, said) < ALIKE for said in lately)), None)


# our own questions that offered a channel, in any words (a check on our replies, never the buyer's words)
_CHANNEL_NAMES: Final = (
    re.compile(r"whats\s?app|واتساب", re.IGNORECASE),
    re.compile(r"e-?mail|البريد", re.IGNORECASE),
    re.compile(r"telegram|تيليجرام|تلغرام", re.IGNORECASE),
)


def channel_asked(said: Sequence[str]) -> bool:
    """We already asked this buyer how they want to be reached (a question naming two channels)."""
    return any(sum(1 for c in _CHANNEL_NAMES if c.search(q)) > 1 for text in said for q in questions_in(text))


def channel_chosen(deal: DealContext) -> bool:
    """The buyer told us where they want to hear from us (WhatsApp, email or Telegram), and we have that
    address. On the website nothing may be promised ("our team will send it to you") before this."""
    where = deal.contact.preferred_channel
    if where == "whatsapp":
        return deal.contact.has_phone
    if where == "email":
        return deal.contact.has_email
    return where == "telegram"


class Topic(NamedTuple):
    """The product the visitor is looking at (or the AI just showed), before one is saved on the deal."""

    name: str
    by_weight: bool = False


_FOIL: Final = "foil"  # the site map's own family (and the start of its product ids): sold in kg (27 Dec)


def _product(r: RequirementView) -> str | None:
    return r.product_text or r.product_sku


def by_weight(r: RequirementView) -> bool:
    """27 Dec (Hamthan): foil is counted in kg only, also before its item is matched."""
    return r.unit == "kg" or str(r.spec.get("website_product") or "").startswith(_FOIL)


def missing_for_link(deal: DealContext) -> tuple[LinkDetail, ...]:
    """28 Dec (Hamthan, fix.md 25): who is moving to Telegram: the buyer's name, and a phone number or an
    email. A website chat on a saved buyer's enquiry has them on record and is never asked."""
    contact = deal.contact
    if contact.guest:
        return ()
    have: tuple[tuple[LinkDetail, bool], ...] = (
        ("name", bool(contact.name)),
        ("contact", contact.has_phone or contact.has_email),
    )
    return tuple(what for what, known in have if not known)


def ask_before_link(deal: DealContext, asked: Sequence[str]) -> tuple[LinkDetail, ...]:
    """What to ask for before the link goes out now; empty: give the link. Strongly recommended, never a
    block: everything missing is asked for once, and the rest once more when only a part of it came. `asked`:
    what was missing each time we asked ("name,contact"), from the chat history, never the AI's word for it
    (it said "already asked" to a visitor nobody had asked)."""
    missing = missing_for_link(deal)
    if len(asked) > 1 or (asked and len(missing) >= len(asked[0].split(","))):
        return ()
    return missing


LINK_QUESTIONS: Final[dict[tuple[LinkDetail, ...], Phrase]] = {
    ("name", "contact"): Phrase.LINK_DETAILS,
    ("contact",): Phrase.LINK_DETAILS_CONTACT,
    ("name",): Phrase.LINK_DETAILS_NAME,
}


def summary_sent(deal: DealContext) -> bool:
    """#298: the Requirement Summary goes out when the deal is qualified, so any stage after NEW has it."""
    return deal.stage is not DealStage.NEW


def known_details(deal: DealContext, channel: str) -> frozenset[str]:
    """#183 (15 Dec): what the buyer's record already has, on any channel, plus the address of the channel in
    use (never the WhatsApp number on WhatsApp, never the email on email). Kinds as `kx.agents.guard.asks`.
    A phone in doubt (§8.2: a landline, an invalid number, a summary that did not arrive) is not "known":
    the AI must be able to ask about it, and to offer email instead."""
    c, lines = deal.contact, deal.requirements
    doubt = c.phone_kind in ("landline", "invalid") or c.phone_status == "not_reached"
    have = {
        "name": bool(c.name),
        "phone": (c.has_phone or channel == "whatsapp") and not doubt,
        "email": (c.has_email or channel == "email") and not doubt,
        "company": bool(c.company),
        "delivery": any(r.delivery_country or r.delivery_city for r in lines),
        "needed_by": any(r.needed_by for r in lines),
        "transport": any(r.delivery_terms for r in lines),
        "channel": channel_chosen(deal),  # 19 Dec: on every channel, once the buyer said it
    }
    return frozenset(kind for kind, on in have.items() if on)


def _address_question(deal: DealContext) -> tuple[str, Phrase] | None:
    """#184: first where the quotation should go (19 Dec: on every channel), then that channel's address."""
    c = deal.contact
    if c.preferred_channel not in ("whatsapp", "email", "telegram"):
        return "channel", Phrase.NEXT_CHANNEL
    if c.preferred_channel == "whatsapp" and not c.has_phone:
        return "phone", Phrase.NEXT_WHATSAPP
    if c.preferred_channel == "email" and not c.has_email:
        return "email", Phrase.NEXT_EMAIL
    return None


def _email_for_documents(deal: DealContext, channel: str) -> tuple[str, Phrase] | None:
    """#298 (16 Dec): on WhatsApp and Telegram, a missing email, once the Requirement Summary was sent."""
    if channel in _EMAIL_LATER and not deal.contact.has_email and summary_sent(deal):
        return "email", Phrase.NEXT_EMAIL_DOCUMENTS
    return None


def _missing(deal: DealContext, channel: str) -> list[tuple[str, Phrase] | None]:
    """The details still missing before the quotation, in the order of #184 (27 Dec: the name before the phone
    or email) / #238 / #322 / #298."""
    lines = deal.requirements
    return [
        None if deal.contact.name else ("name", Phrase.NEXT_NAME),
        _address_question(deal),  # 19 Dec: asked on every channel, never taken from a link tap
        None
        if any(r.delivery_country or r.delivery_city for r in lines)
        else ("delivery", Phrase.NEXT_DELIVERY),
        None if any(r.needed_by for r in lines) else ("needed_by", Phrase.NEXT_NEEDED_BY),
        None if any(r.delivery_terms for r in lines) else ("transport", Phrase.NEXT_TRANSPORT),
        _email_for_documents(deal, channel),
    ]


# #183: the fixed question for each detail; a detail counts as asked once its question is in an earlier reply
DETAIL_QUESTIONS: Final[tuple[tuple[str, Phrase], ...]] = (
    ("channel", Phrase.NEXT_CHANNEL),
    ("phone", Phrase.NEXT_WHATSAPP),
    ("email", Phrase.NEXT_EMAIL),
    ("email", Phrase.NEXT_EMAIL_DOCUMENTS),
    ("name", Phrase.NEXT_NAME),
    ("delivery", Phrase.NEXT_DELIVERY),
    ("needed_by", Phrase.NEXT_NEEDED_BY),
    ("transport", Phrase.NEXT_TRANSPORT),
    ("use", Phrase.NEXT_USE),
)


def asked_details(said: Sequence[str], prompts: PromptStore, language: str) -> frozenset[str]:
    """#183 / #298 (15-16 Dec): the details this conversation already asked with their fixed question, read
    from our own earlier replies (never the buyer's words), so the fallback question never asks twice."""
    asked: set[str] = set()
    for kind, phrase in DETAIL_QUESTIONS:
        # {product} stands for whatever the buyer called it
        parts = prompts.phrase(phrase, language).split("{product}")
        if any(all(part in text for part in parts) for text in said):
            asked.add(kind)
    return frozenset(asked)


def _unasked(
    candidates: Sequence[tuple[str, Phrase] | None], asked: Collection[str], channel: str
) -> list[Phrase]:
    once = frozenset(asked) - (REPEATABLE if channel in WEBSITE_CHANNELS else frozenset())
    return [c[1] for c in candidates if c is not None and c[0] not in once]


def open_questions(
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    topic: Topic | None = None,
    *,
    asked: Collection[str] = frozenset(),
) -> list[str]:
    """Every fixed question that makes sense now, the most useful first (never empty). #375 (26 Dec): when the
    first was asked a moment ago the next one is taken, so "which product, how many units?" no longer ends
    every reply."""
    lines = deal.requirements
    named = _named(deal, topic)
    more = more_question(deal, prompts, language, topic)
    # 27 Dec (Hamthan): the buyer's use, asked once, so the AI can recommend; then what goes with the product
    known = named is None or any(r.application for r in lines)
    use = None if known else ("use", Phrase.NEXT_USE)
    if deal.stage not in BEFORE_QUOTE:
        later = _unasked([_email_for_documents(deal, channel), use], asked, channel)
        return [*(prompts.phrase(p, language).format(product=named or "") for p in later), more]
    if named is None:
        return [prompts.phrase(Phrase.NEXT_PRODUCT, language), more]
    still = _unasked([use, *_missing(deal, channel)], asked, channel)
    details = [prompts.phrase(p, language).format(product=named) for p in still]
    unsized = next((r for r in lines if r.quantity is None and r.units is None and _product(r)), None)
    if unsized is not None or not lines:  # not lines: only the topic is known
        what = _product(unsized) if unsized is not None else named
        weighed = by_weight(unsized) if unsized is not None else topic is not None and topic.by_weight
        count = Phrase.NEXT_QUANTITY_KG if weighed else Phrase.NEXT_QUANTITY
        details.insert(0, prompts.phrase(count, language).format(product=what))
    return [*details, more]


def _named(deal: DealContext, topic: Topic | None) -> str | None:
    saved = next((p for r in deal.requirements if (p := _product(r))), None)
    return saved or (topic.name if topic is not None else None)


def next_question(
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    topic: Topic | None = None,
    *,
    asked: Collection[str] = frozenset(),
    lately: Sequence[str] = (),
) -> str:
    """One short question for the most useful thing still missing. `topic`: the product the visitor is
    looking at (or the AI just showed) when none is saved on the deal yet, so the question fits the chat.
    `asked`: the details the AI already asked in this conversation (#183: never twice). `lately`: the
    questions of our last replies (#375); when each of ours was among them, the last one (a suggestion)."""
    questions = open_questions(deal, channel, prompts, language, topic, asked=asked)
    return new_question(questions, lately) or questions[-1]


def more_question(deal: DealContext, prompts: PromptStore, language: str, topic: Topic | None = None) -> str:
    """27 Dec: what else the buyer packs or serves, so the AI can suggest a product that goes with this one
    (never an empty "anything else about the product?"); it asks for nothing the deal is missing."""
    if (named := _named(deal, topic)) is not None:
        return prompts.phrase(Phrase.NEXT_MORE, language).format(product=named)
    return prompts.phrase(Phrase.NEXT_MORE_GENERAL, language)


def with_next_question(
    line: str,
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    *,
    topic: Topic | None = None,
    asked: Collection[str] = frozenset(),
    lately: Sequence[str] = (),
) -> str:
    """A fixed line, then the next question: the chat never stops on the fixed line."""
    question = next_question(deal, channel, prompts, language, topic, asked=asked, lately=lately)
    return f"{line.rstrip()} {question}"


def topic_of(
    manifest: SiteManifest | None, site: SiteContext | None, shown: Sequence[SiteAction]
) -> Topic | None:
    """The product the AI showed this turn, else the one the visitor has open: "Aluminium Foil (30 cm)"."""
    if manifest is None:
        return None
    pid = next((a.product_id for a in reversed(shown) if isinstance(a, ShowProduct)), None)
    if pid is None and site is not None:
        pid = site.product_id or site.quick_view_id
    product = next((p for p in manifest.products if p.id == pid), None) if pid else None
    if product is None:
        return None
    name = product.name if product.ref in product.name else f"{product.name} ({product.ref})"
    return Topic(name, by_weight=product.family == _FOIL)


def with_buyer_words(contact: ContactPatch, buyer_words: str) -> ContactPatch:
    """#306 / #177 (16 Dec, Hamthan): the AI reads the buyer's choice of channel itself, with negation and
    context ("I don't use WhatsApp" chooses nothing); no word list decides it. When the patch carries a choice
    or an opt-in, the buyer's own message goes with it, word for word, as the consent proof the CRM keeps
    (with the channel it was said on and the time); never the model's paraphrase."""
    chose = contact.preferred_channel is not None or contact.whatsapp_opt_in or contact.email_opt_in
    words = buyer_words.strip()
    if not chose or not words:
        return contact
    return contact.model_copy(update={"consent_wording": words[:500]})


def only_what_was_said(contact: ContactPatch, buyer_words: str) -> tuple[ContactPatch, list[str]]:
    """Kept for `set_contact` (tools/service.py): since #306 nothing is dropped any more; the patch carries
    the buyer's own words as the consent proof (`with_buyer_words`). The list of dropped fields is empty."""
    return with_buyer_words(contact, buyer_words), []


def stored(contact: ContactView, kind: str, value: str) -> bool:
    """The CRM holds exactly this email / phone now (a hash, the AI never sees the stored address)."""
    ref = {"email": contact.email_ref, "whatsapp": contact.whatsapp_ref}.get(kind, contact.phone_ref)
    try:
        return ref is not None and ref == recipient_hash("email" if kind == "email" else "phone", value)
    except ValueError:
        return False
