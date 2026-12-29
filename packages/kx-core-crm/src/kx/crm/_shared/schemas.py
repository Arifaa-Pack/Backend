"""Request/response models for the staff CRM API. Cost data has its own MD-only model (LineCostOut)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, computed_field, field_validator

from kx.core.contracts import DealStage
from kx.core.errors import RuleViolation
from kx.crm._shared.quote_edits import (
    CHECK_DATE,
    MANAGER_WHY,
    LineEdit,
    Made,
    ManagerWhy,
    QuoteEdits,
    says_when,
)
from kx.crm.rules import LostReason


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SavedBuyerRef(_Out):
    """28 Dec: the saved buyer a visitor's record points to. `why`: "typed" = they typed that buyer's phone or
    email (staff read the enquiry under that buyer; it is no proof), "asked" = the link was opened from that
    buyer's Telegram account and they have not answered whether they ordered before, "joined" = it is that
    buyer."""

    id: uuid.UUID
    name: str | None
    why: str


class DealSummary(_Out):
    id: uuid.UUID
    number: str
    stage: DealStage
    ai_enabled: bool
    ai_paused_reason: str | None
    currency: str
    concessions_used: int
    next_action_at: datetime | None
    owner_user_id: uuid.UUID | None
    taken_over_by: uuid.UUID | None = None
    opted_out_at: datetime | None = None  # §8.1 step 8: the Opted out badge
    version: int
    updated_at: datetime
    created_at: datetime | None = None  # BE-26 (frontend, 19 Dec): when the deal started
    # #320 / #327 (16 Dec): a quote (or revised quote) drafted and waiting for Approval 1, not sent yet
    quotation_in_progress: bool = False
    # 28 Dec (fix.md 44): the quotation that waits: for the manager's approval of its price, or approved by
    # the manager and waiting for the salesperson ("Waiting for manager", "Approved by manager")
    manager_approval: Literal["waiting", "approved"] | None = None
    # #180 (16 Dec): the board shows the buyer first: the deal's buyer, their name, whether they confirmed
    # their contact details (#179: the double tick) and whether a website visitor has been identified yet
    # (False: "Website visitor (not identified)")
    contact_id: uuid.UUID | None = Field(
        default=None, validation_alias=AliasChoices("primary_contact_id", "contact_id")
    )
    buyer_name: str | None = None
    buyer_confirmed: bool = False
    buyer_identified: bool = False
    same_as: SavedBuyerRef | None = None  # 28 Dec: the saved buyer this visitor may be
    # #180 (17 Dec): what the deal is for: each line's product name, else the buyer's own words, in line order
    products: list[str] = Field(default_factory=list)
    # BE-11 (frontend, 19 Dec): the buyer's company and the current quotation's total (None before one)
    company_name: str | None = None
    value: Decimal | None = None
    value_currency: str | None = None
    # 27 Dec: only on the Visitors list (`visits=true`), where the row has no name and no product to show:
    # what the visitor wrote last, when, and how many messages they sent
    last_message: str | None = None
    last_message_at: datetime | None = None
    messages: int | None = None


class RequirementOut(_Out):
    id: uuid.UUID
    product_id: uuid.UUID | None
    product_text: str | None
    spec: dict[str, Any]
    quantity: Decimal | None
    unit: str
    delivery_country: str | None
    delivery_city: str | None
    needed_by: date | None
    delivery_terms: str | None = None  # #322: 'collect' or 'deliver'
    # #362 (26 Dec): pieces in one unit of the line. Above 1 the quantity is in units and `pieces` is the same
    # quantity in pieces, to show beside it ("100 units (50,000 pcs)"); 1 = pieces (or kg), as `unit` says
    pieces_per_unit: int = 1

    @field_validator("pieces_per_unit", mode="before")
    @classmethod
    def _one_when_unset(cls, value: object) -> object:
        return 1 if value is None else value  # a line not yet saved has no value: one piece a unit

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pieces(self) -> Decimal | None:
        if self.quantity is None or self.pieces_per_unit <= 1:
            return None
        return self.quantity * self.pieces_per_unit


class CompanyRef(_Out):
    """CRM-15: the buyer's company named on the deal page and the contact (SRS §20 item 4 "buyer and
    company"); the full record is on Contacts > Companies."""

    id: uuid.UUID
    name: str


