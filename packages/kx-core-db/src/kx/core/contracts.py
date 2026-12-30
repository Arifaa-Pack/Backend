"""Cross-package contracts. Packages never import each other: they depend on these types/protocols,
and the client app wires real implementations together (kx.crm implements CrmGateway & GrantConsumer,
kx.automation implements MessageSender).

Nothing here may expose cost, markup, margin range or floor: these DTOs reach the AI.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Final, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from kx.core.currencies import QuoteCurrency
from kx.core.optout import Scope
from kx.core.timewindow import language_tag, valid_timezone


class DealStage(StrEnum):
    NEW = "NEW"
    QUALIFIED = "QUALIFIED"
    QUOTATION = "QUOTATION"
    NEGOTIATION = "NEGOTIATION"
    READY_TO_CLOSE = "READY_TO_CLOSE"  # #321 (16 Dec): no PAYMENT stage; WON follows READY_TO_CLOSE
    WON = "WON"
    LOST = "LOST"


class AiRole(StrEnum):
    ORCHESTRATOR = "orchestrator"
    CONCIERGE = "factory_concierge"
    PRODUCT = "product_intelligence"
    MANUFACTURING = "manufacturing_intelligence"
    LEAD_QUALIFICATION = "lead_qualification"
    CONTACT_CAPTURE = "contact_capture"
    QUOTATION = "quotation"
    COMMERCIAL_APPROVAL = "commercial_approval"
    COMMUNICATION = "communication"
    FOLLOW_UP = "follow_up"
    DEAL_CLOSER = "deal_closer"
    REPEAT_SALES = "repeat_sales"


Channel = Literal["web_voice", "web_chat", "whatsapp", "email", "phone", "telegram"]
OptOutScope = Scope  # §8.1: "all" or one channel (the one list lives in kx.core.optout)
# a written channel a message to the buyer can leave on (#116, 1 Dec: Telegram works like WhatsApp)
BuyerChannel = Literal["whatsapp", "email", "telegram"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


# ---------------- price guard types (implementation: kx.core.price_guard) -------------------------
class AllowedPrice(_Frozen):
    """An amount the AI may say for this deal: approved quote line, total, or an issued offer."""

    amount: Decimal
    currency: str
    label: str = ""


class PriceMention(_Frozen):
    amount: Decimal
    currency: str | None  # None when no currency could be determined
    start: int
    end: int
    raw: str
    is_percentage: bool = False


class GuardResult(_Frozen):
    ok: bool
    mentions: tuple[PriceMention, ...] = ()
    violations: tuple[PriceMention, ...] = ()


# ---------------- what the AI may see about a deal ------------------------------------------------
class ContactView(_Frozen):
    contact_id: uuid.UUID
    name: str | None
    company: str | None
    language: str
    timezone: str
    preferred_channel: str | None
    has_phone: bool
    has_email: bool
    phone_verified: bool
    # §8.2: unknown | not_reached | reachable | likely | verified, and mobile | landline | invalid | unknown
    phone_status: str = "unknown"
    phone_kind: str | None = None
    # where an approved quotation goes (whatsapp | telegram | email), decided by the CRM's own rule; None = no
    # address yet. Live Telegram test, 3 Dec: the AI promised "by email" and "to your phone" while the CRM
    # sent the quotation to Telegram.
    quote_channel: str | None = None
    # WP-H7 (15 Dec): hashes of the stored email and phone (kx.core.identity.recipient_hash), so a caller can
    # tell whether the value it sent was stored (D-4 may refuse one) without seeing the address itself. Never
    # shown to the AI (get_deal_context leaves them out).
    email_ref: str | None = None
    phone_ref: str | None = None
    whatsapp_ref: str | None = None  # #380: their WhatsApp number, when it is another one than the phone
    confirmed: bool = False  # #179: the buyer confirmed the contact check (✓✓ in the CRM)
    # 28 Dec (fix.md 3): a website chat on the enquiry of a buyer we know from elsewhere: `name` and the refs
    # are only what was typed in this chat; the AI neither asks for contact details nor mentions the saved
    # ones
    guest: bool = False
    # 28 Dec (fix.md 30): other records that turned out to be this buyer (a website visit, a first chat): what
    # was said to them was said to the buyer. Never for a guest
    records: tuple[uuid.UUID, ...] = ()


# #322 (16 Dec): how the order reaches the buyer; quotes are EXW Ajman, freight is a separate line
DeliveryTerms = Literal["collect", "deliver"]


class RequirementView(_Frozen):
    requirement_id: uuid.UUID
    product_sku: str | None
    product_text: str | None
    spec: dict[str, str | int | float | bool | None]
    quantity: Decimal | None
    unit: str
    application: str | None
    delivery_country: str | None
    delivery_city: str | None
    needed_by: date | None
    # 27 Dec: the matched item's own name ("8325 ALUMINIUM CONTAINER"): the line holds this item and nothing
    # else, whatever the buyer or the website calls it ("Container & Lid")
    item_name: str | None = None
    # 4 Dec (the owner) and #362 (26 Dec, the units standard): quantities are talked in the item's unit
    # (1 unit = 1*1000 PCS). `units` is what the buyer asked for and what pricing counts, `unit_label` names
    # one unit and `pieces_per_unit` says how many pieces it holds; `quantity` is the same in pieces (or kg),
    # shown only beside the units. An item sold loose: `units` empty, `pieces_per_unit` 1
    units: Decimal | None = None
    unit_label: str | None = None
    pieces_per_unit: int = 1
    # the shipping packing (cartons) once discussed: pieces per carton, cartons, suggested | confirmed;
    # #284 (16 Dec): counted in units (units per carton), the pieces kept beside
    carton_pcs: int | None = None
    cartons: int | None = None
    carton_plan: str | None = None
    carton_units: Decimal | None = None
    delivery_terms: DeliveryTerms | None = None  # #322: collect from the Ajman factory, or deliver / ship


class CartonPlan(_Frozen):
    """4 Dec: the shipping cartons for one requirement line, worked out by the backend (never by the AI): the
    pieces to ship, pieces per carton, whole cartons, and where the carton size came from. #284 (16 Dec): the
    size is in the item's units (20 units a carton: 500 units = 25 cartons); for an item sold by the piece a
    unit is one piece."""

    pieces: Decimal
    pieces_per_carton: int
    cartons: int
    source: Literal["product", "ai_suggestion", "buyer", "staff"]
    status: Literal["suggested", "confirmed"]
    units: Decimal | None = None  # #284: the units to ship
    units_per_carton: Decimal | None = None


class QuoteLineView(_Frozen):
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal
    # #362 (26 Dec, the units standard): above 1, `quantity` is in units of this many pieces, `unit` says
    # "units" and `unit_price` is the price of one unit; 1 = a line in pieces or kg (issued before, or loose)
    pieces_per_unit: int = 1


class QuoteView(_Frozen):
    quote_number: str
    version_no: int
    status: str
    currency: str
    total: Decimal
    valid_until: date | None
    lines: tuple[QuoteLineView, ...]
    delivery_time_text: str | None = None  # §14.2: confirmed back to the buyer on agreement
    incoterm: str | None = None
    # #322 (16 Dec): the freight the salesperson added as its own line (not in `lines`); the AI never
    # prices it
    freight: Decimal | None = None
    vat_rate: Decimal | None = None  # per cent, added to the lines in `total`; 0 for an export


class OrderLineView(_Frozen):
    """28 Dec (fix.md 28): one product of the order as it is discussed now. The quantity counts the quotation
    line's own units (#362); no price yet: before the first quotation, or a person prices it first."""

    description: str
    quantity: Decimal | None = None
    unit: str = "pcs"
    pieces_per_unit: int = 1
    unit_price: Decimal | None = None
    line_total: Decimal | None = None
    line_no: int | None = None  # its line on the quotation


