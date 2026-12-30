"""What the AI may ask at the end of a reply: only what the order still needs, else nothing.

28 Dec (Hamthan, fix.md 29): "Ask only for something still missing that the order needs, even if it was asked
before and not answered. If nothing is missing, ask nothing. Never ask about something the buyer didn't
raise." It replaces WP-H3 (15 Dec), a question under every reply: "Do you need all 4 pots on that day, or in
batches?" made no sense to the buyer, who still had not said whether we deliver.

The order needs, in the order a salesperson asks (#184, 27 Dec): the product and its quantity; the buyer's
name; where the quotation goes, and that address (first, once they chose it: fix.md 46), on Telegram a phone
number or an email (45); where to deliver, or that they collect it, in one question (42); by when (#238). On
WhatsApp and Telegram also a missing email, once, after the Requirement Summary (#298). The AI is told what is
open and asks in its own words (`deal_facts`); these fixed, editable texts (`kx.core.texts` "ai.next_*") are
for a reply that forgot it, or when no model can write one: no price, nothing to guard.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence
from difflib import SequenceMatcher
from typing import Final, NamedTuple

from kx.agents.roles.registry import Phrase, PromptStore
from kx.agents.runtime.context import AgentContext, LinkDetail
from kx.agents.site.models import ShowProduct, SiteAction, SiteContext
from kx.core.contact_text import in_country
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
# the order can still change; once it is locked (or closed) it needs nothing from the buyer
OPEN_ORDER: Final = BEFORE_QUOTE | {DealStage.QUOTATION, DealStage.NEGOTIATION}
# #298: on these channels a missing email is asked once, after the Requirement Summary was sent
_EMAIL_LATER: Final = frozenset({"whatsapp", "telegram"})


# ------------------------------------------------------------ #375 (26 Dec): never the same question twice
QUESTION_MARKS: Final = ("?", "\u061f", "\uff1f")
SENTENCE_END: Final = re.compile(  # 29 Dec: no space after a Chinese mark
    r"(?<=[.!?\u061f\u0964])\s+|(?<=[\u3002\uff01\uff1f])(?![\u3002\uff01\uff1f\u201d\u300d\uff09])\s*|\n+"
)
LATELY: Final = 3  # our last replies whose questions are not asked again
ALIKE: Final = 0.6  # two of our questions share so many words that the second one repeats the first
_WORDS: Final = re.compile(r"\w+")
MODEL_NO: Final = re.compile(r"(?<![\d.,])\d{3,}(?![\d.,]*\d)")  # the 8325 of "8325 lid"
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


# "May I have your name?", "What should I call you?", as our texts and the AI ask it. A check on our own
# message: a false alarm only costs one small reading
_ASKS_NAME: Final = re.compile(
    r"\byour (?:full |first |own |good )?name\b|\bcall you\b|\u0627\u0633\u0645\u0643|\u0928\u093e\u092e"
    r"|\u0baa\u0bc6\u0baf\u0bb0\u0bcd|\u59d3\u540d|\u540d\u5b57|\u79f0\u547c|\u0db1\u0db8",
    re.IGNORECASE,
)


def asks_for_name(text: str) -> bool:
    """One of our own messages asks the visitor who they are, in any of our six languages."""
    return _ASKS_NAME.search(text) is not None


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


# our own questions that offered a channel, in any words (a check on our replies, never the buyer's words)
_EMAIL: Final = re.compile(r"e-?mail|البريد", re.IGNORECASE)
_CHANNEL_NAMES: Final = (
    re.compile(r"whats\s?app|واتساب", re.IGNORECASE),
    _EMAIL,
    re.compile(r"telegram|تيليجرام|تلغرام", re.IGNORECASE),
)


def _offers_channels(question: str) -> bool:
    return sum(1 for c in _CHANNEL_NAMES if c.search(question)) > 1


def names_channel(text: str) -> bool:
    """Our own sentence names a channel ("Telegram it is!")."""
    return any(c.search(text) for c in _CHANNEL_NAMES)


def channel_asked(said: Sequence[str]) -> bool:
    """We already asked this buyer how they want to be reached (a question naming two channels)."""
    return any(_offers_channels(q) for text in said for q in questions_in(text))


# the detail one of our own questions asks for, in the AI's words too (#304: a check on our replies). Only for
# speed: a question in other words or another language is read by the FAST model (`runtime/questions.py`)
_ASKS_FOR: Final[tuple[tuple[Phrase, re.Pattern[str]], ...]] = (
    (
        Phrase.NEXT_NEEDED_BY,
        re.compile(
            r"\bby when\b|\bwhen (?:do|would|will) you (?:need|want|like)\b"
            r"|\b(?:by )?(?:what|which) (?:date|day)\b|متى تحتاج",
            re.IGNORECASE,
        ),
    ),
    (
        Phrase.NEXT_DELIVERY,
        re.compile(
            r"\bwhere (?:should|shall|do|would|can|will|to)\b[^?]*\b(?:deliver|ship|go)\b"
            r"|\b(?:which|what) city\b|\b(?:will|would) you (?:like to )?(?:collect|pick)\b"
            r"|إلى أي مدينة|إلى أين نوصل",
            re.IGNORECASE,
        ),
    ),
    (Phrase.NEXT_NAME, re.compile(r"\b(?:have|know|tell me|what(?:'s| is)) your name\b|اسمك", re.IGNORECASE)),
    (
        Phrase.NEXT_CONTACT,
        re.compile(
            r"\b(?:number|phone|mobile)\b[^?]*\bor\b[^?]*\be-?mail\b"
            r"|\be-?mail\b[^?]*\bor\b[^?]*\b(?:number|phone|mobile)\b|رقم هاتفك أو بريدك",
            re.IGNORECASE,
        ),
    ),
    (
        Phrase.NEXT_WHATSAPP,
        re.compile(r"\byour (?:whatsapp |phone |mobile )?number\b|رقم واتساب", re.IGNORECASE),
    ),
    (Phrase.NEXT_EMAIL, _EMAIL),
    (
        Phrase.NEXT_QUANTITY,
        re.compile(
            r"\bhow (?:many|much)\b(?![^?]*\b(?:day|daily|week|weekly|month|monthly|year|usually)\b)"
            r"|\bwhat quantity\b|\bكم (?:وحدة|كيلو)",
            re.IGNORECASE,
        ),
    ),
)
# the phrases that ask for the same detail in another case of it
_SAME_DETAIL: Final[dict[Phrase, Phrase]] = {
    Phrase.NEXT_CITY: Phrase.NEXT_DELIVERY,
    Phrase.NEXT_CITY_IN: Phrase.NEXT_DELIVERY,
    Phrase.NEXT_AJMAN: Phrase.NEXT_DELIVERY,
    Phrase.NEXT_QUANTITY_KG: Phrase.NEXT_QUANTITY,
    Phrase.NEXT_EMAIL_DOCUMENTS: Phrase.NEXT_EMAIL,
}


def detail_of(question: str) -> Phrase | None:
    """What one of our own questions asks for, when its words say it plainly."""
    if _offers_channels(question):
        return Phrase.NEXT_CHANNEL
    return next((phrase for phrase, words in _ASKS_FOR if words.search(question)), None)


def alike(one: str, other: str) -> bool:
    """Both ask for the same thing."""
    detail = detail_of(one)
    return likeness(one, other) >= ALIKE or (detail is not None and detail is detail_of(other))


def twice_running(said: Sequence[str]) -> tuple[str, ...]:
    """What our last two replies both asked: once more right away would press the buyer."""
    if len(said) < 2:
        return ()
    before = questions_in(said[-2])
    return tuple(q for q in questions_in(said[-1]) if any(alike(q, b) for b in before))


def channel_chosen(deal: DealContext) -> bool:
    """The buyer told us where they want to hear from us (WhatsApp, email or Telegram), and we have that
    address. On the website nothing may be promised ("our team will send it to you") before this."""
    where = deal.contact.preferred_channel
    if where == "whatsapp":
        return deal.contact.has_phone
    if where == "email":
        return deal.contact.has_email
    return where == "telegram"


SENT_ON: Final = {"whatsapp": "on WhatsApp", "telegram": "on Telegram", "email": "by email"}


def quote_destination(contact: ContactView, channel: str) -> str:
    """Where the approved quotation will go: the CRM's own answer (`ContactView.quote_channel`, from the rule
    that sends it). Live Telegram test, 3 Dec: the AI told the buyer "by email", then "to your phone", while
    the CRM sent the quotation to Telegram."""
    if contact.guest:  # 28 Dec (fix.md 3): the buyer's own record decides, and this chat never hears it
        return "to them (never say where)"
    where = contact.quote_channel
    if contact.preferred_channel == "telegram" and where != "telegram":
        # 27 Dec (live check: "once, by email" to a buyer who had just chosen Telegram on the website)
        other = SENT_ON.get(where or "")
        return "on Telegram once they open the Telegram link" + (f" (until then {other})" if other else "")
    if where in SENT_ON:
        return "here in this chat" if where == channel else SENT_ON[where]
    return "once we have a way to reach them (ask for a phone number or email)"


# what the CRM still waits for before it moves a deal by itself (`DealContext.missing_fields`), for the AI
_MISSING: Final[dict[str, str]] = {
    "product": "which product",
    "product_details": "the exact catalogue item (yours to match, never the buyer's)",
    "quantity": "the quantity",
    "contact_name": "the buyer's name",
    "preferred_channel": "where the quotation should go",
    "whatsapp_number": "their WhatsApp number",
    "email_address": "their email address",
    "contact_phone_or_email": "a phone number or an email",
    "delivery_place": "where to deliver it, or that they collect it",
    "needed_by": "the delivery date",
}


def missing_words(missing: Collection[str]) -> str:
    return ", ".join(_MISSING.get(m, m.replace("_", " ")) for m in missing)


class Topic(NamedTuple):
    """The product the visitor is looking at (or the AI just showed), before one is saved on the deal."""

    name: str
    by_weight: bool = False


# the site map's families (and the start of their product ids) that are sold in kg: foil (27 Dec), cling film
_BY_WEIGHT: Final = ("foil", "cling")


def _product(r: RequirementView) -> str | None:
    return r.product_text or r.product_sku


def by_weight(r: RequirementView) -> bool:
    """27 Dec (Hamthan): foil is counted in kg only, also before its item is matched; so is cling film."""
    return r.unit == "kg" or str(r.spec.get("website_product") or "").startswith(_BY_WEIGHT)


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


class Needed(NamedTuple):
    """One thing the order still needs. `question`: ours, in the buyer's language; `words`: for the AI."""

    phrase: Phrase
    question: str
    words: str

    @property
    def detail(self) -> Phrase:
        return _SAME_DETAIL.get(self.phrase, self.phrase)