class ContactOut(_Out):
    id: uuid.UUID
    full_name: str | None
    phone_e164: str | None
    whatsapp_e164: str | None
    email: str | None
    preferred_channel: str | None
    language: str
    timezone: str
    # §8.2: Verified | Likely | Reachable | Not reached (+ unknown before any signal), with its time
    phone_status: str = "unknown"
    phone_status_at: datetime | None = None
    whatsapp_profile_name: str | None = None
    company_id: uuid.UUID | None = None
    company: CompanyRef | None = None  # CRM-15: id + name, so the deal page needs no second call
    telegram_chat_id: str | None = None  # #116: the buyer's private chat with the Telegram bot (staff only)
    # #179 (16 Dec): the double tick: the buyer confirmed the details we hold now (and when they last did)
    confirmed: bool = False
    confirmed_at: datetime | None = None
    same_as: SavedBuyerRef | None = None  # 28 Dec: the saved buyer this visitor may be


class BuyerCard(_Out):
    """#180 (16 Dec): one card of the board by buyer: the buyer and their deals (one per product, #115), also
    those of a visitor who typed this buyer's phone or email (28 Dec: `same_as` on the deal says so).
    `identified` False: a website visitor we cannot reach yet ("Website visitor (not identified)")."""

    contact_id: uuid.UUID
    name: str | None
    company: CompanyRef | None = None
    phone: str | None = None
    email: str | None = None
    confirmed: bool = False
    identified: bool = False
    last_activity_at: datetime
    deals: list[DealSummary]


class DealDetail(DealSummary):
    contact: ContactOut
    requirements: list[RequirementOut]
    missing_fields: list[str]
    lost_reason: str | None
    lost_note: str | None
    ai_summary: str | None = None  # §7A.2: shown at the top of the deal page
    ai_summary_at: datetime | None = None
    personal_contact_shared_at: datetime | None = None  # §14 practical notes
    followups_paused_at: datetime | None = None  # D63: "Resume follow-ups" shows while set
    auto_refresh_quote: bool = False  # D64: manager / MD "keep refreshing this quote" on expiry
    taken_over_channels: list[str] = []  # D65 (#113): the AI is quiet on these channels only
    open_request: Literal["special_price", "change_request", "review"] | None = None  # D65: AI holds
    qualification: Literal["basic", "full"] | None = None  # D68 (#103): manual or automatic quotation
    # WP-E28: the stage moves that will work right now (POST /stage); WON has its own action (POST /won)
    next_stages: list[DealStage] = []


class StaffMessageIn(BaseModel):
    """§14: the salesperson writes to the buyer from the CRM inbox (same channel, same company number)."""

    text: str = Field(default="", max_length=4000)
    client_key: str = Field(min_length=8, max_length=80)  # the screen's id for this message: one send per tap
    # default: the buyer's channel on the contact record (#116: Telegram too)
    channel: Literal["whatsapp", "email", "telegram"] | None = None
    reopen_template: bool = False  # WhatsApp after 24 h of silence: the approved re-open template instead


class StaffMessageOut(BaseModel):
    message_id: uuid.UUID  # automation outbound message; its delivery status arrives on the timeline


class WinbackOut(BaseModel):
    """#232 (16 Dec): the win-back message of a LOST deal. `status`: drafting (the AI is writing it), ready
    (its draft waits for the salesperson), write (the AI could not write one: write it or skip it), sent,
    skipped. `draft` is the AI's text; `sent` what went to the buyer."""

    task_id: uuid.UUID
    status: Literal["drafting", "ready", "write", "sent", "skipped"]
    channel: Literal["whatsapp", "email", "telegram"] | None
    draft: str | None
    sent: str | None
    lost_at: datetime | None
    created_at: datetime


class WinbackIn(BaseModel):
    """#232: the salesperson sends the win-back message (the AI's draft, or `text` when they edited it or
    wrote their own) or skips it. Nothing goes to the buyer without this."""

    action: Literal["send", "skip"]
    text: str | None = Field(default=None, max_length=1000)


class CallIn(BaseModel):
    client_key: str = Field(min_length=8, max_length=80)


class CallOut(BaseModel):
    call_id: uuid.UUID  # the call log row; the salesperson's phone rings first, then the buyer


class EraseIn(BaseModel):
    """#124: what the buyer said when asking for their data to be deleted (kept with the stop record)."""

    words: str = Field(min_length=1, max_length=2000)


class OptOutIn(BaseModel):
    """§8.1 step 4: a salesperson records a stop the buyer asked for in a conversation the buyer started
    (e.g. on a call). Add only: nobody removes a stop here (step 6)."""

    scope: Literal["all", "whatsapp", "email", "phone", "telegram"] = "all"
    words: str = Field(min_length=1, max_length=2000, description="what the buyer said, as close as possible")
    reason: str | None = Field(default=None, max_length=2000, description="only a reason the buyer gave")