class Changed(_Frozen):
    """One thing that is different now, in words. `day`: a delivery date, so it is written in the buyer's
    language."""

    field: Literal[
        "quantity",
        "product",
        "added",
        "removed",
        "delivery_date",
        "delivery_place",
        "collection",
        "unit_price",
    ]
    now: str
    was: str | None = None
    line_no: int | None = None
    day: date | None = None


class OrderView(_Frozen):
    """28 Dec (Hamthan, fix.md 13, 28, 37): the buyer's order as it is discussed now, with our price for every
    line. One reading for the AI, the summary the buyer confirms and the final quotation; the system writes
    the summary in one fixed layout, the AI only its first line.

    `kind`: `first` before a quotation exists (no price), else `final`. `state`: `shown` = the buyer has seen
    exactly this and we asked for a clear yes; any change makes it `open` again, so a yes to an older summary
    never counts. `complete`: nothing waits for a person, so their yes makes the final quotation. `waiting`:
    what our team decides first, in words."""

    kind: Literal["first", "final"]
    lines: tuple[OrderLineView, ...] = ()
    currency: str = "AED"
    subtotal: Decimal | None = None  # before VAT, with the freight line
    freight: Decimal | None = None
    needed_by: date | None = None
    delivery_time: str | None = None  # as the quotation prints it
    from_buyer: bool = False  # that time is the buyer's own date and no salesperson approved it yet
    city: str | None = None
    country: str | None = None
    collect: bool | None = None  # True: they collect from our factory; None: not said
    incoterm: str | None = None
    changes: tuple[Changed, ...] = ()  # against the quotation the buyer has
    waiting: tuple[str, ...] = ()
    state: Literal["open", "shown", "confirmed"] = "open"
    asks: int = 0  # how often we asked for this yes
    complete: bool = False
    # 30 Dec: what a colleague changed on the enquiry after the buyer last read it ("13 units" there, 14 now),
    # and a unit price that moved by itself: the next summary says what is different
    by_our_team: tuple[Changed, ...] = ()


class OtherDeal(_Frozen):
    """#115 (D6b): another open deal of the same buyer, as the AI may see it: no prices, no ids."""

    number: str
    stage: DealStage
    products: str  # "8325 container x 20,000 pcs; cling film x 50 rolls"
    missing: tuple[str, ...] = ()  # fix.md 45: what a NEW deal still waits for (`missing_fields`)


class TeamQuestion(_Frozen):
    """#376 (26 Dec): a question of the buyer the AI passed to our team, and the salesperson's answer once it
    is there (a fact the AI may repeat)."""

    asked: str
    answer: str | None = None


class EnquiryView(_Frozen):
    """26 Dec (#365): one of the buyer's own enquiries, as the bot lists it when they open the website's
    Telegram link. `quote`: only a quotation that already went out to this buyer, so nothing here is a price
    they have not seen; None = none sent yet."""

    number: str
    stage: DealStage
    opened_on: date
    products: tuple[str, ...]  # "8325 container x 6 units (6,000 pcs)"
    delivery: str | None = None  # "Dubai, AE"
    collect: bool = False  # they collect it from our factory
    needed_by: date | None = None
    quote: QuoteView | None = None


class BuyerEnquiries(_Frozen):
    """#365: the enquiry the buyer is on, and up to five earlier ones (open or closed), the newest first.
    `more`: earlier enquiries beyond those. `latest` is empty while the enquiry they are on has no product yet
    (28 Dec: another enquiry was shown in its place, with its price)."""

    latest: EnquiryView | None = None
    earlier: tuple[EnquiryView, ...] = ()
    more: int = 0


