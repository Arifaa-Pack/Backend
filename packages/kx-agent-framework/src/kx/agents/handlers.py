"""Event handlers for the app's relay. Each runs at most once per event (`inbox_once` in the agents DB).

The inbox row is written AFTER the handler succeeds instead of in a transaction held open across
LLM calls (seconds, idle-in-transaction). That is safe because every handler is idempotent on its own:
replies via the agent_runs claim + the sender's idempotency key, resumes via the run claim, deletes
and re-indexing by nature.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final, Protocol, runtime_checkable

from langgraph.checkpoint.base import BaseCheckpointSaver
from sqlalchemy import text

from kx.agents.knowledge.service import KnowledgeIndexer
from kx.agents.memory.service import TurnStore
from kx.agents.orm import SCHEMA
from kx.agents.roles.language import reply_language
from kx.agents.roles.registry import Phrase
from kx.agents.runtime import team_news
from kx.agents.runtime.enquiry_list import (
    LINK_GONE,
    SAID_NO,
    SAID_YES_OTHER,
    enquiry_list,
    link_note,
    sent_prices,
    without_prices,
)
from kx.agents.runtime.next_step import with_next_question
from kx.agents.runtime.service import AgentService, Deliver, InboundTurn
from kx.core import events as ev
from kx.core.causes import FIXES, with_why
from kx.core.contracts import (
    TRANSIENT_REFUSALS,
    AiRole,
    BuyerChannel,
    BuyerEnquiries,
    ChannelLink,
    ChatDeal,
    DealContext,
    HoldsReplies,
    MessageSender,
    OutboundKind,
    OutboundRequest,
)
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.event_payloads import (
    ChangeRequestClosed,
    ContactAnonymised,
    KbContentPublished,
    MessageReceived,
    MessageRecorded,
    QuoteApproved,
    QuoteCorrectionRequested,
    QuoteRejected,
    QuoteSubmitted,
    SpecialPriceSet,
    StaffReplied,
    WinbackDue,
    parse_payload,
)
from kx.core.events import Event, inbox_once
from kx.core.logging import bind_ids, get_logger
from kx.core.price_guard import check_prices
from kx.core.settings import LogicalDb

log = get_logger(__name__)

_CHANNEL_NAMES: Final[dict[str, str]] = {"whatsapp": "WhatsApp", "telegram": "Telegram"}
EventHandler = Callable[[Event], Awaitable[None]]

HANDLERS: Final[dict[str, str]] = {  # event type -> stable inbox handler name
    ev.MESSAGE_RECEIVED: "agents.reply",
    ev.QUOTE_SUBMITTED: "agents.cover_note",  # D9 / #246 (16 Dec): the AI's line for the quote message
    ev.QUOTE_APPROVED: "agents.quotation_resume",
    ev.QUOTE_REJECTED: "agents.quotation_resume",
    ev.QUOTE_CORRECTION_REQUESTED: "agents.quotation_resume",
    ev.CHANGE_REQUEST_CLOSED: "agents.tell_change_declined",
    ev.SPECIAL_PRICE_SET: "agents.tell_special_price",
    ev.CONTACT_ANONYMISED: "agents.anonymise",
    ev.KB_CONTENT_PUBLISHED: "agents.kb_reindex",
    ev.MESSAGE_RECORDED: "agents.english",  # #323 (16 Dec): the English of a message line for the salesperson
    ev.DEAL_WINBACK_DUE: "agents.winback",  # #232 (16 Dec): the win-back draft for the salesperson to check
    ev.STAFF_REPLIED: "agents.staff_line",  # 19 Dec: what a salesperson wrote joins the AI's history
}


@dataclass(frozen=True, slots=True)
class ReplyAddress:
    """Where the AI's answer goes: the buyer's thread on a written channel. #116 (1 Dec): Telegram is a buyer
    channel like WhatsApp, its address the private chat id (digits). Resolved by the app from automation's
    threads, never by the model."""

    channel: BuyerChannel
    address: str
    contact_ref: uuid.UUID | None = None
    timezone: str | None = None
    subject: str | None = None  # an email that starts a thread of its own (#382); a reply keeps the buyer's


@runtime_checkable
class ReplyAddressBook(Protocol):
    """App-wired from automation's threads: the recipient never comes from the model."""

    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None: ...
    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None: ...


