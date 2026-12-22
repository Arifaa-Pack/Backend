"""#323 (16 Dec, Hamthan): the salesperson reads every conversation in English.

A buyer message, AI reply or staff message line that may not be in English asks the agents for its
translation (one outbox event, written with the line); the agents write it once with the FAST model, beside
the original, which stays as written. The first look here is cheap and deterministic (a letter outside
ASCII, or a buyer whose language is not English); the agents decide with the text's script, as they do for
the reply language, and make no model call for an English line.
"""

from __future__ import annotations

from typing import Final, Literal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import MessageRecorded, make_event
from kx.core.events import Outbox
from kx.core.logging import get_logger
from kx.crm.models import Contact, TimelineEvent
from kx.crm.models.base import SCHEMA

log = get_logger(__name__)

LINE_KINDS: Final = ("message_in", "message_out")  # junk and unverified email stay untranslated (spam)
ENGLISH_CHARS: Final = 4000


def maybe_foreign(text: str, language: str | None) -> bool:
    """True when the line may not be English: a letter outside ASCII (Arabic, Hindi, Tamil, Chinese,
    Sinhala ... or an accent), or a buyer whose stored language is not English."""
    base = (language or "en").replace("_", "-").split("-", 1)[0].strip().lower() or "en"
    return base != "en" or any(ch.isalpha() and not ch.isascii() for ch in text)


async def ask(session: AsyncSession, line: TimelineEvent) -> None:
    """Written with the line itself (same transaction): the agents translate it after the commit."""
    if line.kind not in LINE_KINDS or not line.summary.strip():
        return
    contact = await session.get(Contact, line.contact_id) if line.contact_id is not None else None
    language = contact.language if contact is not None else None
    if not maybe_foreign(line.summary, language):
        return
    await session.flush()  # the line's id, for the translation
    direction: Literal["in", "out"] = "in" if line.direction == "in" else "out"
    payload = MessageRecorded(
        line_id=line.id, deal_ref=line.deal_id, direction=direction, text=line.summary, language=language
    )
    await Outbox.add(session, SCHEMA, make_event(ev.MESSAGE_RECORDED, "timeline_event", line.id, payload))


async def save(session: AsyncSession, line_id: int, original: str, english: str) -> bool:
    """Stored once, and only beside the text that was translated: a line erased meanwhile (retention) or
    already translated keeps what it has. False when nothing was stored."""
    result = await session.execute(
        update(TimelineEvent)
        .where(
            TimelineEvent.id == line_id,
            TimelineEvent.summary == original,
            TimelineEvent.summary_en.is_(None),
        )
        .values(summary_en=english[:ENGLISH_CHARS])
        .execution_options(synchronize_session=False)
    )
    saved = bool(getattr(result, "rowcount", 0))
    log.info("crm.message_english", line_id=line_id, saved=saved)
    return saved
