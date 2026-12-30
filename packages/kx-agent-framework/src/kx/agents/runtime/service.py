"""AgentService: one inbound buyer turn -> route -> one idempotent run -> guarded reply.

Used by the MESSAGE_RECEIVED handler (WhatsApp, Telegram, email), the web-chat API and the voice worker alike.
`GraphRunner` is the DB-free core (also used by the offline evals); `AgentService` adds transcripts,
run bookkeeping and delivery. The reply is delivered BEFORE the run is marked ok: if delivery fails
the run is marked failed and the redelivered event re-runs it (the sender's idempotency key keeps
the buyer from getting two messages).
"""

from __future__ import annotations

import asyncio
import copy
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

import anthropic
import httpx
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphRecursionError
from langgraph.types import Checkpointer, Command
from pydantic import BaseModel, Field

from kx.agents.graphs.compose import compose
from kx.agents.graphs.conversation import build_conversation_agent, final_reply
from kx.agents.graphs.deal import build_deal_graph
from kx.agents.graphs.hold import holding_line
from kx.agents.graphs.quotation import COVER_NOTE, build_quotation_graph, cover_line
from kx.agents.graphs.reading import transcript
from kx.agents.guard.promises import (
    not_known,
    own_answer,
    promised_answer,
    with_passed_line,
    without_approval_claim,
    without_early_quotation,
    without_sentence,
)
from kx.agents.guard.service import PriceSecondOpinion, clip_for_channel, looks_like_injection
from kx.agents.guard.text import (
    before_the_question,
    enquiry_reference,
    few_emojis,
    foil_in_kg,
    without_inner_notes,
)
from kx.agents.knowledge.service import KnowledgeSearch
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.memory.service import History, Memory, TurnStore
from kx.agents.roles.language import (
    DEFAULT_LANGUAGE,
    language_name,
    normalise_language,
    reply_language,
    written_in,
)
from kx.agents.roles.registry import (
    AgentRegistry,
    DefaultPromptStore,
    GraphName,
    ModelTier,
    Phrase,
    PromptStore,
    team_member,
)
from kx.agents.router.service import Route, route
from kx.agents.runtime import staff_english
from kx.agents.runtime.contact_check import (
    CHECK_CHANNELS,
    CheckAnswer,
    check_message,
    check_reading,
    check_rows,
    history_line,
    shown_in,
)
from kx.agents.runtime.context import (
    REFERENCE_FROM,
    AgentContext,
    GuardEventRecord,
    PriceCheck,
    RunLog,
    numbers_told,
)
from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.next_step import (
    BEFORE_QUOTE,
    LINK_QUESTIONS,
    MODEL_NO,
    OPEN_ORDER,
    QUESTION_MARKS,
    SENTENCE_END,
    WEBSITE_CHANNELS,
    Needed,
    alike,
    ask_before_link,
    asks_to_confirm,
    channel_asked,
    channel_chosen,
    detail_of,
    lately_asked,
    names_channel,
    once_asked,
    questions_in,
    still_open,
    topic_of,
    twice_running,
    with_buyer_words,
    with_next_question,
)
from kx.agents.runtime.order_summary import (
    Summary,
    above,
    asked_for_yes,
    figures,
    first_name,
    in_words,
    names_all,
    with_line,
)
from kx.agents.runtime.questions import (
    SPOKEN,
    buyer_asked,
    right_question,
    without_closing_question,
    without_repeats,
)
from kx.agents.runtime.runs import RunStatus, RunStore, Unsent, UsageMeter
from kx.agents.runtime.tidy import (
    beneath,
    beside_payment,
    by_name,
    not_again,
    one_detail,
    one_referral,
    said_once,
    without_asking,
    without_details_below,
    without_one,
    without_questions,
    without_summary_below,
)
from kx.agents.site.actions import usable_manifest, without_site_ids
from kx.agents.site.models import SiteAction, SiteContext, visit_thread
from kx.agents.tools.channel import first_choice
from kx.agents.tools.enquiries import line_words
from kx.agents.tools.saved import what_it_started
from kx.agents.tracing.service import Tracer, current_trail
from kx.core.causes import FIXES, with_why
from kx.core.contact_text import read_contact
from kx.core.contracts import (
    AiRole,
    ChangeField,
    Channel,
    CheckKind,
    ContactPatch,
    ContactView,
    CrmGateway,
    DealContext,
    DealStage,
    KnownAnswer,
    OptOutScope,
    OrderView,
    RequirementPatch,
    SiteManifest,
    SiteManifestSource,
)
from kx.core.db import Databases
from kx.core.errors import DomainError, RuleViolation
from kx.core.event_payloads import WinbackDue
from kx.core.fallback import CircuitBreaker
from kx.core.logging import bind_ids, bound_ids, content, get_logger, mask_pii
from kx.core.metrics import emit_metric
from kx.core.optout import CHANNEL_SCOPE, StopMatch, where_said
from kx.core.price_guard import check_prices
from kx.core.settings import LogicalDb
from kx.core.texts import ASSISTANT_NAME, LANGUAGES
from kx.core.visible_text import pieces, visible_text

log = get_logger(__name__)

# #232 / #330 (16 Dec): messages the AI writes outside a buyer turn from the buyer's own conversation
NO_CONVERSATION: Final = uuid.UUID(int=0)  # every conversation of the deal counts as "another channel"
TRANSCRIPT_TURNS: Final = 12
FOLLOWUP_LINE_CHARS: Final = 300
WINBACK: Final = (
    "This buyer's deal was closed as lost a few days ago. What our salesperson recorded about why (for you "
    "only; never quote it): {why}. Write ONE short, warm message (at most three sentences) to win them back, "
    "from their own conversation above: show that we remember what they were looking for and invite them to "
    "tell us if their plans change or if we can help with anything now. Never push. Never offer or mention a "
    "price, discount, percentage, sample, lid, delivery date or payment term, and never promise anything our "
    "team has not approved. Do not sign it: our salesperson checks it before it is sent."
)
FOLLOWUP_LINE: Final = (
    "Write ONE short sentence (at most 25 words) for our follow-up message to this buyer about their "
    "quotation. Our fixed opening already greets them and mentions the quotation, so do not greet, "
    "introduce yourself or sign. Give them one natural reason to reply that fits their own conversation "
    "above, such as a question about their plans, the product or the quantity they asked about. Never offer "
    "a sample or a lid unless the buyer asked about it themselves (samples are our salesperson's decision); "
    "never mention a price, discount, percentage, delivery date or payment term."
)
# Channels a quotation goes out on (the CRM's `ContactView.quote_channel`), as the reply channel type
_QUOTE_CHANNELS: Final[dict[str, Channel]] = {
    "whatsapp": "whatsapp",
    "email": "email",
    "telegram": "telegram",
}
# #117: these guards rewrite one sentence; they never hand the deal over
_NO_HANDOVER: Final = frozenset({"citation", "commitment"})
# (reply text, language) -> False: the sender refused it for good, so the buyer reads nothing (#382); a time:
# it is kept back until then
Deliver = Callable[[str, str], Awaitable[bool | datetime | None]]
# D27 "5xx or 429" and timeouts, after the client's own retries and any fallback model
MODEL_ERRORS: Final = (anthropic.APIError, httpx.HTTPError, TimeoutError)
# Graph steps per turn. The conversation agent stops itself after 10 model calls and hands over
# (ModelCallLimitMiddleware); each call costs about 5 steps with the guard middleware, so the old limit of 30
# raised GraphRecursionError after 6 calls and the website answered 503 instead (2 Dec e2e, WEB-05, WP-E2).
RECURSION_LIMIT: Final = 100
# The CRM records these inbound messages itself (`message.received`: every written chat, #116 Telegram too);
# the service records the other channels (website chat and voice).
CRM_RECORDS_INBOUND: Final[frozenset[str]] = frozenset({"whatsapp", "email", "telegram"})
# M6: the anonymous website channels, with their own AI spend sub-cap
PUBLIC_CHANNELS: Final[frozenset[str]] = frozenset({"web_chat", "web_voice"})
# The Gemini standby raises its own errors once it is the last model tried (D-1, live test 18 Nov: they
# escaped as HTTP 500 on the website). Matched by module so the Gemini client is imported only when used.
_STANDBY_ERROR_MODULES: Final = ("google.", "langchain_google_genai")
# WP-H2: a reply that promises the Telegram link
TELEGRAM_WORD: Final = re.compile(r"telegram|تيليجرام|تلغرام", re.IGNORECASE)
LINK_WORD: Final = re.compile(r"\blink\b|\btap\b|رابط", re.IGNORECASE)
# WP-H5: the cause code of each hand-over reason (kx.core.causes.FIXES says what to do)
_HANDOVER_CAUSES: Final = {
    "circuit_open": "ai_circuit_open",
    "spend_cap": "ai_spend_cap",
    "public_spend_cap": "ai_public_spend_cap",
    "price_guard": "ai_price_guard",
    "GraphRecursionError": "ai_step_limit",
}
# 28 Dec (fix.md 28, decision 12): the buyer did not answer the summary of their order: asked again with a
# later reply, three times in all and never in one of our next two replies ("more than once, but not keep on
# repeating, which irritates them")
MOST_ASKS: Final = 3
# #229 (16 Dec): the first reply of a conversation says it is the company's AI assistant; a reply that says it
# already (in any of the six languages) gets no second line. A check on the AI's own reply (#304). 27 Dec: her
# name too; a short sentence that says "AI assistant" without it gives way to the full line
_SAYS_AI: Final = re.compile(
    r"\bA\.?I\b|\bassistant\b|مساعد|الذكاء الاصطناعي|सहायक|உதவியாளர்|助手|සහායක", re.IGNORECASE
)
_SAYS_NAME: Final = re.compile(rf"\b{ASSISTANT_NAME}\b|زارا|ज़ारा|ज़ारा|ஸாரா|සාරා", re.IGNORECASE)
_INTRO_CHARS: Final = 90  # a longer sentence says more than who she is: it stays as written
# a short first exclamation is a greeting ("Hello Ahmed!", "Welcome!"): the intro goes after it
_GREETING_CHARS: Final = 40
_EXCLAIMS: Final = ("!", "\uff01")
LONG_REPLY: Final = 4  # #292: more sentences than three and the question is logged as a long reply
CHAT_CHANNELS: Final = frozenset({"web_chat", "whatsapp", "telegram"})


def with_intro_line(reply: str, intro: str) -> str:
    """#229: the AI line in a reply that does not say it already: after a short greeting, else first."""
    if says := _SAYS_AI.search(reply):
        if _SAYS_NAME.search(reply):
            return reply
        said = next((p for p in pieces(reply) if _SAYS_AI.search(p)), says.group(0))
        if len(said.strip()) > _INTRO_CHARS or said.strip().endswith(QUESTION_MARKS):
            return reply
        return reply.replace(said, f"{intro}{said[len(said.rstrip()) :]}", 1)
    first, *rest = SENTENCE_END.split(reply.strip(), maxsplit=1)
    greets = len(first) <= _GREETING_CHARS and first.rstrip().endswith(_EXCLAIMS)
    if any(rest) and greets and not names_channel(first):  # 30 Dec: "Telegram it is! I'm Zara ..."
        return f"{first} {intro} {rest[0]}"
    return f"{intro} {reply.strip()}"


# #233 / #308 (16 Dec): the one greeting before a new website visitor writes, written from the page
WEBSITE_GREETING: Final = (
    f"You are {ASSISTANT_NAME}, the AI assistant of {{company}}, a packaging manufacturer, on its website: "
    "warm, lively and a little playful, like a favourite salesperson. A visitor has "
    "been on the site for a while without writing. Write ONE short greeting in {language}: say your name, "
    "that you are {company}'s AI assistant and what you can do for them (find the right product, answer "
    "questions, prepare a quotation), then ask ONE question that fits where they are: {page}. Two or three "
    "short sentences, plain text, one or two friendly emojis. No price or amount, no promise, no product the "
    "page does not show."
)


# #302 / #303 (16 Dec): the one confirm question before a stop or a deletion, tagged in the AI's history
CONFIRM_ROLES: Final[dict[str, str]] = {"stop": "stop_confirm", "delete": "delete_confirm"}
CONFIRM_KINDS: Final[dict[str, Literal["stop", "delete"]]] = {
    "stop_confirm": "stop",
    "delete_confirm": "delete",
}
CONFIRM_PHRASES: Final[dict[str, Phrase]] = {"stop": Phrase.STOP_CONFIRM, "delete": Phrase.DELETE_CONFIRM}
# 28 Dec: the same for "Have you ordered with us before?" (fix.md 1), and for the details we asked for before
# the Telegram link (fix.md 25, "link_details:name,contact"): the system notes that it asked, never the AI
KNOWN_ROLE: Final = "known_buyer"
LINK_ROLE: Final = "link_details"
_JUST_MOVED: Final = 3  # our messages in a chat that goes on from the website: the list and a welcome
# our own words that we keep a price they named (#304: a check on our reply)
_WISH_NOTED: Final = re.compile(
    r"\b(?:noted?|keep|kept|remember|pass(?:ed)?)\b[^.!?\n]{0,50}"
    r"\b(?:target|budget|your (?:price|figure)|(?:price|figure) you)\b",
    re.IGNORECASE,
)
_NAME_WORDS: Final = re.compile(r"[^\W_]{2,}")
# what our salesperson reads when the system leaves the item to them (`_item_left_to_team`)
ITEM_NOT_MATCHED: Final = "the chat could not tell which exact catalogue item it is"
# 30 Dec (live check): an Arabic buyer asked for "8325 containers"; our product 8325 has two items, the
# container and its lid, and the AI saved neither, although the chat was clear
ITEM_READ: Final = (
    "A buyer's order names a product of ours that has several items. Which ONE of them do they want? The "
    "line: {line}. Our items:\n{items}\nAnswer with its code when the chat makes it clear: who asks for "
    "containers and never says yes to the lid wants the container. When they want more than one of them, or "
    "it is not clear, answer with an empty code. THE CHAT, oldest first:\n{chat}"
)
CONFIRM_READ: Final = (
    'Our last message asked the buyer: "{question}" Read the buyer\'s reply below, in any language, with '
    "that in mind. answer: yes when they confirm (yes, please do, a thumbs up, or the same request again); "
    "no when they say no or want to carry on; other when the reply is about something else."
)


# 30 Dec (live check, an Arabic buyer): "12" - "Do you mean 12 units instead of 10?" - "ok" - "Great!", and
# the order still said 10
_SAVE_THEIR_YES: Final = (
    'Your last message asked: "{question}" The buyer says yes to it with this message, and nothing of it is '
    "saved yet: save it now with the right tool, then say what you saved."
)
_SAVES: Final = frozenset(
    {"update_requirement", "save_products", "open_new_deal", "set_contact", "raise_change_request"}
)
_SHORT_ANSWER: Final = 40  # characters: a yes, never a message of its own
_MODEL_FROM: Final = 1000  # a reference like 8325; 45 (cm) and 750 (ml) may be a quantity too
_WRITTEN: Final = frozenset({"whatsapp", "email", "telegram"})
_BESIDE_AN_ADDRESS: Final = 2  # words


