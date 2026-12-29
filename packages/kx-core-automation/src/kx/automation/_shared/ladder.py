"""The §16 staff-reminder ticket: what the approval ladder follows for one quote approval or change request.

It lives in `_shared/` because the TaskScheduler port (`_shared/ports.py`) carries it to the job table, and
shared code imports no slice; the ladder itself is `alerts/service.py`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from kx.automation.models import CallPurpose
from kx.core.event_payloads import ChangeRequested, NegotiationPaused, QuoteSubmitted, StaffContact
from kx.core.texts import TEXTS


class LadderTicket(BaseModel):
    """One thing waiting for a person (§16 "Staff reminders"): a quote approval or a change request.

    Built from QuoteSubmitted / ChangeRequested; the CRM computed every time in alert hours from
    `approval.reminder_minutes`, so automation only follows the schedule."""

    model_config = ConfigDict(frozen=True)

    ref: uuid.UUID  # approval_ref or change_request_ref (the CRM status reader knows both)
    kind: Literal["approval", "change_request", "below_range", "review"]
    deal_ref: uuid.UUID
    approver: StaffContact
    escalate_to: StaffContact | None
    remind_at: tuple[datetime, ...]  # [WhatsApp reminder (30 min), alert call (60 min)]
    escalate_at: datetime  # 120 min: the manager (WhatsApp + call)
    title: str  # what the message and the call say, e.g. "Quote Q-2026-00012 for AED 13,125.00"
    respond_by: datetime | None = None  # below_range: the reply the buyer was told to expect (working hours)
    # 27 Dec: what the email and the Telegram notice say (the WhatsApp templates and the call keep `title`)
    headline: str = ""
    detail: str = ""
    # 28 Dec (fix.md 8): who hears the reminder too: the salesperson, while the manager decides a price
    also_remind: tuple[StaffContact, ...] = ()
    question: bool = False  # a buyer's question: no new quotation was promised

    @classmethod
    def for_approval(cls, p: QuoteSubmitted) -> LadderTicket:
        key = "staff.special_price_title" if p.kind == "special_price" else "staff.approval_title"
        if p.reason == "no_catalogue_price":
            key = "staff.hand_price_title"
        return cls(
            ref=p.approval_ref,
            kind="approval",
            deal_ref=p.deal_ref,
            approver=p.approver,
            escalate_to=p.escalate_to,
            remind_at=p.remind_at,
            escalate_at=p.due_at,
            title=TEXTS.get(key, "en", quote=p.quote_number, total=p.total_display),
            headline=p.headline,
            detail=p.detail,
        )

    @classmethod
    def for_change(cls, p: ChangeRequested) -> LadderTicket:
        question = p.type == "question"
        title = (
            TEXTS.get("staff.question_title", "en", deal=p.deal_number)
            if question
            else TEXTS.get("staff.change_request_title", "en", type=p.type, deal=p.deal_number)
        )
        return cls(
            ref=p.alert_ref or p.change_request_ref,
            kind="change_request",
            deal_ref=p.deal_ref,
            approver=p.assigned_to,
            escalate_to=p.escalate_to,
            remind_at=p.remind_at,
            escalate_at=p.escalate_at or p.sla_due_at,
            title=title.replace("  ", " "),
            headline=p.headline,
            detail=p.detail,
            question=question,
        )

    @classmethod
    def for_pause(cls, p: NegotiationPaused) -> LadderTicket:
        """D66 (#101): the buyer insists below the minimum: a price request the manager or the MD decides (28
        Dec: the reminders go to them, and to the salesperson too). 27 Dec: any other stop of the AI
        (`review`) is the salesperson's; the manager only at the last step."""
        assert p.request_ref is not None and p.alert
        price = p.reason in ("below_range", "concessions_exhausted")
        what = "The price request" if price else "The buyer who waits for a colleague"
        return cls(
            ref=p.request_ref,
            kind="below_range" if price else "review",
            deal_ref=p.deal_ref,
            approver=p.alert[0],
            escalate_to=p.escalate_to,
            remind_at=p.remind_at,
            escalate_at=p.escalate_at or p.respond_by,
            title=f"{what} on deal {p.deal_number}".strip(),
            respond_by=p.respond_by,
            headline=p.headline,
            detail=p.detail,
            also_remind=p.also_remind,
        )

    @property
    def purpose(self) -> CallPurpose:
        match self.kind:
            case "approval":
                return "approval_alert"
            case "below_range":
                return "below_range_alert"
            case _:
                return "change_request_alert"