@runtime_checkable
class MessageBurst(Protocol):
    """App-wired from automation's inbound messages (19 Nov, merge quick buyer messages): a buyer who sends
    three short WhatsApp or Telegram lines or emails in a row gets ONE answer to all of them, not three."""

    async def unanswered(self, thread_ref: uuid.UUID, message_ref: uuid.UUID) -> tuple[str, ...] | None:
        """None when a newer buyer message on the thread waits for its turn (that one answers all of them),
        or a turn has read this one already; else the texts of the buyer's messages on the thread that no
        turn has read, oldest first."""
        ...

    async def answered(self, thread_ref: uuid.UUID, message_ref: uuid.UUID) -> None:
        """The turn is done: this message and the ones before it are never read as new again."""
        ...


def _nobody_answers(m: MessageReceived) -> str | None:
    """Why the AI leaves this message alone."""
    if not m.sender_verified:  # M8: a forged sender gets no AI answer (staff review it)
        return "agents.unverified_sender_no_reply"
    if m.junk:  # #145 (16 Dec): filed as junk by the spam filter: staff check it, the AI never answers
        return "agents.junk_email_no_reply"
    if m.opted_out:  # §8.1 steps 2-3: the stop already happened; the one confirmation is all that leaves
        return "agents.opted_out_no_reply"
    return None


async def _nowhere(body: str, language: str) -> bool:
    """The `Deliver` of a buyer we have no address for: nothing leaves."""
    return False


