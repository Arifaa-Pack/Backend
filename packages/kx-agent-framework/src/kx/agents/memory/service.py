"""Conversation memory.

Short-term memory is the `agents.turns` table itself (the transcript we must keep anyway), replayed
as a window of recent turns plus a rolling summary of older ones. Keeping it out of LangGraph
checkpoints means one place to read, retain and anonymise (T20). Checkpoints are used only where a
graph must survive a long wait: the quotation approval interrupt.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal, NamedTuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import ColumnElement, delete, func, null, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from kx.agents.llm.service import ModelSet
from kx.agents.memory.notes import NOTES_PROMPT, without_figures
from kx.agents.orm import SCHEMA, AgentRun, Conversation, GuardEvent, KnowledgeGap, Turn, Visitor
from kx.core import events as ev
from kx.core.contracts import Channel
from kx.core.db import Databases
from kx.core.event_payloads import ConversationSummaryUpdated, make_event
from kx.core.events import Outbox
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb

log = get_logger(__name__)
Speaker = Literal["buyer", "ai", "human", "system"]
_COVERED: Final = re.compile(r"^\[turns 1-(\d+)\] ")  # DDL has no summary watermark column (see report)
DEAL_SUMMARY_CHARS: Final = 1200
DEAL_SUMMARY_PROMPT: Final = (
    "Write what a salesperson reads at the top of a B2B deal page, in 3 to 5 short lines: what the buyer "
    "wants (product, quantity, destination, date), where the conversation stands, open questions, and what "
    "the buyer is waiting for. What the buyer wants is exactly what 'On file' says, whatever else the chat "
    "says. Plain words, no greeting, English. A day is always its date, never 'next Saturday' or 'tomorrow'. "
    "Copy a price only if it appears in the turns; never invent one. No phone numbers or email addresses."
)


def deal_summary_due(turn_count: int, *, handoff: bool) -> bool:
    """§7A.2: the deal-page summary is written after the first exchange, refreshed every third exchange,
    and at every hand-over (the moment the salesperson opens the deal)."""
    return turn_count >= 2 and (handoff or turn_count == 2 or turn_count % 6 == 0)


class Memory(NamedTuple):
    """One buyer's memory of a chat: its key, and the enquiry and buyer it was on last."""

    key: str
    deal_ref: uuid.UUID | None
    contact_ref: uuid.UUID | None


def _of_chat(chat: str) -> ColumnElement[bool]:
    """Every memory of one chat: its own key and, for each further buyer who used it, "<chat>#<buyer>"."""
    key = Conversation.langgraph_thread_id
    return or_(key == chat, key.startswith(f"{chat}#", autoescape=True))


@dataclass(frozen=True, slots=True)
class History:
    messages: list[BaseMessage]
    summary: str | None
    turn_count: int
    last_at: datetime | None = None  # the newest turn's time (§8.1 step 6 "live conversation")


def _split_summary(raw: str | None) -> tuple[int, str | None]:
    if not raw:
        return 0, None
    m = _COVERED.match(raw)
    return (int(m.group(1)), raw[m.end() :]) if m else (0, raw)