_FOR_THE_AI: Final[dict[Phrase, str]] = {
    Phrase.NEXT_PRODUCT: "which product they need",
    Phrase.NEXT_QUANTITY: "how many units of the {product} they need",
    Phrase.NEXT_QUANTITY_KG: "how many kg of the {product} they need",
    Phrase.NEXT_NAME: "the buyer's name",
    Phrase.NEXT_CHANNEL: "where the quotation should go (WhatsApp, email or Telegram)",
    Phrase.NEXT_WHATSAPP: "their WhatsApp number",
    Phrase.NEXT_EMAIL: "their email address",
    Phrase.NEXT_CONTACT: "a phone number or an email, so our team can reach them",
    Phrase.NEXT_DELIVERY: "where to deliver it (city and country) or whether they collect it from our Ajman "
    "factory, in ONE question",
    Phrase.NEXT_CITY: "the city and country to deliver to",
    Phrase.NEXT_CITY_IN: "the city in {country} to deliver to",
    Phrase.NEXT_AJMAN: "whether they collect it from our factory in Ajman or want it delivered in Ajman",
    Phrase.NEXT_NEEDED_BY: "by which date they need it",
    Phrase.NEXT_EMAIL_DOCUMENTS: "their email address, once, so we can also send documents by email",
}


def needed(
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    topic: Topic | None = None,
    *,
    asked_once: Collection[Phrase] = frozenset(),
) -> list[Needed]:
    """What the order still needs, the most useful first; empty when there is nothing to ask. `topic`: the
    product the visitor is looking at (or the AI just showed) while none is saved on the deal. `asked_once`:
    what we ask only once in a conversation (`once_asked`)."""
    out = []
    where = next((r.delivery_country for r in deal.requirements if r.delivery_country), None)
    for phrase, product in _open(deal, channel, topic):
        if phrase in asked_once:
            continue
        key = Phrase.NEXT_CITY_IN if phrase is Phrase.NEXT_CITY and where else phrase
        named = {"product": product or "", "country": in_country(where, language) if where else ""}
        question = prompts.phrase(key, language).format(**named)
        out.append(Needed(key, question, _FOR_THE_AI[key].format(**named)))
    return out


