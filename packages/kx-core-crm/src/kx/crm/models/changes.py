"""Change requests (§13, D12): anything the buyer asks that the AI may not decide goes to a person.

28 Dec (fix.md 4, 6, 32): the one record of what the buyer asked. A deal has at most one open card with every
change to its quotation, one with a price below the minimum, one with questions and one with payment terms."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kx.crm.models.base import DB_DEFAULT, TOUCHED, TZ, Base, created_at, ref, updated_at, uuid_pk


class ChangeRequest(Base):
    """One card on the deal: the buyer's exact words, the table of what changes, an SLA timer.
    Status: open -> in_progress -> resolved (a new version sent, or answered) | declined (with the reason) |
    withdrawn (the buyer took it back). `waits_for` says who acts next while it is open: the team (alert and
    reminders), the buyer (the AI asked for their yes) or an approval (a quotation with the change waits)."""

    __tablename__ = "change_requests"
    __mapper_args__ = TOUCHED

    id: Mapped[uuid.UUID] = uuid_pk()
    deal_id: Mapped[uuid.UUID] = mapped_column(ref("deals.id"))
    quote_version_id: Mapped[uuid.UUID | None] = mapped_column(ref("quote_versions.id"))
    # price|product|spec|printing|quantity|delivery|samples|payment|question|other
    type: Mapped[str] = mapped_column(Text)
    buyer_text: Mapped[str] = mapped_column(Text)
    buyer_text_en: Mapped[str | None] = mapped_column(Text)
    # one row per change: field, line_no, current, requested; for a change of the order also value, was (what
    # the enquiry said, to put it back), words, version_id and state (open|done|declined|withdrawn)
    fields: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    ai_notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="open")
    waits_for: Mapped[str] = mapped_column(Text, default="team")  # team | buyer | approval (crm_0054)
    waits_since: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
    # a price request: unit_price, quantity (the buyer's own figures), currency, unit, pieces_per_unit, and
    # what they have from us: product, quoted_price, quoted_quantity, offer_price, offer_quantity
    ask: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    chat_before: Mapped[str | None] = mapped_column(Text)  # our message before the buyer's question
    ai_answer: Mapped[str | None] = mapped_column(Text)  # what the AI answered; staff confirm or correct it
    asked_again: Mapped[int] = mapped_column(Integer, default=0)
    asked_again_at: Mapped[datetime | None] = mapped_column(TZ)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    sla_due_at: Mapped[datetime] = mapped_column(TZ)
    escalated_at: Mapped[datetime | None] = mapped_column(TZ)
    alert_ref: Mapped[uuid.UUID] = mapped_column()  # the current reminder ladder (new on reassignment)
    resolved_version_id: Mapped[uuid.UUID | None] = mapped_column(ref("quote_versions.id"))
    decline_reason: Mapped[str | None] = mapped_column(Text)
    answer: Mapped[str | None] = mapped_column(Text)  # #376 (crm_0050): the salesperson's answer
    started_at: Mapped[datetime | None] = mapped_column(TZ)
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