def _only_an_address(text: str) -> bool:
    """The message is an email address or a phone number, with a word or two beside it at most."""
    found = read_contact(text)
    beside = [w for w in text.split() if "@" not in w and not any(c.isdigit() for c in w)]
    return bool(found.emails or found.phones) and len(beside) <= _BESIDE_AN_ADDRESS


class ItemRead(BaseModel):
    """Which of our items a line of the order is about, by its code; "" when the chat does not say."""

    code: str = Field(description="The item's code exactly as listed, or an empty text")


class ConfirmAnswer(BaseModel):
    """#302 / #303: the buyer's answer to our one confirm question."""

    answer: Literal["yes", "no", "other"]


def _records(buyer: ContactView) -> frozenset[uuid.UUID]:
    """Every record of the deal's buyer: what was said to any of them was said to this buyer."""
    return frozenset((buyer.contact_id, *buyer.records))


# WP-H3: the one plain retry when the agent ended without a reply
PLAIN_ANSWER: Final = (
    "Answer the buyer's last message helpfully in at most three sentences, using only the facts above and "
    "the conversation so far. Ask something only when it is STILL OPEN in the facts, one short question, "
    "else ask nothing. Never promise that anyone will confirm something, or contact, call, email or message "
    "the buyer."
)


def with_confirm_question(reply: str, question: str | None, value: str | None) -> str:
    """WP-H7: an email or number in doubt is asked about this turn, as the reply's one question. The AI's
    answer is never lost: only a closing question sentence after it gives way (a one-sentence reply keeps it
    and gets the question after it). A reply that already asks about the value is kept as it is."""
    if not question:
        return reply
    if asks_to_confirm(reply, question, value):
        return reply  # word for word (live replay: it came twice), or about the value itself
    head = without_closing_question(reply.rstrip())
    log.info("turn.confirm_question_added")
    return beneath(head, question) if head else question


def is_model_error(exc: BaseException) -> bool:
    """True when every model failed (vendor outage, rate limit, timeout): the buyer gets the safe reply."""
    return isinstance(exc, MODEL_ERRORS) or any(
        cls.__module__.startswith(_STANDBY_ERROR_MODULES) for cls in type(exc).__mro__
    )


@dataclass(frozen=True, slots=True)
class InboundTurn:
    channel: Channel
    text: str
    deal_id: uuid.UUID
    thread_key: str  # stable per buyer thread, e.g. "whatsapp:<thread_ref>"
    trigger_event: str
    trigger_event_id: uuid.UUID
    contact_ref: uuid.UUID | None = None
    language: str | None = None
    stop_word: bool = False  # §8.1 step 1: a stop word inside a sentence -> read its meaning first
    # D55 website turns: where the visitor is, what the site has, where an action goes at once, and the
    # actions the instant resolver already sent (the agent does not repeat them)
    site: SiteContext | None = None
    manifest: SiteManifest | None = None
    on_action: Callable[[SiteAction], Awaitable[None]] | None = None
    on_status: Callable[[str, str], Awaitable[None]] | None = None  # #313: the live status lines
    site_actions: tuple[SiteAction, ...] = ()
    # #115 (D6b): the reply's sender for another deal of the same buyer, used when the AI moved the
    # conversation to it during the turn (None: the reply always goes with `deal_id`)
    retarget: Callable[[uuid.UUID], Deliver] | None = None
    # WP-H7: the website contact reader's facts for this turn and its one question (kx.agents.website)
    contact_notes: tuple[str, ...] = ()
    confirm_question: str | None = None
    confirm_value: str | None = None
    passed_on: bool = False  # #380: the reader already gave our salesperson a card about this message
    ask_known: bool = False  # 28 Dec (fix.md 1): a saved buyer's Telegram account opened a new visitor's link
    listed: bool = False  # #365: their enquiry in full went out right before this answer
    said_at: datetime | None = None  # when the buyer wrote it


@dataclass(frozen=True, slots=True)
class _End:
    """What goes under the AI's words: the summary of the order (`confirm` asks for their yes), and the one
    question the system asks."""

    show: Literal["confirm", "overview"] | None = None
    question: str | None = None


def scope_on_channel(scope: OptOutScope, channel: Channel) -> OptOutScope | None:
    """The AI's stop reading on the channel the buyer is in (decided 3 Dec): a stop counts only where it is
    said, so the reading's scope becomes this channel, or None (nothing to stop here: the website chat, or
    "don't call me" written in a chat). The word rules' own function decides, so the AI's reading and the
    rules never stop different channels for the same words."""
    stop = where_said(StopMatch("opt_out" if scope == "all" else "channel_stop", scope), channel)
    return None if stop.kind == "none" else stop.scope


@dataclass(frozen=True, slots=True)
class TurnResult:
    reply: str | None
    route: Route
    status: RunStatus | Literal["silent", "duplicate", "acknowledged", "held"]
    language: str
    run_id: uuid.UUID | None = None
    log: RunLog = field(default_factory=RunLog)


def _follow_moves(
    ctx: AgentContext, deliver: Deliver | None, retarget: Callable[[uuid.UUID], Deliver] | None
) -> Deliver | None:
    """#115 (D6b): when the AI moved the conversation to another of the buyer's deals during the turn, the
    reply goes with that deal; the buyer's thread then follows it, so their next message lands there too."""
    if deliver is None or retarget is None:
        return deliver

    async def send(body: str, language: str) -> bool | datetime | None:
        moved = ctx.log.moved_to
        return await (retarget(moved) if moved is not None else deliver)(body, language)

    return send


_ALSO_ASKED: Final = (
    "The buyer's message is about their quotation and asks something else as well. The part about the "
    'quotation is done, and our message about it goes out together with your answer: "{done}" Do not save, '
    "repeat, confirm or question that part. Answer ONLY this question of theirs, in one to three sentences, "
    'and ask nothing yourself: "{question}"'
)


# 29 Dec: the payment part of a message, or a card for our team, beside something else they said
_SAID_BESIDE: Final = (
    "One part of the buyer's message is done already: our team has it, and the buyer reads this together "
    'with your answer: "{line}" Do not repeat it and say nothing more about that part, or about payment. '
    "Answer or do the rest of what they wrote."
)


def _with_ours(ctx: AgentContext, line: str, deal: DealContext) -> str:
    """A fixed line of ours, then our own question for what the order still needs, if anything: no model
    reads it (they may all be down)."""
    ctx.log.no_question = True
    if ctx.log.show_order is not None:  # the summary goes under it
        return line
    return with_next_question(
        line,
        deal,
        ctx.channel,
        ctx.prompts,
        ctx.language,
        topic=topic_of(ctx.manifest, ctx.site, ctx.log.site_actions),
        asked_once=ctx.asked_once,
        lately=ctx.asked_lately,
        twice=ctx.asked_twice,
    )


class GraphRunner:
    """Compiled graphs per model tier, executed for a route."""

    def __init__(
        self, models: ModelRouter, registry: AgentRegistry, checkpointer: Checkpointer = None
    ) -> None:
        self.models = models
        self.registry = registry
        self._agents = {
            t: build_conversation_agent(models.for_tier(t)) for t in (ModelTier.FAST, ModelTier.SMART)
        }
        # #326 (16 Dec): a money turn makes ONE SMART call (the reading of the buyer's intent and numbers);
        # the FAST tier writes the reply
        self._deal = build_deal_graph(models.for_tier(ModelTier.FAST), models.for_tier(ModelTier.SMART))
        # D27: the quotation turn is a money turn (Sonnet); the backend still builds every price (§11.1)
        self.quotation = build_quotation_graph(models.for_tier(ModelTier.SMART), checkpointer)
        self.has_checkpointer = checkpointer is not None

    async def run(
        self, rt: Route, ctx: AgentContext, text: str, history: Sequence[BaseMessage], config: RunnableConfig
    ) -> tuple[str | None, RunStatus]:
        beside = ""
        if rt.graph is GraphName.DEAL:
            out = await self._deal.ainvoke({"text": text, "history": list(history)}, config, context=ctx)
            if question := out.get("also_asked"):
                return await self._with_answer(
                    ctx, [*history, HumanMessage(text)], config, out, question
                ), "ok"
            if out.get("status") != "conversation":
                said = out.get("reply") or ""
                if not said.strip() and ctx.log.show_order is None:  # 29 Dec: a refused or empty draft
                    said = _with_ours(ctx, ctx.prompts.phrase(Phrase.SAFE_REPLY, ctx.language), ctx.deal)
                return said, out.get("status", "ok")
            if beside := out.get("beside") or "":
                ctx.turn_notes = (*ctx.turn_notes, _SAID_BESIDE.format(line=beside))
            # #247: not about the quotation (a product, the factory ...): the conversation agent answers it
            # with its tools and approved content, as the role that answers on an open quote
            ctx.spec = self.registry.get(AiRole.COMMUNICATION)
        if rt.graph is GraphName.QUOTATION and self.has_checkpointer:
            cfg: RunnableConfig = {**config, "configurable": {"thread_id": str(ctx.deal_id)}}
            if not (await self.quotation.aget_state(cfg)).interrupts:  # never restart a pending approval
                res = await self.quotation.ainvoke(
                    {"text": text, "reply": None, "outcome": None}, cfg, context=ctx, version="v2"
                )
                return res.value.get("reply"), "ok"
        reply = await self._by_agent(ctx, text, history, config)
        if beside and ctx.log.confirm is None:  # a stop or a deletion: only the one question goes out
            reply = beside_payment(reply, beside, ctx.deal.salesperson_name)
            reply = before_the_question(without_repeats(reply, beside), beside)
        return reply, "ok"

    async def _by_agent(
        self, ctx: AgentContext, text: str, history: Sequence[BaseMessage], config: RunnableConfig
    ) -> str:
        """The conversation agent's answer, or a fixed line of ours: never nothing."""
        agent = self._agents[ModelTier.FAST if ctx.spec.tier is ModelTier.FAST else ModelTier.SMART]
        try:
            out = await agent.ainvoke({"messages": [*history, HumanMessage(text)]}, config, context=ctx)
            if (question := await self._yes_not_saved(ctx, text, history)) is not None:
                ctx.turn_notes = (*ctx.turn_notes, _SAVE_THEIR_YES.format(question=question))
                again = await agent.ainvoke({"messages": [*history, HumanMessage(text)]}, config, context=ctx)
                out = again if final_reply(again["messages"]) is not None else out
        except GraphRecursionError:  # WP-E2: a runaway tool loop hands over, it never fails the turn
            log.warning("agent.step_limit", role=ctx.spec.role.value, limit=config.get("recursion_limit"))
            out = {"messages": []}
        reply = final_reply(out["messages"])
        if reply is None:  # call limit hit or empty answer
            reply = await self.plain_answer(ctx, text, config)
        if reply is None:  # still nothing: never go quiet
            if ctx.channel in WEBSITE_CHANNELS:
                # WP-H3: the website is never handed over (§18), and "a member of our team will reply" there
                # promised contact before the visitor had said how to reach them
                return _with_ours(ctx, ctx.prompts.phrase(Phrase.SAFE_REPLY, ctx.language), ctx.deal)
            ctx.log.handoff = True
            reply = ctx.prompts.phrase(Phrase.HANDOFF, ctx.language)
        return reply

    async def _yes_not_saved(
        self, ctx: AgentContext, text: str, history: Sequence[BaseMessage]
    ) -> str | None:
        """Our last question, when it named a new figure for the order ("12 units instead of 10?"), the buyer
        answers yes, and the agent saved nothing. The figures are ours; the model reads the yes (#301)."""
        saved = any(c.tool in _SAVES and c.status == "ok" for c in ctx.log.tool_calls)
        if (
            saved
            or ctx.channel in SPOKEN
            or ctx.deal.stage not in BEFORE_QUOTE
            or ctx.log.confirm is not None
        ):
            return None
        said = next((m.text for m in reversed(history) if isinstance(m, AIMessage)), "")
        asked = questions_in(said)
        answer = text.strip()
        if not asked or len(answer) > _SHORT_ANSWER or figures(answer):
            return None
        on_file = figures(" ".join(line_words(r) for r in ctx.deal.requirements))
        pages = ctx.manifest.products if ctx.manifest is not None else ()
        models = {n for p in pages for n in figures(p.ref) if n >= _MODEL_FROM}
        if not figures(asked[-1]) - on_file - models:  # "How many units of the 8357 ...?" names no new figure
            return None
        prompt = CONFIRM_READ.format(question=asked[-1])
        config: RunnableConfig = {"callbacks": [UsageMeter(ctx.log)], "run_name": "yes_read"}
        model = self.models.for_tier(ModelTier.FAST).structured(ConfirmAnswer)
        try:
            read = await model.ainvoke([SystemMessage(prompt), HumanMessage(answer)], config)
            yes = ConfirmAnswer.model_validate(read).answer == "yes"
        except Exception as exc:  # the agent's own answer stands
            log.warning("turn.yes_read_failed", error=type(exc).__name__)
            return None
        log.info("turn.yes_not_saved", yes=yes, **content(question=asked[-1]))
        return asked[-1] if yes else None

    async def _with_answer(
        self,
        ctx: AgentContext,
        messages: Sequence[BaseMessage],
        config: RunnableConfig,
        change: Mapping[str, Any],
        question: str,
    ) -> str:
        """27 Dec (live check): the buyer changed their quotation and asked about something else in the same
        message. The change is done; the conversation agent answers the question with its tools, and the buyer
        reads both in one message: the answer first when the summary of the order follows (28 Dec), or when
        our own part asks something. When it cannot answer, our team gets the question (#376): it never
        disappears."""
        done = str(change.get("reply") or "")
        ctx.spec = self.registry.get(AiRole.COMMUNICATION)
        ctx.turn_notes = (*ctx.turn_notes, _ALSO_ASKED.format(done=done, question=question[:500]))
        agent = self._agents[ModelTier.FAST if ctx.spec.tier is ModelTier.FAST else ModelTier.SMART]
        answer = None
        try:
            out = await agent.ainvoke({"messages": list(messages)}, config, context=ctx)
            answer = final_reply(out["messages"])
        except Exception as exc:
            if not (isinstance(exc, GraphRecursionError) or is_model_error(exc)):
                raise
            log.warning("agent.question_with_change_failed", error=type(exc).__name__)
        if answer is None:
            said = [m.text for m in messages if isinstance(m, AIMessage)]
            fields = (ChangeField(field="question", requested=question[:500]),)
            await ctx.gateway.raise_change_request(
                ctx.deal_id,
                "question",
                messages[-1].text,
                fields,
                ctx.spec.role,
                chat_before=said[-1] if said else None,
            )
            ctx.log.passed_on = True
            answer = ctx.prompts.phrase(Phrase.QUESTION_PASSED, ctx.language).format(
                name=team_member(ctx.deal.salesperson_name, ctx.language), hours=ctx.deal.change_request_hours
            )
        if ctx.log.show_order is not None:
            parts = [without_questions(answer), done]
        elif done.rstrip().endswith(QUESTION_MARKS):
            parts = [without_closing_question(answer), done]
        else:
            parts = [done, answer]
        return " ".join(p for p in parts if p)

    async def plain_answer(self, ctx: AgentContext, text: str, config: RunnableConfig) -> str | None:
        """WP-H3 (15 Dec): the agent ended without a reply (an empty answer, or the call limit after a tool
        loop). One plain answer without tools, price-guarded like any reply, before a fixed line."""
        allowed = ctx.deal.allowed_prices if ctx.spec.may_quote_prices else ()
        tier = ModelTier.FAST if ctx.spec.tier is ModelTier.FAST else ModelTier.SMART
        try:
            reply = await compose(self.models.for_tier(tier), ctx, text, PLAIN_ANSWER, allowed, config)
        except Exception as exc:
            if not is_model_error(exc):
                raise
            log.warning("agent.plain_answer_failed", error=type(exc).__name__)
            return None
        log.info("agent.plain_answer", empty=not reply.strip())
        return reply.strip() or None

    async def resume(
        self, ctx: AgentContext, outcome: dict[str, Any], config: RunnableConfig
    ) -> tuple[str | None, RunStatus]:
        """Resume the pending approval wait; (None, "ok") when nothing is pending for the deal."""
        cfg: RunnableConfig = {**config, "configurable": {"thread_id": str(ctx.deal_id)}}
        if not (await self.quotation.aget_state(cfg)).interrupts:
            return None, "ok"
        res = await self.quotation.ainvoke(Command(resume=outcome), cfg, context=ctx, version="v2")
        status: RunStatus = "handoff" if res.value.get("status") == "handoff" else "ok"
        return res.value.get("reply"), status