class ReopenIn(BaseModel):
    """§7A.1 / D24: the manager reopens a LOST deal (back to the stage it was lost from)."""

    reason: str = Field(min_length=1, max_length=500)


class StageMoveIn(BaseModel):
    to: DealStage
    expected_version: int
    reason: str | None = Field(default=None, max_length=500)
    lost_reason: LostReason | None = None
    lost_note: str | None = Field(default=None, max_length=2000)


class OutdatedQuoteOut(BaseModel):
    """D64 (#100): a sent quotation whose catalogue price changed since it was sent."""

    deal_id: uuid.UUID
    deal_number: str
    version_id: uuid.UUID
    version_no: int
    changed_lines: list[str]
    direction: Literal["down", "up", "mixed"]  # #131: only a drop is re-priced by the one click
    negotiated: bool  # #130: a step or a special price: the manager decides it on the deal


class RepriceIn(BaseModel):
    """The manager's one click. No `deal_ids`: every outdated quotation on the list."""

    deal_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)


class RepriceOut(BaseModel):
    repriced: list[uuid.UUID]  # the updated quotation is approved and goes to the buyer
    skipped: dict[uuid.UUID, str]  # left for the salesperson, with the reason


class QuoteRefreshIn(BaseModel):
    """D64: "keep refreshing this quote" (manager / MD)."""

    enabled: bool


class AiToggleIn(BaseModel):
    """Pause the AI (any reason) or resume it. A deal paused for `opt_out` cannot be resumed here: the AI
    may never remove a stop (§8.1 step 6); only a fresh, logged consent from the buyer lifts it."""

    enabled: bool
    reason: Literal["human_takeover", "md_takeover", "opt_out", "exception"] = "human_takeover"


class ManualDealIn(BaseModel):
    """#103: a deal entered by hand. A product description and a phone or email are enough."""

    product_text: str = Field(min_length=1, max_length=500)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    name: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    product_sku: str | None = Field(default=None, max_length=100, description="the catalogue code, if known")
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    unit: str | None = Field(
        default=None,
        max_length=40,
        description="what `quantity` counts: `pcs`, `units` (the item's packing) or `kg`; left out, it is "
        "read as the item's units (#362)",
    )
    delivery_country: str | None = Field(default=None, min_length=2, max_length=2)
    delivery_city: str | None = Field(default=None, max_length=200)


class TakeoverIn(BaseModel):
    """D65 (#113): pausing the AI is a takeover of one channel or all (never the website chat)."""

    channels: list[Literal["whatsapp", "email", "phone", "telegram"]] | None = Field(
        default=None, description="None = every buyer channel"
    )


class SpecialPriceDeclineIn(BaseModel):
    """#101: the manager or MD declines a special price; the salesperson tells the buyer this reason."""

    note: str = Field(min_length=1, max_length=1000)


class FinalQuoteIn(BaseModel):
    """#138 (WP-E13): the staff make the final quote (worst case only); an optional note for the audit and
    the timeline (why the AI could not, e.g. "agreed on the phone"). The price is never typed here."""

    note: str | None = Field(default=None, max_length=1000)


class ManagerOfferIn(BaseModel):
    """The price the manager or the MD approves; `quantity`: what it is for (28 Dec; left out: the quantity
    discussed now). Both in the quotation line's own units."""

    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=6)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    resume_ai: bool = True


class PriceAnswerIn(BaseModel):
    """28 Dec: the answer to a price request. `accept`: "Accept 300", with the figures the person saw (409
    `ask_changed` when the buyer asked for another price meanwhile); false: "Set another price"."""

    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=6)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    accept: bool = False


class PaymentIn(BaseModel):
    """§15.1 / D20: the salesperson confirms the advance was received. Every detail is optional; an amount
    needs its currency. ARIFA-004: an unknown field (e.g. `received_on` for `paid_on`) is refused, never
    silently dropped."""

    model_config = ConfigDict(extra="forbid")

    amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    method: str | None = Field(default=None, min_length=1, max_length=100)
    reference: str | None = Field(default=None, max_length=200)
    paid_on: date | None = None
    note: str | None = Field(default=None, max_length=2000)
    proof_s3_key: str | None = Field(default=None, max_length=500)


class PaymentOut(_Out):
    id: uuid.UUID
    deal_id: uuid.UUID
    amount: Decimal | None
    currency: str | None
    method: str | None
    reference: str | None
    paid_on: date | None


class WonIn(BaseModel):
    expected_reorder_date: date | None = None  # D20: optional; when filled, v2 re-order follow-ups use it
    # #321 / #193 (16 Dec): no PAYMENT stage; the advance, when there is one, is recorded with Mark WON
    advance: PaymentIn | None = None