class DealContext(_Frozen):
    deal_id: uuid.UUID
    number: str
    stage: DealStage
    ai_enabled: bool
    currency: str
    contact: ContactView
    requirements: tuple[RequirementView, ...]
    missing_fields: tuple[str, ...]
    latest_quote: QuoteView | None
    allowed_prices: tuple[AllowedPrice, ...]
    concessions_left: int
    estimated_delivery: date | None
    next_action_at: datetime | None
    salesperson_name: str | None = None  # D11: messages are signed with the assigned salesperson's name
    change_request_hours: int = 4  # §13.1: "updated quotation within N working hours" (CRM setting)
    ai_paused_reason: str | None = None  # e.g. "handover" after the final quote (D13, §14.6)
    team_available: bool = True  # inside staff hours now (08:00-22:00 Dubai); outside: auto-acknowledge only
    # D65 (#113): a request the AI cannot decide is open on the deal (every channel gives the holding line)
    open_request: Literal["special_price", "change_request", "review"] | None = None
    # D65: channels a person took over: quiet there; `fallback_channels` = no staff reply within the
    # fallback working hours, so the AI sends a holding line there only (never the website chat)
    quiet_channels: tuple[str, ...] = ()
    fallback_channels: tuple[str, ...] = ()
    # #115 (D6b): one deal per product; the buyer's other open deals, so the AI can tell which one a message
    # is about (switch_deal) or open a new one for a new product (open_new_deal)
    other_open_deals: tuple[OtherDeal, ...] = ()
    # 19 Dec (Hamthan: "the AI confirms the terms twice; then the deal is locked"): `to_confirm` = the buyer
    # has the summary of the order (`order`), so their clear yes drafts the final quote; `locked` = the final
    # quote waits for Approval 2 or was approved: no more price talk, the salesperson has the order. 28 Dec:
    # only a clear change of the order opens it again
    agreement: Literal["to_confirm", "locked"] | None = None
    # our price for the main product and the quantity discussed now, in the quotation line's own units: an
    # agreement in words ("ok, deal") is to this price, never to the first quoted one
    latest_offer: Decimal | None = None
    latest_offer_quantity: Decimal | None = None
    salesperson_phone: str | None = None  # 19 Dec (Q1): the salesperson's work phone from the CRM
    # #368 (26 Dec): what the revised quotation that waits for our salesperson's approval says (never its
    # price), in words
    revision_waiting: str | None = None
    # 29 Dec: the validity of the quotation they have has ended and no newer one is with them or in the making
    quote_expired: bool = False
    order: OrderView | None = None  # 28 Dec: the order as it is discussed now
    team_questions: tuple[TeamQuestion, ...] = ()  # #376: with our team, or answered in the last weeks


class RequirementPatch(BaseModel):
    # #115: the line this is about (a requirement_id from the deal); omit it for a new product
    requirement_id: uuid.UUID | None = None
    product_sku: str | None = None
    product_text: str | None = None
    spec: dict[str, str | int | float | bool | None] | None = None
    # pieces or kg with `unit` ("pcs", "kg"), else the item's units; #362: the CRM keeps an item sold in packs
    # in whole units (pieces round up to the units that hold them)
    quantity: Decimal | None = Field(default=None, gt=0)
    unit: str | None = None
    # 4 Dec / #362: how many of the item's own units the buyer wants (1 unit = 1*1000 PCS); the line keeps it
    units: Decimal | None = Field(default=None, gt=0)
    application: str | None = None
    # WP-H5 (15 Dec): the model wrote "India" / "UAE"; the description is in the tool schema it reads
    delivery_country: str | None = Field(
        default=None,
        min_length=2,
        max_length=2,
        description="Two-letter ISO country code, e.g. AE for the UAE, IN for India, SA for Saudi Arabia.",
    )
    delivery_city: str | None = None
    needed_by: date | None = None
    # #115 (D6b), 19 Dec (Hamthan): a second product joins this deal only when it is the matching lid of a
    # product already on it, never because the buyer asked; any other product is a new deal (open_new_deal)
    same_deal: bool | None = Field(
        default=None,
        description="True only for the matching lid of a product already on this deal; any other product "
        "is its own deal (open_new_deal)",
    )
    delivery_terms: DeliveryTerms | None = None  # #322: collect from the Ajman factory, or deliver / ship
    # 27 Dec: we quote in AED; dollars are the only other currency, for a buyer who asks for one
    currency: QuoteCurrency | None = Field(
        default=None,
        description="Only when the buyer asks for another currency than AED and agrees to US dollars: USD; "
        "AED when they want dirhams again. Never for a price they merely wrote in their own currency",
    )
    # #370 (26 Dec, Hamthan): "actually 45 cm" is the same enquiry with its product put right, never a second
    corrects: bool | None = Field(
        default=None,
        description="True only when the buyer corrects the product of a line: they want ONE product and "
        "named the wrong one before ('actually 45 cm', 'no, the 8345'). Pass the line's requirement_id "
        "with it. Never for a product they want as well (open_new_deal)",
    )


class ContactPatch(BaseModel):
    name: str | None = Field(
        default=None,
        description="Their own name only, as they gave it, without the words around it. Never 'say my name' "
        "or another phrase that is no person's name",
    )
    # #380 (26 Dec): the first name stays on record; another one is the salesperson's to settle. 28 Dec
    # (fix.md 40): unless what stands on record is no name ("Say My Name")
    name_corrected: bool | None = Field(
        default=None,
        description="True when the buyer says the name we have is wrong or misspelled ('no, it is Rupert, "
        "not Robert'), or when the name we have is plainly no person's name ('Say My Name') and they give "
        "theirs now; another real name in the same chat alone is no correction",
    )
    company: str | None = None
    phone: str | None = None
    whatsapp: str | None = Field(
        default=None,
        description="Only when they gave a WhatsApp number that is another one than their phone. Saving it "
        "is no choice of a channel and no consent",
    )
    email: str | None = None
    preferred_channel: Literal["whatsapp", "email", "phone", "telegram"] | None = None
    language: str | None = None
    timezone: str | None = None
    # D59 (SRS §8, §22): the buyer agreed to hear from us on this channel. True records a consent row with the
    # wording they saw and when; False / None records nothing (a stop is an opt-out, never set from here).
    whatsapp_opt_in: bool | None = None
    email_opt_in: bool | None = None
    consent_wording: str | None = Field(default=None, max_length=500)
    consent_via: (
        Literal["web_chat", "web_voice", "web_form", "whatsapp", "email", "phone", "telegram"] | None
    ) = None
    confirmed: bool | None = None  # #179: the buyer confirmed the contact check

    @field_validator("name", mode="after")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        """28 Dec (fix.md 40): without spare spaces; what holds no letter, or is an address, is no name and
        is dropped, never an error that would stop the turn."""
        name = " ".join((v or "").split())
        return name if "@" not in name and any(c.isalpha() for c in name) else None

    @field_validator("language", mode="after")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        """L8: the AI (or the website) may only store a real language tag; anything else is dropped, never
        an error that would stop the turn."""
        return language_tag(v) if v else None

    @field_validator("timezone", mode="after")
    @classmethod
    def _timezone(cls, v: str | None) -> str | None:
        """L8: only a zone ZoneInfo can load ("Asia/Dubai"); "Not/AZone" is dropped (it broke follow-ups)."""
        return v.strip() if v and valid_timezone(v.strip()) else None


# what became of a phone or email the buyer typed (`ContactOutcome`)
DetailState = Literal["saved", "registered", "kept", "none"]