def still_open(ctx: AgentContext, deal: DealContext | None = None) -> list[Needed]:
    """`needed` for the turn at hand (`deal`: as it is now, after what the turn saved)."""
    topic = topic_of(ctx.manifest, ctx.site, ctx.log.site_actions)
    return needed(deal or ctx.deal, ctx.channel, ctx.prompts, ctx.language, topic, asked_once=ctx.asked_once)


def _open(deal: DealContext, channel: str, topic: Topic | None) -> Iterator[tuple[Phrase, str | None]]:
    if deal.stage in OPEN_ORDER and deal.agreement != "locked":
        yield from _for_the_order(deal, topic)
    # #298: on WhatsApp and Telegram, a missing email, once the Requirement Summary was sent
    if channel in _EMAIL_LATER and not deal.contact.has_email and summary_sent(deal):
        yield Phrase.NEXT_EMAIL_DOCUMENTS, None


def _for_the_order(deal: DealContext, topic: Topic | None) -> Iterator[tuple[Phrase, str | None]]:
    lines, contact = deal.requirements, deal.contact
    asks_who = deal.stage in BEFORE_QUOTE and not contact.guest  # 28 Dec (fix.md 3): a guest is on record
    address = _address(contact) if asks_who else None
    if address in (Phrase.NEXT_WHATSAPP, Phrase.NEXT_EMAIL):  # they just chose it (fix.md 46)
        yield address, None
    if _named(deal, topic) is None:
        if (
            deal.stage in BEFORE_QUOTE
        ):  # later the quotation names them, also one our salesperson built by hand
            yield Phrase.NEXT_PRODUCT, None
        return
    unsized = next((r for r in lines if _product(r) and not _counted(r)), None)
    if unsized is not None:
        yield (Phrase.NEXT_QUANTITY_KG if by_weight(unsized) else Phrase.NEXT_QUANTITY), _product(unsized)
    elif not lines and topic is not None:
        yield (Phrase.NEXT_QUANTITY_KG if topic.by_weight else Phrase.NEXT_QUANTITY), topic.name
    if asks_who and not contact.name:
        yield Phrase.NEXT_NAME, None
    # 19 Dec: where to is asked on every channel, never taken from a link tap
    if address in (Phrase.NEXT_CHANNEL, Phrase.NEXT_CONTACT):
        yield address, None
    if (delivery := _delivery(lines)) is not None:
        yield delivery, None
    if not any(r.needed_by for r in lines):
        yield Phrase.NEXT_NEEDED_BY, None