class OrderStatusIn(BaseModel):
    status: Literal["ready", "shipped", "delivered", "cancelled"]
    on_date: date | None = None
    tracking_ref: str | None = None


class OrderOut(_Out):
    id: uuid.UUID
    number: str
    deal_id: uuid.UUID
    status: str
    final_quote_version_id: uuid.UUID
    expected_reorder_date: date | None = None


class TimelineOut(_Out):
    id: int
    kind: str
    channel: str | None
    direction: str | None
    summary: str
    # #323 (16 Dec): the English of a message line not written in English, shown next to the original (which
    # stays as written); null for an English line, or for a few seconds while the AI writes it
    summary_en: str | None = None
    actor_type: str
    actor_id: str | None
    at: datetime
    # #182 (17 Dec): what the line points to, for a link (a `probable_buyer` line: `contact` and the saved
    # buyer's id); null for most lines
    ref_type: str | None = None
    ref_id: str | None = None
    actor_name: str | None = None  # BE-29 (19 Dec): the staff member's name on a line a person wrote


class QuoteLineOut(_Out):
    line_no: int
    line_type: str = "product"  # #322: product | freight (the transport line the salesperson adds)
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal
    # CRM-03 (#114, #109): what the PDF prints next to the line. Pieces per carton, the quantity in cartons
    # ("50,000 pcs = 100 cartons of 500"), the carton price ("AED 125.00 per carton of 500") and the brand;
    # null when the item has no pieces per carton / no brand. Staff only: no cost, minimum or tier data.
    brand: str | None = None
    carton_qty: int | None = None
    cartons: Decimal | None = None
    carton_price: Decimal | None = None
    # #282 (16 Dec): the same figures under unit names (an ERP pack is a unit, a carton is only the shipping
    # carton); the carton names above stay a while so the screens do not break
    pieces_per_unit: int | None = None
    units: Decimal | None = None
    unit_pack_price: Decimal | None = None
    # #362 (26 Dec): true when `quantity` is in units and `unit_price` is per unit (every line issued since
    # then for an item sold in packs); false for a line in pieces or kg. `pieces` is the quantity in pieces,
    # to show beside the units ("6 units (6,000 pcs)"); null when the item is sold loose
    priced_per_unit: bool = False
    pieces: Decimal | None = None
    # 28 Dec: a person set this price (no price-list or cost snapshot): a lower price or a smaller quantity
    # goes to the manager first
    by_hand: bool = False


class ApprovalBrief(BaseModel):
    """#218 (16 Dec): one approval step of a version on the quotes page, with the people's names. 28 Dec: who
    it waits for (`assigned_user_name`) and until when, for every role."""

    id: uuid.UUID
    kind: str
    status: str
    reason: ManagerWhy | None = None
    required_role: str
    assigned_user_id: uuid.UUID | None = None
    assigned_user_name: str | None = None
    submitted_at: datetime
    deadline_at: datetime
    decided_by: uuid.UUID | None = None
    decided_by_name: str | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None


class ManagerStepOut(BaseModel):
    """28 Dec (Hamthan, fix.md 44): the manager's part of a quotation, for the box above it that the
    salesperson, the manager and the MD all see. `waiting`: it waits for the manager; `approved`: the price is
    approved and the salesperson approves the quotation now; `sent`: the manager approved the quotation itself
    and it goes to the buyer; `correction` and `rejected`: with the manager's `note`."""

    state: Literal["waiting", "approved", "sent", "correction", "rejected"]
    made: Made = Field(description="manual, revised, final or first: how the quotation is named")
    reason: ManagerWhy | None = None
    reason_text: str | None = None
    manager_id: uuid.UUID | None
    manager_name: str
    manager_role: str
    asked_by: uuid.UUID | None = Field(default=None, description="Who made the quotation; null: the system")
    asked_by_name: str | None = None
    at: datetime = Field(description="When it was asked (waiting) or decided")
    due_at: datetime | None = None
    note: str | None = None


