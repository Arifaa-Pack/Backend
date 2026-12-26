"""A buyer's written channels on the contact record (#116, 1 Dec: Telegram works like WhatsApp).

Quotes, the thank-you, staff replies and the stop rules (§8.1 step 6) ask the same question: at which address
does this written channel reach the buyer? The answer always comes from the contact record, never from the AI
or the caller.
"""

from __future__ import annotations

from typing import Final, Literal, get_args

from kx.crm.models import Contact

WrittenChannel = Literal["whatsapp", "email", "telegram"]
WRITTEN_CHANNELS: Final[tuple[str, ...]] = get_args(WrittenChannel)
# without a usable preference (none, or "phone": calls are not a written channel): the chat channels first,
# Telegram before WhatsApp, then email. A Telegram chat exists only when the buyer wrote to the bot, so it is
# their channel (#116, #127 Telegram first). Live Telegram test, 3 Dec: a Telegram buyer who wrote "my mobile
# +971..." got preferred_channel "phone"; WhatsApp came first (its address falls back to the phone) and the
# quote went to a WhatsApp the buyer never used, blocked (window closed): the buyer got no quotation.
_ORDER: Final[tuple[WrittenChannel, ...]] = ("telegram", "whatsapp", "email")


def address_on(contact: Contact, channel: str) -> str | None:
    """The contact's own address on one written channel; WhatsApp falls back to the phone number. None for a
    channel the buyer has no address on (or one that is not a written channel)."""
    if channel == "email":
        return contact.email
    if channel == "telegram":
        return contact.telegram_chat_id
    if channel == "whatsapp":
        return contact.whatsapp_e164 or contact.phone_e164
    return None


def addresses(contact: Contact) -> list[tuple[WrittenChannel, str]]:
    """Every written channel the record has an address for, the one to use first at the front: the buyer's
    preference, then Telegram, WhatsApp, email. Quotes, follow-ups, reminders, the win-back message and what
    the AI writes by itself all use this one order."""
    order = sorted(_ORDER, key=lambda channel: channel != contact.preferred_channel)  # stable: the rest as is
    return [(channel, address) for channel in order if (address := address_on(contact, channel))]