class ContactOutcome(_Frozen):
    """#175 / #181 / #188 / #297 (15-16 Dec): what became of the phone and email the buyer typed, never whose
    they are. `registered`: the detail belongs to another saved buyer (D-4: never copied onto this one);
    `kept` (28 Dec, fix.md 26): the one we already had stays, and our team has the other one to check;
    `known_buyer`: the conversation moved to that saved buyer (the same detail from their own Telegram
    account). When both details are other buyers', the deal's salesperson's WORK phone and email (#300, never
    a private mobile) for the AI to give."""

    phone: DetailState = "none"
    email: DetailState = "none"
    name_kept: bool = False  # #380: they gave another name; the first one stays, the salesperson has a note
    known_buyer: bool = False
    salesperson_phone: str | None = None
    salesperson_email: str | None = None


LinkOutcome = Literal["linked", "link_used"]
# 28 Dec (fix.md 1): the buyer's answer to "have you ordered with us before?" on Telegram
KnownAnswer = Literal["yes", "no"]


class ChatDeal(_Frozen):
    """29 Dec (fix.md 1-3): whose message it is and the enquiry it goes on with (`CrmGateway.deal_of_chat`).
    `visit`: set when the address was only typed in a website chat: nothing proves they are the enquiry's
    buyer, so they see and change what that website visit may (`CrmGateway.for_visit`), nothing else."""

    deal_id: uuid.UUID
    contact_id: uuid.UUID  # the record of whoever wrote
    visit: uuid.UUID | None = None


class ChannelLink(_Frozen):
    """What opening a website t.me / wa.me link did.

    * `linked`: the chat joined the website buyer; the conversation continues on `deal_id`. On Telegram this
      is every phone that opens the link (26 Dec, Hamthan, #365; it replaces the 19 Dec rule of one account).
      `ask_known` (28 Dec): the Telegram account already belongs to a saved buyer and the visitor gave nothing
      that proves they are that buyer: the bot asks "have you ordered with us before?" and joins nothing until
      they say yes (`CrmGateway.answer_known`).
    * `link_used`: nothing joined, and the chat or number goes on as its own buyer. The website buyer already
      has another WhatsApp number (19 Dec), or the enquiry meanwhile belongs to a saved buyer and this account
      is not theirs (28 Dec)."""

    deal_id: uuid.UUID | None = None
    outcome: LinkOutcome = "linked"
    ask_known: bool = False


# #179 (16 Dec): the details the contact check shows the buyer
CheckKind = Literal["name", "email", "phone", "country"]


class ContactCheckView(_Frozen):
    """#179 / #187 (15-16 Dec): the buyer's details for the contact check, from the CRM, in the order name,
    email, phone, country (the country as its ISO code). The backend writes them into the buyer's message;
    they never go to the model (its history keeps only which details were shown). Empty: nothing to check
    now."""

    details: tuple[tuple[CheckKind, str], ...] = ()


class QualifyResult(_Frozen):
    qualified: bool
    missing_fields: tuple[str, ...]  # what the automatic move still waits for (D68; fix.md 45)
    level: Literal["basic", "full"] | None = None  # D68 (#103): basic = manual quotation, full = automatic


class CounterVerdictKind(StrEnum):
    ACCEPT = "accept"  # buyer's ask is at or above the current offer
    COUNTER = "counter"  # AI may offer `offer_unit_price`
    NEEDS_MANAGER = "needs_manager"  # a human decides: insisted below minimum, steps used up, exception
    # §12.2 rule 5, before 28 Dec: the quantity moved into another tier. The order now takes our list price
    # for the new quantity by itself (`OrderView`), so no verdict says this any more
    REQUOTE = "requote"
    # D12: quantity below the MOQ or outside the tiers: the salesperson has the request (`change`)
    CHANGE_REQUEST = "change_request"


class LineQuantity(_Frozen):
    """One line of a quotation (numbered as the quotation numbers it) and the quantity the buyer wants on
    it, in the line's own units (#362)."""

    line_no: int = Field(ge=1)
    quantity: Decimal = Field(gt=0)


class OrderChange(_Frozen):
    """What the buyer wants different on the quotation they have (#368; 28 Dec, fix.md 28: saved at once, then
    the whole order is shown again for a clear yes). Quantities count the quotation line's own units: `lines`
    on a quotation of several, every line the buyer named (live check, 27 Dec: "15 units for both" reached one
    line only); `quantity` when no line is named. `product_sku`: another product instead of the quoted one.
    `confirmed`: they clearly told us to make the change, never a question or a maybe. Only that opens an
    order they already agreed to."""

    quantity: Decimal | None = Field(default=None, gt=0)
    lines: tuple[LineQuantity, ...] = ()
    needed_by: date | None = None
    city: str | None = None
    country: str | None = None  # two letters
    collect: bool | None = None  # True: they collect from our factory; False: we deliver
    product_sku: str | None = None
    product_line: int | None = None
    confirmed: bool = False


class OrderChangeResult(_Frozen):
    """What the CRM did with it (28 Dec):

    * `summary`: saved; the AI shows the whole order (`order`) and asks for a clear yes;
    * `noted`: saved, and our team decides something else first (`order.waiting`), so no yes is asked now;
    * `revision`: saved in the quotation that waits for the salesperson's approval;
    * `person`: the salesperson has the request (`reason`: why the system has no price for it);
    * `same`: that is what was agreed already (`text`);
    * `bad_date`: a date that has passed; `which_line`: they have to say which product they mean;
    * `locked`: they agreed to this order already and only wondered: nothing was changed.

    `changed`: what this message changed, against what was discussed before it."""

    kind: Literal["summary", "noted", "revision", "person", "same", "bad_date", "which_line", "locked"]
    text: str = ""
    reason: str | None = None
    changed: tuple[Changed, ...] = ()
    order: OrderView | None = None


class CounterVerdict(_Frozen):
    kind: CounterVerdictKind
    offer_unit_price: Decimal | None  # per unit of the quote line (#362): per unit, or per piece / kg
    # #151 / #362 (26 Dec): the pieces in the unit the offer is priced in; the AI states it per unit with the
    # pieces beside ("AED 54.00 per unit of 500 pcs"). None = the line is priced per `unit` itself
    pieces_per_unit: int | None = None
    unit: str = "pcs"  # #363: what the line counts then: pcs, or kg for foil ("AED 12.50 per kg")
    currency: str
    concessions_left: int
    # D67 (#9): a price move is tied to more quantity, to what the AI judged from the chat, or is goodwill
    traded_for: (
        Literal["quantity_increase", "goodwill", "repeat_order", "firm_order", "other_pitch"] | None
    ) = None
    reason: str = ""
    requires_approval: bool = False  # the answer needs a salesperson-approved quote version first
    # §12.3 / §14.2 (4 Dec audit): the quantity this answer is for, the one the final quote is drafted with;
    # the AI confirms exactly this quantity and total (before, it could confirm the buyer's or the quote's)
    quantity: Decimal | None = None
    change: OrderChangeResult | None = None  # what the quantity they named with the price did to the order


