"""§16 follow-ups: the day 2 / 5 / 10 / 17 / 24 (or re-order) reminder (D62).

#330 (16 Dec, Hamthan): the day-10 follow-up keeps its fixed opening (the approved template) and the AI writes
its reason line from the buyer's own conversation (`FollowUpWriter`, the template's one variable); it never
offers a sample or a lid on its own. Without a line from the AI the fixed `buyer.followup_reason` goes.
"""

from __future__ import annotations

import asyncio
from typing import Final, Literal

from sqlalchemy import select

from kx.automation._shared.sending import _send_or_skip
from kx.automation._shared.settings import AutomationSettings
from kx.automation.models import ChannelAccount, Thread
from kx.core.contracts import BuyerAddresses, FollowUpWriter, MessageSender, OutboundKind, OutboundRequest
from kx.core.db import Databases
from kx.core.event_payloads import DealNextActionSet
from kx.core.followups import message_key
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.core.texts import TEXTS

log = get_logger(__name__)

AI_LINE_REASONS: Final = frozenset({"followup_d10"})  # #330: the follow-ups whose reason the AI writes
LINE_SECONDS: Final = 30.0  # the follow-up never waits longer for the AI's line


class FollowUps:
    """Sends the day 2/5/10/17/24 (or reorder) reminder when its job fires, on the channel the buyer wants to
    hear from us on that day. The address comes from the buyer's own thread there, or from the CRM's contact
    record (a reminder they asked for before we ever wrote to them there, #378; a channel they chose since):
    never from an agent."""

    def __init__(
        self,
        databases: Databases,
        settings: AutomationSettings,
        sender: MessageSender,
        writer: FollowUpWriter | None = None,
        buyers: BuyerAddresses | None = None,
    ) -> None:
        self._db = databases
        self._settings = settings
        self._sender = sender
        self._writer = writer
        self._buyers = buyers

    async def send(self, action: DealNextActionSet) -> None:
        channel, address = await self._where(action)
        if address is None:
            log.info("followup.no_thread", deal_ref=str(action.deal_ref), channel=channel)
            return
        kind = OutboundKind.REORDER if action.reason == "reorder" else OutboundKind.FOLLOWUP
        theme = action.theme or action.reason
        await _send_or_skip(
            self._sender,
            OutboundRequest(
                channel=channel,
                to_address=address,
                kind=kind,
                template_name=self._settings.followup.template_for(theme),
                template_params=(await self._line(action),) if theme in AI_LINE_REASONS else (),
                deal_ref=action.deal_ref,
                contact_ref=action.contact_ref,
                buyer_timezone=action.buyer_timezone,
                requested_by="system:followup",
                idempotency_key=message_key(action.deal_ref, action.reason, action.due_at),
            ),
        )

    async def _line(self, action: DealNextActionSet) -> str:
        """#330: the AI's reason line in the template's language, else the fixed one. Never holds the
        follow-up up for long, never fails it."""
        language = self._settings.whatsapp.template_language
        line: str | None = None
        if self._writer is not None:
            try:
                line = await asyncio.wait_for(
                    self._writer.followup_line(action.deal_ref, language), timeout=LINE_SECONDS
                )
            except Exception as exc:
                log.warning(
                    "followup.line_failed",
                    deal_ref=str(action.deal_ref),
                    error=type(exc).__name__,
                    cause="followup_line_not_written",
                )
        log.info("followup.reason_line", deal_ref=str(action.deal_ref), written_by="ai" if line else "fixed")
        return line or TEXTS.get("buyer.followup_reason", language)

    async def _where(
        self, action: DealNextActionSet
    ) -> tuple[Literal["whatsapp", "email", "telegram"], str | None]:
        """28 Dec (fix.md 46): follow-ups are planned weeks ahead. Five of them were set to WhatsApp for a
        buyer who then chose Telegram and later wrote "no no contact me email": they follow the buyer."""
        now = None if self._buyers is None else await self._buyers.buyer_address(action.deal_ref)
        planned = action.preferred_channel
        if now is not None and now.channel != planned:
            log.info(
                "followup.follows_buyer", deal_ref=str(action.deal_ref), planned=planned, now=now.channel
            )
            return now.channel, now.address
        return planned, await self._address(action) or action.address

    async def _address(self, action: DealNextActionSet) -> str | None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            return (
                await s.execute(
                    select(Thread.external_key)
                    .join(ChannelAccount, ChannelAccount.id == Thread.channel_account_id)
                    .where(
                        Thread.contact_ref == action.contact_ref,
                        ChannelAccount.channel == action.preferred_channel,
                        ChannelAccount.purpose == "customer",
                        Thread.external_key.not_like("anon:%"),
                    )
                    .order_by(Thread.last_inbound_at.desc().nulls_last())
                    .limit(1)
                )
            ).scalar_one_or_none()
