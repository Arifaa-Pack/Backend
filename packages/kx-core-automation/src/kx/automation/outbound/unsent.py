"""#382 (27 Dec): what the CRM hears of a message to a buyer that never left.

A refused or failed message was a line in our log: the buyer waited, and the salesperson believed it went out.
It is reported in one of two ways, in the transaction that records the refusal:

- an approved quotation on a chat channel (the 24-hour window closed, no account for the channel, the provider
  refused it) is reported like one that was not delivered (D32): the CRM sends the same approved quotation by
  email, or tells the salesperson. Not when its approval was the problem: email would refuse it as well;
- everything else is a MESSAGE_STATUS "failed" that says how it ended: "blocked:" our own gate refused it,
  "cancelled:" the kill switch stopped it in the queue, "not_sent:" the provider refused it. The CRM tells the
  salesperson, and never reads it as a sign about the buyer's number (§8.2).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from kx.automation._shared.outbox import status_kind
from kx.automation.models import OutboundMessage
from kx.core.contracts import PRICED_KINDS, OutboundKind, OutboundRequest
from kx.core.event_payloads import MessageStatus, QuoteNotDelivered

__all__ = ["Ending", "Unsent"]

Ending = Literal["blocked", "cancelled", "not_sent"]
_CHAT: Final = frozenset({"whatsapp", "telegram"})
_APPROVAL: Final = frozenset({"grant_refused", "content_mismatch", "no_grant"})


@dataclass(frozen=True, slots=True)
class Unsent:
    """One message that did not leave, whether it was stored (a row) or refused before that (a request)."""

    message_ref: uuid.UUID
    channel: str
    kind: OutboundKind
    deal_ref: uuid.UUID | None
    contact_ref: uuid.UUID | None
    grant_ref: uuid.UUID | None
    body: str | None
    subject: str | None
    pdf_s3_key: str | None
    content_sha256: str | None
    idempotency_key: str

    @classmethod
    def of_request(cls, request: OutboundRequest, message_ref: uuid.UUID) -> Unsent:
        return cls(
            message_ref=message_ref,
            channel=request.channel,
            kind=request.kind,
            deal_ref=request.deal_ref,
            contact_ref=request.contact_ref,
            grant_ref=request.grant_id,
            body=request.body,
            subject=request.subject,
            pdf_s3_key=request.media_s3_key,
            content_sha256=request.content_sha256,
            idempotency_key=request.idempotency_key,
        )

    @classmethod
    def of_row(cls, row: OutboundMessage, channel: str) -> Unsent:
        return cls(
            message_ref=row.id,
            channel=channel,
            kind=OutboundKind(row.kind),
            deal_ref=row.deal_ref,
            contact_ref=row.contact_ref,
            grant_ref=row.grant_ref,
            body=row.body,
            subject=row.subject,
            pdf_s3_key=row.media_s3_key,
            content_sha256=row.content_sha256,
            idempotency_key=row.idempotency_key,
        )

    def event(self, ending: Ending, why: str, at: datetime) -> MessageStatus | QuoteNotDelivered:
        if (
            self.kind in PRICED_KINDS
            and self.channel in _CHAT
            and why not in _APPROVAL
            and self.grant_ref is not None
            and self.content_sha256 is not None
        ):
            return QuoteNotDelivered(
                message_ref=self.message_ref,
                grant_ref=self.grant_ref,
                deal_ref=self.deal_ref,
                contact_ref=self.contact_ref,
                kind=self.kind.value,
                status=ending,
                body=self.body,
                subject=self.subject,
                pdf_s3_key=self.pdf_s3_key,
                content_sha256=self.content_sha256,
                why=why,
            )
        return MessageStatus(
            message_ref=self.message_ref,
            status="failed",
            provider_message_id=None,
            error=f"{ending}:{why}",
            at=at,
            contact_ref=self.contact_ref,
            deal_ref=self.deal_ref,
            channel=self.channel,
            kind=status_kind(self.kind.value, self.idempotency_key),
        )