def _counted(r: RequirementView) -> bool:
    """They said how much; a figure in packs or cartons may still wait for the item to be known."""
    waits = r.spec.get("units_pending") or r.spec.get("cartons_pending")
    return r.quantity is not None or r.units is not None or bool(waits)


def _address(contact: ContactView) -> Phrase | None:
    """#184: first where the quotation should go (19 Dec: on every channel), then that channel's address; a
    Telegram chat alone gives us no way to call or write (fix.md 45)."""
    if contact.preferred_channel not in ("whatsapp", "email", "telegram"):
        return Phrase.NEXT_CHANNEL
    if contact.preferred_channel == "whatsapp" and not contact.has_phone:
        return Phrase.NEXT_WHATSAPP
    if contact.preferred_channel == "email" and not contact.has_email:
        return Phrase.NEXT_EMAIL
    return None if contact.has_phone or contact.has_email else Phrase.NEXT_CONTACT


def _delivery(lines: Sequence[RequirementView]) -> Phrase | None:
    """fix.md 42: a city means we deliver there, collecting needs no city; only "Ajman" can mean both."""
    terms = next((r.delivery_terms for r in lines if r.delivery_terms), None)
    city = next((r.delivery_city for r in lines if r.delivery_city), None)
    if terms == "collect":
        return None
    if city is None:
        there = terms == "deliver" or any(r.delivery_country for r in lines)
        return Phrase.NEXT_CITY if there else Phrase.NEXT_DELIVERY
    return Phrase.NEXT_AJMAN if terms is None and at_our_factory(city) else None