def waits_for_us(before: DealContext, now: DealContext) -> bool:
    """Something began to wait for a person in this turn: a quotation to approve, a request, the buyer's final
    yes. 30 Dec (live check): our salesperson opened the deal to approve 20 units, and the note on it, written
    five messages earlier, said 15."""
    if before.deal_id != now.deal_id:
        return False
    asked = now.open_request is not None and now.open_request != before.open_request
    agreed = now.agreement == "locked" and before.agreement != "locked"
    return asked or agreed or (now.stage is DealStage.QUALIFIED and before.stage is DealStage.NEW)


def _status(log_: RunLog, graph_status: RunStatus) -> RunStatus:
    if log_.blocked:
        return "blocked"
    return "handoff" if log_.handoff or graph_status == "handoff" else "ok"


def _log_context(deal: DealContext) -> DealContext:
    """What the router decides from (WP-G4b; the allowed prices as a count only, never the figures). The
    deal as the AI sees it goes on the turn's Phoenix trace too (WP-G15)."""
    current_trail().deal(deal)
    log.debug(
        "turn.context",
        stage=str(deal.stage),
        ai_enabled=deal.ai_enabled,
        quiet_channels=",".join(deal.quiet_channels) or None,
        fallback_channels=",".join(deal.fallback_channels) or None,
        open_request=deal.open_request,
        allowed_prices=len(deal.allowed_prices),
    )
    return deal


def _log_route(
    rt: Route, conversation_id: uuid.UUID, turn: InboundTurn, history: History, others: str | None
) -> None:
    """WP-G4b: the router's decision was never logged, so a held or silent turn looked like a freeze. WP-G15:
    on the Phoenix trace too, with what the AI remembers (summary, recent turns, other channels)."""
    first_turn = history.turn_count == 0
    bind_ids(conversation_id=conversation_id)
    log.info(
        "turn.routed",
        action=rt.action,
        graph=rt.graph.value if rt.graph else None,
        role=rt.role.value,
        reason=rt.reason,
        first_turn=first_turn,
    )
    trail = current_trail()
    trail.session(conversation_id, turn.contact_ref)
    trail.memory(
        summary=history.summary,
        history=history.messages,
        turn_count=history.turn_count,
        other_channels=others,
    )
    trail.route(
        text=turn.text,
        action=rt.action,
        graph=rt.graph.value if rt.graph else None,
        role=rt.role.value,
        reason=rt.reason,
        first_turn=first_turn,
    )


def _tag(ctx: AgentContext) -> str:
    """What the AI's history notes beside its line: the role that wrote it, or our question in it: the next
    message is read as the answer (#302 / #303 a stop or a deletion, fix.md 1 "ordered before?"), or asking
    twice is what we count (fix.md 25)."""
    if ctx.log.confirm is not None:
        return CONFIRM_ROLES[ctx.log.confirm]
    if ctx.ask_known:
        return KNOWN_ROLE
    if ctx.log.link_question_sent:
        return f"{LINK_ROLE}:{','.join(ctx.log.link_held)}"
    return ctx.spec.role.value


def _log_long(reply: str, channel: str) -> None:
    """#292 (15 Dec): a chat reply is one to three sentences and one question; a longer one is logged (the
    model was asked; a list the buyer asked for is fine), so long replies can be found and the prompt
    tuned."""
    if channel not in CHAT_CHANNELS:
        return
    count = len([p for p in SENTENCE_END.split(reply.strip()) if p.strip()])
    if count > LONG_REPLY:
        log.info("turn.reply_long", sentences=count, channel=channel)


