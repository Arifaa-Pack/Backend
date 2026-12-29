"""Where a buyer can still be written to (§8.1; #147: a stop counts only on the channel it was said on).

The contact record gives the addresses in the order to try them (`_shared.buyer_channels.addresses`); the
consent records say where the buyer asked us to stop. The win-back message, the email copy of a quotation and
the messages the AI starts itself (#382) all ask here.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.contracts import BuyerAddress
from kx.crm._shared.buyer_channels import WrittenChannel, address_on, addresses
from kx.crm._shared.stops import stopped_channels, stops
from kx.crm._shared.telegram_chats import buyer_hashes
from kx.crm.deals.service import contact_of
from kx.crm.models import Contact, Deal


@dataclass(frozen=True, slots=True)
class BuyerReach:
    """#382 (27 Dec): what the app's address book needs to write to the buyer of a deal. It carries raw
    addresses, so it goes to the app only, never to an AI agent."""

    contact_ref: uuid.UUID
    deal_number: str
    language: str | None
    addresses: tuple[tuple[WrittenChannel, str], ...]  # the one to try first at the front
    stopped: Mapping[str, datetime]  # the channels the buyer stopped, and since when
    # 29 Dec: `recipient_hash` of every address whose writer is this buyer (their other Telegram phones too):
    # a chat on this enquiry that is at none of them is somebody else's, whatever its last message was about
    theirs: frozenset[str] = frozenset()


async def reach(session: AsyncSession, contact: Contact) -> WrittenChannel | None:
    """The buyer's first written channel that still reaches them; None when every channel is stopped or has
    no address."""
    stopped = await stopped_channels(session, contact.id)
    return next((channel for channel, _ in addresses(contact) if channel not in stopped), None)


async def address_now(session: AsyncSession, contact: Contact) -> BuyerAddress | None:
    """fix.md 46 (28 Dec): where a message that was planned earlier goes today."""
    channel = await reach(session, contact)
    address = None if channel is None else address_on(contact, channel)
    return None if channel is None or address is None else BuyerAddress(channel=channel, address=address)


async def buyer_reach(session: AsyncSession, deal: Deal) -> BuyerReach:
    contact = await contact_of(session, deal)
    return BuyerReach(
        contact_ref=contact.id,
        deal_number=deal.number,
        language=contact.language,
        addresses=tuple(addresses(contact)),
        stopped=await stops(session, contact.id),
        theirs=frozenset(await buyer_hashes(session, contact)),
    )
