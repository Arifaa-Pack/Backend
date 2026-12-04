"""D55 / D57 / D58: one website turn, where the visitor is on the site, and the assistant's few nudges.

The router (`website/router.py`) checks the session token, the rate limits and the AI budget; this module
does the work:

* **A turn** (`WebsiteTurns.turn`). The instant resolver (`kx.agents.site.resolver`, layer 1) answers a clear
  "show me foil" in milliseconds: its action is sent before the agent starts. The agent (layer 2) may add
  actions with its site tools while it writes the reply; every action is checked against the site manifest,
  sent once (the same intent from both layers has the same id) and at most `MAX_ACTIONS` per turn. The reply
  has passed the price guard as a whole before any of it is sent.
* **One thread** (D58): chat and voice of one website visit share `web:{session_id}`, so a visitor who
  types after speaking (or the other way round) continues the same conversation.
* **The visitor's place** (`site_context`): saved with every message and every page / product change, so a
  voice turn or a nudge knows the page even when the browser did not send it again.
* **Nudges** (`WebsiteTurns.nudge`): the assistant speaks first only after the visitor has engaged
  (design doc AS-01), and only on: a product open for `PRODUCT_DWELL_SECONDS`, an item added to the enquiry
  list, or `CONTACT_IDLE_SECONDS` idle on the Contact page (user decision 19 Nov). #86 (1 Dec): each kind at
  most once a visit, at least `QUIET` (90 s) after the latest visitor message or assistant reply, never while
  a voice session may be open; the website is never taken over, so only an opted-out buyer (or the AI
  switched off for everyone) gets none (#113 rule 4). Nudges are fixed texts (no model call, no price,
  nothing to guard); they exist in English and Arabic, the two site languages, and are skipped in the other
  chat languages.
* **After the enquiry form** (#85): the assistant does not let the visitor walk away. With the chat open, the
  form's answer carries one follow-up question for the most useful detail still missing (the salesperson
  already has the enquiry).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import select

from kx.agents.memory.service import TurnStore
from kx.agents.orm import Visitor
from kx.agents.runtime.service import AgentService, InboundTurn, TurnResult
from kx.agents.site.actions import resolve_action
from kx.agents.site.models import AskContact, SiteAction, SiteContext, visit_thread
from kx.agents.site.resolver import instant_actions
from kx.core.contracts import AiRole, CrmGateway, SiteManifest, SiteManifestSource
from kx.core.db import Databases
from kx.core.logging import get_logger
from kx.core.optout import confirmation_text
from kx.core.settings import LogicalDb

log = get_logger(__name__)

TRIGGER: Final = "website.message"
MAX_ACTIONS: Final = 3
MAX_NUDGES: Final = 3  # one of each kind (#86)
QUIET: Final = timedelta(seconds=90)  # #86: after the latest visitor message or assistant reply
ENQUIRY_TRIGGER: Final = "website.enquiry_sent"
# #85: the first question after the enquiry form (the lead-qualification role writes it)
AFTER_ENQUIRY: Final = (
    "The visitor has just sent the enquiry form on the website and our sales team already has it. Thank "
    "them in one short sentence, then ask ONE natural question for the most useful detail still missing: "
    "{missing}. Keep it to two sentences, never mention a price, and do not repeat what they already told us."
)
_OPTIONAL: Final = (
    "the quantity of each product",
    "the size or capacity they need",
    "the delivery country and city",
    "their company",
    "when they need it",
)
PRODUCT_DWELL_SECONDS: Final = 20.0
CONTACT_IDLE_SECONDS: Final = 45.0
HANDED_OVER: Final = frozenset({"handoff", "acknowledged", "silent"})
_SENTENCE: Final = re.compile(r"(?<=[.!?؟。])\s+")

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
SiteEvent = Literal["page_view", "product_open", "product_dwell", "enquiry_add", "idle"]
NudgeKind = Literal["product", "enquiry", "contact"]


def sentences(text: str) -> list[str]:
    """The reply in sentence-sized pieces (the SSE `delta` events; voice speaks them one by one). Each piece
    keeps the space (or line break) that follows it, so pieces joined as they arrive give back the reply
    exactly. 4 Dec (the owner: "the AI's answers are grammatically bad"): the spaces were dropped, and the
    website widget, which joins the deltas, showed "Arifa Pack.Yes, we make ..." on every reply."""
    text = text.strip()
    out: list[str] = []
    start = 0
    for gap in _SENTENCE.finditer(text):
        out.append(text[start : gap.end()])
        start = gap.end()
    if start < len(text):
        out.append(text[start:])
    return out


class ActionSink:
    """Sends each action once (the same intent id = the same action, D57), at most `MAX_ACTIONS` a turn."""

    def __init__(self, emit: Emit | None) -> None:
        self._emit = emit
        self._ids: set[str] = set()
        self.sent: list[SiteAction] = []

    async def __call__(self, action: SiteAction) -> None:
        if action.id in self._ids or len(self.sent) >= MAX_ACTIONS:
            return
        self._ids.add(action.id)
        self.sent.append(action)
        if self._emit is not None:
            await self._emit("action", action.model_dump(mode="json"))


def stopped_everywhere(result: TurnResult) -> bool:
    """The turn recorded a stop on every channel: a data-deletion request (#124), by the rule or the AI's
    stop tool. Since 3 Dec (#147) nothing else is stopped from the website chat, which carries on."""
    if result.log.stopped:
        return result.log.stop_scope == "all"
    return result.status == "silent" and result.route.reason in ("deletion_request", "stop:opt_out")


@dataclass(frozen=True, slots=True)
class WebTurn:
    reply: str | None
    language: str
    handed_over: bool
    actions: tuple[SiteAction, ...] = ()


@dataclass(frozen=True, slots=True)
class Nudge:
    kind: NudgeKind
    reply: str
    actions: tuple[SiteAction, ...] = ()


# fixed nudge texts (no model call). {name}: the product's name as the website shows it.
NUDGES: Final[dict[str, dict[NudgeKind, str]]] = {
    "en": {
        "product": "Would you like the sizes, packing and availability of the {name}? Just ask.",
        "enquiry": "Added to your list. When it is ready, I can pass it to our sales team for a quotation.",
        "contact": "Need a hand with the enquiry? Tell me what you need and I will fill it in for you.",
    },
    "ar": {
        "product": "هل تريد معرفة المقاسات والتعبئة والتوفر لـ {name}؟ اسألني.",
        "enquiry": "تمت الإضافة إلى قائمتك. عندما تكون جاهزة، أرسلها إلى فريق المبيعات لإعداد عرض السعر.",
        "contact": "هل تحتاج مساعدة في الاستفسار؟ أخبرني بما تحتاجه وسأملؤه لك.",
    },
}


@dataclass
class WebsiteTurns:
    databases: Databases
    service: AgentService
    gateway: CrmGateway
    manifest_source: SiteManifestSource | None
    clock: Callable[[], datetime]
    nudges: dict[str, dict[NudgeKind, str]] = field(default_factory=lambda: NUDGES)
    company: str = ""  # named in the stop confirmation ("You're unsubscribed from <company> messages")

    async def current_deal(self, session_id: uuid.UUID) -> uuid.UUID:
        """The deal this visit is on. 4 Dec (#115, the owner: "the second product replaced the first deal's
        product"): one deal per product means a visitor can have several open deals, and the AI moves the
        chat between them. Every website message used to go to the visitor's NEWEST deal, so after the AI
        switched back to the first product the next message was saved on the second product's deal. The
        visit's conversation keeps the deal it is on; the CRM keeps it while it is still open."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            current = await TurnStore.deal_of_thread(s, visit_thread(session_id))
        return await self.gateway.resolve_deal("web_chat", None, session_id, current=current)

    async def manifest(self) -> SiteManifest | None:
        """The site map, or None: the assistant still answers, it just cannot move the page."""
        if self.manifest_source is None:
            return None
        try:
            return await self.manifest_source.manifest()
        except Exception:
            log.warning("website.manifest_unavailable", exc_info=True)
            return None

    async def remember(
        self, session_id: uuid.UUID, context: SiteContext | None, *, engaged: bool = False, turn: bool = False
    ) -> SiteContext | None:
        """Save the visitor's place (when sent) and return the latest one known. `turn`: the visitor wrote or
        spoke (the quiet time before a nudge starts again, #86)."""
        now = self.clock()
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is None:
                return context
            if context is not None:
                visitor.site_context = context.model_dump(mode="json")
            if engaged and visitor.engaged_at is None:
                visitor.engaged_at = now
            if turn:
                visitor.last_turn_at = now
            visitor.last_seen_at = now
            saved = visitor.site_context
        if context is not None or saved is None:
            return context
        return SiteContext.model_validate(saved)

    async def turn(
        self,
        session_id: uuid.UUID,
        deal_id: uuid.UUID,
        text: str,
        *,
        language: str | None,
        context: SiteContext | None,
        channel: Literal["web_chat", "web_voice"] = "web_chat",
        emit: Emit | None = None,
    ) -> WebTurn:
        context = await self.remember(session_id, context, engaged=True, turn=True)
        manifest = await self.manifest()
        sink = ActionSink(emit)
        if manifest is not None:  # layer 1: a clear request moves the page before the agent starts
            for match in instant_actions(text, manifest, context):
                await sink(match.action)
        result = await self.service.handle_turn(
            InboundTurn(
                channel=channel,
                text=text,
                deal_id=deal_id,
                thread_key=visit_thread(session_id),
                trigger_event=TRIGGER,
                trigger_event_id=uuid.uuid7(),
                language=language,
                stop_word=False,  # 3 Dec: the website chat is never stopped (a deletion request still is)
                site=context,
                manifest=manifest,
                on_action=sink,
                site_actions=tuple(sink.sent),
            )
        )
        if manifest is not None:
            for action in result.log.site_actions:  # anything the agent asked for and not sent yet
                if (checked := resolve_action(action, manifest, context)) is not None:
                    await sink(checked)
        handed_over = result.status in HANDED_OVER
        reply = result.reply
        if reply is None and stopped_everywhere(result):
            # §8.1 step 3 (live test 2 Dec: the visitor saw nothing): the one plain confirmation, in the chat
            # they wrote in and in their language; automation sends none for a stop said on the website
            reply = confirmation_text(result.language, self.company or "our")
        if reply:
            await self._mark_turn(session_id)  # #86: the assistant's reply restarts the quiet time
        if emit is not None:
            for piece in sentences(reply or ""):
                await emit("delta", {"text": piece})
            await emit("done", {"language": result.language, "handed_over": handed_over})
        return WebTurn(reply, result.language, handed_over, tuple(sink.sent))

    async def nudge(
        self,
        session_id: uuid.UUID,
        event: SiteEvent,
        context: SiteContext,
        seconds: float | None,
    ) -> Nudge | None:
        """The assistant speaks first, within the limits in the module docstring; None = stay quiet."""
        kind = _nudge_kind(event, context, seconds)
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is None:
                return None
            visitor.site_context = context.model_dump(mode="json")
            visitor.last_seen_at = self.clock()
            language = visitor.language or "en"
            allowed = kind is not None and language in self.nudges and self._allowed(visitor, kind)
        if not allowed or kind is None:
            return None
        deal_id = await self.current_deal(session_id)
        deal = await self.gateway.deal_context(deal_id)
        if not deal.ai_enabled:
            return (
                None  # #113 rule 4: the website is never silent; only an opt-out (or the AI off for all) is
            )
        manifest = await self.manifest()
        name = _product_name(manifest, context) or ""
        if (kind == "product" and not name) or not await self._take_nudge(session_id, kind):
            return None
        reply = self.nudges[language][kind].format(name=name)
        actions: tuple[SiteAction, ...] = ()
        if kind == "enquiry" and not (deal.contact.has_phone or deal.contact.has_email):
            ask = resolve_action(AskContact(), manifest) if manifest is not None else None
            actions = (ask,) if ask is not None else ()
        async with self.databases.transaction(LogicalDb.AGENTS) as s:  # the agent sees it in the history
            conv = await TurnStore.open_conversation(
                s,
                thread_key=visit_thread(session_id),
                channel="web_chat",
                deal_ref=deal_id,
                contact_ref=None,
                language=language,
            )
            await TurnStore.append(s, conv, "ai", reply, role="nudge", language=language)
        await self.gateway.record_message(deal_id, "out", "web_chat", reply, AiRole.COMMUNICATION)
        log.info("website.nudge", kind=kind, session=str(session_id))
        return Nudge(kind, reply, actions)

    async def recording_notice_due(self, session_id: uuid.UUID) -> bool:
        """True once per visit (§6.1): the first call plays the recording notice; a rejoin after a page load
        does not (agents_0006 `recording_notice_at`)."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            stmt = select(Visitor).where(Visitor.id == session_id).with_for_update()
            visitor = (await s.execute(stmt)).scalar_one_or_none()
            if visitor is None:
                return True
            if visitor.recording_notice_at is not None:
                return False
            visitor.recording_notice_at = self.clock()
            return True

    async def voice_opened(self, session_id: uuid.UUID, until: datetime) -> None:
        """#86: the site asked for a voice room: no nudge while that voice session may be open."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is not None:
                visitor.voice_until = until

    async def after_enquiry(self, session_id: uuid.UUID, deal_id: uuid.UUID) -> str | None:
        """#85 (1 Dec): after the enquiry form the assistant keeps the visitor talking: one question for the
        most useful detail still missing, written by the lead-qualification role, saved in the visit's thread
        (the chat goes on from it). None after an opt-out."""
        deal = await self.gateway.deal_context(deal_id)
        missing = ", ".join([*(f.replace("_", " ") for f in deal.missing_fields), *_OPTIONAL])
        reply = await self.service.tell_buyer(
            deal_id,
            AFTER_ENQUIRY.format(missing=missing),
            channel="web_chat",
            trigger_event=ENQUIRY_TRIGGER,
            trigger_event_id=uuid.uuid7(),
            role=AiRole.LEAD_QUALIFICATION,
        )
        if not reply:
            return None
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            conv = await TurnStore.open_conversation(
                s,
                thread_key=visit_thread(session_id),
                channel="web_chat",
                deal_ref=deal_id,
                contact_ref=None,
                language=deal.contact.language,
            )
            await TurnStore.append(s, conv, "ai", reply, role="after_enquiry", language=deal.contact.language)
        await self._mark_turn(session_id)
        return reply

    async def _mark_turn(self, session_id: uuid.UUID) -> None:
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is not None:
                visitor.last_turn_at = self.clock()

    def _allowed(self, visitor: Visitor, kind: NudgeKind) -> bool:
        """#86: engaged (AS-01), this kind not used yet, at most one of each kind, 90 s of quiet, no voice."""
        now = self.clock()
        return (
            visitor.engaged_at is not None  # AS-01: never before the visitor has spoken
            and kind not in (visitor.nudge_kinds or [])
            and visitor.proactive_count < MAX_NUDGES
            and (visitor.last_turn_at is None or now - visitor.last_turn_at >= QUIET)
            and (visitor.voice_until is None or now >= visitor.voice_until)
        )

    async def _take_nudge(self, session_id: uuid.UUID, kind: NudgeKind) -> bool:
        """Count the nudge under a row lock: two events at once cannot both nudge. A nudge is an assistant
        message, so the quiet time starts again after it."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            stmt = select(Visitor).where(Visitor.id == session_id).with_for_update()
            visitor = (await s.execute(stmt)).scalar_one_or_none()
            if visitor is None or not self._allowed(visitor, kind):
                return False
            now = self.clock()
            visitor.proactive_count += 1
            visitor.nudge_kinds = [*(visitor.nudge_kinds or []), kind]
            visitor.last_proactive_at = visitor.last_turn_at = now
            return True


def _nudge_kind(event: SiteEvent, context: SiteContext, seconds: float | None) -> NudgeKind | None:
    if event == "product_dwell" and (context.product_id or context.quick_view_id):
        return "product" if (seconds or 0) >= PRODUCT_DWELL_SECONDS else None
    if event == "enquiry_add" and context.enquiry_list:
        return "enquiry"
    if event == "idle" and context.page == "contact":
        return "contact" if (seconds or 0) >= CONTACT_IDLE_SECONDS else None
    return None


def _product_name(manifest: SiteManifest | None, context: SiteContext) -> str | None:
    pid = context.product_id or context.quick_view_id
    if manifest is None or pid is None:
        return None
    return next((p.name for p in manifest.products if p.id == pid), None)