def at_our_factory(city: str | None) -> bool:
    """Our factory is in Ajman: "Ajman" alone may mean collecting it there, or a delivery."""
    return (city or "").strip().casefold() == "ajman"


def once_asked(
    said: Sequence[str], prompts: PromptStore, language: str, stage: DealStage = DealStage.NEW
) -> frozenset[Phrase]:
    """What we ask only once in a conversation and did already, read from our own earlier replies: the email
    for the documents (#298), and what "Ajman" means (fix.md 42). 30 Dec (live check: "no date needed! By when
    do you need it?"): once our team prepares the quotation, a detail the buyer left open when we asked is
    theirs to leave open."""
    questions = [q for text in said for q in questions_in(text)]
    out = set()
    if stage is DealStage.QUALIFIED:
        details = {detail_of(q) for q in questions}
        out |= {p for p in _FOR_THE_AI if _SAME_DETAIL.get(p, p) in details}
    if any(_EMAIL.search(q) and not _offers_channels(q) for q in questions):
        out.add(Phrase.NEXT_EMAIL_DOCUMENTS)
    if any(prompts.phrase(Phrase.NEXT_AJMAN, language) in text for text in said):
        out.add(Phrase.NEXT_AJMAN)
    return frozenset(out)


def to_ask(open_: Sequence[Needed], lately: Sequence[str], twice: Sequence[str] = ()) -> Needed | None:
    """The one question for this reply: what our last replies did not ask, else what they asked and the buyer
    left open, but never a third time in a row (`twice`)."""

    def first_without(said: Sequence[str]) -> Needed | None:
        return next((n for n in open_ if not any(alike(n.question, q) for q in said)), None)

    return first_without(lately) or first_without(twice)


def _named(deal: DealContext, topic: Topic | None) -> str | None:
    saved = next((p for r in deal.requirements if (p := _product(r))), None)
    return saved or (topic.name if topic is not None else None)


def with_next_question(
    line: str,
    deal: DealContext,
    channel: str,
    prompts: PromptStore,
    language: str,
    *,
    topic: Topic | None = None,
    asked_once: Collection[Phrase] = frozenset(),
    lately: Sequence[str] = (),
    twice: Sequence[str] = (),
) -> str:
    """A fixed line, then the question for what the order still needs, if anything."""
    open_ = needed(deal, channel, prompts, language, topic, asked_once=asked_once)
    ours = to_ask(open_, lately, twice)
    return line if ours is None else f"{line.rstrip()} {ours.question}"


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
    return Topic(name, by_weight=product.family.startswith(_BY_WEIGHT))


def with_buyer_words(contact: ContactPatch, buyer_words: str) -> ContactPatch:
    """#306 / #177 (16 Dec, Hamthan): the AI reads the buyer's choice of channel itself, with negation and
    context ("I don't use WhatsApp" chooses nothing); no word list decides it. When the patch carries a choice
    or an opt-in, the buyer's own message goes with it, word for word, as the consent proof the CRM keeps
    (with the channel it was said on and the time) and, for a choice, as the reason in the history of their
    deals (28 Dec, fix.md 46); never the model's paraphrase."""
    chose = contact.preferred_channel is not None or contact.whatsapp_opt_in or contact.email_opt_in
    words = buyer_words.strip()
    if not chose or not words:
        return contact
    return contact.model_copy(update={"consent_wording": words[:500]})


def stored(contact: ContactView, kind: str, value: str) -> bool:
    """The CRM holds exactly this email / phone now (a hash, the AI never sees the stored address)."""
    ref = {"email": contact.email_ref, "whatsapp": contact.whatsapp_ref}.get(kind, contact.phone_ref)
    try:
        return ref is not None and ref == recipient_hash("email" if kind == "email" else "phone", value)
    except ValueError:
        return False