class TurnStore:
    def __init__(self, window: int = 12, step: int = 8) -> None:
        self.window = window  # recent turns replayed verbatim
        self.step = step  # summarise in batches, so the summary model runs every `step` turns

    @staticmethod
    async def open_conversation(
        s: AsyncSession,
        *,
        thread_key: str,
        channel: Channel,
        deal_ref: uuid.UUID,
        contact_ref: uuid.UUID | None,
        language: str,
    ) -> uuid.UUID:
        stmt = insert(Conversation).values(
            langgraph_thread_id=thread_key,
            channel=channel,
            deal_ref=deal_ref,
            contact_ref=contact_ref,
            language=language,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["langgraph_thread_id"],
            set_={
                "last_activity_at": func.now(),
                "deal_ref": deal_ref,
                "language": language,
                # the visitor may have become a saved buyer since (28 Dec); None: not known here
                "contact_ref": func.coalesce(stmt.excluded.contact_ref, Conversation.contact_ref),
            },
        )
        return (await s.execute(stmt.returning(Conversation.id))).scalar_one()

    @staticmethod
    async def memories(s: AsyncSession, chat: str) -> list[Memory]:
        """The AI's memories of one chat, the one used last first (28 Dec, fix.md 30: one per buyer)."""
        stmt = (
            select(Conversation.langgraph_thread_id, Conversation.deal_ref, Conversation.contact_ref)
            .where(_of_chat(chat))
            .order_by(Conversation.last_activity_at.desc())
        )
        return [Memory(*row) for row in (await s.execute(stmt)).tuples()]

    @staticmethod
    async def tagged(s: AsyncSession, conversation_id: uuid.UUID, tag: str) -> tuple[str, ...]:
        """What our own replies in this conversation were tagged with after "<tag>:", oldest first."""
        stmt = (
            select(Turn.ai_role)
            .where(
                Turn.conversation_id == conversation_id,
                Turn.speaker == "ai",
                Turn.ai_role.startswith(f"{tag}:", autoescape=True),
            )
            .order_by(Turn.turn_no)
        )
        return tuple(role.partition(":")[2] for role in (await s.execute(stmt)).scalars() if role)

    @staticmethod
    async def last_reply(s: AsyncSession, thread_key: str) -> tuple[str | None, str | None]:
        """#302 / #303 (16 Dec): what our side said last in this thread (the AI's role tag and the text; a
        staff message gives (None, text)), so the buyer's next message can be read as the answer to a confirm
        question that is still open. (None, None) before any reply."""
        stmt = (
            select(Turn.speaker, Turn.ai_role, Turn.text)
            .join(Conversation, Conversation.id == Turn.conversation_id)
            .where(Conversation.langgraph_thread_id == thread_key, Turn.speaker.in_(("ai", "human")))
            .order_by(Turn.turn_no.desc())
            .limit(1)
        )
        row = (await s.execute(stmt)).one_or_none()
        if row is None:
            return None, None
        speaker, role, text = row
        return (role if speaker == "ai" else None), text

    @staticmethod
    async def conversation_on(s: AsyncSession, deal_ref: uuid.UUID, channel: str) -> uuid.UUID | None:
        """19 Dec: the buyer's newest conversation about this deal on this channel (where a salesperson's
        reply belongs), or None when the AI never talked with them there."""
        stmt = (
            select(Conversation.id)
            .where(Conversation.deal_ref == deal_ref, Conversation.channel == channel)
            .order_by(Conversation.last_activity_at.desc())
            .limit(1)
        )
        return (await s.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def language_of(s: AsyncSession, chat: str) -> str | None:
        """The language this chat went on in last; None before the first turn."""
        stmt = (
            select(Conversation.language)
            .where(_of_chat(chat))
            .order_by(Conversation.last_activity_at.desc())
            .limit(1)
        )
        return (await s.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def language_on(s: AsyncSession, deal_ref: uuid.UUID, channel: str | None = None) -> str | None:
        """The language of the buyer's newest chat about this deal, on this channel (None: on any)."""
        stmt = select(Conversation.language).where(Conversation.deal_ref == deal_ref)
        if channel is not None:
            stmt = stmt.where(Conversation.channel == channel)
        stmt = stmt.order_by(Conversation.last_activity_at.desc()).limit(1)
        return (await s.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def deal_of_thread(s: AsyncSession, thread_key: str) -> uuid.UUID | None:
        """The deal this buyer thread is on now (#115: the AI may have moved it to another of the buyer's
        deals); None before the first turn."""
        stmt = (
            select(Conversation.deal_ref)
            .where(_of_chat(thread_key))
            .order_by(Conversation.last_activity_at.desc())
            .limit(1)
        )
        return (await s.execute(stmt)).scalar_one_or_none()

    @staticmethod
    async def set_deal(s: AsyncSession, conversation_id: uuid.UUID, deal_ref: uuid.UUID) -> None:
        """4 Dec: the conversation follows the deal the AI moved it to (`open_new_deal`, `switch_deal`), so
        the buyer's next message lands on that deal, on the website as on the written channels."""
        conv = await s.get(Conversation, conversation_id)
        if conv is not None:
            conv.deal_ref = deal_ref

    @staticmethod
    async def set_buyer(s: AsyncSession, conversation_id: uuid.UUID, contact_ref: uuid.UUID) -> None:
        """Whose memory this is now: the details they gave may have shown that they are a saved buyer."""
        conv = await s.get(Conversation, conversation_id)
        if conv is not None:
            conv.contact_ref = contact_ref

    @staticmethod
    async def append(
        s: AsyncSession,
        conversation_id: uuid.UUID,
        speaker: Speaker,
        text: str,
        *,
        role: str | None = None,
        language: str | None = None,
    ) -> int:
        """Next turn_no under a row lock on the conversation (concurrent workers cannot collide)."""
        await s.execute(select(Conversation.id).where(Conversation.id == conversation_id).with_for_update())
        last = (
            await s.execute(
                select(func.coalesce(func.max(Turn.turn_no), 0)).where(
                    Turn.conversation_id == conversation_id
                )
            )
        ).scalar_one()
        s.add(
            Turn(
                conversation_id=conversation_id,
                turn_no=last + 1,
                speaker=speaker,
                text=text,
                ai_role=role,
                language=language,
            )
        )
        await s.flush()
        return int(last) + 1

    async def history(self, s: AsyncSession, conversation_id: uuid.UUID) -> History:
        raw = (
            await s.execute(select(Conversation.summary).where(Conversation.id == conversation_id))
        ).scalar()
        covered, summary = _split_summary(raw)
        rows = (
            await s.execute(
                select(Turn.speaker, Turn.text, Turn.turn_no, Turn.created_at)
                .where(Turn.conversation_id == conversation_id, Turn.turn_no > covered)
                .order_by(Turn.turn_no.desc())
                .limit(self.window + 2 * self.step)
            )
        ).all()
        count = rows[0].turn_no if rows else covered
        messages: list[BaseMessage] = []
        for speaker, text, _, _ in reversed(rows):
            if speaker == "buyer":
                messages.append(HumanMessage(text))
            elif speaker in ("ai", "human"):
                messages.append(AIMessage(text, name="staff" if speaker == "human" else None))
        return History(messages, summary, count, rows[0].created_at if rows else None)

    @staticmethod
    async def other_channels(
        s: AsyncSession,
        deal_ref: uuid.UUID,
        conversation_id: uuid.UUID,
        buyer: Collection[uuid.UUID],
        *,
        limit: int = 10,
        only: str | None = None,
    ) -> str | None:
        """#113 rule 7: the buyer's latest turns on the deal's OTHER channels (a quantity given on WhatsApp is
        known on Telegram or email), oldest first, each clipped. Only conversations of the same deal count,
        and only the buyer's own (28 Dec, fix.md 30; `buyer`: their records): a colleague may have found that
        the enquiry is another buyer's. `only`: this one chat, for a website chat that need not be the buyer's
        own (`ContactView.guest`): their Telegram chat holds the list of their earlier enquiries with prices.
        Turns are what the buyer and we said to the buyer; staff-only notes, cost and the minimum are not
        turns."""
        whose = or_(Conversation.contact_ref.is_(None), Conversation.contact_ref.in_(buyer))
        if only is not None:
            whose = Conversation.langgraph_thread_id == only
        rows = (
            await s.execute(
                select(Conversation.channel, Turn.speaker, Turn.text)
                .join(Turn, Turn.conversation_id == Conversation.id)
                .where(Conversation.deal_ref == deal_ref, Conversation.id != conversation_id, whose)
                .order_by(Turn.created_at.desc())
                .limit(limit)
            )
        ).all()
        if not rows:
            return None
        who = {"buyer": "Buyer", "ai": "We", "human": "Our team"}
        return " | ".join(
            f"[{channel}] {who.get(speaker, speaker)}: {' '.join(text.split())[:200]}"
            for channel, speaker, text in reversed(rows)
        )

    async def summarise(
        self,
        databases: Databases,
        models: ModelSet,
        conversation_id: uuid.UUID,
        config: RunnableConfig | None = None,
    ) -> bool:
        """Fold turns older than the window into the rolling summary (one fast-model call per `step`).
        `config` traces the call in Phoenix under the turn (WP-G15)."""
        async with databases.transaction(LogicalDb.AGENTS) as s:
            raw = (
                await s.execute(select(Conversation.summary).where(Conversation.id == conversation_id))
            ).scalar()
            covered, summary = _split_summary(raw)
            count = (
                await s.execute(
                    select(func.coalesce(func.max(Turn.turn_no), 0)).where(
                        Turn.conversation_id == conversation_id
                    )
                )
            ).scalar_one()
            target = ((count - self.window) // self.step) * self.step
            if target <= covered:
                return False
            rows = (
                await s.execute(
                    select(Turn.speaker, Turn.text)
                    .where(
                        Turn.conversation_id == conversation_id,
                        Turn.turn_no > covered,
                        Turn.turn_no <= target,
                    )
                    .order_by(Turn.turn_no)
                )
            ).all()
        transcript = "\n".join(f"{sp}: {tx}" for sp, tx in rows)
        msg = await models.runnable().ainvoke(
            [
                SystemMessage(NOTES_PROMPT),
                HumanMessage(f"Notes so far: {summary or '-'}\n\nNew turns:\n{transcript}"),
            ],
            config,
        )
        async with databases.transaction(LogicalDb.AGENTS) as s:
            await s.execute(
                update(Conversation)
                .where(Conversation.id == conversation_id)
                .values(summary=f"[turns 1-{target}] {without_figures(msg.text)}")
            )
        return True

    async def deal_summary(
        self,
        databases: Databases,
        models: ModelSet,
        conversation_id: uuid.UUID,
        *,
        on_file: str = "",
        handoff: bool = False,
        config: RunnableConfig | None = None,
    ) -> str | None:
        """§7A.2 (D23): the short summary at the top of the CRM deal page, published as
        `conversation.summary_updated.v1` (the CRM stores it on the deal). `on_file`: the order as the CRM
        holds it, which counts more than the chat. Returns the text, or None when no refresh is due."""
        async with databases.transaction(LogicalDb.AGENTS) as s:
            stmt = select(Conversation.summary, Conversation.deal_ref).where(
                Conversation.id == conversation_id
            )
            conv = (await s.execute(stmt)).one_or_none()
            if conv is None or conv.deal_ref is None:
                return None
            history = await self.history(s, conversation_id)
        if not deal_summary_due(history.turn_count, handoff=handoff):
            return None
        _, earlier = _split_summary(conv.summary)
        transcript = "\n".join(
            f"{'buyer' if m.type == 'human' else 'us'}: {m.text}" for m in history.messages[-self.window :]
        )
        msg = await models.runnable().ainvoke(
            [
                SystemMessage(DEAL_SUMMARY_PROMPT),
                HumanMessage(
                    f"On file: {on_file or '-'}\n\nEarlier: {earlier or '-'}\n\nRecent turns:\n{transcript}"
                ),
            ],
            config,
        )
        text = msg.text.strip()[:DEAL_SUMMARY_CHARS]
        if not text:
            return None
        async with databases.transaction(LogicalDb.AGENTS) as s:
            await Outbox.add(
                s,
                SCHEMA,
                make_event(
                    ev.CONVERSATION_SUMMARY_UPDATED,
                    "deal",
                    conv.deal_ref,
                    ConversationSummaryUpdated(deal_ref=conv.deal_ref, summary=text, at=datetime.now(UTC)),
                ),
            )
        return text

    @staticmethod
    async def anonymise(s: AsyncSession, contact_ref: uuid.UUID) -> list[uuid.UUID]:
        """Retention (T20): drop transcripts and visitors of the contact; returns deal refs whose
        checkpoint threads must also be deleted."""
        convs = (
            await s.execute(
                select(Conversation.id, Conversation.deal_ref).where(Conversation.contact_ref == contact_ref)
            )
        ).all()
        ids = [c.id for c in convs]
        if ids:
            await s.execute(delete(Turn).where(Turn.conversation_id.in_(ids)))
            await s.execute(
                update(Conversation)
                .where(Conversation.id.in_(ids))
                .values(summary=None, contact_ref=None, visitor_id=None)
            )
            # D8: the buyer's own words also sit in knowledge gaps and in injection flags of their runs
            await s.execute(delete(KnowledgeGap).where(KnowledgeGap.conversation_id.in_(ids)))
            runs = select(AgentRun.id).where(AgentRun.conversation_id.in_(ids))
            await s.execute(
                update(GuardEvent)
                .where(GuardEvent.run_id.in_(runs))
                .values(detail={})
                .execution_options(synchronize_session=False)
            )
            await s.execute(
                update(AgentRun).where(AgentRun.conversation_id.in_(ids)).values(unsent=null())
            )  # a reply that never went out
        await s.execute(delete(Visitor).where(Visitor.contact_ref == contact_ref))
        return sorted({c.deal_ref for c in convs if c.deal_ref is not None})


def psycopg_conninfo(dsn: str) -> str:
    """SQLAlchemy URL ('postgresql+asyncpg://...') -> libpq conninfo for psycopg."""
    return re.sub(r"^postgresql\+\w+://", "postgresql://", dsn)


@asynccontextmanager
async def open_checkpointer(
    dsn: str, *, max_size: int = 3, setup: bool = True, pgbouncer: bool = False
) -> AsyncIterator[AsyncPostgresSaver]:
    """AsyncPostgresSaver on a pooled psycopg connection set, tables in the `agents` schema.
    Call once per process (app lifespan / worker startup). D48: a small pool (it is opened by every api,
    worker and voice process); behind PgBouncer (transaction mode) no prepared statements and no startup
    options, the role's own `search_path` applies, and the tables are created by `kx migrate`
    (setup=False)."""
    kwargs: dict[str, Any] = {"autocommit": True, "row_factory": dict_row}
    if pgbouncer:
        kwargs["prepare_threshold"] = None
    else:
        kwargs |= {"prepare_threshold": 0, "options": "-c search_path=agents,public"}
    # min_size must be set: psycopg_pool defaults it to 4, which is above max_size (3, or 1 for `kx migrate`)
    # and makes the pool refuse to start.
    pool: AsyncConnectionPool = AsyncConnectionPool(
        psycopg_conninfo(dsn), min_size=1, max_size=max_size, open=False, kwargs=kwargs
    )
    await pool.open()
    try:
        saver = AsyncPostgresSaver(pool)  # type: ignore[arg-type]
        if setup:
            await saver.setup()
        yield saver
    finally:
        await pool.close()
