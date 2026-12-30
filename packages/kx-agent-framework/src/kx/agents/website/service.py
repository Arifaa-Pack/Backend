"""D55 / D57 / D58: one website turn, where the visitor is on the site, and the assistant's few nudges.

The router (`website/router.py`) checks the session token, the rate limits and the AI budget; this module
does the work:

* **A turn** (`WebsiteTurns.turn`). The instant resolver (`kx.agents.site.resolver`, layer 1) opens a product
  whose number the visitor wrote ("8325") in milliseconds: its action is sent before the agent starts. Every
  other move is the agent's (layer 2, #379), with its site tools while it writes the reply; every action is
  checked against the site manifest,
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
* **After the enquiry form** (#85): with the chat open, the form's answer carries the assistant's thank-you
  and one question for what the enquiry still needs, if anything (28 Dec, fix.md 29).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.agents.memory.service import TurnStore
from kx.agents.orm import Conversation, Visitor
from kx.agents.roles.language import reply_language
from kx.agents.roles.registry import ModelTier, Phrase
from kx.agents.runtime.next_step import needed
from kx.agents.runtime.service import AgentService, InboundTurn, TurnResult
from kx.agents.site.actions import resolve_action, usable_manifest
from kx.agents.site.models import SiteAction, SiteContext, visit_thread
from kx.agents.site.resolver import instant_actions
from kx.agents.website.contact_reader import (
    ContactCheck,
    ContactReader,
    confirm_text,
    remember_question,
    set_pending,
)
from kx.core.causes import with_why
from kx.core.contact_text import check_email
from kx.core.contracts import AiRole, CrmGateway, DealStage, SiteManifest, SiteManifestSource
from kx.core.db import Databases
from kx.core.errors import DomainError
from kx.core.logging import content, get_logger
from kx.core.optout import confirmation_text
from kx.core.settings import LogicalDb
from kx.core.signed import continued_deal
from kx.core.visible_text import visible_text

log = get_logger(__name__)

TRIGGER: Final = "website.message"
MAX_ACTIONS: Final = 3
MAX_NUDGES: Final = 3  # one of each kind (#86)
QUIET: Final = timedelta(seconds=90)  # #86: after the latest visitor message or assistant reply
ENQUIRY_TRIGGER: Final = "website.enquiry_sent"
# #85: the first words after the enquiry form (the lead-qualification role writes them)
AFTER_ENQUIRY: Final = (
    "The visitor has just sent the enquiry form on the website and our sales team already has it. Thank "
    "them in one short sentence, then {then} Never mention a price, and do not repeat what they already told "
    "us."
)
_ASK_FOR: Final = "ask ONE natural question, for this: {missing}. Keep it to two sentences."
_ASK_NOTHING: Final = "say that our team is preparing the quotation. Ask nothing."
_WHICH_ITEM: Final = "which size, shape or capacity of the product they need"
PRODUCT_DWELL_SECONDS: Final = 20.0
CONTACT_IDLE_SECONDS: Final = 45.0
HANDED_OVER: Final = frozenset({"handoff", "acknowledged", "silent"})
_SENTENCE: Final = re.compile(r"(?<=[.!?؟。])\s+")

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
SiteEvent = Literal["page_view", "product_open", "product_dwell", "enquiry_add", "idle", "greeting"]
NudgeKind = Literal["product", "enquiry", "contact", "greeting"]
GREETING_SECONDS: Final = 40  # #233 (16 Dec): the one greeting, after about 40 seconds on the site
RETURNING_DAYS: Final = 90  # #182: the browser key remembers a visitor this long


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


def handed_to_a_person(result: TurnResult) -> bool:
    """The website shows "a member of our sales team will continue with you" and a WhatsApp link. WP-H3 (15
    Dec): only when a person really has the conversation (the AI handed over at the visitor's request, or the
    deal is answered by staff), never for our own failure (every model down, a guard block): the website is
    never handed over (§18) and the visitor had not yet said how to reach them."""
    if result.status != "handoff":
        return result.status in HANDED_OVER
    return any(t.tool == "handoff_to_human" and t.status == "ok" for t in result.log.tool_calls)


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
        # #176 (15 Dec): the details are typed in the chat; the AI no longer fills the form
        "contact": "Need a hand? Tell me here what you need and I will pass it to our sales team.",
    },
    "ar": {
        "product": "هل تريد معرفة المقاسات والتعبئة والتوفر لـ {name}؟ اسألني.",
        "enquiry": "تمت الإضافة إلى قائمتك. عندما تكون جاهزة، أرسلها إلى فريق المبيعات لإعداد عرض السعر.",
        "contact": "هل تحتاج مساعدة؟ أخبرني هنا بما تحتاجه وسأحيله إلى فريق المبيعات.",
    },
}


@dataclass
class WebsiteTurns:
    """28 Dec (Hamthan, fix.md 3): everything the AI reads or says for a visit goes through `for_visit`: the
    CRM as that website chat may see it (never a saved buyer's other enquiries, name or details)."""

    databases: Databases
    service: AgentService
    gateway: CrmGateway
    manifest_source: SiteManifestSource | None
    clock: Callable[[], datetime]
    nudges: dict[str, dict[NudgeKind, str]] = field(default_factory=lambda: NUDGES)
    company: str = ""  # named in the stop confirmation ("You're unsubscribed from <company> messages")
    secret: str = ""  # #299: checks the "continue the chat" links (signed like the session tokens)

    async def continue_on(self, session_id: uuid.UUID, token: str, language: str) -> bool:
        """#299 (15 Dec): a visit started from a "continue the chat" link opens on the buyer's deal while it
        is open, so nothing is asked again, and counts as a returning visitor (no greeting, #308). A tampered
        or expired link, or a closed deal, starts an ordinary visit."""
        deal_id = continued_deal(self.secret, token, now=self.clock()) if self.secret else None
        if deal_id is None:
            log.info("website.continue_refused", cause="continue_link_invalid", session=str(session_id))
            return False
        try:
            deal = await self.gateway.deal_context(deal_id)
        except DomainError:
            log.info("website.continue_refused", cause="continue_deal_gone", session=str(session_id))
            return False
        if deal.stage in (DealStage.WON, DealStage.LOST):
            log.info("website.continue_refused", cause="continue_deal_closed", session=str(session_id))
            return False
        await self.gateway.continue_visit(session_id, deal_id)  # 28 Dec: our own link to this very buyer
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            await TurnStore.open_conversation(
                s,
                thread_key=visit_thread(session_id),
                channel="web_chat",
                deal_ref=deal_id,
                contact_ref=deal.contact.contact_id,
                language=language,
            )
            visitor = await s.get(Visitor, session_id)
            if visitor is not None:
                visitor.via_link = True
                visitor.contact_ref = deal.contact.contact_id
        log.info("website.continued", session=str(session_id), deal_ref=str(deal_id))
        return True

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
            return usable_manifest(await self.manifest_source.manifest())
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
        text, said_at = visible_text(text), datetime.now(UTC)  # #380: before anything reads it
        await self._probable_buyer(session_id, deal_id)  # #182: before `remember` marks the first turn
        context = await self.remember(session_id, context, engaged=True, turn=True)
        await self._greeting_into_chat(session_id, deal_id, language or "en")  # #233
        on_status = _status_sender(emit)
        if on_status is not None:  # #313: something shows at once, before the first model call
            thinking = self.service.prompts.phrase(Phrase.STATUS_THINKING, language or "en")
            await on_status(Phrase.STATUS_THINKING.value, thinking)
        check = await self._read_contact(session_id, deal_id, text, language, channel)
        manifest = await self.manifest()
        sink = ActionSink(emit)
        if manifest is not None:  # layer 1: a product number moves the page before the agent starts (#379)
            for match in instant_actions(text, manifest, context):
                await sink(match.action)
        result = await self.service.for_visit(session_id).handle_turn(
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
                on_status=on_status,
                site_actions=tuple(sink.sent),
                contact_notes=check.notes,
                confirm_question=check.confirm,
                confirm_value=check.value,
                passed_on=check.passed_on,
                said_at=said_at,
            )
        )
        if manifest is not None:
            for action in result.log.site_actions:  # anything the agent asked for and not sent yet
                if (checked := resolve_action(action, manifest, context)) is not None:
                    await sink(checked)
        handed_over = handed_to_a_person(result)
        reply = result.reply
        if reply is None and stopped_everywhere(result):
            # §8.1 step 3 (live test 2 Dec: the visitor saw nothing): the one plain confirmation, in the chat
            # they wrote in and in their language; automation sends none for a stop said on the website
            reply = confirmation_text(result.language, self.company or "our")
        # WP-H7: the email / number question is kept only when the reply asking it went out
        await remember_question(self.databases, session_id, check, reply)
        if reply:
            await self._mark_turn(session_id)  # #86: the assistant's reply restarts the quiet time
        if emit is not None:
            for piece in sentences(reply or ""):
                await emit("delta", {"text": piece})
            await emit("done", {"language": result.language, "handed_over": handed_over})
        return WebTurn(reply, result.language, handed_over, tuple(sink.sent))

    async def _probable_buyer(self, session_id: uuid.UUID, deal_id: uuid.UUID) -> None:
        """#182 (15 Dec): on a visit's first message, the deals of the same browser's earlier visits (90 days)
        go to the CRM, which notes "probably <buyer>" for the salesperson when one belongs to a saved buyer.
        The AI is told nothing: a phone or email the visitor types must still match (D-4). Never fails the
        turn."""
        try:
            async with self.databases.transaction(LogicalDb.AGENTS) as s:
                visitor = await s.get(Visitor, session_id)
                if visitor is None or visitor.last_turn_at is not None or visitor.via_link:
                    return
                earlier = await _earlier_deals(s, visitor, self.clock())
            if earlier:
                await self.gateway.note_probable_buyer(deal_id, earlier, AiRole.CONCIERGE)
        except Exception:
            log.warning("website.probable_buyer_failed", session=str(session_id), exc_info=True)

    async def _read_contact(
        self, session_id: uuid.UUID, deal_id: uuid.UUID, text: str, language: str | None, channel: str
    ) -> ContactCheck:
        """WP-H7: the visitor's email, phone and name from their own words, saved before the AI answers. Never
        fails the turn: the assistant can still save them with its own tool."""
        reader = ContactReader(
            self.databases,
            self.gateway.for_visit(session_id),
            self.service.prompts,
            self.service.runner.models.for_tier(ModelTier.SMART),  # the stronger model: a doubt, a name
            self.service.tracer.config("contact.verify", deal_ref=deal_id, channel=channel),
            spend=self._spend,
            budget_ok=self._budget_ok,
            spoken=channel == "web_voice",
        )
        try:
            return await reader.read(session_id, deal_id, text, reply_language(text, language))
        except Exception as exc:
            log.warning("website.contact_read_failed", deal_ref=str(deal_id), **with_why({}, exc))
            return ContactCheck()

    async def _spend(self, cost: Decimal) -> None:
        """The contact check's model call counts in the AI budget and the website's share of it (M6)."""
        if self.service.on_spend is not None:
            await self.service.on_spend(cost)
        if self.service.on_public_spend is not None:
            await self.service.on_public_spend(cost)

    async def _budget_ok(self) -> bool:
        for left in (self.service.budget_left, self.service.public_budget_left):
            if left is not None and not await left():
                return False
        return True

    async def check_enquiry_email(
        self, session_id: uuid.UUID | None, deal_id: uuid.UUID, email: str | None
    ) -> dict[str, Any] | None:
        """WP-H7: the enquiry desk is a form (its fields are saved as typed), but an email that looks mistyped
        ("gmial.com") is checked: with the chat open, the assistant's one question after the form asks about
        it; without a chat the salesperson gets a note."""
        found = check_email(email) if email else None
        if found is None or found.sure:
            return None
        meant = found.suggestion or found.value
        log.info(
            "website.enquiry_email_doubt",
            doubt=found.doubt,
            chat=session_id is not None,
            **content(email=email),
        )
        if session_id is not None:  # asked in the chat right after the form (after_enquiry)
            return {"kind": "email", "value": meant, "written": found.value, "doubt": found.doubt}
        hint = f" (did they mean {found.suggestion}?)" if found.suggestion else ""
        try:
            await self.gateway.add_timeline(
                deal_id,
                "ai_note",
                f"The enquiry's email may be mistyped: {found.value}{hint}. Check it before the quotation "
                "goes out.",
                AiRole.CONTACT_CAPTURE,
            )
        except Exception as exc:
            log.warning("website.enquiry_note_failed", **with_why({}, exc))
        return None

    async def nudge(
        self,
        session_id: uuid.UUID,
        event: SiteEvent,
        context: SiteContext,
        seconds: float | None,
    ) -> Nudge | None:
        """The assistant speaks first, within the limits in the module docstring; None = stay quiet."""
        kind = _nudge_kind(event, context, seconds)
        if kind == "greeting":
            return await self._greet(session_id, context)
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
        deal = await self.gateway.for_visit(session_id).deal_context(deal_id)
        if not deal.ai_enabled:
            return (
                None  # #113 rule 4: the website is never silent; only an opt-out (or the AI off for all) is
            )
        contact = deal.contact
        if kind == "contact" and (contact.guest or contact.has_phone or contact.has_email):
            # WP-H2 (live website test, 15 Dec): "Need a hand with the enquiry? ... I will fill it in for you"
            # after the visitor had given everything in the chat and the quotation was on its way
            log.info("website.nudge_skipped", kind=kind, why="contact_known", session=str(session_id))
            return None
        manifest = await self.manifest()
        name = _product_name(manifest, context) or ""
        if (kind == "product" and not name) or not await self._take_nudge(session_id, kind):
            return None
        reply = self.nudges[language][kind].format(name=name)
        actions: tuple[SiteAction, ...] = ()  # #176 (15 Dec): never the contact card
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

    async def _greet(self, session_id: uuid.UUID, context: SiteContext) -> Nudge | None:
        """#233 / #308 (16 Dec): one greeting before a NEW visitor writes (about 40 seconds on the site),
        written by the AI from the page: what the assistant can do and a question that fits the page. Never
        for a returning visitor (the browser key seen before, or a "continue the chat" link), never twice,
        never after they wrote. It creates no deal: the text waits on the visit until the visitor writes."""
        now = self.clock()
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id, with_for_update=True)
            if visitor is None or visitor.greeted_at or visitor.engaged_at or visitor.via_link:
                return None
            if await _seen_before(s, visitor, now):
                log.info("website.greeting_skipped", why="returning", session=str(session_id))
                return None
            visitor.greeted_at = now  # claimed first: one greeting a visit, even with two tabs open
            visitor.site_context = context.model_dump(mode="json")
            language = visitor.language or "en"
        if not await self._budget_ok():
            return None
        text, cost = await self.service.website_greeting(context, language)
        await self._spend(cost)
        if text is None:
            return None
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is not None:
                visitor.greeting = text
        log.info("website.greeting", session=str(session_id))
        return Nudge("greeting", text)

    async def _greeting_into_chat(self, session_id: uuid.UUID, deal_id: uuid.UUID, language: str) -> None:
        """#233: the greeting joins the conversation (and the deal's timeline) once the visitor writes, so the
        AI knows it greeted them and does not introduce itself again."""
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id, with_for_update=True)
            if visitor is None or not visitor.greeting:
                return
            text, visitor.greeting = visitor.greeting, None
            conv = await TurnStore.open_conversation(
                s,
                thread_key=visit_thread(session_id),
                channel="web_chat",
                deal_ref=deal_id,
                contact_ref=None,
                language=language,
            )
            await TurnStore.append(s, conv, "ai", text, role="greeting", language=language)
        await self.gateway.record_message(deal_id, "out", "web_chat", text, AiRole.CONCIERGE)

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

    async def after_enquiry(
        self, session_id: uuid.UUID, deal_id: uuid.UUID, pending: dict[str, Any] | None = None
    ) -> str | None:
        """#85 (1 Dec): after the enquiry form the assistant thanks the visitor and asks one question for what
        the enquiry still needs (28 Dec: nothing when it is complete), written by the lead-qualification role,
        saved in the visit's thread (the chat goes on from it). None after an opt-out. WP-H7: when the form's
        email looks mistyped, that is the question (fixed text, no model call)."""
        deal = await self.gateway.for_visit(session_id).deal_context(deal_id)
        if not deal.ai_enabled:  # an opt-out: nothing from the assistant (WP-H7 review)
            return None
        if pending is not None:
            language = deal.contact.language
            question = confirm_text(
                self.service.prompts, "email", str(pending["value"]), str(pending["written"]), language
            )
            await set_pending(self.databases, session_id, pending)  # it is shown now: answered next
            await self._save_ai_line(session_id, deal_id, question, language, "confirm_contact")
            return question
        open_ = [n.words for n in needed(deal, "web_chat", self.service.prompts, deal.contact.language)]
        if "product_details" in deal.missing_fields:
            open_.insert(0, _WHICH_ITEM)
        then = _ASK_FOR.format(missing=open_[0]) if open_ else _ASK_NOTHING
        reply = await self.service.for_visit(session_id).tell_buyer(
            deal_id,
            AFTER_ENQUIRY.format(then=then),
            channel="web_chat",
            trigger_event=ENQUIRY_TRIGGER,
            trigger_event_id=uuid.uuid7(),
            role=AiRole.LEAD_QUALIFICATION,
            remember=False,  # kept below, in the visitor's own chat (it may be the first line there)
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

    async def _save_ai_line(
        self, session_id: uuid.UUID, deal_id: uuid.UUID, line: str, language: str, role: str
    ) -> None:
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            conv = await TurnStore.open_conversation(
                s,
                thread_key=visit_thread(session_id),
                channel="web_chat",
                deal_ref=deal_id,
                contact_ref=None,
                language=language,
            )
            await TurnStore.append(s, conv, "ai", line, role=role, language=language)
        await self.gateway.record_message(deal_id, "out", "web_chat", line, AiRole.CONTACT_CAPTURE)
        await self._mark_turn(session_id)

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
    if event == "greeting":  # #233: the website's timer, before the visitor writes
        return "greeting" if (seconds or 0) >= GREETING_SECONDS else None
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


def _status_sender(emit: Emit | None) -> Callable[[str, str], Awaitable[None]] | None:
    """#313 (16 Dec): a live line on the website stream (`status` event: {"step", "text"}), replaced by the
    answer; none without a stream (the JSON answer has no live part)."""
    if emit is None:
        return None
    send = emit

    async def status(step: str, text: str) -> None:
        await send("status", {"step": step, "text": text})

    return status


async def _earlier_deals(s: AsyncSession, visitor: Visitor, now: datetime) -> tuple[uuid.UUID, ...]:
    """#182: the deals of the same browser's earlier visits in the last 90 days (newest first)."""
    if not visitor.visitor_key_hash:
        return ()
    earlier = select(Visitor.id).where(
        Visitor.visitor_key_hash == visitor.visitor_key_hash,
        Visitor.id != visitor.id,
        Visitor.first_seen_at >= now - timedelta(days=RETURNING_DAYS),
    )
    ids = [visit_thread(v) for v in (await s.execute(earlier)).scalars()]
    if not ids:
        return ()
    rows = await s.execute(
        select(Conversation.deal_ref)
        .where(Conversation.langgraph_thread_id.in_(ids), Conversation.deal_ref.is_not(None))
        .order_by(Conversation.last_activity_at.desc())
    )
    return tuple(dict.fromkeys(ref for ref in rows.scalars() if ref is not None))


async def _seen_before(s: AsyncSession, visitor: Visitor, now: datetime) -> bool:
    """#182 / #308: the same browser key on an earlier visit in the last 90 days: a returning visitor."""
    if not visitor.visitor_key_hash:
        return False
    earlier = select(Visitor.id).where(
        Visitor.visitor_key_hash == visitor.visitor_key_hash,
        Visitor.id != visitor.id,
        Visitor.first_seen_at >= now - timedelta(days=RETURNING_DAYS),
    )
    return bool(await s.scalar(select(exists(earlier))))
