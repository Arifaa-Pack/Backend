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
