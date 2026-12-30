"""Whose message it is, and which enquiry it goes on with (29 Dec, the review of fix.md 1-3).

A chat thread remembers the enquiry our last message on it was about. That says where we wrote, not who reads
it: a website visitor may have typed a saved buyer's number, so the thread of HER WhatsApp named HIS enquiry
and her "I accept" landed there; and a number may belong to another buyer by now. So a message is first
matched with the record of the address it came from:

* the enquiry is theirs: the chat goes on with it;
* its visitor had only typed this buyer's address: the buyer writes from it, so the enquiry is theirs after
  all (`visitors.join_who_wrote`);
* the address is known only from a website chat that was joined to a saved buyer: they go on with the
  enquiries of that chat and see nothing else of the buyer's (`Chat.visit`);
* else they go on with an enquiry of their own.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import Channel
from kx.core.identity import recipient_hash
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor
from kx.crm.deals import service, visitors
from kx.crm.models import Contact, Deal

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Chat:
    deal: Deal
    writer_id: uuid.UUID  # the record of whoever wrote
    visit: uuid.UUID | None  # set: they see what this website visit may see


async def goes_on(
    session: AsyncSession,
    deal: Deal,
    writer: Contact | None,
    address_hash: str,
    actor: Actor,
    *,
    proves: bool = True,
) -> bool:
    """May this message go on with the enquiry its thread names? `proves=False` (a stop): the buyer who asks
    us to stop does not take over the enquiry of whoever typed their number."""
    if deal.deleted_at is not None or (await service.contact_of(session, deal)).deleted_at is not None:
        # 30 Dec (live check): the enquiry, or its buyer, was deleted in the CRM. The AI is off there and
        # nobody looks at it, so a buyer who wrote again got no answer
        return False
    if writer is None or writer.deleted_at is not None:  # nobody else's (staff changed the address, say)
        return True
    if writer.id == deal.primary_contact_id:
        return True
    if (visit := visitors.guest_visit(writer)) is not None:
        return await visitors.may_see(session, visit, deal)
    typed = await service.contact_of(session, deal)
    if not (proves and typed.same_as_id == writer.id and typed.same_as_why == "typed"):
        return False
    await visitors.join_who_wrote(session, writer, address_hash, actor)
    await session.refresh(deal)
    return deal.primary_contact_id == writer.id


async def deal_of_chat(
    session: AsyncSession,
    channel: Channel,
    address: str,
    *,
    on_thread: uuid.UUID | None,
    current: uuid.UUID | None,
    actor: Actor,
) -> Chat:
    """The enquiry a message from this address goes on with, made when they have none. `on_thread`: the one
    the chat thread names; `current`: the one the AI's conversation is on (#115)."""
    kind, value = service.parse_identity(channel, address)
    address_hash = recipient_hash(kind, value)
    writer = await service.contact_by_recipient_hash(session, address_hash)
    deal = await session.get(Deal, on_thread) if on_thread is not None else None
    if deal is None or not await goes_on(session, deal, writer, address_hash, actor):
        if deal is not None:
            why = "deleted" if deal.deleted_at is not None else "another_buyer"
            log.info("chat.enquiry_not_theirs", deal_ref=str(deal.id), channel=channel, why=why)
        deal = await service.resolve_deal(session, channel, address, None, actor, current=current)
        writer = await service.contact_by_recipient_hash(session, address_hash)  # maybe made just now
    return Chat(
        deal=deal,
        writer_id=writer.id if writer is not None else deal.primary_contact_id,
        visit=visitors.guest_visit(writer) if writer is not None else None,
    )