@dataclass(frozen=True, slots=True)
class AgentHandlers:
    databases: Databases
    service: AgentService
    sender: MessageSender
    addresses: ReplyAddressBook
    indexer: KnowledgeIndexer | None = None
    checkpointer: BaseCheckpointSaver[Any] | None = None
    burst: MessageBurst | None = None  # merge quick buyer messages (any written chat); None = one turn each
    merge_seconds: float = 8.0  # how long after a buyer message its turn waits for the next one

    def handlers(self) -> dict[str, EventHandler]:
        impl: dict[str, EventHandler] = {
            ev.MESSAGE_RECEIVED: self._message,
            ev.QUOTE_SUBMITTED: self._cover_note,
            ev.QUOTE_APPROVED: self._quote,
            ev.QUOTE_REJECTED: self._quote,
            ev.QUOTE_CORRECTION_REQUESTED: self._quote,
            ev.CHANGE_REQUEST_CLOSED: self._change_closed,
            ev.SPECIAL_PRICE_SET: self._special_price,
            ev.CONTACT_ANONYMISED: self._anonymise,
            ev.KB_CONTENT_PUBLISHED: self._kb,
            ev.MESSAGE_RECORDED: self._english,
            ev.DEAL_WINBACK_DUE: self._winback,
            ev.STAFF_REPLIED: self._staff_line,
        }
        return {t: self._once(HANDLERS[t], h) for t, h in impl.items()}

    async def dispatch(self, event: Event) -> bool:
        handler = self.handlers().get(event.event_type)
        if handler is None:
            return False
        await handler(event)
        return True

    def _once(self, name: str, handler: EventHandler) -> EventHandler:
        async def run(event: Event) -> None:
            async with self.databases.transaction(LogicalDb.AGENTS) as s:
                seen = (
                    await s.execute(
                        text("SELECT 1 FROM inbox_events WHERE event_id = :e AND handler = :h"),
                        {"e": event.event_id, "h": name},
                    )
                ).first()
            if seen is not None:
                log.debug("agents.event_already_handled", handler=name)
                return
            await handler(event)
            async with self.databases.transaction(LogicalDb.AGENTS) as s:
                await inbox_once(s, SCHEMA, event.event_id, name)

        return run

    def _deliver(self, addr: ReplyAddress, deal_ref: uuid.UUID, key: str) -> Deliver:
        async def send(body: str, language: str) -> bool | datetime:
            """A time: kept back until then. False: refused for good (an address without mail, a closed
            WhatsApp window ...). #382 (27 Dec):
            it was raised, so the whole AI turn ran again (and was paid for) up to five times, for a buyer no
            retry can reach. The CRM hears it from the sender and tells the salesperson. A refusal that clears
            by itself (a limit, a switch) is still raised: the job tries again."""
            try:
                sent = await self.sender.send(
                    OutboundRequest(
                        channel=addr.channel,
                        to_address=addr.address,
                        kind=OutboundKind.REPLY,
                        body=body,
                        subject=addr.subject,
                        deal_ref=deal_ref,
                        contact_ref=addr.contact_ref,
                        buyer_timezone=addr.timezone,
                        language=language,
                        requested_by="agent:reply",
                        idempotency_key=key,
                    )
                )
            except RuleViolation as exc:
                reason = str(exc.extra.get("reason"))
                if reason in TRANSIENT_REFUSALS:
                    raise
                log.warning(
                    "agents.reply_refused",
                    deal_ref=str(deal_ref),
                    channel=addr.channel,
                    reason=reason,
                    **with_why({}, exc),
                )
                return False
            later = await self.sender.leaves_at(sent) if isinstance(self.sender, HoldsReplies) else None
            return later or True

        return send

    async def _linked_deal(self, payload: str, addr: ReplyAddress) -> ChannelLink | None:
        """4 Dec: the deal a website t.me link names (signed, 24 h); the chat joins that buyer. #165 (16 Dec):
        the same for the wa.me link's reference on WhatsApp. None for an expired or forged link: the chat then
        starts as a new buyer, as before. 26 Dec (#365): every phone that opens the Telegram link joins; a
        WhatsApp link still belongs to one number (19 Dec), and the result says when it was refused."""
        links = self.service.channel_links
        deal = links.read(payload) if links is not None else None
        if deal is None or addr.channel not in ("telegram", "whatsapp"):
            log.info("agents.channel_link_refused", channel=addr.channel)
            return None
        if addr.channel == "whatsapp":
            return await self.service.gateway.link_whatsapp(deal, addr.address, AiRole.ORCHESTRATOR)
        return await self.service.gateway.link_telegram(deal, addr.address, AiRole.ORCHESTRATOR)

    async def _link_notice(
        self, link: ChannelLink | None, addr: ReplyAddress, deal_ref: uuid.UUID, event: Event, text: str
    ) -> None:
        """19 Dec (Hamthan): a buyer whose website link opened a separate chat reads why, before the AI's
        answer, so nobody thinks the earlier conversation was lost (or that it is someone else's)."""
        if link is None or link.outcome == "linked":
            return
        language = reply_language(text, None)
        channel = _CHANNEL_NAMES.get(addr.channel, addr.channel)
        line = self.service.prompts.phrase(Phrase.LINK_USED, language).format(channel=channel)
        await self._deliver(addr, deal_ref, f"link-notice:{event.event_id}")(line, language)
        log.info("agents.link_notice_sent", outcome=link.outcome, channel=addr.channel)

    async def _enquiry_list(
        self,
        addr: ReplyAddress,
        deal_ref: uuid.UUID,
        event: Event,
        thread_key: str,
        *,
        said_yes: bool = False,
    ) -> tuple[tuple[str, ...], bool]:
        """26 Dec (Hamthan, #365): the phone that opened the website's Telegram link gets the buyer's earlier
        enquiries (up to five, one line each) and the one of the link in full, before the AI's answer. The
        list is written by the backend from the CRM, and its only amounts are of quotations this buyer was
        already sent; the price guard checks them all the same, and without its yes the list goes out without
        any amount. The AI is told what went out (the note returned), and its history keeps it. 28 Dec (fix.md
        1): when they have just said that they ordered before (`said_yes`), only the earlier ones: they have
        read this one. Returns the note, and whether this enquiry in full went out."""
        gateway = self.service.gateway
        found, deal = await gateway.buyer_enquiries(deal_ref), await gateway.deal_context(deal_ref)
        shown = found.model_copy(update={"latest": None}) if said_yes else found
        sent = await self._send_list(shown, deal, addr, event, thread_key)
        note = link_note(found, listed=sent, said_yes=said_yes)
        return (note,), sent and shown.latest is not None

    async def _send_list(
        self, found: BuyerEnquiries, deal: DealContext, addr: ReplyAddress, event: Event, thread_key: str
    ) -> bool:
        deal_ref = deal.deal_id
        language = await self.service.language_so_far(thread_key, deal, deal.contact.language or "en")
        body = enquiry_list(found, language)
        if body is None:
            return False
        if not check_prices(body, sent_prices(found)).ok:
            log.error(
                "agents.enquiry_list_price_refused",
                deal_ref=str(deal_ref),
                cause="enquiry_list_price",
                fix=FIXES["enquiry_list_price"],
            )
            body = enquiry_list(without_prices(found), language) or ""
        if await self._deliver(addr, deal_ref, f"enquiry-list:{event.event_id}")(body, language) is False:
            return False  # #382: the buyer has no list, so the AI is not told that they do
        await self.service.keep_sent(deal, addr.channel, thread_key, body, language=language)
        log.info("agents.enquiry_list_sent", earlier=len(found.earlier), more=found.more)
        return True

    async def _known_answer(
        self, addr: ReplyAddress, deal_ref: uuid.UUID, event: Event, thread_key: str, text: str
    ) -> tuple[str, ...]:
        """28 Dec (Hamthan, fix.md 1): the answer to "Have you ordered with us before?". Yes: the enquiry
        joins the saved buyer of this Telegram account, who reads their earlier enquiries. No: a separate
        buyer from now on. Neither: nothing is joined, and it is not asked again."""
        answer = await self.service.known_answer(thread_key, text, deal_ref)
        if answer is None:
            return ()
        joined = await self.service.gateway.answer_known(deal_ref, answer, AiRole.ORCHESTRATOR)
        if answer == "no":
            return (SAID_NO,)
        if not joined:
            return (SAID_YES_OTHER,)
        notes, _ = await self._enquiry_list(addr, deal_ref, event, thread_key, said_yes=True)
        return notes

    async def _whose(self, m: MessageReceived, addr: ReplyAddress) -> ChatDeal:
        """29 Dec (fix.md 1-3): whose message it is and the enquiry it goes on with. The thread names the one
        our last message was about (`m.deal_ref`), which may be the enquiry of a website visitor who had typed
        this buyer's number; else the one this conversation is on (#115: the AI may have moved it, 4 Dec),
        else their newest open one."""
        current = None
        if self.databases is not None:  # unit tests wire the handlers without a database
            async with self.databases.transaction(LogicalDb.AGENTS) as s:
                current = await TurnStore.deal_of_thread(s, f"{m.channel}:{m.thread_ref}")
        return await self.service.gateway.deal_of_chat(
            addr.channel, addr.address, on_thread=m.deal_ref, current=current
        )

    async def _message(self, event: Event) -> None:
        m = parse_payload(event, MessageReceived)
        try:
            read = await self._turn(event, m)
        except Exception:
            # the turn is done and only its sending failed: a newer message is a new one, never both again
            if self.burst is not None and await self.service.has_unsent(event.event_id):
                await self.burst.answered(m.thread_ref, m.message_ref)
            raise
        if read and self.burst is not None:
            await self.burst.answered(m.thread_ref, m.message_ref)

    async def _turn(self, event: Event, m: MessageReceived) -> bool:
        """The turn this message starts. False: a newer message's turn answers it."""
        if (why := _nobody_answers(m)) is not None:
            log.info(why, message_ref=str(m.message_ref))
            return True
        addr = await self.addresses.for_thread(m.thread_ref)
        deal_ref, service = m.deal_ref, self.service
        link = None
        if m.start_payload and addr is not None:
            link = await self._linked_deal(m.start_payload, addr)
        if link is not None and link.outcome == "linked" and link.deal_id is not None:
            deal_ref = link.deal_id  # 4 Dec: the website buyer tapped the t.me link
        elif addr is not None:
            chat = await self._whose(m, addr)
            deal_ref, addr = chat.deal_id, replace(addr, contact_ref=chat.contact_id)
            if chat.visit is not None:  # known only from a website chat: they see what it may see
                service = self.service.for_visit(chat.visit)
        if deal_ref is None or not m.text.strip():
            reason = "no_deal" if deal_ref is None else "empty_text"
            log.info("agents.message_skipped", message_ref=str(m.message_ref), reason=reason)
            return True
        if addr is not None:  # 19 Dec: the link opened a separate chat: say so first
            await self._link_notice(link, addr, deal_ref, event, m.text)
        bind_ids(deal_ref=deal_ref)  # WP-G4b: the deal this turn runs on (resolved or linked just now)
        # 28 Dec (fix.md 30): this buyer's own memory of the chat (a colleague may use the same account)
        thread_key = await service.memory_key(f"{m.channel}:{m.thread_ref}", deal_ref)
        notes: tuple[str, ...] = ()
        listed = False
        opened = link is not None and link.outcome == "linked"
        if addr is not None and opened and addr.channel == "telegram":
            notes, listed = await self._enquiry_list(addr, deal_ref, event, thread_key)
        text = m.text
        again = self.burst is not None and await self.service.has_unsent(event.event_id)
        if self.burst is not None and self.merge_seconds > 0 and not again:
            # wait out the rest of the merge window, counted from the message: under load the queue has
            # usually spent it already, so only a quiet worker waits (never longer than the window)
            age = (datetime.now(UTC) - m.received_at).total_seconds()
            if 0 <= age < self.merge_seconds:
                log.debug("agents.merge_wait", seconds=round(self.merge_seconds - age, 1))
                await asyncio.sleep(self.merge_seconds - age)
            texts = await self.burst.unanswered(m.thread_ref, m.message_ref)
            if texts is None:
                log.info("agents.merged_into_newer_message", message_ref=str(m.message_ref))
                return False
            text = "\n".join(t for t in texts if t.strip()) or m.text
            if len(texts) > 1:
                log.info("agents.messages_merged", message_ref=str(m.message_ref), count=len(texts))
        if addr is not None and link is None and addr.channel == "telegram":
            notes = (
                (LINK_GONE,)
                if m.start_payload
                else await self._known_answer(addr, deal_ref, event, thread_key, text)
            )
        key = f"agent-reply:{event.event_id}"
        deliver = self._deliver(addr, deal_ref, key) if addr else None
        if deliver is None:  # the AI still answers (timeline), but nothing can be sent
            log.warning("agents.no_reply_address", thread=str(m.thread_ref))
        await service.handle_turn(
            InboundTurn(
                channel=m.channel,
                text=text,
                deal_id=deal_ref,
                thread_key=thread_key,
                trigger_event=event.event_type,
                trigger_event_id=event.event_id,
                contact_ref=m.contact_ref,
                stop_word=m.stop_word or m.stop_in_sentence,  # #302: an exact STOP: the AI asks first
                # #115 (D6b): the same reply (same key) with the deal the AI moved to
                retarget=(lambda moved: self._deliver(addr, moved, key)) if addr else None,
                contact_notes=notes,
                ask_known=link is not None and link.ask_known,
                listed=listed,
                said_at=m.received_at,
            ),
            deliver,
        )
        return True

    async def last_resort(self, event: Event) -> None:
        """D9 (architecture guide): the buyer's turn failed for a reason that is not the model (a database
        error, a structured-output parse error ...) on the job's LAST attempt. Without this the buyer got
        nothing and the AI stayed on. Now the buyer gets the safe reply and the deal goes to the salesperson,
        as for a model failure (D27). The reply uses the same idempotency key as the normal reply, so a reply
        that did go out is never sent twice."""
        if event.event_type != ev.MESSAGE_RECEIVED:
            return
        m = parse_payload(event, MessageReceived)
        if m.opted_out or not m.sender_verified or m.junk or not m.text.strip():
            return
        addr = await self.addresses.for_thread(m.thread_ref)
        deal_ref, chat = m.deal_ref, None
        if addr is not None:
            try:
                chat = await self._whose(m, addr)
            except Exception:  # finding their enquiry may be what failed: the one the thread names, then
                if deal_ref is None:
                    raise
                log.warning("agents.last_resort_thread_deal", deal_ref=str(deal_ref), exc_info=True)
            else:
                deal_ref = chat.deal_id
        if deal_ref is None:
            return
        language = reply_language(m.text, None)
        if addr is not None:
            deliver = self._deliver(addr, deal_ref, f"agent-reply:{event.event_id}")
            line = self.service.prompts.phrase(Phrase.SAFE_REPLY, language)
            try:  # WP-H3 (15 Dec): never the safe line alone; the deal may be what failed, so it is optional
                if chat is not None:  # whose enquiry it is, is known: only then a question about it
                    service = self.service if chat.visit is None else self.service.for_visit(chat.visit)
                    deal = await service.gateway.deal_context(deal_ref)
                    line = with_next_question(line, deal, addr.channel, self.service.prompts, language)
            except Exception:
                log.warning("agents.last_resort_no_question", deal_ref=str(deal_ref), exc_info=True)
            await deliver(line, language)
        await self.service.gateway.pause_ai(deal_ref, "exception", AiRole.ORCHESTRATOR)
        log.error(
            "agents.turn_failed_last_resort",
            deal_ref=str(deal_ref),
            event_id=str(event.event_id),
            cause="ai_turn_failed",
            fix=FIXES["ai_turn_failed"],
        )

    async def _cover_note(self, event: Event) -> None:
        """D9 / #246 (16 Dec): Approval 1 of a quote opened (the CRM drafted it at full qualification, or the
        AI's or a salesperson's request): the AI writes the line for the message that will carry it. Not for
        the final quote (Approval 2) or a special price: those carry no such line."""
        p = parse_payload(event, QuoteSubmitted)
        if p.kind != "commercial":
            return
        await self.service.write_cover_note(
            p.deal_ref, trigger_event=event.event_type, trigger_event_id=event.event_id
        )

    async def _english(self, event: Event) -> None:
        """#323 (16 Dec): a message line that may not be in English: its English beside it in the CRM."""
        p = parse_payload(event, MessageRecorded)
        await self.service.write_english(p.line_id, p.text, p.language)

    async def _staff_line(self, event: Event) -> None:
        """19 Dec (Hamthan: "take over should not be automatic"): a salesperson wrote to the buyer from the
        CRM inbox and the AI keeps answering on that channel, so the line joins the AI's conversation as what
        "our team" said: the AI's next answer follows it instead of contradicting it. No conversation there
        yet (the AI never talked with the buyer on that channel): nothing to add."""
        p = parse_payload(event, StaffReplied)
        if self.databases is None or not p.text.strip():
            return
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            conv = await TurnStore.conversation_on(s, p.deal_ref, p.channel)
            if conv is None:
                log.info("agents.staff_line_no_conversation", deal_ref=str(p.deal_ref), channel=p.channel)
                return
            await TurnStore.append(s, conv, "human", p.text)
        log.info("agents.staff_line_added", deal_ref=str(p.deal_ref), channel=p.channel)

    async def _winback(self, event: Event) -> None:
        """#232 (16 Dec): a deal LOST 3 days ago: the AI drafts one win-back message from the buyer's own
        conversation; it goes on the salesperson's inbox task (they send, edit or skip it), never to the buyer
        from here. No draft (a failure, the spend cap, a guard block): the task asks them to write it."""
        p = parse_payload(event, WinbackDue)
        text = await self.service.write_winback(p)
        await self.service.gateway.save_winback(p.deal_ref, p.task_ref, text)

    async def _quote(self, event: Event) -> None:
        if event.event_type == ev.QUOTE_APPROVED:
            p = parse_payload(event, QuoteApproved)
            deal_ref, outcome = p.deal_ref, {"kind": "approved", "approval_kind": p.kind}
        elif event.event_type == ev.QUOTE_REJECTED:
            r = parse_payload(event, QuoteRejected)
            deal_ref, outcome = r.deal_ref, {"kind": "rejected", "note": r.reason}
        else:
            c = parse_payload(event, QuoteCorrectionRequested)
            deal_ref, outcome = c.deal_ref, {"kind": "correction", "note": c.note}
        addr = await self.addresses.for_deal(deal_ref)
        # #382 (27 Dec): with nowhere to write, the timeline said "out on WhatsApp" and the buyer read nothing
        deliver = self._deliver(addr, deal_ref, f"agent-quote:{event.event_id}") if addr else _nowhere
        await self.service.resume_quotation(
            deal_ref,
            outcome,
            trigger_event=event.event_type,
            trigger_event_id=event.event_id,
            deliver=deliver,
            # the deal's chat sets the reply's form and its timeline entry (#116: plain text on Telegram)
            channel=addr.channel if addr else "whatsapp",
        )

    async def _change_closed(self, event: Event) -> None:
        """#123 (2 Dec): a request our team declined: the AI tells the buyer at once, politely, exactly what
        it was and why; a declined price with our offer that stands (28 Dec, decision 5). #376 (26 Dec): an
        answered question is passed on. One resolved with a new version needs no message (the revised quote
        goes out with its own text). A website visitor who left no address hears it at their next message
        (`DealContext.team_questions`)."""
        p = parse_payload(event, ChangeRequestClosed)
        role = AiRole.DEAL_CLOSER if p.type == "price" else AiRole.COMMUNICATION
        await self._tell(
            event,
            p.deal_ref,
            lambda deal, channel: team_news.closed(p, deal, self.service.prompts, channel),
            key="agent-decline",
            role=role,
        )

    async def _special_price(self, event: Event) -> None:
        """#156 (decided 4 Dec): the manager (or MD) set a special price: the AI tells the buyer at once on
        their chat channel (WhatsApp, email or Telegram), with no salesperson approval. The price is already
        one the AI may state (`allowed_prices`), and the price guard checks the reply like any other. A
        website visitor who left no address: the AI offers the approved price at their next message."""
        p = parse_payload(event, SpecialPriceSet)
        await self._tell(
            event,
            p.deal_ref,
            lambda deal, channel: team_news.special_price(p, deal, self.service.prompts, channel),
            key="agent-special-price",
            role=AiRole.DEAL_CLOSER,
        )

    async def _tell(
        self,
        event: Event,
        deal_ref: uuid.UUID,
        news: Callable[[DealContext, str], team_news.News | None],
        *,
        key: str,
        role: AiRole,
    ) -> None:
        """What our team decided, on the buyer's own chat. Not on a channel a person took over: they tell it
        there."""
        addr = await self.addresses.for_deal(deal_ref)
        if addr is None:
            return
        deal = await self.service.gateway.deal_context(deal_ref)
        if addr.channel in (*deal.quiet_channels, *deal.fallback_channels):
            return
        if (told := news(deal, addr.channel)) is None:
            return
        await self.service.tell_buyer(
            deal_ref,
            told.say,
            channel=addr.channel,
            trigger_event=event.event_type,
            trigger_event_id=event.event_id,
            deliver=self._deliver(addr, deal_ref, f"{key}:{event.event_id}"),
            role=role,
            safe=told.safe,
            asks=told.asks,
        )

    async def _anonymise(self, event: Event) -> None:
        p = parse_payload(event, ContactAnonymised)
        async with self.databases.transaction(LogicalDb.AGENTS) as s:
            deals = await TurnStore.anonymise(s, p.contact_ref)
        if self.checkpointer is not None:
            for deal_ref in deals:
                await self.checkpointer.adelete_thread(str(deal_ref))

    async def _kb(self, event: Event) -> None:
        if self.indexer is not None:
            p = parse_payload(event, KbContentPublished)
            await self.indexer.reindex(p.collection, p.doc_id, p.locale)
