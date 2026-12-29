"""Where a buyer wants to hear from us: one channel per buyer, not per deal (28 Dec, Hamthan, fix.md 46).

"When the buyer says in any chat which channel they prefer, it changes for all their deals. The latest word
counts." The choice is on the buyer's record, and everything that writes to them reads it there at the moment
it leaves (quotations, follow-ups, our staff's messages), so it reaches what was planned before it too. Only
the buyer's own words or a colleague change it; a stop on a channel moves it as well (§8.1 step 6). Every
open deal shows the change in its history, with the words it was made with.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm.models import Contact, Deal
from kx.crm.rules import OPEN_STAGES

_NAMES: Final = {"whatsapp": "WhatsApp", "email": "Email", "telegram": "Telegram", "phone": "Phone"}
_AT: Final = "channel_at"  # in `contacts.contact_check`, beside the times of the other typed details
_WORDS: Final = 300


def chosen_at(buyer: Contact) -> datetime | None:
    """When this record's channel was last chosen; None: never, or before we kept the time."""
    at = (buyer.contact_check or {}).get(_AT)
    return datetime.fromisoformat(str(at)) if at else None


def chose_later(one: Contact, other: Contact) -> bool:
    """`one` said it after `other` did (the latest word counts)."""
    at, others = chosen_at(one), chosen_at(other)
    return at is not None and (others is None or others < at)


def they_said(words: str | None) -> str:
    """The buyer's own words, for the history."""
    said = " ".join((words or "").split())
    return f"The buyer said: {said[:_WORDS]}" if said else ""


async def choose_channel(
    session: AsyncSession, buyer: Contact, channel: str | None, actor: Actor, *, at: datetime, why: str = ""
) -> bool:
    """We write to this buyer on `channel` from now on, whichever deal it is about. `why`: their own words
    (`they_said`), or what else moved it; a colleague's change needs none. True when it is another one than
    before."""
    before = buyer.preferred_channel
    buyer.contact_check = {**(buyer.contact_check or {}), _AT: at.isoformat()}
    if channel == before:
        return False
    buyer.preferred_channel = channel
    await session.flush()
    now = _NAMES.get(channel or "", "not chosen")
    line = f"Contact via: {_NAMES.get(before, before)} \u2192 {now}" if before else f"Contact via: {now}"
    await record(
        session,
        actor,
        "contact.channel_changed",
        "contact",
        buyer.id,
        before={"preferred_channel": before},
        after={"preferred_channel": channel},
    )
    for deal_id in await _open_deals(session, buyer):
        await record(
            session,
            actor,
            "deal.contact_via",
            "deal",
            deal_id,
            before={"preferred_channel": before},
            after={"preferred_channel": channel},
            timeline=Timeline("contact", f"{line}. {why}".rstrip(". "), deal_id, buyer.id),
        )
    return True


async def _open_deals(session: AsyncSession, buyer: Contact) -> list[uuid.UUID]:
    stmt = select(Deal.id).where(
        Deal.primary_contact_id == buyer.id,
        Deal.stage.in_([s.value for s in OPEN_STAGES]),
        Deal.deleted_at.is_(None),
    )
    return list((await session.execute(stmt.order_by(Deal.created_at))).scalars())