# §13 change request types (D12): the AI never decides these, the salesperson does. `question` (#376, 26 Dec):
# something the buyer asked and the AI does not know; the salesperson answers it, no new quotation needed
ChangeType = Literal[
    "product", "spec", "printing", "quantity", "delivery", "samples", "payment", "question", "other"
]
# #378 (26 Dec): what became of a reminder the buyer asked for: a message goes to them then, our team was told
# (a call, more than a month ahead, or follow-ups are off), or we have no address to write to
FollowUpOutcome = Literal["scheduled", "team_told", "no_address"]


class ChangeField(_Frozen):
    """One row of the change-request card: the field, its value on the quote, what the buyer asked."""

    field: str
    current: str | None = None  # the CRM fills it from the quote when the AI leaves it empty
    requested: str


class DeliveryEstimateView(_Frozen):
    """v2 (`features.delivery_calc`): calculated dates. v1: only `lead_time_text`, the product's default
    "X-Y working days after advance payment" that the salesperson confirms on the quote (D10)."""

    estimated_ready: date | None = None
    estimated_delivery: date | None = None
    confirmed: bool = False
    lead_time_text: str | None = None


# #91 (27 Nov): the buyer never hears a stock level: enough for their quantity, or made to order
Availability = Literal["in_stock", "made_to_order", "unknown"]


class VariantView(_Frozen):
    """D61: one sellable ERP item of a website product, as the AI may describe it. Stock is a word only (#91:
    "in_stock" = enough free stock for the buyer's quantity, else for the MOQ: the AI only says Arifa can
    supply it; "made_to_order" otherwise); Arifa's own brand stands for the same item in other brands (#109).
    Price tiers appear only as the quantities where a better price starts, never as amounts. No cost, minimum
    price or list price."""

    sku: str
    description: str  # the ERP item: 8325 ALUMINIUM CONTAINER
    packing: str | None  # 1*1000 PCS, 1*1.400 KG, CARTON
    unit: str
    unit_size: Decimal = Decimal(1)  # 4 Dec: pieces (or kg) in ONE unit of this item: 1*1000 PCS -> 1000
    availability: Availability
    moq: int | None = None  # in units of this item (#362)
    # #362 (26 Dec): in units of this item, e.g. (10, 50): better pricing starts at 10 units (10,000 pcs)
    quantity_breaks: tuple[Decimal, ...] = ()
    quotable: bool = True  # False: the salesperson prices it (no approved price list yet)


class WebEnquiry(_Frozen):
    """CT-01 (WP-C3): the website's enquiry desk as the CRM records it. The contact is a claim (the D-4 rules
    decide whether it is a known buyer); the summary carries English labels for the salesperson (design doc
    §6) with the values as the visitor typed them."""

    contact: ContactPatch
    requirement: RequirementPatch | None = None
    summary: str = Field(max_length=4000)
    website_products: tuple[str, ...] = ()  # the enquiry list (website product ids)


# ---------------- protocols implemented by packages, wired by the app -----------------------------
# #148 (16 Dec): what became of a buyer's "send it by email too"
# `team_checks` (28 Dec): a website chat on the enquiry of a buyer we know from elsewhere
QuoteEmailCopy = Literal["now", "on_approval", "already", "no_email", "unconfirmed", "team_checks"]