class QuoteVersionOut(_Out):
    id: uuid.UUID
    quote_id: uuid.UUID
    version_no: int
    kind: str
    status: str
    currency: str
    subtotal: Decimal
    vat_rate: Decimal
    vat_amount: Decimal
    total: Decimal
    total_aed: Decimal
    incoterm: str
    validity_days: int
    valid_until: date | None
    clauses: list[str]
    approver_summary: str | None
    delivery_time_text: str | None = None
    delivery_place: str | None = None
    # #368 (26 Dec): the buyer's own date this version was drafted with; `delivery_from_buyer`: the delivery
    # time above IS that date and nobody approved it yet (show `delivery_warning` beside it)
    delivery_requested_date: date | None = None
    delivery_from_buyer: bool = False
    payment_terms_text: str | None = Field(
        default=None, description="Always null on new v1 quotes (#7); kept for older versions and v2"
    )
    fx_rate: Decimal | None = None
    fx_rate_date: date | None = None
    cover_note: str | None = None
    change_summary: str | None = None
    pdf_s3_key: str | None
    created_at: datetime
    lines: list[QuoteLineOut] = []
    # #218 (16 Dec): the version's newest approval, when it was sent and where (filled by the quotes page and
    # the version screen; null / empty elsewhere)
    approval: ApprovalBrief | None = None
    sent_at: datetime | None = None
    sent_channels: list[str] = []
    buyer_confirmed_at: datetime | None = Field(
        default=None, description="28 Dec: the buyer's clear yes in the chat to exactly this order"
    )
    # 28 Dec (fix.md 44): every approval step, the oldest first, and the manager's part (null: none, or done)
    steps: list[ApprovalBrief] = []
    manager_step: ManagerStepOut | None = None
    # 28 Dec (fix.md 19): the answer to a form that says exactly what the waiting quotation says already:
    # nothing new was made and nobody was alerted again
    unchanged: bool = False

    @computed_field  # type: ignore[prop-decorator]
    @property
    def delivery_warning(self) -> str | None:
        """#368: the line to show the salesperson beside the delivery time, until the version is approved."""
        waiting = self.status in ("draft", "pending_approval", "overdue", "correction_requested")
        return CHECK_DATE if self.delivery_from_buyer and waiting else None


def reason_text(why: ManagerWhy | None) -> str | None:
    return None if why is None else MANAGER_WHY[why]


class LineCostOut(_Out):
    """MD only."""

    line_no: int
    material_rate: Decimal
    kg_per_1000: Decimal
    yield_pct: Decimal
    production_per_1000: Decimal
    packaging_per_1000: Decimal
    freight_per_1000: Decimal
    unit_cost: Decimal
    markup_pct: Decimal
    markup_min_pct: Decimal
    markup_max_pct: Decimal


class ApprovalOut(_Out):
    id: uuid.UUID
    quote_version_id: uuid.UUID
    kind: str
    reason: ManagerWhy | None = None  # 28 Dec (fix.md 38): why the manager approves the price first
    required_role: str
    assigned_user_id: uuid.UUID | None
    approver_user_id: uuid.UUID | None = None
    status: str
    submitted_at: datetime
    deadline_at: datetime
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    decision_note: str | None
    # #214 (16 Dec): the names beside the ids ("Approved by Zaabir")
    assigned_user_name: str | None = None
    approver_name: str | None = None
    decided_by_name: str | None = None


class LineEditIn(BaseModel):
    line_no: int = Field(ge=1)
    unit_price: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=6)
    quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)


Incoterm = Literal["EXW", "FCA", "FOB", "CFR", "CIF", "CPT", "CIP", "DAP", "DDP"]
_DELIVERY_TIME: Final = "A date or a number of days (28 Dec), else 422 `delivery_time_no_date`"
_SEEN: Final = (
    "The newest version when the form was opened. 409 `old_version` when another one was made since (28 Dec)"
)
_SEEN_ORDER: Final = (
    "The `order_key` the form was opened with. 409 `old_version` when the buyer or a colleague changed the "
    "order since (29 Dec)"
)


def _delivery_time(text: str | None) -> str | None:
    """28 Dec (fix.md 33): "send to Qatar" is a place, not a delivery time."""
    if text and text.strip() and not says_when(text):
        raise RuleViolation(
            'the delivery time needs a date or a number of days, for example "By 9 January 2027" or '
            '"10 working days"; a place goes in Delivery place',
            reason="delivery_time_no_date",
            fields=["delivery_time_text"],
        )
    return text


