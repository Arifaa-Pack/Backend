"""4 Dec (the owner): the website buyer continues on Telegram. A Telegram bot cannot message a phone number
first, so the website AI gives the buyer a t.me link carrying a signed token; when the buyer taps it, the
bot's first message (`/start <token>`) joins their Telegram chat to the same contact and deal, and the
conversation goes on with the website chat as context. Token: `kx.core.signed.link_token` (24 h, nothing
stored)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final
from urllib.parse import quote

from kx.core.signed import link_token, read_link_token

_T_ME: Final = re.compile(r"(?:https?://)?\bt\.me/[\w-]+(?:/?\?start=[\w-]*)?")
_WA_ME: Final = re.compile(r"(?:https?://)?\bwa\.me/\d+(?:/?\?text=[\w%+~.-]*[\w%+~-])?")
# #165: the prefilled first WhatsApp message (automation reads the reference back: `inbound.website_ref`)
WHATSAPP_REF: Final = "Hello! Please continue my website chat here. Ref: {token}"


@dataclass(frozen=True, slots=True)
class ChannelLinks:
    secret: str
    telegram_bot: str | None  # the bot's @username (KX_AUTO_TELEGRAM__BOT_USERNAME); None = no Telegram
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    # #165 (16 Dec): the company's WhatsApp number (KX_AUTO_WHATSAPP__DISPLAY_NUMBER); None = no wa.me link
    whatsapp_number: str | None = None

    def whatsapp_url(self, deal_id: uuid.UUID) -> str | None:
        """#165: a click-to-chat link whose prefilled message carries the same signed reference (24 h): the
        buyer's first WhatsApp message proves the number and joins it to this deal."""
        digits = "".join(c for c in self.whatsapp_number or "" if c.isdigit())
        if not digits:
            return None
        token = link_token(self.secret, deal_id, now=self.clock())
        return f"https://wa.me/{digits}?text={quote(WHATSAPP_REF.format(token=token))}"

    def telegram_url(self, deal_id: uuid.UUID) -> str | None:
        if not self.telegram_bot:
            return None
        token = link_token(self.secret, deal_id, now=self.clock())
        return f"https://t.me/{self.telegram_bot.lstrip('@')}?start={token}"

    def put_right(self, text: str, deal_id: uuid.UUID) -> str:
        """The reply with our own links written by us. 30 Dec (live check): the AI copied the Telegram link
        with two letters missing, and the buyer who opened it landed in another enquiry of that account."""
        for pattern, url in ((_T_ME, self.telegram_url), (_WA_ME, self.whatsapp_url)):
            parts = pattern.split(text)
            if len(parts) > 1 and (ours := url(deal_id)) is not None:
                text = ours.join(parts)
        return text

    def read(self, payload: str) -> uuid.UUID | None:
        return read_link_token(self.secret, payload, now=self.clock())
