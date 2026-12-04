"""4 Dec (the owner): the website buyer continues on Telegram. A Telegram bot cannot message a phone number
first, so the website AI gives the buyer a t.me link carrying a signed token; when the buyer taps it, the
bot's first message (`/start <token>`) joins their Telegram chat to the same contact and deal, and the
conversation goes on with the website chat as context. Token: `kx.core.signed.link_token` (24 h, nothing
stored)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from kx.core.signed import link_token, read_link_token


@dataclass(frozen=True, slots=True)
class ChannelLinks:
    secret: str
    telegram_bot: str | None  # the bot's @username (KX_AUTO_TELEGRAM__BOT_USERNAME); None = no Telegram
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    def telegram_url(self, deal_id: uuid.UUID) -> str | None:
        if not self.telegram_bot:
            return None
        token = link_token(self.secret, deal_id, now=self.clock())
        return f"https://t.me/{self.telegram_bot.lstrip('@')}?start={token}"

    def read(self, payload: str) -> uuid.UUID | None:
        return read_link_token(self.secret, payload, now=self.clock())