class QuoteEditsIn(BaseModel):
    """§11.3 "Edit then approve" / §13.3 "Revise quote": only the fields that change. 28 Dec: a form sends
    everything it shows and `base_version_id`; a delivery place or a cover note sent empty is taken away."""

    lines: list[LineEditIn] = []
    base_version_id: uuid.UUID | None = Field(default=None, description=_SEEN)
    order_key: str | None = Field(default=None, max_length=64, description=_SEEN_ORDER)
    delivery_time_text: str | None = Field(default=None, max_length=300, description=_DELIVERY_TIME)
    delivery_place: str | None = Field(default=None, max_length=300)
    incoterm: Incoterm | None = None
    payment_terms_text: str | None = Field(
        default=None,
        max_length=1000,
        description="Refused in v1 (#7): 422 `no_payment_terms_v1` if not empty",
    )
    note: str | None = Field(default=None, max_length=2000)
    buyer_note: str | None = Field(
        default=None,
        max_length=500,
        description='What changed, for the buyer: "Updated: delivery in 5 working days". Left out keeps the '
        "note of a version that still waits; an empty one takes it away",
    )
    cover_note: str | None = Field(default=None, max_length=500)
    currency: str | None = Field(default=None, pattern="^[A-Za-z]{3}$")  # the buyer asked for e.g. USD
    # #322 (16 Dec): the freight as its own line of the quotation, in the quote currency (the salesperson
    # prices it; never inside a product price). 0 removes it; null keeps the freight line as it is.
    freight: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    freight_description: str | None = Field(default=None, min_length=1, max_length=300)

    def to_edits(self, answers: str | None = None) -> QuoteEdits:
        """The service's QuoteEdits (review D8: the revise and change-request routes built it twice).
        #7 (CRM-17): payment terms are refused, not silently dropped, so an old screen learns why. `answers`:
        the request it is for, when the salesperson wrote no note."""
        if self.payment_terms_text and self.payment_terms_text.strip():
            raise RuleViolation(
                "no payment terms on quotes in v1 (#7): the salesperson agrees payment with the buyer after "
                "the deal is ready to close",
                reason="no_payment_terms_v1",
            )
        return QuoteEdits(
            lines=tuple(LineEdit(e.line_no, e.unit_price, e.quantity) for e in self.lines),
            seen_version_id=self.base_version_id,
            seen_order=self.order_key,
            delivery_time_text=_delivery_time(self.delivery_time_text),
            delivery_place=self.delivery_place,
            incoterm=self.incoterm,
            payment_terms_text=None,
            buyer_note=self.buyer_note,
            cover_note=self.cover_note,
            note=self.note,
            answers=answers,
            currency=self.currency,
            freight=self.freight,
            freight_description=self.freight_description,
        )


RequestAction = Literal[
    "accept_price",
    "offer_price",
    "decline_price",
    "confirm_answer",
    "answer",
    "approve",
    "revise",
    "make_quotation",
    "decline",
    "ask_manager",
]


class RevisionBrief(BaseModel):
    """28 Dec: the quotation prepared behind a request, and its approval while it waits (`approval_id`: for
    `POST /approvals/{id}/decision`)."""

    version_id: uuid.UUID
    version_no: int
    quote_number: str
    kind: str
    status: str
    approval_id: uuid.UUID | None = None
    approval_kind: str | None = None


class PriceAskOut(BaseModel):
    """28 Dec: the figures of a price request, in the quotation line's own units (`pieces_per_unit` pieces in
    one unit; 1: sold by the piece or `unit`, e.g. kg). What the buyer asks, what is quoted now and our last
    offer."""

    currency: str = "AED"
    product: str | None = None
    unit: str = "pcs"
    pieces_per_unit: int = 1
    unit_price: Decimal | None = Field(
        default=None, description="The buyer's price; null: only 'a better price'"
    )
    quantity: Decimal | None = None
    quoted_price: Decimal | None = None
    quoted_quantity: Decimal | None = None
    offer_price: Decimal | None = Field(default=None, description="Our last price below the quotation's own")
    offer_quantity: Decimal | None = None


class ChangeRequestOut(_Out):
    """The §13.2 card: the buyer's words, what changes, the SLA timer. 28 Dec: `type` `price` is a price below
    the minimum (`ask`); `waits_for`: `team` (a person has to act), `buyer` (the AI asked for their yes) or
    `approval` (`revision` waits for its approval); `actions`: what the signed-in person may do about it."""

    id: uuid.UUID
    deal_id: uuid.UUID
    quote_version_id: uuid.UUID | None
    type: str
    buyer_text: str
    buyer_text_en: str | None
    fields: list[dict[str, Any]]
    ai_notes: str | None
    status: str
    assigned_to: uuid.UUID | None
    sla_due_at: datetime
    escalated_at: datetime | None
    resolved_version_id: uuid.UUID | None
    decline_reason: str | None
    answer: str | None = None  # #376: the salesperson's answer to a question
    created_at: datetime
    # BE-23 (frontend, 19 Dec): the buyer first, without looking the deal up in another list
    buyer_name: str | None = None
    buyer_identified: bool = False
    buyer_confirmed: bool = False
    company_name: str | None = None
    # 28 Dec
    title: str = Field(default="", description="One name for the request: this page, the Inbox, the alerts")
    assigned_to_name: str | None = Field(
        default=None, description="Who handles it; a salesperson can't look a colleague's name up"
    )
    deal_number: str | None = None
    waits_for: Literal["team", "buyer", "approval"] = "team"
    waits_since: datetime | None = None
    ask: PriceAskOut | None = None
    chat_before: str | None = Field(default=None, description="A question: our message before it")
    ai_answer: str | None = Field(default=None, description="A question: what the AI answered the buyer")
    asked_again: int = 0
    asked_again_at: datetime | None = None
    revision: RevisionBrief | None = None
    actions: list[RequestAction] = []


class ManualLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=6)
    unit: str = "pcs"
    product_id: uuid.UUID | None = None
    # #362 (26 Dec): pieces in one unit of the line. Left out for a catalogue item sold in packs: the
    # quantity is in its units and the price per unit (its "Pieces per unit"). 1 = the line is in pieces.
    pieces_per_unit: int | None = Field(default=None, ge=1)


class ManualQuoteIn(BaseModel):
    """D8: the salesperson prices a custom, printed or unpriced item by hand. 28 Dec (fix.md 39): with its
    delivery terms, place and freight. Send each line's `product_id`: a price at or above the item's minimum
    then needs no manager (#209). Send the `currency` the prices are typed in too: the buyer may have asked
    for dollars while the form still showed dirhams."""

    lines: list[ManualLineIn] = Field(min_length=1)
    base_version_id: uuid.UUID | None = Field(default=None, description=_SEEN)
    order_key: str | None = Field(default=None, max_length=64, description=_SEEN_ORDER)
    delivery_time_text: str | None = Field(default=None, max_length=300, description=_DELIVERY_TIME)
    delivery_place: str | None = Field(default=None, max_length=300)
    incoterm: Incoterm | None = Field(default=None, description="Left out: the company's standard term (EXW)")
    freight: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    freight_description: str | None = Field(default=None, min_length=1, max_length=300)
    buyer_note: str | None = Field(default=None, max_length=500)
    currency: str | None = Field(
        default=None,
        pattern="^[A-Za-z]{3}$",
        description="AED or USD: what the prices are typed in. Left out: the deal's currency",
    )

    def terms(self) -> QuoteEdits:
        return QuoteEdits(
            seen_version_id=self.base_version_id,
            seen_order=self.order_key,
            currency=self.currency,
            delivery_time_text=_delivery_time(self.delivery_time_text),
            delivery_place=self.delivery_place,
            incoterm=self.incoterm,
            freight=self.freight,
            freight_description=self.freight_description,
            buyer_note=(self.buyer_note or "").strip() or None,
        )


class CheckedLine(BaseModel):
    """One line as the quotation would say it. `reason`: why the manager approves its price first."""

    line_no: int
    description: str
    quantity: Decimal
    unit: str
    pieces_per_unit: int
    unit_price: Decimal
    line_total: Decimal
    line_type: str = "product"
    reason: ManagerWhy | None = None


class QuoteCheckOut(BaseModel):
    """28 Dec (Hamthan, fix.md 18, 38): what the quotation would say if the form were sent now; nothing is
    saved. The form shows these prices (a new quantity can have another one) and tells the salesperson before
    sending that the manager has to approve it first, and why. `unchanged`: the quotation that waits says
    exactly this already."""

    lines: list[CheckedLine]
    currency: str
    subtotal: Decimal
    vat_rate: Decimal
    vat_amount: Decimal
    total: Decimal
    needs_manager: bool
    reason: ManagerWhy | None = None
    reason_text: str | None = None
    manager_name: str | None = None
    unchanged: bool = False


class QuoteFormLine(BaseModel):
    """One product as the quotation forms start with it."""

    line_no: int | None = Field(description="Its line on `version_id`; null: not on that quotation yet")
    requirement_id: uuid.UUID | None
    product_id: uuid.UUID | None
    description: str
    unit: str
    pieces_per_unit: int
    quantity: Decimal | None = Field(description="The quantity discussed now")
    unit_price: Decimal | None = Field(description="Our price for that quantity now; null: `why`")
    quoted_quantity: Decimal | None = None
    quoted_price: Decimal | None = None
    asked_price: Decimal | None = Field(default=None, description='"Buyer asked: AED 300"')
    why: str | None = Field(default=None, description="Why our system has no price for it")
    replaces: str | None = Field(
        default=None,
        description="The product this line has on the quotation, when the buyer took this one instead: a "
        "revision keeps that product, the Manual quote form quotes this one",
    )