@runtime_checkable
class CrmGateway(Protocol):
    """What agents may ask of the CRM. Implemented by kx.crm.

    §8.1: `record_opt_out` may only ADD a stop (the AI may add a stop, never remove one); there is no method
    that lifts one. `flag_unclear_stop` pauses follow-ups and either lets the AI ask one question (`live`)
    or puts the message in front of the salesperson."""

    def for_visit(self, visit: uuid.UUID) -> CrmGateway:
        """28 Dec (Hamthan, fix.md 3): the same CRM as one website chat may see it. A phone or email typed
        there, or a chat link somebody else opened, may show the enquiry belongs to a saved buyer: this chat
        still sees only the enquiries it asked for, never that buyer's other ones, their name, details or
        prices."""
        ...

    async def continue_visit(self, visit: uuid.UUID, deal_id: uuid.UUID) -> None:
        """28 Dec: the visitor came to the website from the "continue the chat" link in our own message to the
        buyer: this website visit may go on with that enquiry."""
        ...

    async def resolve_deal(
        self,
        channel: Channel,
        address: str | None,
        visitor_ref: uuid.UUID | None,
        current: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """The buyer's open deal. `current`: the deal the conversation is on (the AI may have moved it to
        another of the buyer's deals, #115); kept while it is still an open deal of the same buyer, else the
        newest open deal (4 Dec: the website chat always fell back to the newest deal, so a buyer talking
        about their first product after a switch had it saved on the second product's deal)."""
        ...

    async def deal_of_chat(
        self, channel: Channel, address: str, *, on_thread: uuid.UUID | None, current: uuid.UUID | None = None
    ) -> ChatDeal:
        """29 Dec (fix.md 1-3): the enquiry a message on a written channel goes on with, by who wrote it.
        `on_thread`: the one the chat thread names (what our last message there was about); kept only while it
        is theirs. `current`: as for `resolve_deal`."""
        ...

    async def deal_context(self, deal_id: uuid.UUID) -> DealContext: ...
    async def update_requirement(
        self, deal_id: uuid.UUID, patch: RequirementPatch, actor: AiRole
    ) -> None: ...
    async def open_deal(
        self, deal_id: uuid.UUID, first_line: RequirementPatch, actor: AiRole, *, separate_order: bool = False
    ) -> uuid.UUID:
        """#115 (D6b): a new deal for the same buyer (a new product or a separate order); returns its id.
        #223 (16 Dec): `separate_order` opens a new deal even for a product the buyer already has a deal
        for."""
        ...

    async def other_deal(self, deal_id: uuid.UUID, number: str) -> uuid.UUID:
        """#115 (D6b): the id of another open deal of the same buyer, by its number (NotFound otherwise)."""
        ...

    async def link_telegram(self, deal_id: uuid.UUID, chat_id: str, actor: AiRole) -> ChannelLink:
        """4 Dec: the buyer tapped the website's t.me link: their Telegram chat joins this deal's contact and
        the conversation continues on the deal. 26 Dec (#365): every phone that opens the link joins."""
        ...

    async def answer_known(self, deal_id: uuid.UUID, answer: KnownAnswer, actor: AiRole) -> bool:
        """28 Dec (fix.md 1): the buyer answered "have you ordered with us before?" on Telegram
        (`ChannelLink.ask_known`). Yes: their enquiry joins the saved buyer of that Telegram account (True).
        No: they stay a separate buyer."""
        ...

    async def buyer_enquiries(self, deal_id: uuid.UUID) -> BuyerEnquiries:
        """#365: the buyer's own enquiries for the list sent when the Telegram link is opened. 28 Dec: the one
        of the link, and up to five earlier ones; `latest` is empty while the link's has no product yet."""
        ...

    async def link_whatsapp(self, deal_id: uuid.UUID, phone: str, actor: AiRole) -> ChannelLink:
        """#165 (16 Dec): the buyer sent the website's wa.me message from this number: it joins this deal's
        buyer (proven: they wrote from it). 19 Dec: a buyer who already has another WhatsApp number keeps it
        (`link_used`: the new number goes on as its own buyer)."""
        ...

    async def plan_cartons(
        self,
        deal_id: uuid.UUID,
        requirement_id: uuid.UUID,
        units_per_carton: Decimal | None,
        *,
        confirmed: bool,
        source: Literal["ai_suggestion", "buyer"],
        actor: AiRole,
    ) -> CartonPlan | None:
        """4 Dec: the shipping cartons of a line (saved on it); None when no carton size is known yet.
        #284 (16 Dec): the size is in units per carton."""
        ...

    async def set_contact(self, deal_id: uuid.UUID, patch: ContactPatch, actor: AiRole) -> ContactOutcome: ...
    async def contact_check(self, deal_id: uuid.UUID, actor: AiRole) -> ContactCheckView:
        """#179: the details to show the buyer now (they count as shown from here: never twice)."""
        ...

    async def note_probable_buyer(
        self, deal_id: uuid.UUID, earlier_deals: tuple[uuid.UUID, ...], actor: AiRole
    ) -> None:
        """#182: a website visit from a browser that came before: the salesperson reads "probably <buyer>" on
        the deal (once) when an earlier visit's deal belongs to a saved buyer. Staff only: the AI uses nothing
        of that buyer's until a phone or email the visitor types matches (D-4)."""
        ...

    async def confirm_contact(self, deal_id: uuid.UUID, wrong: tuple[CheckKind, ...], actor: AiRole) -> bool:
        """#179: the buyer answered the check: every detail shown is confirmed except `wrong`; True once
        the buyer has the double tick. A confirmed email also gets the quotation already sent (#406)."""
        ...

    async def price_by_hand(self, deal_id: uuid.UUID, why: str, actor: AiRole) -> QualifyResult:
        """28 Dec (fix.md 45): the CRM moves a deal to QUALIFIED by itself, at the save that completes it, and
        prepares the quotation. This is for a deal that cannot be completed: `why` says it in the AI's words
        (a custom product, a detail the buyer will not give). The salesperson prices it by hand with what is
        missing in front of them. Not qualified: no product, or no phone or email yet (`missing_fields`)."""
        ...

    async def request_quote(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        """The buyer's expired quotation is drafted again. The first one needs no request."""
        ...

    async def quote_by_email_too(self, deal_id: uuid.UUID, actor: AiRole) -> QuoteEmailCopy:
        """#148 (16 Dec): the buyer asked for the quotation by email as well: "now" (the approved one goes by
        email at once), "on_approval" (each approved version also goes by email), "already" (it went by
        email), "no_email" (ask for the address first), "unconfirmed" (#406: the check shows them the address;
        their yes sends it)."""
        ...

    async def evaluate_counter(
        self,
        deal_id: uuid.UUID,
        ask_unit_price: Decimal | None,  # None (27 Dec): a better price asked for without a figure
        ask_quantity: Decimal | None,
        channel: Channel,
        # D67: what a price move is tied to (repeat_order, firm_order, other_pitch)
        basis: str | None = None,
        *,
        words: str = "",  # the buyer's own words, for the person who has to decide
        said_at: datetime | None = None,  # when they wrote them: before they read our offer, nothing moves
    ) -> CounterVerdict:
        """§12.2. 28 Dec: a quantity named with the price is saved on the order first; a price below the
        minimum is one request for the manager, brought up to date by every later message about the same
        offer."""
        ...

    async def change_order(
        self, deal_id: uuid.UUID, change: OrderChange, buyer_words: str, actor: AiRole
    ) -> OrderChangeResult:
        """What the buyer changed on the quotation they have (28 Dec, fix.md 28): see `OrderChangeResult`."""
        ...

    async def take_our_price(self, deal_id: uuid.UUID, actor: AiRole) -> bool:
        """30 Dec: the buyer gives up the price they asked for and goes on with ours: nobody has to decide it
        any more. False when no price of theirs was open."""
        ...

    async def drop_change(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView | None:
        """The buyer keeps the quotation as it was sent: the open changes are taken back. Returns the order
        then; None when no change was open."""
        ...

    async def pause_ai(self, deal_id: uuid.UUID, reason: str, actor: AiRole) -> None: ...
    async def realert(
        self, deal_id: uuid.UUID, why: str, channel: Channel, actor: AiRole, *, words: str = ""
    ) -> None:
        """The buyer asked again about something that waits for a person; `words`: what they wrote (28 Dec,
        fix.md 34: the alert said only "asked again")."""
        ...

    async def read_back_terms(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView:
        """19 Dec / 28 Dec: the AI shows the summary of the order now and asks for a clear yes. Returns
        exactly what to show; a yes counts for this summary only."""
        ...

    async def mark_agreed(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        """§14: the buyer said a clear yes to the summary shown last (refused otherwise): the final quote is
        drafted. Before the first quotation: the salesperson reads "confirmed by the buyer" on it."""
        ...

    async def schedule_follow_up(
        self, deal_id: uuid.UUID, due_at: datetime, reason: str, *, call: bool = False
    ) -> FollowUpOutcome:
        """#378: a reminder the buyer asked for; the answer says what really happened. RuleViolation
        `past_time` for a time that has passed."""
        ...

    async def delivery_estimate(self, deal_id: uuid.UUID) -> DeliveryEstimateView | None: ...
    async def product_variants(
        self, website_product_id: str, *, deal_id: uuid.UUID | None = None
    ) -> tuple[VariantView, ...]:
        """D61: the sellable variants (ERP items) linked to a website product, for the AI to explain. #91:
        with `deal_id`, availability is checked against the quantity the buyer gave on that deal."""
        ...

    async def website_enquiry(self, visitor_ref: uuid.UUID, enquiry: WebEnquiry) -> uuid.UUID:
        """CT-01: record the enquiry desk on the visit's deal (or a new `web_form` deal), assign it and alert
        the salesperson; the deal id. A phone or email that cannot be read is refused (RuleViolation)."""
        ...

    async def add_timeline(self, deal_id: uuid.UUID, kind: str, summary: str, actor: AiRole) -> None: ...
    async def record_message(
        self,
        deal_id: uuid.UUID,
        direction: Literal["in", "out"],
        channel: Channel,
        text: str,
        actor: AiRole,
        *,
        at: datetime | None = None,
    ) -> None:
        """A buyer message (`in`) or an AI reply (`out`) on the deal timeline (SRS: every message on the
        deal). Inbound WhatsApp and email are recorded by the CRM from `message.received`. `at`: when a reply
        that is kept back goes out."""
        ...

    async def save_english(self, line_id: int, original: str, english: str) -> bool:
        """#323 (16 Dec): the English of a message line not written in English, for the salesperson, stored
        once beside the original; kept only while the line still holds `original` (an erased line stays
        erased). False when nothing was stored."""
        ...

    async def save_winback(self, deal_id: uuid.UUID, task_ref: uuid.UUID, text: str | None) -> bool:
        """#232 (16 Dec): the AI's win-back draft on the salesperson's inbox task (None: the AI could not
        write it, the salesperson writes or skips it); the salesperson is alerted. Once per task; False when
        the task is gone or already has its draft."""
        ...

    async def raise_change_request(
        self,
        deal_id: uuid.UUID,
        type: ChangeType,
        buyer_text: str,
        fields: tuple[ChangeField, ...],
        actor: AiRole,
        *,
        ai_answer: str | None = None,
        chat_before: str | None = None,
    ) -> uuid.UUID:
        """§13. 28 Dec (decision 6): a question goes to the salesperson and the manager with our message
        before it (`chat_before`) and what the AI answered (`ai_answer`): they confirm it or give the right
        answer."""
        ...

    async def set_cover_note(self, deal_id: uuid.UUID, note: str, actor: AiRole) -> None: ...
    async def record_opt_out(
        self,
        deal_id: uuid.UUID,
        *,
        scope: OptOutScope,
        exact_words: str,
        reason: str | None,
        decided_by: str,
        actor: AiRole,
        deletion_request: bool = False,  # #124: they asked for their data to be deleted (manager alerted)
        channel: str = "crm",  # where the buyer said it (whatsapp, telegram, email, web_chat, web_voice)
    ) -> bool:
        """False (28 Dec): said in a website chat on a saved buyer's enquiry, which need not be that buyer's
        own: nothing is stopped or deleted, and our team has the request."""
        ...

    async def flag_unclear_stop(
        self, deal_id: uuid.UUID, *, exact_words: str, live: bool, actor: AiRole
    ) -> None: ...


@runtime_checkable
class GrantConsumer(Protocol):
    """Implemented by kx.crm; used by kx.automation before any priced message leaves."""

    async def consume_grant(
        self, grant_id: uuid.UUID, content_sha256: str, message_id: uuid.UUID, recipient_hash: str
    ) -> bool: ...


class OutboundKind(StrEnum):
    QUOTE = "quote"
    FINAL_QUOTE = "final_quote"
    COUNTER_OFFER = "counter_offer"
    REPLY = "reply"
    FOLLOWUP = "followup"
    SUMMARY_PDF = "summary_pdf"
    APPROVAL_ALERT = "approval_alert"
    MD_NOTICE = "md_notice"
    ORDER_UPDATE = "order_update"
    REORDER = "reorder"
    NOTIFICATION = "notification"
    OPT_OUT_CONFIRMATION = "opt_out_confirmation"  # §8.1 step 3: the one message after a stop
    STAFF_REPLY = "staff_reply"  # §14: the salesperson writes from the CRM inbox on the company number


PRICED_KINDS = frozenset({OutboundKind.QUOTE, OutboundKind.FINAL_QUOTE, OutboundKind.COUNTER_OFFER})
# The refusals of `MessageSender.send` that clear by themselves (a switch turned back on, a limit refilled,
# the next day's budget): the caller may try again. Every other refusal is final: nothing left, and the CRM
# hears why (MESSAGE_STATUS "blocked:<reason>"), so the salesperson knows the buyer got nothing (#382)
TRANSIENT_REFUSALS: Final = frozenset({"kill_switch", "rate_limited", "spend_cap"})


class OutboundRequest(BaseModel):
    channel: BuyerChannel
    to_address: str
    kind: OutboundKind
    body: str | None = None
    subject: str | None = None
    template_name: str | None = None
    template_params: tuple[str, ...] = ()
    media_s3_key: str | None = None
    content_sha256: str | None = None
    grant_id: uuid.UUID | None = None
    deal_ref: uuid.UUID | None = None
    contact_ref: uuid.UUID | None = None
    buyer_timezone: str | None = None
    buyer_country: str | None = None  # ISO-2; picks the regional WhatsApp number (§11.4, D11)
    language: str | None = None  # BCP-47; picks the WhatsApp template language
    not_before: datetime | None = None  # earliest send time (aware, UTC); automation may push it later
    sender_name: str | None = None  # §14: email From display name ("Sara, Arifa Pack"), company address
    requested_by: str
    idempotency_key: str


@runtime_checkable
class MessageSender(Protocol):
    """Implemented by kx.automation (OutboundService). The only way anything leaves the platform."""

    async def send(self, request: OutboundRequest) -> uuid.UUID: ...


@runtime_checkable
class HoldsReplies(Protocol):
    """30 Dec: a sender that keeps a reply back for a moment (the per-buyer limit) says when it goes out:
    until then the buyer has not read it."""

    async def leaves_at(self, message_id: uuid.UUID) -> datetime | None: ...


@runtime_checkable
class FollowUpWriter(Protocol):
    """#330 (16 Dec): the AI's reason line for a follow-up whose reason the conversation decides (day 10).
    Implemented by kx.agents, used by kx.automation when the follow-up is due: one short sentence from the
    buyer's own conversation, in `language`, never a price, and never a sample or a lid the buyer did not ask
    about (samples are the salesperson's decision). None: the fixed line goes instead (AI paused, the spend
    cap, a model failure, a guard block)."""

    async def followup_line(self, deal_ref: uuid.UUID, language: str) -> str | None: ...


class BuyerAddress(_Frozen):
    """28 Dec (fix.md 46): where a message to a deal's buyer goes today: the channel they want to hear from
    us on, as long as they did not stop it, and their own address there."""

    channel: Literal["whatsapp", "email", "telegram"]
    address: str


@runtime_checkable
class BuyerAddresses(Protocol):
    """One channel per buyer, for everything we send. Implemented by kx.crm (the contact record and the
    stops), used by kx.automation when a follow-up planned days or weeks ago is due. None: no written channel
    is left. An AI agent never gets it: it carries a raw address."""

    async def buyer_address(self, deal_id: uuid.UUID) -> BuyerAddress | None: ...


@runtime_checkable
class ClickToCall(Protocol):
    """§14 (D21): "click-to-call from the CRM through the company number". Implemented by kx.automation:
    rings the salesperson's own phone first, then bridges to the buyer with the company number as caller ID
    (the buyer never sees a personal number). Checks the §8.1 suppression list for calls before dialing and
    raises `RuleViolation(reason="opt_out")` when the buyer asked not to be called. Returns the call attempt
    id (idempotent per `idempotency_key`)."""

    async def bridge(
        self,
        *,
        deal_ref: uuid.UUID,
        contact_ref: uuid.UUID | None,
        staff_e164: str,
        buyer_e164: str,
        idempotency_key: str,
    ) -> uuid.UUID: ...


@runtime_checkable
class SpeechToText(Protocol):
    """#106 (WP-D15): a recorded voice note (a buyer's WhatsApp audio) as text, through the stt field's
    vendors in the platform order. Raises when every vendor fails (the caller keeps the audio for a person
    then)."""

    async def transcribe(self, audio: bytes, mime: str, language: str | None = None) -> str: ...


class PushSender(Protocol):
    """D71 (#2): one browser notification (Web Push, VAPID). Payload-less: it wakes the CRM's service worker,
    which reads the notifications itself. Returns the push service's status (201 sent; 404 / 410 gone)."""

    @property
    def public_key(self) -> str: ...
    async def push(self, endpoint: str) -> int: ...


class StaffMailer(Protocol):
    """Sends a one-time login or recovery code to a staff member's work address (D26). Implemented by the app
    over the email field's vendors (Stalwart, then the SES API). Never through the buyer queue: a code must
    not be
    stored in a message table."""

    async def send_code(self, to_email: str, subject: str, body: str) -> None: ...


@runtime_checkable
class BlobStore(Protocol):
    """D45 / D48: object storage through the S3 API (#360: MinIO in v1; Cloudflare R2 before v2) for archives
    and other files any package writes. The app's `S3MediaStore` satisfies it."""

    async def put(self, key: str, data: bytes, content_type: str) -> None: ...


# ---------------- D55: the website as the AI sees it (built by kx.cms from published content) ------------
class ManifestSection(_Frozen):
    """One section of a page. `id` is the DOM id the website scrolls to (a contract with the site, D55)."""

    id: str
    design_id: str | None = None  # the design doc's id, e.g. HM-05
    title: str = ""
    purpose: str = ""
    keywords: tuple[str, ...] = ()


class ManifestPage(_Frozen):
    key: str  # home, products, about, quality, clients, contact, privacy ...
    title: str
    names: dict[str, str] = {}  # language -> the page's name (en / ar): "Contact", "تواصل معنا"
    path_en: str
    path_ar: str
    sections: tuple[ManifestSection, ...] = ()


class ManifestFamily(_Frozen):
    id: str  # containers, foil, platters, cups-trays, pots, microwave, cutlery, cling-film
    name: str
    names: dict[str, str] = {}  # language -> name
    synonyms: dict[str, tuple[str, ...]] = {}  # language -> words a visitor may use
    path_en: str = ""
    path_ar: str = ""


class ManifestProduct(_Frozen):
    """What the AI may say about a product and where it lives on the site. Never a price (§7)."""

    id: str  # the site's id / URL slug, e.g. ac-8325 (unique; its CRM variants are linked by it, D61)
    ref: str  # what buyers say: 8325 (not unique: the trade carton and the self-range pack share it)
    catalogue_code: str | None = None  # AC-1
    family: str
    name: str
    packing: str | None = None  # 1 x 1000 pcs
    range: Literal["trade", "self"] = "trade"
    path_en: str = ""
    path_ar: str = ""
    has_photo: bool = True
    # #87 / #88: the approved specifications the CMS holds (material, capacity, dimensions, thickness,
    # colours, lid_options, pieces_per_carton); the AI may state only these (the spec guard checks every
    # reply)
    specs: dict[str, str] = Field(default_factory=dict)


class ManifestChapter(_Frozen):
    """A factory-tour chapter (HM-05): the film opens at `seconds`."""

    id: str
    title: str
    seconds: float = 0
    family: str | None = None


class SiteManifest(_Frozen):
    """D55: everything the assistant may show on the website. `revision` changes on every publish."""

    revision: int
    built_at: datetime
    pages: tuple[ManifestPage, ...] = ()
    families: tuple[ManifestFamily, ...] = ()
    products: tuple[ManifestProduct, ...] = ()
    chapters: tuple[ManifestChapter, ...] = ()
    product_pages: bool = False  # PG-03 /products/<id> is live on the site; else the quick view (?p=<id>)


@runtime_checkable
class SiteManifestSource(Protocol):
    """Implemented by kx.cms (from published content); read by kx.agents. Cached: cheap to call per turn."""

    async def manifest(self) -> SiteManifest: ...
