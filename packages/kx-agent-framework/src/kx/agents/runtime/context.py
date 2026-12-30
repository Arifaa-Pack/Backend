"""Per-run context injected into graphs (`context=`), tools (`ToolRuntime.context`) and middleware.

The deal id lives here, never in tool arguments, so the model cannot act on another buyer's deal.
`RunLog` collects tool calls, guard events and token usage in memory; `runs.RunStore` writes them
in one transaction when the run ends (no DB round-trips inside the agent loop).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Final, Literal

from kx.agents.knowledge.service import KnowledgeSearch
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentSpec, Phrase, PromptStore
from kx.agents.runtime.links import ChannelLinks
from kx.agents.site.models import SiteAction, SiteContext
from kx.core.contracts import AllowedPrice, Channel, CrmGateway, DealContext, SiteManifest
from kx.core.money import grouped
from kx.core.units import measure_word

GuardKind = Literal[
    "price_number", "injection", "disclosure", "cost_leak", "language", "citation", "commitment"
]
# (reply, allowed prices, run log) -> True when the reply states or implies a price not in the allowed list
type PriceCheck = Callable[[str, Sequence[AllowedPrice], RunLog], Awaitable[bool]]
GuardAction = Literal["blocked", "rewritten", "flagged"]
LinkDetail = Literal["name", "contact"]


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    tool: str
    args: dict[str, Any]  # PII-masked
    status: Literal["ok", "error", "denied"]
    result_summary: str
    duration_ms: int


@dataclass(frozen=True, slots=True)
class GuardEventRecord:
    guard: GuardKind
    action: GuardAction
    detail: dict[str, Any]


REFERENCE_FROM: Final = 3  # 27 Dec: our third reply is the first that tells the enquiry reference ID
_ENQUIRY_NUMBER: Final = re.compile(r"\bD-[\d-]*\d\b")


def numbers_told(said: Sequence[str]) -> frozenset[str]:
    """The enquiry numbers our own earlier messages named."""
    return frozenset(n for text in said for n in _ENQUIRY_NUMBER.findall(text))


MEASURE_AR: Final = {"kg": "كيلوغرام", "roll": "رول", "carton": "كرتون", "packet": "عبوة", "unit": "وحدة"}


@dataclass(frozen=True, slots=True)
class OfferMade:
    """#243 (17 Dec live test): the counter-offer the CRM made during this turn (a ladder step). The buyer
    must hear it before they can accept it, also when the AI's own reply never comes (`amount` is per unit
    when `pieces` > 1, else per piece or kg, as `unit` says; the CRM's figure, never the AI's)."""

    amount: Decimal
    currency: str
    pieces: int = 1
    unit: str = "pcs"

    def line(self, prompts: PromptStore, language: str) -> str:
        """The offer in the fixed, editable words: "Our offer is AED 52.65 per unit of 500 pcs."."""
        measure = measure_word(self.unit)
        if self.pieces > 1:
            key = Phrase.OFFER_PER_UNIT
        else:
            key = Phrase.OFFER_PER_PIECE if measure == "piece" else Phrase.OFFER_PER_MEASURE
        if language.split("-", 1)[0].lower() == "ar":
            measure = MEASURE_AR.get(measure, measure)
        return prompts.phrase(key, language).format(
            currency=self.currency, amount=grouped(self.amount), pieces=f"{self.pieces:,}", measure=measure
        )


@dataclass(slots=True)
class RunLog:
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    guard_events: list[GuardEventRecord] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    regenerations: int = 0  # the price guard regenerates at most once per run
    handoff: bool = False
    stopped: bool = False  # #42 / #118: the AI recorded the buyer's stop: no reply after it
    stop_scope: str | None = None  # "all" or the one channel stopped (the website confirms a full stop)
    # #302 / #303 (16 Dec): the AI read a stop or a deletion request: the reply is the one confirm question
    confirm: Literal["stop", "delete"] | None = None
    cost_usd: Decimal = Decimal(0)  # D34: summed per model call from the official price table
    site_actions: list[SiteAction] = field(default_factory=list)  # D55: what the website was asked to show
    # #115 (D6b): the AI moved the conversation to another of the buyer's deals (open_new_deal / switch_deal);
    # the reply goes with that deal, so the buyer's thread follows it
    moved_to: uuid.UUID | None = None
    statuses: list[str] = field(default_factory=list)  # #313: the status lines already shown this turn
    # 28 Dec (fix.md 25): the details we ask for before the Telegram link goes out ("name", "contact"): the
    # system puts that one question under this reply, and no link this turn
    link_held: tuple[LinkDetail, ...] = ()
    link_question_sent: bool = False  # that question went out with this reply
    passed_on: bool = False  # #376: a card for our team was opened this turn, so a promise is a real one
    # 28 Dec (decision 6): a real question goes to the salesperson and the manager together with the AI's
    # answer, so its card is opened when the reply is written (`AgentService._ask_team`)
    questions: list[str] = field(default_factory=list)
    offer: OfferMade | None = None  # #243: the CRM's counter-offer of this turn (deal graph)
    quote_requested: bool = False  # 27 / 28 Dec: a save of this turn made our system prepare a quotation
    # by deal, everything the buyer's message changed on its order, added up (the AI saves one line per
    # call), and what the AI was told last about it. Plain text: the tool layer dumps this log with every call
    order_changes: dict[str, str] = field(default_factory=dict)
    order_change_told: dict[str, str] = field(default_factory=dict)
    # 28 Dec (fix.md 28, 37): the order goes under this reply in its fixed layout, written by the system:
    # `confirm` asks for their clear yes, `overview` only shows it. `order_line`: our own first line for it,
    # said when the AI's does not name every one of `order_values` (what the message changed)
    show_order: Literal["confirm", "overview"] | None = None
    order_line: str | None = None
    order_values: tuple[str, ...] = ()
    # 28 Dec: the system asks nothing under this reply (a goodbye, the thank-you after their yes, a locked
    # order, a hand-over)
    no_question: bool = False
    # 27 Dec (live check): this reply's own question stands, also when a recent reply asked much the same: a
    # tool or the deal graph needs exactly that answer (cartons we cannot count, a date that has passed)
    ask_again: bool = False
    # 17 Dec live test: the models that actually answered (a standby too), not only the primary's name
    models: set[str] = field(default_factory=set)

    @property
    def blocked(self) -> bool:
        return any(g.action == "blocked" for g in self.guard_events)


@dataclass(slots=True)  # not frozen: open_new_deal / switch_deal move `deal` during the turn (#115, D6b)
class AgentContext:
    deal: DealContext
    spec: AgentSpec
    channel: Channel
    language: str
    gateway: CrmGateway
    prompts: PromptStore
    log: RunLog = field(default_factory=RunLog)
    knowledge: KnowledgeSearch | None = None
    conversation_id: uuid.UUID | None = None
    summary: str | None = None  # rolling summary of turns older than the window
    other_channels: str | None = None  # #113 rule 7: the buyer's latest turns on the deal's other channels
    # the AI already wrote in this conversation: no second greeting (live Telegram test, 3 Dec: "Hello again")
    replied_before: bool = False
    # 27 Dec (Hamthan): the enquiry reference ID is told only from our third reply on, and only once
    replies: int = 0  # how many replies the AI already wrote in this conversation
    told_numbers: frozenset[str] = frozenset()  # the enquiry numbers they named
    # M7 layer 3: the FAST-model second opinion on a reply the deterministic guard found clean (None = off)
    price_check: PriceCheck | None = None
    # D55 website turns: where the visitor is, what the site has, and where to send an action at once (the
    # website starts moving while the agent is still writing its reply)
    site: SiteContext | None = None
    manifest: SiteManifest | None = None
    on_action: Callable[[SiteAction], Awaitable[None]] | None = None
    # #313 (16 Dec): where a live status line goes (step, text) while a tool works (the website stream)
    on_status: Callable[[str, str], Awaitable[None]] | None = None
    # D56: the fast model the product / manufacturing specialists answer with (None = specialists off)
    specialist_model: ModelSet | None = None
    channel_links: ChannelLinks | None = None  # 4 Dec: the website's Telegram link (None = no Telegram)
    # WP-H7 (15 Dec): what the website's contact reader found in the visitor's message this turn, and the one
    # question to ask when an email or number is in doubt (the reply must ask it)
    turn_notes: tuple[str, ...] = ()
    confirm_question: str | None = None
    confirm_value: str | None = None
    # #375 (26 Dec): the questions of our last three replies, and whether we already asked how the buyer wants
    # to be reached. 28 Dec (fix.md 29): one the order still needs may come again, but never a third time in a
    # row (`asked_twice`); `asked_once`: what we ask only once in a conversation
    asked_lately: tuple[str, ...] = ()
    asked_twice: tuple[str, ...] = ()
    asked_once: frozenset[Phrase] = frozenset()
    asked_channel: bool = False
    # 28 Dec (fix.md 25): what was missing each time we asked before the Telegram link, as the system noted it
    link_asked: tuple[str, ...] = ()
    # 28 Dec (fix.md 1): the link was opened from a Telegram account that belongs to a saved buyer: our one
    # question is "Have you ordered with us before?"
    ask_known: bool = False
    listed: bool = False  # #365: the enquiry in full went out right before this answer
    said_at: datetime | None = None  # when the buyer wrote this message (30 Dec: maybe before our last one)
    chat_so_far: str = (
        ""  # 27 Dec: the last turns as plain lines, for what is written or read outside an agent
    )

    @property
    def told_reference(self) -> bool:
        return self.deal.number in self.told_numbers

    @property
    def past_opening(self) -> bool:
        """The first moments of the chat are over: enquiry reference IDs may be told. An email is one whole
        message, so there they may at once."""
        return self.channel == "email" or self.replies + 1 >= REFERENCE_FROM

    @property
    def reference_due(self) -> bool:
        """The buyer hears this enquiry's reference ID now: not in the first moments, and only once."""
        return self.past_opening and not self.told_reference

    @property
    def deal_id(self) -> uuid.UUID:
        return self.deal.deal_id