class QuoteFormOut(BaseModel):
    """28 Dec (Hamthan, fix.md 17, 18, 33, 39): what the Revise, the Manual quote and the Special price form
    start with: the order as it is discussed now, beside the newest quotation. `delivery`: what the buyer
    wants (collect from the factory, or delivered to `place`); `check_delivery`: the quotation says something
    else, so the Incoterm and the freight have to be looked at."""

    version_id: uuid.UUID | None = Field(description="Send it back as `base_version_id`")
    order_key: str = Field(description="Send it back: the order this form shows (29 Dec)")
    version_no: int | None = None
    status: str | None = None
    waits_for: str | None = Field(default=None, description="Who the waiting quotation it replaces waits for")
    waits_for_role: str | None = None
    currency: str = Field(description="What the prices below are in; a Manual quote sends it back")
    asked_currency: str | None = Field(
        default=None, description="The currency the buyer asked for since, when it is not the quotation's"
    )
    lines: list[QuoteFormLine]
    delivery_time_text: str | None = None
    delivery_place: str | None = None
    incoterm: str
    freight: Decimal | None = None
    freight_description: str | None = None
    cover_note: str | None = None
    buyer_note: str | None = Field(
        default=None, description="The note to the buyer on the version that waits for approval"
    )
    delivery_warning: str | None = Field(
        default=None, description="The delivery time is the date the buyer asked for: verify it (#368)"
    )
    delivery: Literal["collect", "deliver"] | None = None
    place: str | None = Field(default=None, description='The place the buyer named: "Murzuk, Qatar"')
    check_delivery: bool = False
    price_talk: PriceAskOut | None = Field(
        default=None, description="The Special price form: the buyer's price, the quantity and our last price"
    )


class ReassignIn(BaseModel):
    user_id: uuid.UUID


class AvailabilityIn(BaseModel):
    """§9.3 away / holiday and the backup who covers."""

    is_away: bool
    backup_user_id: uuid.UUID | None = None


class UserOut(_Out):
    id: uuid.UUID
    full_name: str
    role: str
    is_active: bool
    is_away: bool
    backup_user_id: uuid.UUID | None
    languages: list[str]
    countries: list[str]
    category_codes: list[str]
    alert_channels: list[str]


class ResolveIn(BaseModel):
    version_id: uuid.UUID


class DeclineIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class AskManagerIn(BaseModel):
    """27 Dec: the salesperson asks the manager for help on an open request; what they need, if anything."""

    note: str | None = Field(default=None, max_length=500)


class ConfirmAnswerIn(BaseModel):
    """28 Dec: "The answer is right"; `tell_buyer` false: the AI sends no message about it."""

    tell_buyer: bool = True


class AnswerIn(BaseModel):
    """#376 (26 Dec): the answer to the buyer's question. `tell_buyer` false: the salesperson told them
    already, so the AI sends nothing (it still knows the answer)."""

    answer: str = Field(min_length=1, max_length=1000)
    tell_buyer: bool = True


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject", "correct"]
    note: str | None = Field(default=None, max_length=2000)


class RateOut(_Out):
    id: uuid.UUID
    material_code: str
    rate_per_unit: Decimal
    currency: str
    source: str
    source_url: str | None
    change_pct: Decimal | None
    status: str
    proposed_at: datetime
    decided_at: datetime | None
    note: str | None


class RateDecisionIn(BaseModel):
    rate_per_unit: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=4)
    note: str | None = Field(default=None, max_length=1000)


class FreshnessOut(BaseModel):
    material_code: str
    days_since_approval: int | None
    level: Literal["ok", "warn", "block"]


class SettingOut(_Out):
    key: str
    value: Any
    description: str
    updated_at: datetime
    # BE-27 (19 Dec): the screen's label and the unit; for a setting with several values, a label per part
    label: str | None = None
    unit: str | None = None
    parts: dict[str, str] | None = None


class SettingIn(BaseModel):
    value: Any


class FlagIn(BaseModel):
    enabled: bool


class FlagOut(_Out):
    """§20.11 a feature switch as the Settings screen shows it (D14: v2 features stay off in v1). #264
    (16 Dec): with what it does and its default."""

    key: str
    enabled: bool
    updated_at: datetime
    purpose: str = ""
    default: bool = False


class DashboardSummary(BaseModel):
    deals_by_stage: dict[str, int]
    open_pipeline_aed: Decimal
    approvals_pending: int
    approvals_overdue: int
    open_tasks: int
    ai_paused_deals: int
    # #207 (16 Dec): the raw-material rates' age, v2 cost pricing only (left out of the answer in v1)
    materials: list[FreshnessOut] | None = None
