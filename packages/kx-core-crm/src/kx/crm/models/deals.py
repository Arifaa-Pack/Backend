"""Deals, captured requirements, stage history, the per-deal timeline and staff tasks."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CHAR, BigInteger, Boolean, Date, Integer, Numeric, SmallInteger, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from kx.crm.models.base import (
    DB_DEFAULT,
    TOUCHED,
    TZ,
    Base,
    SoftDeleted,
    created_at,
    ref,
    updated_at,
    uuid_pk,
)


class Deal(SoftDeleted, Base):
    """One sales opportunity. `version` is the optimistic lock: every UPDATE bumps it and a stale
    writer gets StaleDataError (mapped to 409 Conflict by kx.crm.deals.service)."""

    __tablename__ = "deals"

    id: Mapped[uuid.UUID] = uuid_pk()
    number: Mapped[str] = mapped_column(Text, unique=True, server_default=DB_DEFAULT)
    company_id: Mapped[uuid.UUID | None] = mapped_column(ref("companies.id"))
    primary_contact_id: Mapped[uuid.UUID] = mapped_column(ref("contacts.id"))
    stage: Mapped[str] = mapped_column(Text, default="NEW")
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    # 27 Dec (crm_0052): when the salesperson was told the deal is theirs. They are chosen at the buyer's
    # first message without a word, and told once there is a name, a product or a contact detail
    owner_alerted_at: Mapped[datetime | None] = mapped_column(TZ)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_paused_reason: Mapped[str | None] = mapped_column(Text)
    ai_paused_at: Mapped[datetime | None] = mapped_column(TZ)
    source: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(CHAR(3), default="AED")
    concessions_used: Mapped[int] = mapped_column(SmallInteger, default=0)
    # §12.2 rule 4: asks below the minimum in the open negotiation (the 2nd one pauses the AI)
    low_ask_count: Mapped[int] = mapped_column(Integer, default=0)
    # 28 Dec (crm_0054, fix.md 28): the order summary the buyer was shown last: kind (first | final),
    # version_id, key (the order it said), asks, shown_at, confirmed_at. Only a yes to that key drafts the
    # final quotation. It replaces `terms_read_back_version_id` and `pending_change`, which stay in the
    # database unused: a change the buyer says is on the enquiry at once
    order_check: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # D5 / §3: MD takeover; the owner is read-only until hand-back
    taken_over_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    taken_over_at: Mapped[datetime | None] = mapped_column(TZ)
    lost_reason: Mapped[str | None] = mapped_column(Text)
    lost_note: Mapped[str | None] = mapped_column(Text)
    qualified_at: Mapped[datetime | None] = mapped_column(TZ)
    won_at: Mapped[datetime | None] = mapped_column(TZ)
    lost_at: Mapped[datetime | None] = mapped_column(TZ)
    next_action_at: Mapped[datetime | None] = mapped_column(TZ)
    next_action_kind: Mapped[str | None] = mapped_column(Text)
    next_action_reason: Mapped[str | None] = mapped_column(Text)
    opted_out_at: Mapped[datetime | None] = mapped_column(TZ)  # §8.1 step 8: the Opted out badge
    followups_paused_at: Mapped[datetime | None] = mapped_column(TZ)  # D63: manual pause (crm_0020)
    followups_paused_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    followup_fresh_at: Mapped[datetime | None] = mapped_column(TZ)  # D63: the one fresh sequence's start
    auto_refresh_quote: Mapped[bool] = mapped_column(Boolean, default=False)  # D64 (crm_0021)
    # #148 (16 Dec): the buyer asked for the quotation "here and by email" (crm_0037)
    quote_also_email: Mapped[bool] = mapped_column(Boolean, default=False)
    expiry_requoted_at: Mapped[datetime | None] = mapped_column(TZ)  # D64: one re-quote on expiry
    qualification: Mapped[str | None] = mapped_column(Text)  # D68 (#103): basic | full (crm_0023)
    ai_summary: Mapped[str | None] = mapped_column(Text)  # §7A.2: short AI summary on the deal page
    ai_summary_at: Mapped[datetime | None] = mapped_column(TZ)
    personal_contact_shared_at: Mapped[datetime | None] = mapped_column(TZ)  # §14 practical notes
    personal_contact_shared_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()

    __mapper_args__ = {**TOUCHED, "version_id_col": version}  # noqa: RUF012 - SQLAlchemy mapper config


class DealRequirement(SoftDeleted, Base):
    __tablename__ = "deal_requirements"
    __mapper_args__ = TOUCHED

    id: Mapped[uuid.UUID] = uuid_pk()
    deal_id: Mapped[uuid.UUID] = mapped_column(ref("deals.id", ondelete="CASCADE"))
    product_id: Mapped[uuid.UUID | None] = mapped_column(ref("products.id"))
    product_text: Mapped[str | None] = mapped_column(Text)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    unit: Mapped[str] = mapped_column(Text, default="pcs")
    # #362 (26 Dec, crm_0047): the pieces in one counted unit: `quantity` is in the item's units (6 units of
    # 1,000 pcs); 1 = counted in `unit` itself (an item sold by the piece, kg ..., or not matched yet)
    pieces_per_unit: Mapped[int] = mapped_column(Integer, default=1)
    application: Mapped[str | None] = mapped_column(Text)
    delivery_country: Mapped[str | None] = mapped_column(CHAR(2))
    delivery_city: Mapped[str | None] = mapped_column(Text)
    delivery_port: Mapped[str | None] = mapped_column(Text)
    needed_by: Mapped[date | None] = mapped_column(Date)
    incoterm: Mapped[str | None] = mapped_column(Text)
    delivery_terms: Mapped[str | None] = mapped_column(Text)  # #322: 'collect' or 'deliver' (crm_0032)
    # 28 Dec (crm_0054): the product was replaced then, so an earlier quotation has another one
    product_changed_at: Mapped[datetime | None] = mapped_column(TZ)
    captured_by: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class StageHistory(Base):
    __tablename__ = "stage_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    deal_id: Mapped[uuid.UUID] = mapped_column(ref("deals.id", ondelete="CASCADE"))
    from_stage: Mapped[str | None] = mapped_column(Text)
    to_stage: Mapped[str] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    deal_id: Mapped[uuid.UUID | None] = mapped_column(ref("deals.id", ondelete="CASCADE"))
    contact_id: Mapped[uuid.UUID | None] = mapped_column(ref("contacts.id"))
    kind: Mapped[str] = mapped_column(Text)
    channel: Mapped[str | None] = mapped_column(Text)
    direction: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    # #323 (crm_0041): the English of a message line not written in English, written once by the agents
    summary_en: Mapped[str | None] = mapped_column(Text)
    ref_type: Mapped[str | None] = mapped_column(Text)
    ref_id: Mapped[str | None] = mapped_column(Text)
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)


class ChannelTakeover(Base):
    """D65 (#113): a person took this buyer channel over; the AI is quiet on it only (crm_0022)."""

    __tablename__ = "channel_takeovers"

    deal_id: Mapped[uuid.UUID] = mapped_column(ref("deals.id", ondelete="CASCADE"), primary_key=True)
    channel: Mapped[str] = mapped_column(Text, primary_key=True)  # whatsapp | email | phone | telegram
    taken_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    taken_at: Mapped[datetime] = mapped_column(TZ, server_default=DB_DEFAULT)
    reason: Mapped[str] = mapped_column(
        Text
    )  # manual | ready_to_close | md_takeover | staff_reply | reopened


class Task(SoftDeleted, Base):
    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = uuid_pk()
    deal_id: Mapped[uuid.UUID | None] = mapped_column(ref("deals.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
    due_at: Mapped[datetime | None] = mapped_column(TZ)
    status: Mapped[str] = mapped_column(Text, default="open")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = created_at()
    done_at: Mapped[datetime | None] = mapped_column(TZ)
    done_by: Mapped[uuid.UUID | None] = mapped_column(ref("users.id"))