class AgentService:
    def __init__(
        self,
        *,
        databases: Databases,
        gateway: CrmGateway,
        models: ModelRouter,
        registry: AgentRegistry | None = None,
        prompts: PromptStore | None = None,
        knowledge: KnowledgeSearch | None = None,
        checkpointer: Checkpointer = None,
        tracer: Tracer | None = None,
        turns: TurnStore | None = None,
        live_minutes: int = 10,
        deal_summaries: bool = True,
        company: str = "pack",
        company_name: str = "the company",  # #229: the display name the AI introduces itself with
        web_turn_seconds: float = 25.0,  # #243: a website turn stops waiting after this
        llm_breaker: CircuitBreaker | None = None,
        on_spend: Callable[[Decimal], Awaitable[object]] | None = None,
        budget_left: Callable[[], Awaitable[bool]] | None = None,
        on_public_spend: Callable[[Decimal], Awaitable[object]] | None = None,
        public_budget_left: Callable[[], Awaitable[bool]] | None = None,
        price_second_opinion: bool = False,
        site_manifest: SiteManifestSource | None = None,
        specialists: bool = False,
        channel_links: ChannelLinks | None = None,
    ) -> None:
        self.db = databases
        self.gateway = gateway
        self.registry = registry or AgentRegistry()
        self.prompts = prompts or DefaultPromptStore()
        self.knowledge = knowledge
        self.tracer = tracer or Tracer()
        self.turns = turns or TurnStore()
        self.live_minutes = live_minutes  # §8.1 step 6 (CRM setting optout.live_minutes)
        self.company = company
        self.company_name = company_name
        self.web_turn_seconds = web_turn_seconds
        self._after: set[asyncio.Task[None]] = set()  # summaries written after a website reply
        self.llm_breaker = llm_breaker or CircuitBreaker()  # D30: 3 failures / 60 s -> 5 min
        self.on_spend = on_spend  # D34: the daily AI spend cap counts every run's cost
        self.budget_left = budget_left  # D34: at 100 % every channel degrades to hand-over
        # M6: the website's own sub-cap (default 30 % of the AI cap): when reached, website turns degrade to
        # the safe reply + hand-over while WhatsApp, Telegram and email keep their budget
        self.on_public_spend = on_public_spend
        self.public_budget_left = public_budget_left
        self.deal_summaries = deal_summaries  # §7A.2 deal-page summary (one fast-model call when due)
        self.runner = GraphRunner(models, self.registry, checkpointer)
        self.channel_links = channel_links  # 4 Dec: website -> Telegram deep links
        self.visit: uuid.UUID | None = None  # 28 Dec: the website visit it answers (`for_visit`)
        self.site_manifest = site_manifest  # D55 / D61: the published site map (kx.cms), cached there
        # D56: the product / manufacturing specialists answer with the fast model (the app turns them on)
        self.specialist_model: ModelSet | None = models.for_tier(ModelTier.FAST) if specialists else None
        # M7 layer 3: the app turns it on (KX_APP_PRICE_SECOND_OPINION, default on); off by default here, so
        # tests with scripted models do not spend a script line on it unless they ask for it. #326 (16 Dec):
        # a hard read, so the SMART tier (it runs only on a reply with money words the checks passed)
        self.price_check: PriceCheck | None = (
            PriceSecondOpinion(models.for_tier(ModelTier.SMART)) if price_second_opinion else None
        )

    def for_visit(self, visit: uuid.UUID) -> AgentService:
        """28 Dec (fix.md 3): the same service for one website visit: every tool and reading of its turns sees
        the CRM as that visit may (`CrmGateway.for_visit`)."""
        own = copy.copy(self)
        own.gateway, own.visit = self.gateway.for_visit(visit), visit
        return own

    async def memory_key(self, chat: str, deal_ref: uuid.UUID) -> str:
        """28 Dec (Hamthan, fix.md 30): the memory of this chat that belongs to the enquiry's buyer. One
        Telegram account may be used by several buyers (a link opened on a colleague's phone), and each has a
        memory of their own there, so the AI never carries one buyer's products and prices to another. All the
        enquiries of one buyer share theirs."""
        if self.db is None:  # unit tests wire the service without a database
            return chat
        buyer = (await self.gateway.deal_context(deal_ref)).contact
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            known = await TurnStore.memories(s, chat)
        for memory in known:
            if await self._is_of(memory, buyer):
                return memory.key
        if all(m.key != chat for m in known):
            return chat
        key = f"{chat}#{buyer.contact_id}"
        used = sum(m.key.startswith(key) for m in known)  # theirs once, before a colleague moved it
        log.info("turn.memory_of_another_buyer", memories=len(known))
        return f"{key}-{used}" if used else key

    async def _is_of(self, memory: Memory, buyer: ContactView) -> bool:
        if memory.contact_ref is not None:
            return memory.contact_ref in _records(buyer)
        if memory.deal_ref is None:
            return False
        try:  # a memory from before 28 Dec: the buyer of the enquiry it was on last
            return (await self.gateway.deal_context(memory.deal_ref)).contact.contact_id in _records(buyer)
        except DomainError:
            return False

    def _config(self, ctx: AgentContext, graph: str, run_id: uuid.UUID) -> RunnableConfig:
        return {
            "callbacks": [UsageMeter(ctx.log), *self.tracer.callbacks()],
            "run_name": graph,
            "metadata": Tracer.metadata(
                deal_ref=ctx.deal_id,
                role=ctx.spec.role.value,
                graph=graph,
                run_id=run_id,
                channel=ctx.channel,
                conversation_id=ctx.conversation_id,
            ),
            "recursion_limit": RECURSION_LIMIT,
        }

    async def handle_turn(self, turn: InboundTurn, deliver: Deliver | None = None) -> TurnResult:
        """One buyer message in, at most one reply out. WP-G4b (8 Dec): `turn.started` and `turn.finished`
        frame every turn (outcome, route, tokens, tools, guard results; the texts with KX_LOG_CONTENT), so a
        tester sees why a buyer got an answer, a holding line, a hand-over or nothing at all."""
        started = time.perf_counter()
        turn = replace(turn, text=visible_text(turn.text))  # #380: hidden characters never reach the AI
        with (
            bound_ids(deal_ref=turn.deal_id, channel=turn.channel),
            self.tracer.turn(  # WP-G15: the whole turn as one Phoenix trace
                "turn",
                text=turn.text,
                deal_ref=turn.deal_id,
                channel=turn.channel,
                trigger=turn.trigger_event,
                trigger_event_id=turn.trigger_event_id,
                thread_key=turn.thread_key,
                contact_ref=turn.contact_ref,
                stop_word=turn.stop_word or None,
                page=turn.site.page if turn.site is not None else None,
            ) as trail,
        ):
            trail.session(None, turn.contact_ref)
            log.info("turn.started", trigger=turn.trigger_event, **content(text=turn.text))
            result = await self._handle_turn(turn, deliver)
            run = result.log
            Tracer.finish(trail, reply=result.reply, outcome=result.status, run_log=run)
            trail.set(run_id=str(result.run_id) if result.run_id else None, language=result.language)
            log.info(
                "turn.finished",
                outcome=result.status,
                action=result.route.action,
                role=result.route.role.value,
                graph=result.route.graph.value if result.route.graph else None,
                reason=result.route.reason,
                ms=round((time.perf_counter() - started) * 1000),
                tokens_in=run.input_tokens,
                tokens_out=run.output_tokens,
                tools=",".join(f"{t.tool}:{t.status}" for t in run.tool_calls) or None,
                guards=",".join(f"{g.guard}:{g.action}" for g in run.guard_events) or None,
                handoff=run.handoff,
                stopped=run.stopped,
                moved_to=str(run.moved_to) if run.moved_to else None,
                run_id=str(result.run_id) if result.run_id else None,
                **content(reply=result.reply),
            )
            return result

    async def _handle_turn(self, turn: InboundTurn, deliver: Deliver | None = None) -> TurnResult:
        deal = _log_context(await self.gateway.deal_context(turn.deal_id))
        turn = replace(turn, contact_ref=deal.contact.contact_id)  # whose memory this is (fix.md 30)
        language = await self._language(turn, deal)
        if (stopped := await self._stop_flow(turn, language, deliver)) is not None:
            return stopped
        claim = None
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            conv_id = await TurnStore.open_conversation(
                s,
                thread_key=turn.thread_key,
                channel=turn.channel,
                deal_ref=deal.deal_id,
                contact_ref=turn.contact_ref,
                language=language,
            )
            history = await self.turns.history(s, conv_id)
            others = None
            if not deal.contact.guest:  # what was said on the buyer's own channels is not for this chat
                others = await TurnStore.other_channels(s, deal.deal_id, conv_id, _records(deal.contact))
            asked_for_link = await TurnStore.tagged(s, conv_id, LINK_ROLE)
            # #301 (16 Dec): the deal's state routes; the graph that answers reads the buyer's words
            rt = route(
                deal,
                channel=turn.channel,
                first_turn=history.turn_count == 0,
                disabled=self.registry.disabled(),
            )
            _log_route(rt, conv_id, turn, history, others)
            if rt.action in ("silent", "acknowledge", "hold"):
                await TurnStore.append(s, conv_id, "buyer", turn.text, language=language)
                if rt.action == "hold":  # D65: the fixed holding line, varied on a repeated ask
                    held = self._holding_line(rt, deal, history.messages, language)
                    await TurnStore.append(s, conv_id, "ai", held, role=rt.role.value, language=language)
            else:
                assert rt.graph is not None
                spec = self.registry.get(rt.role)
                claim = await RunStore.claim(
                    s,
                    trigger_event=turn.trigger_event,
                    trigger_event_id=turn.trigger_event_id,
                    graph=rt.graph.value,
                    role=rt.role.value,
                    deal_ref=deal.deal_id,
                    conversation_id=conv_id,
                    model=self.runner.models.for_tier(spec.tier).name,
                    prompt_version=self.prompts.system_prompt(spec, language).version,
                )
                if claim is None:  # this event's turn already ran (a redelivered job)
                    return TurnResult(None, rt, "duplicate", language)
                if claim.fresh:
                    await TurnStore.append(s, conv_id, "buyer", turn.text, language=language)
        if turn.channel not in CRM_RECORDS_INBOUND and (claim is None or claim.fresh):
            await self._timeline(deal.deal_id, "in", turn.channel, turn.text, AiRole.ORCHESTRATOR)
        if rt.action == "hold":  # D65 (#113): never silent; never a price or a decision on the request
            await self._say(turn, held, language, rt.role, deliver)
            why = "takeover_fallback" if rt.reason == "takeover_fallback" else "open_request"
            try:
                await self.gateway.realert(deal.deal_id, why, turn.channel, rt.role, words=turn.text)
            except Exception:  # the buyer has the holding line; a failed reminder must not fail the turn
                log.warning("agents.realert_failed", deal_ref=str(deal.deal_id), exc_info=True)
            return TurnResult(held, rt, "held", language)
        if rt.action in ("silent", "acknowledge"):  # opted out / taken over: the salesperson's inbox
            # D-9 (live test 18 Nov): with the AI paused nothing refreshed the deal summary, so the deal page
            # still described the old conversation while the buyer was asking for a new price.
            await self._refresh_deal_summary(conv_id, deal.deal_id, force=True)
            if rt.action == "silent":
                return TurnResult(None, rt, "silent", language)
            ack = self.prompts.phrase(Phrase.HANDOVER_ACK, language).format(
                name=deal.salesperson_name or team_member(None, language)
            )
            await self._say(turn, ack, language, AiRole.ORCHESTRATOR, deliver)
            return TurnResult(ack, rt, "acknowledged", language)

        said = [m.text for m in history.messages if isinstance(m, AIMessage)]
        ctx = AgentContext(
            deal=deal,
            spec=spec,
            channel=turn.channel,
            language=language,
            gateway=self.gateway,
            prompts=self.prompts,
            knowledge=self.knowledge,
            conversation_id=conv_id,
            asked_lately=lately_asked(said),  # #375
            asked_twice=twice_running(said),
            asked_once=once_asked(said, self.prompts, language, deal.stage),
            asked_channel=channel_asked(said),
            chat_so_far=transcript(history.messages),
            summary=history.summary,
            other_channels=others,
            replied_before=bool(history.summary) or bool(said),
            # a summary stands for the turns before the window: the first messages are long past
            replies=len(said) + (REFERENCE_FROM if history.summary else 0),
            told_numbers=numbers_told([*said, history.summary or ""]),
            price_check=self.price_check,
            site=turn.site,
            manifest=turn.manifest or await self._manifest(),
            on_action=turn.on_action,
            on_status=turn.on_status,
            specialist_model=self.specialist_model,
            channel_links=self.channel_links,
            turn_notes=turn.contact_notes,
            confirm_question=turn.confirm_question,
            confirm_value=turn.confirm_value,
            link_asked=asked_for_link,
            ask_known=turn.ask_known,
            listed=turn.listed,
            said_at=turn.said_at,
        )
        ctx.log.site_actions.extend(turn.site_actions)
        ctx.log.passed_on = turn.passed_on
        if looks_like_injection(turn.text):
            # D8: phones and emails are masked before the flag is stored (retention cannot reach every copy)
            flagged = mask_pii(turn.text[:200])
            ctx.log.guard_events.append(GuardEventRecord("injection", "flagged", {"text": flagged}))
        assert claim is not None
        send = _follow_moves(ctx, deliver, turn.retarget)
        if claim.unsent is not None:
            return await self._send_again(ctx, rt, claim.run_id, claim.unsent, send)
        return await self._execute(ctx, rt, claim.run_id, turn.text, history.messages, deliver=send)

    async def _language(self, turn: InboundTurn, deal: DealContext) -> str:
        """The language to answer in: the one they write in; a number, "ok" or an address goes on in the
        language of the chat (29 Dec); else the page's or the one on file."""
        if (said := written_in(turn.text)) is not None:
            await self._keep_language(deal, said)
            return said
        stored = turn.language or deal.contact.language
        language = reply_language(turn.text, await self.language_so_far(turn.thread_key, deal, stored))
        if language != DEFAULT_LANGUAGE and language == normalise_language(turn.language):
            await self._keep_language(deal, language)  # "10" on our Arabic pages
        return language

    async def _keep_language(self, deal: DealContext, said: str) -> None:
        """30 Dec (live check; SRS §11.4 and §23 scenario 7): the Requirement Summary, the quotation and its
        message go out in the language on the buyer's record. A buyer who wrote Arabic on our English website
        got all three in English: the language they write in is on their record from the first words in it."""
        if said == normalise_language(deal.contact.language) or deal.contact.guest:
            return
        try:
            patch = ContactPatch(language=said)
            await self.gateway.set_contact(deal.deal_id, patch, AiRole.ORCHESTRATOR)
        except Exception:  # the answer does not depend on it, and the next message tries again
            log.warning("turn.language_not_kept", deal_ref=str(deal.deal_id), exc_info=True)

    async def language_so_far(self, thread_key: str, deal: DealContext, stored: str) -> str:
        """The language this chat went on in, else (30 Dec, live check: an Arabic visitor opened the Telegram
        link and was greeted in English) the buyer's newest chat about this enquiry."""
        if self.db is None:
            return stored
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            said = await TurnStore.language_of(s, thread_key) or await TurnStore.language_on(s, deal.deal_id)
        return said or stored

    async def _language_on(self, deal: DealContext, channel: Channel) -> str:
        """The language of a message we start ourselves: the one the buyer's chat there went on in."""
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            return await TurnStore.language_on(s, deal.deal_id, channel) or deal.contact.language

    def _holding_line(
        self, rt: Route, deal: DealContext, history: Sequence[BaseMessage], language: str
    ) -> str:
        """#113 rule 3: a taken-over channel nobody answered within the fallback hours. An open request is
        held by the deal graph, which reads whether the message is about it (#251); its line is the same."""
        name = team_member(deal.salesperson_name, language)  # "Sara from our sales team"
        if rt.reason == "takeover_fallback":
            return self.prompts.phrase(Phrase.TAKEOVER_FALLBACK, language).format(name=name)
        return holding_line(self.prompts, deal.open_request, history, language, name)

    async def _manifest(self) -> SiteManifest | None:
        """The site map for a non-website turn (find_products on WhatsApp, Telegram or email); None when
        unavailable."""
        if self.site_manifest is None:
            return None
        try:
            return usable_manifest(await self.site_manifest.manifest())
        except Exception:
            log.warning("agents.manifest_unavailable", exc_info=True)
            return None

    async def _stop_flow(
        self, turn: InboundTurn, language: str, deliver: Deliver | None
    ) -> TurnResult | None:
        """#302 / #303 (16 Dec, Hamthan): nothing stops before the buyer confirms. An exact STOP / UNSUBSCRIBE
        (the only fixed rule) gets the one question "Do you want us to stop messaging you here?"; a stop or a
        deletion request in other words is read by the AI in the turn (`record_stop`), which asks the same
        way. The buyer's next message is read as the answer (the AI reads it, #301): only a yes stops (STOP
        again counts as yes); no answer is not a stop; anything else carries the conversation on. None: an
        ordinary turn."""
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            role, _ = await TurnStore.last_reply(s, turn.thread_key)
        pending = CONFIRM_KINDS.get(role or "")
        if pending is not None:
            if (pending == "stop" and turn.stop_word) or await self._confirmed_by(turn, pending, language):
                return await self._record_confirmed(turn, pending, language, deliver)
            if not turn.stop_word:
                log.info("turn.stop_confirm_not_yes", kind=pending)
                return None  # not a yes: nothing stopped, the conversation goes on
        if not turn.stop_word or CHANNEL_SCOPE.get(turn.channel) is None:
            return None  # the website chat is never stopped (3 Dec): the AI answers as usual
        return await self._ask_confirm(turn, "stop", language, deliver)

    async def _ask_confirm(
        self, turn: InboundTurn, kind: Literal["stop", "delete"], language: str, deliver: Deliver | None
    ) -> TurnResult:
        """The one confirm question, fixed and editable (`ai.stop_confirm` / `ai.delete_confirm`); the AI's
        history keeps it tagged so the next message is read as the answer."""
        question = self.prompts.phrase(CONFIRM_PHRASES[kind], language)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            conv_id = await TurnStore.open_conversation(
                s,
                thread_key=turn.thread_key,
                channel=turn.channel,
                deal_ref=turn.deal_id,
                contact_ref=turn.contact_ref,
                language=language,
            )
            await TurnStore.append(s, conv_id, "buyer", turn.text, language=language)
            await TurnStore.append(s, conv_id, "ai", question, role=CONFIRM_ROLES[kind], language=language)
        if turn.channel not in CRM_RECORDS_INBOUND:
            await self._timeline(turn.deal_id, "in", turn.channel, turn.text, AiRole.ORCHESTRATOR)
        await self._say(turn, question, language, AiRole.COMMUNICATION, deliver)
        log.info("turn.stop_confirm_asked", kind=kind, rule="stop_word")
        route = Route("reply", None, AiRole.COMMUNICATION, f"{kind}:confirm")
        return TurnResult(question, route, "ok", language)

    async def _confirmed_by(self, turn: InboundTurn, kind: Literal["stop", "delete"], language: str) -> bool:
        """The buyer's answer to our confirm question: only a clear yes is a yes (nothing ever stops on a
        guess)."""
        question = self.prompts.phrase(CONFIRM_PHRASES[kind], language)
        return await self._answer_to(question, turn.text, "stop_confirm", turn.deal_id) == "yes"

    async def _answer_to(
        self, question: str, text: str, which: Literal["stop_confirm", "known_buyer"], deal_ref: uuid.UUID
    ) -> Literal["yes", "no", "other"]:
        """The AI reads the buyer's answer to one question of ours (#301: no word list). A failed reading is
        no answer."""
        messages = [SystemMessage(CONFIRM_READ.format(question=question)), HumanMessage(text.strip()[:600])]
        run = RunLog()
        config = self.tracer.config(which, deal_ref=deal_ref)
        config["callbacks"] = [UsageMeter(run), *self.tracer.callbacks()]
        try:
            read = await (
                self.runner.models.for_tier(ModelTier.FAST)
                .structured(ConfirmAnswer)
                .ainvoke(messages, config)
            )
            answer = ConfirmAnswer.model_validate(read).answer
        except Exception as exc:
            cause = f"{which}_read_failed"
            log.warning(f"turn.{which}_read_failed", error=type(exc).__name__, cause=cause, fix=FIXES[cause])
            return "other"
        finally:
            await self._count_spend(run.cost_usd)
        log.info(f"turn.{which}_read", answer=answer)
        return answer

    async def known_answer(self, thread_key: str, text: str, deal_ref: uuid.UUID) -> KnownAnswer | None:
        """28 Dec (fix.md 1): what the buyer said to "Have you ordered with us before?", when that was our
        last question in this chat. None: it was not, or they said neither yes nor no; the two buyers then
        stay separate, and it is not asked again."""
        if self.db is None:
            return None
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            role, _ = await TurnStore.last_reply(s, thread_key)
        if role != KNOWN_ROLE:
            return None
        question = self.prompts.phrase(Phrase.KNOWN_BUYER, reply_language(text, None))
        answer = await self._answer_to(question, text, "known_buyer", deal_ref)
        return None if answer == "other" else answer

    async def _record_confirmed(
        self, turn: InboundTurn, kind: Literal["stop", "delete"], language: str, deliver: Deliver | None
    ) -> TurnResult | None:
        """The buyer said yes. A stop: this channel only (3 Dec); a deletion: every channel, the manager is
        told, the CRM hides the data at once and erases it after 30 days (#303). No reply: automation sends
        the one confirmation (the website chat shows it for a deletion). 28 Dec: a website chat that need not
        be the buyer's own gets one line instead: our team has the request."""
        scope = "all" if kind == "delete" else CHANNEL_SCOPE.get(turn.channel)
        if scope is None:
            return None
        stopped = await self.gateway.record_opt_out(
            turn.deal_id,
            scope=scope,
            exact_words=turn.text[:2000],
            reason=None,
            decided_by=f"buyer_confirmed:{kind}",
            actor=AiRole.COMMUNICATION,
            deletion_request=kind == "delete",
            channel=turn.channel,
        )
        line = None if stopped else self.prompts.phrase(Phrase.DELETION_WITH_TEAM, language)
        await self._log_buyer_turn(turn, language, answered=line)
        log.info("turn.stop_confirmed", kind=kind, scope=scope, recorded=stopped)
        if line is not None:
            await self._say(turn, line, language, AiRole.COMMUNICATION, deliver)
            route = Route("reply", None, AiRole.COMMUNICATION, f"{kind}:with_team")
            return TurnResult(line, route, "ok", language)
        route = Route("silent", None, AiRole.COMMUNICATION, f"{kind}:confirmed")
        run = RunLog(stopped=True, stop_scope=scope)
        return TurnResult(None, route, "silent", language, log=run)

    async def _log_buyer_turn(self, turn: InboundTurn, language: str, *, answered: str | None = None) -> None:
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            conv_id = await TurnStore.open_conversation(
                s,
                thread_key=turn.thread_key,
                channel=turn.channel,
                deal_ref=turn.deal_id,
                contact_ref=turn.contact_ref,
                language=language,
            )
            await TurnStore.append(s, conv_id, "buyer", turn.text, language=language)
            if answered is not None:
                role = AiRole.COMMUNICATION.value
                await TurnStore.append(s, conv_id, "ai", answered, role=role, language=language)

    async def resume_quotation(
        self,
        deal_id: uuid.UUID,
        outcome: dict[str, Any],
        *,
        trigger_event: str,
        trigger_event_id: uuid.UUID,
        deliver: Deliver | None = None,
        channel: Channel = "whatsapp",
    ) -> TurnResult | None:
        """The approval wait ends (approved, rejected or a correction): the quotation role tells the buyer on
        `channel`, the chat the deal's reply goes to, which sets the reply's form (#116: plain text on
        Telegram) and the channel of its timeline entry."""
        deal = await self.gateway.deal_context(deal_id)
        spec = self.registry.get(AiRole.QUOTATION)
        rt = Route("reply", GraphName.QUOTATION, AiRole.QUOTATION, f"quote_{outcome.get('kind')}")
        language = await self._language_on(deal, channel)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            claim = await RunStore.claim(
                s,
                trigger_event=trigger_event,
                trigger_event_id=trigger_event_id,
                graph=GraphName.QUOTATION.value,
                role=spec.role.value,
                deal_ref=deal_id,
                conversation_id=None,
                model=self.runner.models.for_tier(spec.tier).name,
                prompt_version=self.prompts.system_prompt(spec, language).version,
            )
        if claim is None:
            return None
        ctx = AgentContext(
            deal=deal,
            spec=spec,
            channel=channel,
            language=language,
            gateway=self.gateway,
            prompts=self.prompts,
            price_check=self.price_check,
        )
        with self.tracer.turn(
            "quotation.resume",
            text=f"approval outcome: {outcome.get('kind')}",
            deal_ref=deal_id,
            channel=channel,
            trigger=trigger_event,
            trigger_event_id=trigger_event_id,
        ) as trail:
            trail.deal(deal)
            result = await self._execute(ctx, rt, claim.run_id, None, (), deliver=deliver, outcome=outcome)
            Tracer.finish(trail, reply=result.reply, outcome=result.status, run_log=result.log)
            return result

    async def write_cover_note(
        self, deal_id: uuid.UUID, *, trigger_event: str, trigger_event_id: uuid.UUID
    ) -> str | None:
        """D9 / §11.4: the one natural line for the message that will carry the buyer's quotation (never the
        PDF), written per buyer when Approval 1 opens, so the salesperson sees it while approving. #246 (16
        Dec): the CRM drafts the first quote itself at full qualification, so the line no longer comes from
        the quotation graph's turn; without it (a model failure, the guard, the spend cap) the CRM uses one of
        its approved variants. FAST tier, no amount allowed; once per event; never after an opt-out."""
        deal = await self.gateway.deal_context(deal_id)
        if not deal.ai_enabled:
            return None
        if self.budget_left is not None and not await self.budget_left():
            log.info("agents.cover_note_skipped", deal_ref=str(deal_id), cause="spend_cap")
            return None
        spec = self.registry.get(AiRole.QUOTATION)
        language = deal.contact.language
        # the quote's channel sets the line's form (#116: plain text on Telegram)
        channel: Channel = _QUOTE_CHANNELS.get(deal.contact.quote_channel or "", "whatsapp")
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            claim = await RunStore.claim(
                s,
                trigger_event=trigger_event,
                trigger_event_id=trigger_event_id,
                graph=GraphName.QUOTATION.value,
                role=spec.role.value,
                deal_ref=deal_id,
                conversation_id=None,
                model=self.runner.models.for_tier(ModelTier.FAST).name,
                prompt_version=self.prompts.system_prompt(spec, language).version,
            )
        if claim is None:
            return None
        ctx = AgentContext(
            deal=deal,
            spec=spec,
            channel=channel,
            language=language,
            gateway=self.gateway,
            prompts=self.prompts,
            price_check=self.price_check,
        )
        started = time.perf_counter()
        config = self._config(ctx, GraphName.QUOTATION.value, claim.run_id)
        try:
            writer = self.runner.models.for_tier(ModelTier.FAST)
            note = cover_line(await compose(writer, ctx, "", COVER_NOTE, (), config))
        except Exception as exc:  # the approved variant goes out instead; the quote itself is not held up
            async with self.db.transaction(LogicalDb.AGENTS) as s:
                await RunStore.fail(s, claim.run_id, f"{type(exc).__name__}: {exc}")
            log.warning(
                "agents.cover_note_failed",
                deal_ref=str(deal_id),
                error=type(exc).__name__,
                cause="cover_note_not_written",
                fix=FIXES["cover_note_not_written"],
            )
            return None
        if note and not ctx.log.blocked:
            await self.gateway.set_cover_note(deal_id, note, spec.role)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            await RunStore.finish(
                s,
                claim.run_id,
                status=_status(ctx.log, "ok"),
                log=ctx.log,
                graph=GraphName.QUOTATION.value,
                deal_ref=deal_id,
                latency_ms=int((time.perf_counter() - started) * 1000),
                cost_usd=ctx.log.cost_usd,
            )
        log.info("agents.cover_note", deal_ref=str(deal_id), written=bool(note) and not ctx.log.blocked)
        return note if note and not ctx.log.blocked else None

    async def write_english(self, line_id: int, text: str, language: str | None) -> bool:
        """#323 (16 Dec): the English of a message line on the deal timeline, for the salesperson, stored once
        beside the original. No model call for an English line; skipped at the daily spend cap (D34), whose
        cost it counts; a model failure leaves the line untranslated (logged with its cause), never the
        buyer's conversation held up: this runs in its own job after the message was recorded."""
        if not staff_english.wanted(text, language):
            return False
        if self.budget_left is not None and not await self.budget_left():
            log.info("agents.english_skipped", line_id=line_id, cause="spend_cap")
            return False
        run = RunLog()
        try:
            english = await staff_english.translate(self.runner.models.for_tier(ModelTier.FAST), text, run)
        except Exception as exc:
            log.warning(
                "agents.english_failed",
                line_id=line_id,
                error=type(exc).__name__,
                cause="english_not_written",
                fix=FIXES["english_not_written"],
            )
            return False
        finally:
            await self._count_spend(run.cost_usd)
        saved = english is not None and await self.gateway.save_english(line_id, text, english)
        log.info("agents.english", line_id=line_id, language=language, saved=saved)
        return saved

    async def _count_spend(self, cost: Decimal) -> None:
        """D34: the daily AI spend cap counts work done outside a buyer turn too; metering never fails it."""
        if self.on_spend is None or not cost:
            return
        try:
            await self.on_spend(cost)
        except Exception:
            log.warning("agents.spend_record_failed", exc_info=True)

    async def _transcript(self, deal: DealContext) -> str | None:
        """The buyer's own conversation on the deal: its latest turns on every channel, oldest first. A
        website chat that need not be the buyer's own (28 Dec) reads only itself."""
        only = visit_thread(self.visit) if deal.contact.guest else None
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            return await TurnStore.other_channels(
                s,
                deal.deal_id,
                NO_CONVERSATION,
                _records(deal.contact),
                limit=TRANSCRIPT_TURNS,
                only=only,
            )

    async def _written_line(
        self,
        deal: DealContext,
        instruction: str,
        *,
        channel: Channel,
        language: str,
        run_name: str,
        cause: str,
    ) -> str | None:
        """One short message the AI writes outside a buyer turn, from the buyer's own conversation (#232 the
        win-back draft, #330 the day-10 reason): the communication role on the FAST tier, no price at all
        (the price guard regenerates once, then blocks), counted by the daily spend cap. None at the cap, on
        a block or on a model failure (logged with `cause`): the caller has its own fallback."""
        if self.budget_left is not None and not await self.budget_left():
            log.info("agents.line_skipped", run=run_name, deal_ref=str(deal.deal_id), cause="spend_cap")
            return None
        ctx = AgentContext(
            deal=deal,
            spec=self.registry.get(AiRole.COMMUNICATION),
            channel=channel,
            language=language,
            gateway=self.gateway,
            prompts=self.prompts,
            price_check=self.price_check,
            summary=await self._transcript(deal),
        )
        config: RunnableConfig = {"callbacks": [UsageMeter(ctx.log)], "run_name": run_name}
        try:
            text = await compose(
                self.runner.models.for_tier(ModelTier.FAST), ctx, "", instruction, (), config
            )
        except Exception as exc:
            log.warning(
                "agents.line_failed",
                run=run_name,
                deal_ref=str(deal.deal_id),
                error=type(exc).__name__,
                cause=cause,
                fix=FIXES[cause],
            )
            return None
        finally:
            await self._count_spend(ctx.log.cost_usd)
        text = clip_for_channel(text.strip(), channel)
        if not text or ctx.log.blocked:
            log.info("agents.line_blocked", run=run_name, deal_ref=str(deal.deal_id), blocked=ctx.log.blocked)
            return None
        log.info("agents.line_written", run=run_name, deal_ref=str(deal.deal_id))
        return text

    async def write_winback(self, due: WinbackDue) -> str | None:
        """#232 (16 Dec): the win-back draft for a deal LOST 3 days ago, in the buyer's language, for the
        salesperson to check and send (it never goes to the buyer from here). None: they write it."""
        deal = await self.gateway.deal_context(due.deal_ref)
        reason = due.lost_reason.replace("_", " ") if due.lost_reason else None  # "bought competitor"
        why = "; ".join(x for x in (reason, due.lost_note) if x) or "not recorded"
        return await self._written_line(
            deal,
            WINBACK.format(why=" ".join(why.split())[:300]),
            channel=due.channel,
            language=due.language,
            run_name="winback",
            cause="winback_not_written",
        )

    async def followup_line(self, deal_ref: uuid.UUID, language: str) -> str | None:
        """#330 (16 Dec), `FollowUpWriter`: the reason line of the day-10 follow-up, one line (a WhatsApp
        template variable holds no line break). None, and the fixed line goes, while a person runs the deal
        (the AI is off), at the spend cap, on a guard block or a failure."""
        try:
            deal = await self.gateway.deal_context(deal_ref)
        except Exception:
            log.warning("agents.followup_line_no_deal", deal_ref=str(deal_ref), exc_info=True)
            return None
        if not deal.ai_enabled:
            return None
        line = await self._written_line(
            deal,
            FOLLOWUP_LINE,
            channel="whatsapp",
            language=language,
            run_name="followup_line",
            cause="followup_line_not_written",
        )
        return " ".join(line.split())[:FOLLOWUP_LINE_CHARS] if line else None

    async def tell_buyer(
        self,
        deal_id: uuid.UUID,
        instruction: str,
        *,
        channel: Channel,
        trigger_event: str,
        trigger_event_id: uuid.UUID,
        deliver: Deliver | None = None,
        role: AiRole = AiRole.COMMUNICATION,
        remember: bool = True,
        safe: str | None = None,
        asks: bool = False,
    ) -> str | None:
        """A message the AI starts itself (no buyer turn), e.g. a declined change request (#123) or the
        question after the website's enquiry form (#85, the lead-qualification role). Written by `role` and
        checked by the price guard like a reply; once per trigger event (a redelivered event says nothing
        twice); never after an opt-out. #382 (27 Dec): a sender that refuses it for now (a limit, a switch)
        leaves the run failed, so the job's next try sends it (it stayed "running", and the next try said
        nothing); refused for good, None: the salesperson hears it from the sender's own report.
        27 Dec (live check): it is written with the chat in view ("Shall I note the delivery to Ajman?" came
        with an answer, to a buyer who had said so) and is kept in the chat on that channel, so the next reply
        knows it. `remember` False: the caller keeps it itself. 28 Dec (fix.md 15): `safe`, our own words for
        the same message, goes out when the AI's were refused twice; its question is checked like any
        reply's (14: the city was asked again beside the team's answer), unless it `asks` what the message
        is about."""
        deal = await self.gateway.deal_context(deal_id)
        if not deal.ai_enabled:
            return None
        spec = self.registry.get(role)
        language = await self._language_on(deal, channel)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            claim = await RunStore.claim(
                s,
                trigger_event=trigger_event,
                trigger_event_id=trigger_event_id,
                graph=GraphName.CONVERSATION.value,
                role=spec.role.value,
                deal_ref=deal_id,
                conversation_id=None,
                model=self.runner.models.for_tier(spec.tier).name,
                prompt_version=self.prompts.system_prompt(spec, language).version,
            )
        if claim is None:
            return None
        said = await self._said_on(deal_id, channel)
        ctx = AgentContext(
            deal=deal,
            spec=spec,
            channel=channel,
            language=language,
            gateway=self.gateway,
            prompts=self.prompts,
            price_check=self.price_check,
            chat_so_far=await self._transcript(deal) or "",
            replied_before=bool(said),
            asked_lately=lately_asked(said),
            asked_twice=twice_running(said),
            asked_once=once_asked(said, self.prompts, language),
            asked_channel=channel_asked(said),
        )
        started = time.perf_counter()
        with self.tracer.turn(  # WP-G15: a message the AI starts itself is a trace of its own
            "tell_buyer",
            text=instruction,
            deal_ref=deal_id,
            channel=channel,
            trigger=trigger_event,
            trigger_event_id=trigger_event_id,
            role=role.value,
        ) as trail:
            trail.deal(deal)
            try:
                reply = await compose(
                    self.runner.models.for_tier(spec.tier),
                    ctx,
                    "",
                    instruction,
                    deal.allowed_prices,
                    self._config(ctx, GraphName.CONVERSATION.value, claim.run_id),
                    safe=safe,
                )
                if questions_in(reply) and not asks:
                    reply = await self._with_right_question(ctx, deal, "", reply)
                reply = clip_for_channel(few_emojis(reply, channel), channel)
                told = deliver is None or await deliver(reply, language) is not False
            except Exception as exc:
                async with self.db.transaction(LogicalDb.AGENTS) as s:
                    await RunStore.fail(s, claim.run_id, f"{type(exc).__name__}: {exc}")
                raise
            Tracer.finish(trail, reply=reply, outcome=_status(ctx.log, "ok"), run_log=ctx.log)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            await RunStore.finish(
                s,
                claim.run_id,
                status=_status(ctx.log, "ok"),
                log=ctx.log,
                graph=GraphName.CONVERSATION.value,
                deal_ref=deal_id,
                latency_ms=int((time.perf_counter() - started) * 1000),
                cost_usd=ctx.log.cost_usd,
            )
        if not told:
            return None
        await self._timeline(deal_id, "out", channel, reply, spec.role)
        if remember:
            async with self.db.transaction(LogicalDb.AGENTS) as s:
                if (conv := await TurnStore.conversation_on(s, deal_id, channel)) is not None:
                    await TurnStore.append(s, conv, "ai", reply, role=spec.role.value, language=language)
        return reply

    async def _answer(
        self,
        ctx: AgentContext,
        rt: Route,
        *,
        text: str | None,
        history: Sequence[BaseMessage],
        config: RunnableConfig,
        outcome: dict[str, Any] | None,
    ) -> tuple[str | None, RunStatus]:
        """The graphs' reply, or D27's last resort: when every model fails (or Claude is cooling down after
        3 failures in 60 s) the buyer gets the safe reply and the deal goes to the salesperson."""
        if not self.llm_breaker.allow():
            return await self._safe_handover(ctx, "circuit_open")
        if self.budget_left is not None and not await self.budget_left():
            return await self._safe_handover(ctx, "spend_cap")
        if (
            ctx.channel in PUBLIC_CHANNELS
            and self.public_budget_left is not None
            and not await self.public_budget_left()
        ):
            return await self._safe_handover(ctx, "public_spend_cap")
        try:
            if outcome is not None:
                result = await self.runner.resume(ctx, outcome, config)
            else:
                assert text is not None
                result = await self.runner.run(rt, ctx, text, history, config)
        except GraphRecursionError:
            # ARIFA-007 (2 Dec Postman run): a graph that loops (the deal or quotation graph too, not only the
            # conversation agent, WP-E2) hands over with the safe reply; never a 500
            self.llm_breaker.release()
            log.warning("agents.step_limit_handover", deal_ref=str(ctx.deal_id))
            return await self._safe_handover(ctx, "GraphRecursionError")
        except Exception as exc:
            if not is_model_error(exc):
                self.llm_breaker.release()
                raise
            self.llm_breaker.failure()
            log.exception(
                "agents.all_models_failed",
                deal_ref=str(ctx.deal_id),
                error=type(exc).__name__,
                **with_why({}, exc),
            )
            return await self._safe_handover(ctx, type(exc).__name__)
        except BaseException:
            self.llm_breaker.release()
            raise
        self.llm_breaker.success()
        if any(g.action == "blocked" and g.guard not in _NO_HANDOVER for g in ctx.log.guard_events):
            # D27 "the price guard rejects twice" (one regeneration, then refused): the buyer gets the guard's
            # safe line and the salesperson an open request (#113: the chat goes on). A claims block (#117)
            # only replaces the sentence with "Our team will confirm." and never hands the deal over.
            await self._hand_over(ctx, "price_guard")
        return result

    async def _hand_over(self, ctx: AgentContext, why: str) -> None:
        ctx.log.handoff = True
        # WP-G4b: the AI stops on this deal and the salesperson gets it (breaker open, spend cap, guard ...)
        cause = _HANDOVER_CAUSES.get(why, "ai_models_down")
        log.warning("turn.handover", why=why, role=ctx.spec.role.value, cause=cause, fix=FIXES[cause])
        current_trail().set(handover_why=why)
        emit_metric(
            "VendorSwitch",
            1,
            company=self.company,
            field="llm",
            from_vendor="claude",
            to_vendor=f"handover:{why}",
        )
        try:
            await self.gateway.pause_ai(ctx.deal_id, "exception", ctx.spec.role)
        except Exception:  # the reply still goes; the salesperson sees the paused deal on retry
            log.exception("agents.handover_pause_failed", deal_ref=str(ctx.deal_id), why=why)

    async def _deal_now(self, ctx: AgentContext) -> DealContext:
        """The deal as it is now: a tool may have saved something this turn. No reply ever fails for it."""
        try:
            return await self.gateway.deal_context(ctx.deal_id)
        except Exception:
            log.warning("agents.deal_not_read_again", deal_ref=str(ctx.deal_id), exc_info=True)
            return ctx.deal

    async def _with_promised_link(self, ctx: AgentContext, reply: str) -> str:
        """WP-H2 (live website test, 15 Dec): "get your quotation on Telegram using the link below" with no
        link (the model never called offer_telegram_link). A website reply that promises the Telegram link
        carries it; not the answer to a stop (26 Dec, #380: it names /stop on Telegram and the unsubscribe
        link, and promised neither). 28 Dec (fix.md 25): while the buyer's name, or a phone or email, still
        has to be asked for, the promise gives way to that question (`_our_question`). 29 Dec (live check: "ok
        telegram, im eddie, eddie@..." was asked for the name): the tool may have looked before the details of
        the same message were saved, so what is missing is looked up again here; when nothing is, the link
        goes out now, in our own words, as the AI was told not to mention it."""
        if ctx.channel not in WEBSITE_CHANNELS or ctx.channel_links is None:
            return reply
        reply = ctx.channel_links.put_right(reply, ctx.deal_id)
        if "t.me/" in reply:
            return reply
        if any(call.tool == "record_stop" for call in ctx.log.tool_calls):
            return reply
        held = bool(ctx.log.link_held)
        if not held and not (TELEGRAM_WORD.search(reply) and LINK_WORD.search(reply)):
            return reply
        url = ctx.channel_links.telegram_url(ctx.deal_id)
        if url is None:
            log.warning(
                "turn.telegram_link_unavailable", cause="no_telegram_bot", fix=FIXES["no_telegram_bot"]
            )
            return reply
        ctx.log.link_held = ask_before_link(await self._deal_now(ctx), ctx.link_asked)
        if ctx.log.link_held:
            return "".join(p for p in pieces(reply) if not LINK_WORD.search(p)).strip()
        log.info("turn.telegram_link_added", held=held)
        ours = self.prompts.phrase(Phrase.TELEGRAM_LINK, ctx.language) if held else ""
        share = self.prompts.phrase(Phrase.TELEGRAM_LINK_SHARE, ctx.language)  # #365
        return "\n".join((f"{reply.rstrip()} {ours}".strip(), url, share))

    def _our_question(self, ctx: AgentContext) -> str | None:
        """The one question the system itself puts under this reply, in fixed words, so it never depends on
        what the AI wrote: an email or number in doubt (WP-H7), whether they ordered with us before (fix.md
        1), or the details before the Telegram link (fix.md 25)."""
        if ctx.confirm_question:
            return ctx.confirm_question
        key = Phrase.KNOWN_BUYER if ctx.ask_known else LINK_QUESTIONS.get(ctx.log.link_held)
        return self.prompts.phrase(key, ctx.language) if key is not None else None

    def _open(self, ctx: AgentContext, deal: DealContext) -> list[Needed]:
        """What the order still needs from the buyer now (28 Dec, fix.md 29)."""
        return still_open(ctx, deal)

    async def _with_right_question(
        self, ctx: AgentContext, deal: DealContext, buyer_text: str, reply: str
    ) -> str:
        head, question = await right_question(
            self.runner.models, ctx, deal, buyer_text, reply, self._open(ctx, deal)
        )
        return head if question is None else beneath(head, question)

    async def _said_on(self, deal_id: uuid.UUID, channel: Channel) -> list[str]:
        """Our own messages in the buyer's chat on this channel, oldest first."""
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            conv = await TurnStore.conversation_on(s, deal_id, channel)
            if conv is None:
                return []
            return [m.text for m in (await self.turns.history(s, conv)).messages if isinstance(m, AIMessage)]

    async def _ask_team(
        self, ctx: AgentContext, buyer_text: str, reply: str, before: str | None
    ) -> tuple[str, bool]:
        """#376 (26 Dec, Hamthan: a promise only with a real task) and decision 6 (28 Dec): what the AI passed
        on, or left to our team in its reply, becomes a card for the salesperson and the manager with the
        buyer's words, our message `before` it and the AI's answer, which they confirm or correct. 28 Dec
        (fix.md 7: "per day 5kg ig" became a request): when the buyer only answered our own question, there is
        nothing to confirm, so the promise goes and no card is opened. The quotation the AI just asked for has
        its own approval. Returns the reply, and whether this turn told our team."""
        passed = self.prompts.phrase(Phrase.QUESTION_PASSED, ctx.language).format(
            name=team_member(ctx.deal.salesperson_name, ctx.language), hours=ctx.deal.change_request_hours
        )
        asked = ctx.log.questions
        if not asked:
            if (promise := self._promise(ctx, buyer_text, reply)) is None:
                return (with_passed_line(reply, passed) if ctx.log.passed_on else reply), False
            if not await buyer_asked(self.runner.models, ctx, buyer_text, promise):
                return await self._without_promise(ctx, buyer_text, reply, promise), False
            log.info("turn.promise_needs_task", **content(promise=promise))
            asked = [buyer_text.strip()]
        fields = tuple(ChangeField(field="question", requested=q[:500]) for q in asked)
        try:
            await self.gateway.raise_change_request(
                ctx.deal_id,
                "question",
                buyer_text,
                fields,
                ctx.spec.role,
                ai_answer=own_answer(reply, passed),
                chat_before=before,
            )
        except Exception:  # the reply still goes; the log says that nobody was told
            log.exception("turn.promise_without_task", cause="team_not_told", fix=FIXES["team_not_told"])
            return reply, False
        ctx.log.passed_on = True
        reply = with_passed_line(reply, passed)
        who = first_name(ctx.deal.salesperson_name)
        if not (who and who in reply) and promised_answer(reply) is None:  # they hear who confirms it
            reply = before_the_question(reply, passed)
        return reply, True

    @staticmethod
    def _promise(ctx: AgentContext, buyer_text: str, reply: str) -> str | None:
        """The sentence of our reply that leaves something to our team, which nobody was told in this turn."""
        if ctx.log.passed_on or ctx.log.handoff or not buyer_text.strip():
            return None
        unknown = not_known(reply)  # 27 Dec: "our product information doesn't say ..." is theirs to answer
        if unknown is not None or ctx.log.quote_requested:
            return unknown
        return promised_answer(reply, before_quote=ctx.deal.stage in BEFORE_QUOTE)

    async def _without_promise(self, ctx: AgentContext, text: str, reply: str, promise: str) -> str:
        """The reply without a promise nobody asked for; when nothing else is left, one plain answer."""
        log.info("turn.promise_dropped", **content(promise=promise))
        left, more = reply, promise
        while more:  # "Our team will check it. They will let you know."
            left = without_sentence(left, more)
            more = self._promise(ctx, text, left) or ""
        if left:
            return left
        config: RunnableConfig = {"callbacks": [UsageMeter(ctx.log)], "run_name": "plain_answer"}
        return await self.runner.plain_answer(ctx, text, config) or reply

    def _where_to_answer(self, ctx: AgentContext, deal: DealContext) -> str | None:
        """#376: a website buyer's question went to our team and we have no way to reach them: that is the
        reply's one question, asked once in a conversation."""
        if ctx.channel != "web_chat" or ctx.asked_channel or channel_chosen(deal):
            return None
        return self.prompts.phrase(Phrase.NEXT_CHANNEL_ANSWER, ctx.language)

    async def website_greeting(self, site: SiteContext, language: str) -> tuple[str | None, Decimal]:
        """#233 / #308 (16 Dec): the greeting a new website visitor gets before writing, written by the FAST
        model from the page, with the AI line (#229); None when the model fails or the text breaks a rule
        (an amount: the price guard allows none). Returns its cost for the AI budgets."""
        run_log = RunLog()
        prompt = WEBSITE_GREETING.format(
            company=self.company_name, language=language_name(language), page=site.summary()
        )
        try:
            msg = (
                await self.runner.models.for_tier(ModelTier.FAST)
                .runnable()
                .ainvoke(
                    [SystemMessage(prompt), HumanMessage("Write the greeting now.")],
                    {"callbacks": [UsageMeter(run_log)], "run_name": "website_greeting"},
                )
            )
        except Exception as exc:
            log.warning(
                "website.greeting_failed",
                error=type(exc).__name__,
                cause="greeting_not_written",
                fix=FIXES["greeting_not_written"],
            )
            return None, run_log.cost_usd
        text = few_emojis(msg.text.strip(), "web_chat")
        if not text or not check_prices(text, (), default_currency="AED").ok:
            log.info("website.greeting_dropped", empty=not text)
            return None, run_log.cost_usd
        intro = self.prompts.phrase(Phrase.ASSISTANT_INTRO, language).format(company=self.company_name)
        return with_intro_line(text, intro), run_log.cost_usd

    async def _answer_in_time(
        self,
        ctx: AgentContext,
        rt: Route,
        text: str | None,
        history: Sequence[BaseMessage],
        *,
        config: RunnableConfig,
        outcome: dict[str, Any] | None,
    ) -> tuple[str | None, RunStatus]:
        """The graphs' answer; #243 (16 Dec): on the website within `web_turn_seconds`, never frozen."""
        limit = self.web_turn_seconds if ctx.channel in WEBSITE_CHANNELS else None
        try:
            async with asyncio.timeout(limit):
                return await self._answer(ctx, rt, text=text, history=history, config=config, outcome=outcome)
        except TimeoutError:
            return self._too_slow(ctx), "ok"

    def _too_slow(self, ctx: AgentContext) -> str:
        """#243 (16 Dec): a website turn that passes its limit stops waiting: the visitor gets the short line
        and the next question instead of a frozen chat, and the log names the models of the turn."""
        models = sorted({self.runner.models.for_tier(t).name for t in (ModelTier.FAST, ModelTier.SMART)})
        log.warning(
            "turn.website_too_slow",
            seconds=self.web_turn_seconds,
            models=",".join(models),
            cause="website_turn_slow",
            fix=FIXES["website_turn_slow"],
        )
        return self._fallback(ctx, ctx.deal)

    def _fallback(self, ctx: AgentContext, deal: DealContext) -> str:
        """The fallback line and the next question for the order; an offer asks its own."""
        line = self._fallback_line(ctx)
        if ctx.log.offer is not None and not ctx.log.blocked:
            ctx.log.no_question = True
            return f"{line} {self.prompts.phrase(Phrase.OFFER_QUESTION, ctx.language)}"
        return _with_ours(ctx, line, deal)

    def _fallback_line(self, ctx: AgentContext) -> str:
        """The safe line; #243 (17 Dec live test): when the CRM made a counter-offer during this turn, the
        offer in fixed words instead, so the buyer never accepts "your last offer" without having read it.
        27 Dec (live check): the same for a quotation requested in this turn; the buyer had given everything
        and read only the safe line. And for a change saved on their order: our own line for it (the new
        summary goes right below)."""
        if ctx.log.offer is not None and not ctx.log.blocked:
            return ctx.log.offer.line(self.prompts, ctx.language)
        if ctx.log.order_line is not None:
            return ctx.log.order_line
        if ctx.log.quote_requested:
            return self.prompts.phrase(Phrase.QUOTE_IN_PREPARATION, ctx.language)
        return self.prompts.phrase(Phrase.SAFE_REPLY, ctx.language)

    def _with_intro(self, ctx: AgentContext, reply: str, history: Sequence[BaseMessage]) -> str:
        """#229 (16 Dec), 27 Dec: the first reply of a conversation (on any channel) says her name and that
        she is the company's AI assistant. When the AI's own reply does not say it, the fixed, editable line
        goes in: after a short greeting ("Hello Ahmed!"), else first."""
        if any(isinstance(m, AIMessage) for m in history):
            return reply
        intro = self.prompts.phrase(Phrase.ASSISTANT_INTRO, ctx.language).format(company=self.company_name)
        return with_intro_line(reply, intro)

    async def _safe_handover(self, ctx: AgentContext, why: str) -> tuple[str, RunStatus]:
        """D27's last resort, then (WP-H3, 15 Dec) the next question from the deal, so the buyer is never left
        with "Let me check" alone."""
        await self._hand_over(ctx, why)
        return self._fallback(ctx, await self._deal_now(ctx)), "handoff"

    async def _channel_read(self, ctx: AgentContext, text: str, history: Sequence[BaseMessage]) -> str | None:
        """30 Dec (live check): where the quotation goes, as the buyer says it in answer to our question or in
        a message that names an address. Read beside the AI's answer, like the contact check, so nobody waits
        for it. Only a first choice: a change is read when the AI saves one (46)."""
        contact, stage = ctx.deal.contact, ctx.deal.stage
        if contact.preferred_channel in _WRITTEN or contact.guest or stage not in BEFORE_QUOTE:
            return None
        ours = next((m.text for m in reversed(history) if isinstance(m, AIMessage)), "")
        question = next((q for q in reversed(questions_in(ours)) if channel_asked([q])), None)
        found = read_contact(text)
        if ctx.channel in SPOKEN or (question is None and not found.emails and not found.phones):
            return None
        return await first_choice(self.runner.models.for_tier(ModelTier.FAST), ctx, question, text)

    async def _channel_kept(self, ctx: AgentContext, text: str, chosen: str | None, reply: str) -> str:
        """The system saves that choice when the AI did not: now and then it kept the address only, and a
        complete order waited for a channel the buyer had already named. After everything else in the message,
        because the quotation starts at the save that completes the order ("Telegram please, but make it 20").
        Returns the reply without a question for what they just said."""
        if chosen is None or ctx.log.stopped or ctx.log.confirm is not None:
            return reply
        before = await self._deal_now(ctx)
        if before.contact.preferred_channel in _WRITTEN:
            return reply
        patch = with_buyer_words(ContactPatch.model_validate({"preferred_channel": chosen}), text)
        try:
            await self.gateway.set_contact(ctx.deal_id, patch, ctx.spec.role)
            ctx.deal = await self.gateway.deal_context(ctx.deal_id)
        except Exception:  # the AI asks again, as before
            log.warning("turn.channel_not_saved", deal_ref=str(ctx.deal_id), exc_info=True)
            return reply
        log.info("turn.channel_kept", channel=chosen)
        what_it_started(ctx, before, new_too=False)
        website = ctx.channel in WEBSITE_CHANNELS and ctx.channel_links is not None
        if website and chosen == "telegram" and not ctx.log.link_held:  # the link goes under this reply
            ctx.log.link_held = ("contact",)
        for question in questions_in(reply):
            if channel_asked([question]):
                reply = without_one(reply, question) or reply
        return reply

    async def _execute(
        self,
        ctx: AgentContext,
        rt: Route,
        run_id: uuid.UUID,
        text: str | None,
        history: Sequence[BaseMessage],
        *,
        deliver: Deliver | None,
        outcome: dict[str, Any] | None = None,
    ) -> TurnResult:
        assert rt.graph is not None
        started, before = time.perf_counter(), ctx.deal
        config = self._config(ctx, rt.graph.value, run_id)
        kept: str | None = None  # #179: what the AI's history keeps of the reply (the check without values)
        made: Unsent | None = None
        told: bool | datetime | None = None
        # #179: the answer to a contact check is read while the AI answers (checkpoint 1, 16 Dec: read first,
        # it added 2 s to the turn and passed the website's 25-second limit)
        reading = channel = None
        if text is not None:
            reading = asyncio.create_task(self._read_check_answer(ctx, text, history))
            channel = asyncio.create_task(self._channel_read(ctx, text, history))
        try:
            reply, graph_status = await self._answer_in_time(
                ctx, rt, text, history, config=config, outcome=outcome
            )
            if text is not None and reading is not None and channel is not None:
                await reading
                reply = await self._channel_kept(ctx, text, await channel, reply or "")
            if ctx.log.stopped:  # #42 / #118: the stop is recorded; the system sends the one confirmation
                reply = None
            if reply or ctx.log.confirm is not None:  # #302: the confirm question goes out even without text
                reply, kept = await self._finished(ctx, rt, text, reply or "", history)
                made = Unsent(
                    reply,
                    kept,
                    _tag(ctx),
                    _status(ctx.log, graph_status),
                    ctx.language,
                    ctx.log.moved_to,
                )
                told = None if deliver is None else await deliver(reply, ctx.language)
                if told is False:
                    reply = None  # #382: the buyer never reads it: not in the AI's memory, nor as sent
        except Exception as exc:
            for task in (reading, channel):
                if task is not None and not task.done():
                    task.cancel()
            async with self.db.transaction(LogicalDb.AGENTS) as s:
                await RunStore.fail(s, run_id, f"{type(exc).__name__}: {exc}", unsent=made)
            await self._spent(ctx)  # the models were paid all the same
            raise
        status = _status(ctx.log, graph_status)
        buyer = await self._who_it_is_now(ctx)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            if ctx.log.moved_to is not None and ctx.conversation_id is not None:
                await TurnStore.set_deal(s, ctx.conversation_id, ctx.log.moved_to)  # #115, 4 Dec
            if buyer is not None and ctx.conversation_id is not None:
                await TurnStore.set_buyer(s, ctx.conversation_id, buyer)
            if reply and ctx.conversation_id is not None:
                await TurnStore.append(
                    s,
                    ctx.conversation_id,
                    "ai",
                    kept or reply,
                    role=_tag(ctx),
                    language=ctx.language,
                )
            await RunStore.finish(
                s,
                run_id,
                status=status,
                log=ctx.log,
                graph=rt.graph.value,
                deal_ref=ctx.deal_id,
                latency_ms=int((time.perf_counter() - started) * 1000),
                cost_usd=ctx.log.cost_usd,
            )
        if reply:
            left_at = told if isinstance(told, datetime) else None
            await self._timeline(ctx.deal_id, "out", ctx.channel, reply, ctx.spec.role, at=left_at)
        await self._spent(ctx)
        await self._summed_up(ctx, before, waiting=deliver is None, force=status == "handoff")
        return TurnResult(reply, rt, status, ctx.language, run_id, ctx.log)

    async def _summed_up(self, ctx: AgentContext, before: DealContext, *, waiting: bool, force: bool) -> None:
        """The AI's memory and the deal page's summary, after the reply. `waiting`: the caller hands the reply
        over itself when this returns; `before`: the deal as the turn began."""
        if ctx.conversation_id is None:
            return
        summaries = self._summaries(ctx.conversation_id, ctx.deal_id, before, force=force)
        if waiting and ctx.channel in WEBSITE_CHANNELS:
            # 27 Dec ("more than 10 seconds is too slow"): the website shows the reply once the turn returns,
            # and the summaries took up to 6 of its seconds. The next message loses nothing: the history keeps
            # the turns that are not in the summary yet.
            task = asyncio.create_task(summaries)
            self._after.add(task)
            task.add_done_callback(self._after.discard)
        else:
            await summaries

    async def has_unsent(self, event_id: uuid.UUID) -> bool:
        """The turn of this event is finished, and its reply waits to be sent again."""
        if self.db is None:
            return False
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            return await RunStore.has_unsent(s, event_id)

    async def _spent(self, ctx: AgentContext) -> None:
        """What the turn cost, for the daily AI budget (D34) and the website's part of it (M6)."""
        await self._count_spend(ctx.log.cost_usd)
        if ctx.log.cost_usd and ctx.channel in PUBLIC_CHANNELS and self.on_public_spend is not None:
            try:
                await self.on_public_spend(ctx.log.cost_usd)
            except Exception:  # metering must never fail the buyer's turn
                log.warning("agents.spend_record_failed", exc_info=True)

    async def _send_again(
        self, ctx: AgentContext, rt: Route, run_id: uuid.UUID, unsent: Unsent, deliver: Deliver | None
    ) -> TurnResult:
        """The job's next try after a failed send: the same words, and nothing is read or decided again."""
        assert rt.graph is not None
        ctx.log.moved_to = unsent.moved_to
        try:
            told = deliver is None or await deliver(unsent.reply, unsent.language) is not False
        except Exception as exc:
            async with self.db.transaction(LogicalDb.AGENTS) as s:
                await RunStore.fail(s, run_id, f"{type(exc).__name__}: {exc}", unsent=unsent)
            raise
        log.info("turn.sent_again", told=told)
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            if ctx.conversation_id is not None:
                if unsent.moved_to is not None:
                    await TurnStore.set_deal(s, ctx.conversation_id, unsent.moved_to)
                if told:
                    text, lang = unsent.kept or unsent.reply, unsent.language
                    await TurnStore.append(
                        s, ctx.conversation_id, "ai", text, role=unsent.role, language=lang
                    )
            await RunStore.finish(
                s,
                run_id,
                status=unsent.status,
                log=ctx.log,
                graph=rt.graph.value,
                deal_ref=ctx.deal_id,
                latency_ms=0,
            )
        if told:
            await self._timeline(ctx.deal_id, "out", ctx.channel, unsent.reply, ctx.spec.role)
        reply = unsent.reply if told else None
        return TurnResult(reply, rt, unsent.status, unsent.language, run_id, ctx.log)

    async def _who_it_is_now(self, ctx: AgentContext) -> uuid.UUID | None:
        """The details given in this turn may have shown who the buyer is (D-4): the chat's memory goes with
        them. None: nothing changed."""
        if not any(call.tool == "set_contact" for call in ctx.log.tool_calls):
            return None
        return (await self._deal_now(ctx)).contact.contact_id

    async def _summaries(
        self, conversation_id: uuid.UUID, deal_ref: uuid.UUID, before: DealContext, *, force: bool
    ) -> None:
        """What we keep of a turn once the buyer has their reply: the AI's rolling memory and the deal page's
        summary (§7A.2: refreshed every few turns, at hand-over and when a person has something to do). It
        never fails the turn."""
        try:
            await self.turns.summarise(
                self.db,
                self.runner.models.for_tier(ModelTier.FAST),
                conversation_id,
                self.tracer.config("memory.summary", conversation_id=conversation_id, deal_ref=deal_ref),
            )
        except Exception:  # summary is an optimisation
            log.warning("agents.summary_failed", conversation_id=str(conversation_id), exc_info=True)
        await self._refresh_deal_summary(conversation_id, deal_ref, force=force, before=before)

    async def settled(self) -> None:
        """Wait for the summaries still being written after a website reply (tests, a clean shutdown)."""
        await asyncio.gather(*tuple(self._after), return_exceptions=True)

    async def _finished(
        self, ctx: AgentContext, rt: Route, text: str | None, reply: str, history: Sequence[BaseMessage]
    ) -> tuple[str, str | None]:
        """The graph's answer as the buyer reads it, and what the AI's history keeps (None: the same)."""
        if ctx.log.confirm is not None:  # #302 / #303: the AI read a stop or a deletion: the one question
            return self.prompts.phrase(CONFIRM_PHRASES[ctx.log.confirm], ctx.language), None
        reply = self._own_words(ctx, reply, to_a_message=text is not None)
        if text is None:
            reply = await self._with_promised_link(ctx, reply)
            return clip_for_channel(few_emojis(reply, ctx.channel), ctx.channel), None
        said = [m.text for m in history if isinstance(m, AIMessage)]
        reply = not_again(reply, said) if _only_an_address(text) else reply
        await self._keep_price_wish(ctx, text, reply)
        if ctx.log.show_order is None and not names_all(reply, ctx.log.order_values):
            reply = f"{ctx.log.order_line} {reply}"  # 28 Dec (fix.md 29): always what was changed
        # #376: before the closing question is written, on the AI's own words
        reply, told = await self._ask_team(ctx, text, reply, said[-1] if said else None)
        reply = await self._with_promised_link(ctx, reply)
        ours, end = self._our_question(ctx), _End(ctx.log.show_order)
        if ours is None:
            reply, end = await self._how_it_ends(ctx, text, reply, said, told=told)
            if end.show is None:  # 30 Dec (live check): "the order summary shown below", and none was
                reply = without_summary_below(reply) or reply
        elif not ctx.confirm_question:
            reply = without_questions(reply)  # ours is the reply's one question
            reply = without_asking(reply) if ctx.log.link_held else reply
        reply = few_emojis(reply, ctx.channel)  # #295
        reply = self._with_intro(ctx, reply, history)  # the first reply says it is the AI assistant (#229)
        _log_long(reply, ctx.channel)
        reply = clip_for_channel(reply, ctx.channel)  # what follows is never cut off (WP-H7 review)
        if ours is not None:
            reply, _ = await self._with_order(ctx, reply, _End("overview" if end.show else None))
            log_ = ctx.log
            log_.link_question_sent = bool(log_.link_held) and not (ctx.confirm_question or ctx.ask_known)
            return with_confirm_question(reply, ours, ctx.confirm_value), None
        return await self._with_order(ctx, reply, end)

    def _own_words(self, ctx: AgentContext, reply: str, *, to_a_message: bool) -> str:
        """The AI's words as a buyer may read them: no note to itself, no approval nobody gave (27 Dec), the
        enquiry reference ID by its name (#374), foil in kg."""
        reply = without_inner_notes(reply)
        reply = (without_approval_claim(reply) if to_a_message else reply) or self._fallback_line(ctx)
        reply = said_once(enquiry_reference(without_site_ids(reply, ctx.manifest)))
        who, items = ctx.deal.salesperson_name, [r.item_name or r.product_text for r in ctx.deal.requirements]
        known = " ".join(i for i in items if i)
        reply = one_referral(reply, who, ctx.deal.salesperson_phone, known) or reply
        reply = by_name(reply, who) if ctx.language == "en" else reply
        foil = {
            r.units: r.quantity for r in ctx.deal.requirements if r.unit == "kg" and r.units and r.quantity
        }
        return foil_in_kg(reply, foil)

    async def _keep_price_wish(self, ctx: AgentContext, text: str, reply: str) -> None:
        """30 Dec (live check): "can you do 0.30 per piece?" before any quotation, and we said "I've noted
        your target". Nobody had: our salesperson now reads it on the deal, in the buyer's words."""
        noted = any(c.tool in ("add_timeline", "raise_change_request") for c in ctx.log.tool_calls)
        said_so = figures(text) and _WISH_NOTED.search(reply) is not None
        if noted or not said_so or ctx.deal.stage not in BEFORE_QUOTE:
            return
        note = f'The buyer named a price before our quotation: "{text.strip()[:500]}"'
        try:
            await self.gateway.add_timeline(ctx.deal_id, "ai_note", note, ctx.spec.role)
        except Exception:  # their message is on the deal all the same
            log.warning("turn.price_wish_not_kept", deal_ref=str(ctx.deal_id), exc_info=True)

    async def _how_it_ends(
        self, ctx: AgentContext, text: str, reply: str, said: Sequence[str], *, told: bool
    ) -> tuple[str, _End]:
        """28 Dec (Hamthan, fix.md 28, 29): the summary of the order when it is due, else the one question
        that is really needed, else nothing."""
        deal = await self._deal_now(ctx)
        show = ctx.log.show_order
        # 30 Dec (live check): the summary stood under the Telegram link, and again on Telegram a moment later
        moving = ctx.channel in WEBSITE_CHANNELS and "t.me/" in reply
        if show == "confirm" or (self._first_summary_due(ctx, deal) and not moving):
            return reply, _End("confirm")
        if told and (where := self._where_to_answer(ctx, deal)) is not None:
            return without_closing_question(reply), _End(show, where)
        if ctx.log.no_question or ctx.log.ask_again:
            return reply, _End(show)
        if self._after_no_stop(said) and self._yes_still_open(ctx, deal, ()) is not None:
            return without_questions(reply) or reply, _End("confirm")  # "no, go on": what waited for a yes
        waits, open_ = self._yes_still_open(ctx, deal, said) if show is None else None, self._open(ctx, deal)
        reply, question = await right_question(
            self.runner.models, ctx, deal, text, one_detail(reply, open_), open_, summary=waits
        )
        if question is None:
            if (which := self._which_item(ctx, deal, said, reply)) is not None:
                return reply, _End(show, which)
            if await self._item_left_to_team(ctx, deal, text, reply):
                due = self._first_summary_due(ctx, await self._deal_now(ctx))
                return reply, _End("confirm" if due else show)
            return reply, _End(show)
        if question == waits:
            return reply, _End("confirm")
        log.info("turn.follow_up_added", role=ctx.spec.role.value, **content(question=question))
        return reply, _End(show, question)

    def _after_no_stop(self, said: Sequence[str]) -> bool:
        """Our last message was "Do you want us to stop messaging you here?", and they do not (a yes never
        gets here)."""
        asked = {self.prompts.phrase(p, language) for p in CONFIRM_PHRASES.values() for language in LANGUAGES}
        return bool(said) and said[-1].strip() in asked

    def _which_item(
        self, ctx: AgentContext, deal: DealContext, said: Sequence[str], reply: str
    ) -> str | None:
        """30 Dec (live check: "12 units of an aluminium container"): everything else is known, and no product
        of ours is named, so our salesperson would only have to ask. Asked once; then it is theirs."""
        only_that = tuple(deal.missing_fields) == ("product_details",)
        if deal.stage is not DealStage.NEW or not only_that or questions_in(reply):
            return None
        vague = next(
            (r for r in deal.requirements if r.product_sku is None and not r.spec.get("website_product")),
            None,
        )
        if vague is None or not vague.product_text or MODEL_NO.search(vague.product_text):
            return None  # "8325 lid": which item that is, is ours to find
        named = set(_NAME_WORDS.findall(vague.product_text.casefold()))
        which = [q for q in ctx.asked_lately if detail_of(q) is None]  # not "how many aluminium containers?"
        if any(len(named & set(_NAME_WORDS.findall(q.casefold()))) > 1 for q in which):
            return None  # we just asked which of them it is, in other words
        question = self.prompts.phrase(Phrase.NEXT_WHICH_ITEM, ctx.language)
        head = question.split("{product}")[0]
        if any(head in text and question.rsplit("{product}")[-1] in text for text in said):
            return None
        return question.format(product=vague.product_text)

    async def _items_read(self, ctx: AgentContext, deal: DealContext, text: str) -> bool:
        """The items the chat makes clear, saved by us: the order is complete then and is quoted by itself."""
        for line in deal.requirements:
            product = line.spec.get("website_product")
            if line.product_sku is not None or not product:
                continue
            items = await self.gateway.product_variants(str(product), deal_id=deal.deal_id)
            listed = "\n".join(f"- {v.sku}: {v.description} ({v.packing or v.unit})" for v in items)
            # 30 Dec (live check): "standard round" was said on the website, the last detail on Telegram
            chat = "\n".join(x for x in (ctx.other_channels, ctx.summary, ctx.chat_so_far) if x)
            prompt = ITEM_READ.format(
                line=line.product_text or product, items=listed, chat=f"{chat}\nBuyer: {text}"
            )
            config: RunnableConfig = {"callbacks": [UsageMeter(ctx.log)], "run_name": "item_read"}
            model = self.runner.models.for_tier(ModelTier.SMART).structured(ItemRead)
            read = ItemRead.model_validate(await model.ainvoke([HumanMessage(prompt)], config))
            log.info("turn.item_read", code=read.code or None, items=len(items))
            if read.code not in {v.sku for v in items}:
                return False
            patch = RequirementPatch(requirement_id=line.requirement_id, product_sku=read.code)
            await self.gateway.update_requirement(deal.deal_id, patch, ctx.spec.role)
        return (await self._deal_now(ctx)).stage is DealStage.QUALIFIED

    async def _item_left_to_team(self, ctx: AgentContext, deal: DealContext, text: str, reply: str) -> bool:
        """29 Dec (live check): "our team prepares your quotation" on an order with every detail but our exact
        catalogue item, which the AI had neither matched nor reported: the deal stayed in New and nobody had
        it. The item is ours to find, so unless this reply asks the buyer which one they mean, our
        salesperson gets the order now. Matched later after all, it is quoted by itself (fix.md 45)."""
        only_that = tuple(deal.missing_fields) == ("product_details",)
        if deal.stage is not DealStage.NEW or not only_that or questions_in(reply):
            return False
        try:
            if ctx.channel not in SPOKEN and await self._items_read(ctx, deal, text):
                ctx.log.quote_requested = True
                return True
        except Exception:  # our salesperson matches it, as before
            log.warning("turn.item_not_read", deal_ref=str(ctx.deal_id), exc_info=True)
        try:
            result = await self.gateway.price_by_hand(ctx.deal_id, ITEM_NOT_MATCHED, ctx.spec.role)
        except Exception:  # the reply still goes; the next one tries again
            log.exception("turn.item_not_left_to_team", cause="team_not_told", fix=FIXES["team_not_told"])
            return False
        ctx.log.quote_requested = result.qualified
        log.info("turn.item_left_to_team", passed_on=result.qualified)
        return result.qualified

    def _first_summary_due(self, ctx: AgentContext, deal: DealContext) -> bool:
        """Before the first quotation, once the order is complete: the buyer reads it back once, without a
        price, and again after every change. The quotation never waits for their yes (decision 12)."""
        order = deal.order
        if order is None or order.kind != "first" or order.state != "open" or not order.complete:
            return False
        if ctx.log.handoff or ctx.log.no_question or ctx.log.ask_again:
            return False
        open_ = self._open(ctx, deal)
        if deal.stage is DealStage.QUALIFIED:  # the quotation is being prepared from exactly this, once we
            return all(n.phrase is not Phrase.NEXT_AJMAN for n in open_)  # know what "Ajman" means (42)
        return not deal.missing_fields and not open_

    def _yes_still_open(self, ctx: AgentContext, deal: DealContext, said: Sequence[str]) -> str | None:
        """The question of a summary the buyer read and did not answer, when it may be asked again."""
        order = deal.order
        if order is None or order.state != "shown" or not order.complete or order.asks >= MOST_ASKS:
            return None
        if deal.stage not in OPEN_ORDER:  # closed meanwhile
            return None
        first = order.kind == "first"
        if ctx.log.handoff or not (first or deal.agreement == "to_confirm"):
            return None
        if any(asked_for_yes(t, self.prompts, first=first) for t in said[-2:]):
            return None
        return Summary.of(self.prompts, ctx.language, deal, ctx.channel).question(order)

    async def _with_order(self, ctx: AgentContext, reply: str, end: _End) -> tuple[str, str | None]:
        """What goes under the AI's words: the summary of the order in its fixed layout, a question of ours,
        the contact check (#179 / #187) as the reply's one question or inside the summary. Returns the reply
        the buyer reads, and what the AI's history keeps (the details' names, never their values; None: the
        reply itself)."""
        order, asks = await self._order_to_show(ctx, end.show) if end.show is not None else (None, False)
        if order is None:
            if end.question is not None:
                return beneath(without_details_below(reply), end.question), None
            return await self._with_contact_check(ctx, reply)
        deal = await self._deal_now(ctx)
        summary = Summary.of(self.prompts, ctx.language, deal, ctx.channel)
        if asks and order.kind == "final":  # the first quotation never waits for their yes
            reply = without_early_quotation(reply)
        by_us, note = summary.updated(order), summary.team_note(order)
        if ctx.log.order_line is not None:
            head = above(reply, ctx.log.order_line, ctx.log.order_values)
        else:
            first = order.kind == "first" and asks
            head = with_line(reply, by_us or (summary.first() if first else summary.now()))
        details = await self._to_check(ctx) if asks else ()
        named = bool(summary.place(order)) and order.country is not None and not order.collect
        rows = check_rows(details, self.prompts, ctx.language, country=not named)
        log.info("turn.order_shown", kind=order.kind, asks=order.asks if asks else 0, contact=len(details))
        if ctx.listed and asks and order.kind == "first" and not details:
            # the enquiry stands in full right above this message: only the question for their yes
            parts = (without_questions(reply), note, summary.question(order))
            return "\n\n".join(p for p in parts if p), None
        note = "" if by_us and by_us in head else note
        shown = [head, summary.block(order, ask=asks, beside=rows, note=note), end.question]
        said = summary.sep.join(p for p in shown if p)
        if not details:
            return said, None
        kept = [head, summary.block(order, ask=asks, beside=(history_line(details),), note=note)]
        return said, summary.sep.join(kept)

    async def _order_to_show(
        self, ctx: AgentContext, show: Literal["confirm", "overview"]
    ) -> tuple[OrderView | None, bool]:
        """The order as the CRM has it at this moment, and whether we ask for their yes: the CRM keeps what
        exactly we show, so only a yes to this one counts. Something that waits for our team first: shown
        without the question."""
        if show == "confirm":
            try:
                return await self.gateway.read_back_terms(ctx.deal_id, ctx.spec.role), True
            except RuleViolation as exc:
                reason = exc.extra.get("reason")
                log.info(
                    "turn.order_not_confirmed", reason=reason, cause=reason, fix=FIXES["order_not_shown"]
                )
                if reason != "order_not_ready":  # locked meanwhile: nothing to confirm
                    return None, False
            except Exception:
                log.exception("turn.order_not_shown", cause="order_not_shown", fix=FIXES["order_not_shown"])
                return None, False
        return (await self._deal_now(ctx)).order, False

    async def _to_check(self, ctx: AgentContext) -> tuple[tuple[CheckKind, str], ...]:
        """#179 / #187 (15-16 Dec): the details the CRM has for the buyer to confirm now; they count as shown
        from here. Never on a call, a stop or a hand-over, nor over a question that needs its answer now."""
        if ctx.channel not in CHECK_CHANNELS or ctx.deal.contact.confirmed or ctx.log.handoff:
            return ()
        if ctx.log.ask_again or self._our_question(ctx) is not None:  # one question a reply
            return ()
        try:
            return (await self.gateway.contact_check(ctx.deal_id, ctx.spec.role)).details
        except Exception:  # the check is a courtesy: never fail the buyer's turn for it
            log.warning("turn.contact_check_failed", deal_ref=str(ctx.deal_id), exc_info=True)
            return ()

    async def _with_contact_check(self, ctx: AgentContext, reply: str) -> tuple[str, str | None]:
        """The contact check on its own, as the reply's one question (the quotation never waits for it)."""
        asks = questions_in(reply)
        if asks:  # what the order needs goes first: the check comes with its summary (30 Dec: two questions)
            open_ = self._open(ctx, await self._deal_now(ctx))
            if any(detail_of(q) is n.detail or alike(q, n.question) for q in asks for n in open_):
                return without_details_below(reply), None
        details = await self._to_check(ctx)
        if not details:
            return without_details_below(reply), None
        head = without_closing_question(reply)
        log.info("turn.contact_check_added", kinds=",".join(kind for kind, _ in details))
        message = check_message(details, self.prompts, ctx.language)
        return f"{head}\n\n{message}", f"{head}\n\n{history_line(details)}"

    async def _read_check_answer(self, ctx: AgentContext, text: str, history: Sequence[BaseMessage]) -> None:
        """#179 (#301: the AI reads it, no word list): the buyer's answer to the check our last reply
        showed, and (28 Dec) their yes to the summary before the first quotation. Every detail shown is
        confirmed except those they say are wrong; a correction itself is saved by the conversation
        (set_contact, update_requirement) and shown again. One FAST reading; when it fails nothing is
        confirmed (the salesperson sees no double tick, and "not confirmed by the buyer")."""
        deal, role = ctx.deal, ctx.spec.role  # the turn's tools may move to another enquiry meanwhile
        said = [m.text for m in history if isinstance(m, AIMessage)]
        kinds = shown_in(said[-1]) if said else None
        order = deal.order
        if order is not None and not (order.kind == "first" and order.state == "shown"):
            order = None
        # 30 Dec (live check): shown and asked on the website, and "yes correct" came as the first words on
        # Telegram: it was asked a second time
        moved_here = 0 < len(said) <= _JUST_MOVED and ctx.channel not in WEBSITE_CHANNELS
        if (
            order is not None
            and not moved_here
            and not any(asked_for_yes(t, self.prompts, first=True) for t in said[-3:])
        ):
            order = None
        if kinds is None and order is None:
            return
        ordered = None if order is None else in_words(order, prices=False)
        messages = [SystemMessage(check_reading(kinds, ordered)), HumanMessage(text.strip()[:600])]
        try:
            read = await (
                self.runner.models.for_tier(ModelTier.FAST)
                .structured(CheckAnswer)
                .ainvoke(messages, {"callbacks": [UsageMeter(ctx.log)], "run_name": "contact_check_read"})
            )
        except Exception as exc:
            log.warning(
                "turn.contact_check_read_failed",
                error=type(exc).__name__,
                cause="contact_check_read_failed",
                fix=FIXES["contact_check_read_failed"],
            )
            return
        log.info(
            "turn.contact_check_read",
            answered=read.answered,
            wrong=",".join(read.wrong) or None,
            order_confirmed=read.order_confirmed,
        )
        # ctx.deal is not touched: the answer runs beside the turn, whose tools may refresh it
        if kinds is not None and read.answered:
            try:
                await self.gateway.confirm_contact(deal.deal_id, tuple(read.wrong), role)
            except Exception:
                log.warning("turn.contact_confirm_failed", deal_ref=str(deal.deal_id), exc_info=True)
        if order is not None and read.order_confirmed:
            try:
                await self.gateway.mark_agreed(deal.deal_id, role)
            except RuleViolation as exc:  # the same message changed the order: the new summary is shown
                reason = exc.extra.get("reason")
                log.info(
                    "turn.first_yes_not_taken", reason=reason, cause=reason, fix=FIXES["order_not_shown"]
                )
            except Exception:
                log.warning("turn.first_yes_failed", deal_ref=str(deal.deal_id), exc_info=True)

    async def _timeline(
        self,
        deal_ref: uuid.UUID,
        direction: Literal["in", "out"],
        channel: Channel,
        text: str,
        role: AiRole,
        *,
        at: datetime | None = None,
    ) -> None:
        """D-3 (live test 18 Nov): every message on the deal timeline. Never fails the buyer's turn."""
        try:
            await self.gateway.record_message(deal_ref, direction, channel, text, role, at=at)
        except Exception:
            log.warning("agents.timeline_failed", deal_ref=str(deal_ref), direction=direction, exc_info=True)

    async def _say(
        self, turn: InboundTurn, line: str, language: str, role: AiRole, deliver: Deliver | None
    ) -> None:
        """A fixed line to the buyer, on the timeline unless the sender refused it for good (#382)."""
        if deliver is None or await deliver(line, language) is not False:
            await self._timeline(turn.deal_id, "out", turn.channel, line, role)

    async def keep_sent(
        self, deal: DealContext, channel: Channel, thread_key: str, text: str, *, language: str | None = None
    ) -> None:
        """#365: a message the backend wrote (the enquiry list) as the AI's own turn, so a later "the second
        one" makes sense to the model, and on the deal's timeline for staff. A redelivered event sends and
        keeps it once."""
        language = language or deal.contact.language or "en"
        async with self.db.transaction(LogicalDb.AGENTS) as s:
            conv_id = await TurnStore.open_conversation(
                s,
                thread_key=thread_key,
                channel=channel,
                deal_ref=deal.deal_id,
                contact_ref=deal.contact.contact_id,
                language=language,
            )
            last = (await self.turns.history(s, conv_id)).messages[-1:]
            if last and isinstance(last[0], AIMessage) and last[0].text == text:
                return
            await TurnStore.append(s, conv_id, "ai", text, role=AiRole.ORCHESTRATOR.value, language=language)
        await self._timeline(deal.deal_id, "out", channel, text, AiRole.ORCHESTRATOR)

    async def _refresh_deal_summary(
        self,
        conversation_id: uuid.UUID,
        deal_ref: uuid.UUID,
        *,
        force: bool,
        before: DealContext | None = None,
    ) -> None:
        """An optimisation: it never fails the turn and is skipped once the daily AI budget is spent."""
        if not self.deal_summaries:
            return
        try:
            if self.budget_left is not None and not await self.budget_left():
                return
            deal = await self.gateway.deal_context(deal_ref)
            order = deal.order
            await self.turns.deal_summary(
                self.db,
                self.runner.models.for_tier(ModelTier.FAST),
                conversation_id,
                on_file="" if order is None else in_words(order),  # 28 Dec (fix.md 31)
                handoff=force or (before is not None and waits_for_us(before, deal)),
                config=self.tracer.config(
                    "memory.deal_summary", conversation_id=conversation_id, deal_ref=deal_ref
                ),
            )
        except Exception:
            log.warning("agents.deal_summary_failed", deal_ref=str(deal_ref), exc_info=True)
