"""Typed payloads for the event catalogue. Producers build these and pass `.model_dump(mode="json")`
as `Event.payload`; consumers parse with `Model.model_validate(event.payload)`.

One model per event name. Add fields only with defaults; breaking changes get a new `.vN` event.
Payloads never carry cost, markup or floor (consumers include the AI).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

from kx.core import events as ev
from kx.core.contracts import BuyerChannel, ChangeType, DealStage, OptOutScope
from kx.core.followups import FollowUpReason


class EventPayload(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class StaffContact(EventPayload):
    """A CRM user to alert (manager / MD). Staff numbers, never buyer data."""

    user_ref: uuid.UUID
    name: str
    phone: str | None
    email: str | None
    whatsapp: str | None = None
    # D66 (#101): where reminders go first (the 30-minute one of the below-minimum ladder)
    preferred: Literal["whatsapp", "email"] = "whatsapp"
    email_alerts: bool = False  # D71 (#2): the person added email to their alert channels
    telegram: str | None = None  # #149 (16 Dec): the staff member's Telegram chat, once they started the bot


class StaffTelegramLinked(EventPayload):
    """#149 (16 Dec): "/start st_<token>" reached the bot: the CRM checks the token and keeps the chat as that
    staff member's alert channel (automation never reads users)."""

    payload: str  # the deep-link payload as received (the CRM verifies it)
    chat_id: str
    profile_name: str | None = None


class MessageRecorded(EventPayload):
    """#323 (16 Dec): a buyer message, AI reply or staff message on the deal timeline that may not be in
    English. The agents write its English once (FAST model) beside the original for the salesperson."""

    line_id: int  # crm.timeline_events.id
    deal_ref: uuid.UUID | None
    direction: Literal["in", "out"]
    text: str  # the line as stored (the translation is kept only while the line still holds it)
    language: str | None = None  # the buyer's stored language; the text's own script decides first


class StaffReplied(EventPayload):
    """19 Dec (Hamthan: "take over should not be automatic"): a salesperson wrote to the buyer from the CRM
    inbox. The reply no longer takes the channel over, so the AI keeps answering there; it reads this line
    as "our team said" in its history and never contradicts it."""

    deal_ref: uuid.UUID
    channel: Literal["whatsapp", "email", "telegram"]
    text: str  # what the salesperson wrote (without the signature)


class WinbackDue(EventPayload):
    """#232 (16 Dec): the deal went LOST 3 days ago; the AI writes one short win-back message from the buyer's
    own conversation for the salesperson to check and send (`task_ref`, their inbox task)."""

    deal_ref: uuid.UUID
    task_ref: uuid.UUID
    channel: Literal["whatsapp", "email", "telegram"]
    language: str = "en"
    lost_reason: str | None = None  # what the salesperson recorded (staff text, never sent as written)
    lost_note: str | None = None


class DealQualified(EventPayload):
    deal_ref: uuid.UUID
    contact_ref: uuid.UUID


class DealStageChanged(EventPayload):
    deal_ref: uuid.UUID
    from_stage: DealStage | None
    to_stage: DealStage
    reason: str = ""


class DealNextActionSet(EventPayload):
    deal_ref: uuid.UUID
    contact_ref: uuid.UUID
    due_at: datetime
    reason: FollowUpReason  # D62: followup_d2 / d5 / d10 / d17 / d24, reorder, custom
    buyer_timezone: str
    # §16 (1 Dec) "the buyer's channel (WhatsApp, email or Telegram)": Telegram added 4 Dec (SRS review)
    preferred_channel: Literal["whatsapp", "email", "telegram"] = "whatsapp"
    # D64 (#100): the follow-up 2 days before the quote expires carries the expiry reminder text instead
    theme: Literal["quote_expiry"] | None = None
    # #378 (26 Dec): a reminder the buyer asked for before we ever wrote to them on that channel (a website
    # buyer who left a number): the contact record's own address, used when there is no thread yet
    address: str | None = None


class FollowUpsStopped(EventPayload):
    """D63: cancel the deal's queued follow-ups. `cadence_only` keeps a follow-up the buyer asked for
    (`custom`, `reorder`: "call me next month") and cancels only the day 2/5/10/17/24 sequence."""

    deal_ref: uuid.UUID
    reason: Literal[
        "paused",
        "buyer_replied",
        "sequence_used",
        "not_awaiting",
        "quote_expired",
        "taken_over",
        "open_request",
        "reminder_moved",
    ]
    cadence_only: bool = True
    reminder_only: bool = False  # #378: only the reminder the buyer asked for (they moved it); the rest stays


class NegotiationPaused(EventPayload):
    """AI told the buyer "within 60 minutes" and stopped; manager + MD must act."""

    deal_ref: uuid.UUID
    deal_number: str = ""  # spoken in the alert call ("deal D-2026-0042")
    reason: Literal["below_range", "concessions_exhausted", "exception", "manual"]
    alert: tuple[StaffContact, ...]  # §17: the salesperson, alerted at once (WhatsApp + call)
    respond_by: datetime
    notify: tuple[StaffContact, ...] = ()  # §17: the manager, notified (WhatsApp)
    # D66 (#101): a below-minimum request runs the reminder ladder (30 min preferred channel, 60 call,
    # 120 the manager); `request_ref` is the open CRM task (each step asks the CRM whether it still waits)
    request_ref: uuid.UUID | None = None
    remind_at: tuple[datetime, ...] = ()
    escalate_at: datetime | None = None
    escalate_to: StaffContact | None = None
    # 28 Dec (fix.md 4, 8, 9): the price request to open from the notification, and who is reminded beside
    # `alert[0]` (the manager answers; the salesperson hears the same reminder)
    card_ref: uuid.UUID | None = None
    also_remind: tuple[StaffContact, ...] = ()
    # 27 Dec: what the alert says: a headline, then the buyer, the product, the price and what to do
    headline: str = ""
    detail: str = ""


class QuoteSubmitted(EventPayload):
    """An approval is open (§11.3, §16). `approver` is the deal's salesperson (D1; the MD on a takeover,
    the manager for a special price); automation alerts them and runs the reminder ladder, escalating to
    `escalate_to` (the manager) at `due_at`."""

    approval_ref: uuid.UUID
    quote_ref: uuid.UUID
    quote_version_ref: uuid.UUID
    deal_ref: uuid.UUID
    kind: Literal["commercial", "final", "special_price"]
    # 28 Dec (fix.md 38): why the manager approves the price first (`special_price` only)
    reason: Literal["below_minimum", "no_catalogue_price"] | None = None
    required_role: Literal["sales", "manager", "md"]
    approver: StaffContact
    escalate_to: StaffContact | None
    due_at: datetime  # escalation time, counted in 08:00-22:00 alert hours (the timer pauses outside)
    quote_number: str
    total_display: str  # e.g. "AED 11,390.20" for the alert text
    # §16 reminders before the escalation (WhatsApp at 30 min, alert call at 60 min), in alert hours
    remind_at: tuple[datetime, ...] = ()
    headline: str = ""  # 27 Dec: "Buyer agreed: finalize D-2026-00084", then the facts to act on
    detail: str = ""


class QuoteApproved(EventPayload):
    """An approval step finished. When `grant_ref` is set a buyer-facing quote is ready and automation
    sends it: after approval 1 (manager, commercial quote) and after approval 2 (MD, final quote).
    No grant means an internal step only (nothing goes to the buyer)."""

    approval_ref: uuid.UUID
    quote_ref: uuid.UUID
    quote_version_ref: uuid.UUID
    deal_ref: uuid.UUID
    contact_ref: uuid.UUID
    kind: Literal["commercial", "final"]
    grant_ref: uuid.UUID | None  # set whenever the quote goes to the buyer
    channel: BuyerChannel | None
    to_address: str | None  # from the contact record, never from the AI
    pdf_s3_key: str | None
    body: str | None
    subject: str | None
    content_sha256: str | None  # kx.core.identity.priced_content_sha256(body, pdf_sha)
    buyer_timezone: str | None = None
    buyer_country: str | None = None  # ISO-2: the regional WhatsApp number (§11.4)
    language: str | None = None
    # final quote only (§14.5, §17): the salesperson is alerted and the manager notified
    salesperson: StaffContact | None = None
    manager: StaffContact | None = None


class QuoteRejected(EventPayload):
    approval_ref: uuid.UUID
    quote_ref: uuid.UUID
    deal_ref: uuid.UUID
    reason: str


class QuoteCorrectionRequested(EventPayload):
    approval_ref: uuid.UUID
    quote_ref: uuid.UUID
    deal_ref: uuid.UUID
    note: str


class ApprovalOverdue(EventPayload):
    approval_ref: uuid.UUID
    deal_ref: uuid.UUID
    overdue_since: datetime
    escalate_to: StaffContact


class ChangeRequested(EventPayload):
    """§13 / D12: the buyer asked for something the AI may not decide. The salesperson is alerted at once
    and reminded like an approval (§13.5, §16): `remind_at`, then escalation to `escalate_to` at
    `escalate_at`. `sla_due_at` is the promise made to the buyer ("within 4 working hours")."""

    deal_ref: uuid.UUID
    deal_number: str = ""
    change_request_ref: uuid.UUID
    type: ChangeType
    assigned_to: StaffContact
    escalate_to: StaffContact | None = None
    sla_due_at: datetime
    remind_at: tuple[datetime, ...] = ()
    escalate_at: datetime | None = None
    alert_ref: uuid.UUID | None = None  # the reminder ladder's ref; a new one after a reassignment
    # 28 Dec (fix.md, decision 6): told at once too, without the reminders: the manager on a buyer's question
    notify: tuple[StaffContact, ...] = ()
    headline: str = ""  # 27 Dec: "Buyer's question on D-2026-00084", then the buyer's words and the facts
    detail: str = ""


class DealAssigned(EventPayload):
    """§9 / §17: a deal got (or changed) its salesperson, or the MD took it over / handed it back. Automation
    alerts `assigned_to` (WhatsApp + CRM) and notifies everyone in `notify`."""

    deal_ref: uuid.UUID
    deal_number: str = ""
    assigned_to: StaffContact
    previous: StaffContact | None = None
    notify: tuple[StaffContact, ...] = ()
    reason: Literal[
        "round_robin",
        "rule",
        "returning_customer",
        "backup",
        "manager",
        "reassigned",
        "takeover",
        "hand_back",
    ]


class SpecialPriceSet(EventPayload):
    """#156 (decided 4 Dec, Hamthan): the manager's (or MD's) special price goes to the buyer straight away,
    with no salesperson approval: the AI tells the buyer on their chat channel (WhatsApp, email, Telegram).
    The price is already one the AI may state (an approved round), so the price guard lets it through."""

    deal_ref: uuid.UUID
    unit_price: Decimal
    currency: str
    quantity: Decimal | None = None  # the quantity the offer is for (the issued quote's)
    # #362: what the price and the quantity count: units of this many pieces, or (1) `unit` itself, pcs or kg
    pieces_per_unit: int = 1
    unit: str = "pcs"


class ChangeRequestClosed(EventPayload):
    """The salesperson resolved the card (a new version was sent), answered it (#376: `answer`, which the AI
    passes on) or declined it with a reason the AI passes on politely (§13.4)."""

    deal_ref: uuid.UUID
    change_request_ref: uuid.UUID
    status: Literal["resolved", "declined"]
    decline_reason: str | None = None
    resolved_version_ref: uuid.UUID | None = None
    # #376 (26 Dec): what the buyer asked and the salesperson's answer; None when the salesperson told the
    # buyer already
    question: str | None = None
    answer: str | None = None
    # 28 Dec (fix.md 6, 15; decision 6): what kind of request it was (`price` too), exactly what was asked, in
    # words ("delivery to Murzuk, Qatar"), and whether `answer` only confirms what the AI had told the buyer
    type: str = ""
    what: str = ""
    confirmed: bool = False


class MessageReceived(EventPayload):
    message_ref: uuid.UUID  # automation.inbound_messages.id
    thread_ref: uuid.UUID
    channel: Literal["whatsapp", "email", "phone", "telegram"]
    from_address_hash: str  # recipient_hash; raw address stays in automation
    contact_ref: uuid.UUID | None
    deal_ref: uuid.UUID | None
    text: str
    media_s3_keys: tuple[str, ...] = ()
    received_at: datetime
    provider_message_id: str
    opted_out: bool = False  # §8 / §17: the address is already suppressed (no message sets it since #302)
    # §8.1 step 1 (rules first): a stop word inside a sentence -> the AI reads the meaning (step 6); since
    # #302 (16 Dec) the AI reads every wording itself and this is no longer set
    stop_in_sentence: bool = False
    # #302 (16 Dec): the message is exactly STOP or UNSUBSCRIBE (or the Arabic word): nothing stopped yet, the
    # AI asks the buyer once to confirm; only a yes stops (no answer is not a stop)
    stop_word: bool = False
    stop_language: str | None = None  # language of the matched stop word (confirmation language)
    profile_name: str | None = None  # §8.2: the WhatsApp profile name shown when the buyer replies
    voice_note: bool = False  # #106: `text` is the transcript of a voice note (no audio is kept)
    # M8: False = an email whose SPF/DKIM/DMARC did not pass. Stored and shown to staff flagged "sender not
    # verified"; the AI does not answer it, it never stops messages by rule and is not linked to a contact.
    sender_verified: bool = True
    # #145 (16 Dec): an email the spam filter filed as junk: stored and shown to staff (who are alerted),
    # never answered by the AI (it may be spam), never a stop by rule
    junk: bool = False
    # 4 Dec (Telegram deep link): the payload of "/start <payload>" when the buyer tapped the website's
    # t.me link; it joins this chat to the website buyer's contact and deal (signed, expiring, kx.core.signed)
    start_payload: str | None = None


ConsentScope = OptOutScope
StopSource = Literal["rule", "ai", "unsubscribe_link", "salesperson", "no_answer"]


class OptedOut(EventPayload):
    """§8.1: a stop. `scope="all"` is the full opt-out (badge, LOST proposed); a channel scope stops one
    channel only ("use email instead" -> whatsapp, "don't call me" -> phone). Raised by automation (rules,
    the unsubscribe link, the 24-hour no-answer timer) or by the CRM (the AI's tool, a salesperson)."""

    contact_ref: uuid.UUID | None
    deal_ref: uuid.UUID | None
    thread_ref: uuid.UUID | None = None
    address_hashes: tuple[str, ...] = ()  # every address to suppress (the CRM adds the contact's others)
    scope: ConsentScope
    source: StopSource
    channel: str  # where the buyer said it (whatsapp, email, web_chat, web_voice, crm)
    exact_words: str | None = None  # permanent log (§8.1 step 9)
    reason: str | None = None  # only a reason the buyer volunteered (step 4)
    language: str | None = None
    decided_by: str  # the rule id, or the AI model + prompt version, or the user
    at: datetime
    log_ref: uuid.UUID | None = None  # automation.opt_out_log id when automation already applied it
    origin: Literal["automation", "crm"] = "automation"  # the producer already applied its own side


class StopUnclear(EventPayload):
    """§8.1 step 6: an unclear stop. Follow-ups pause at once; `live` = the AI asked "should we stop
    messaging you?" (no answer by `answer_by` = opt-out); otherwise the salesperson reviews."""

    contact_ref: uuid.UUID | None
    deal_ref: uuid.UUID
    thread_ref: uuid.UUID | None = None
    live: bool
    exact_words: str
    asked_at: datetime
    answer_by: datetime | None = None


class StaffNotice(EventPayload):
    """A one-line notice to named staff (WhatsApp in alert hours, per their alert channels; CRM always)."""

    deal_ref: uuid.UUID | None
    notify: tuple[StaffContact, ...]
    text: str
    key: str  # idempotency: one notice per key
    detail: str = ""  # 27 Dec: the facts under the headline (email, Telegram and the CRM)
    card_ref: uuid.UUID | None = None  # 28 Dec (fix.md 9): the request the CRM notification opens


class RequirementSummary(EventPayload):
    """§6.5 / §8.2: the one-page Requirement Summary (no prices) to send to the buyer. On WhatsApp it is an
    approved template with a document header, and sending it is what confirms the number. 28 Dec (fix.md 46):
    the CRM fills in one address, on the channel the buyer chose."""

    deal_ref: uuid.UUID
    contact_ref: uuid.UUID
    deal_number: str
    pdf_s3_key: str
    caption: str  # "Hi Ahmed, here's the summary of what we discussed ..." (§8.2 step 2)
    summary_text: str = ""  # the middle of the caption: the WhatsApp template's second parameter
    buyer_name: str | None = None
    whatsapp: str | None = None
    email: str | None = None
    telegram: str | None = None  # the chat id
    language: str = "en"
    buyer_country: str | None = None
    # #299 (16 Dec): the "continue the chat" link, for the email (the WhatsApp template needs Meta's approval
    # for it first; on Telegram the buyer is in the chat already)
    continue_url: str | None = None


class PriceListChanged(EventPayload):
    """#131 (decided 3 Dec): a catalogue price changed (a tier added, edited or removed; a price-list import
    or the product workbook). The CRM expires every sent list-price quote whose price it outdated and drafts
    the re-quote. No `product_refs`: check every open quote."""

    product_refs: tuple[uuid.UUID, ...] = ()


class ProductPublished(EventPayload):
    """§7 / D22: a CMS product was published (or unpublished). The CRM upserts it by product code; prices,
    tiers, MOQ for quoting and the default delivery time are never taken from the CMS."""

    code: str
    cms_id: str
    name: str
    category_code: str | None = None
    category_name: str | None = None
    spec: dict[str, object] = {}
    published: bool = True
    custom_printing: bool | None = None
    # D61: what links the CRM's ERP items (its variants) to this website product: the reference buyers use
    # ("8325") or the editors' own match words, and the range (self = the retail packs)
    ref: str | None = None
    range: Literal["trade", "self"] | None = None
    match_words: list[str] = []


class ProductContentChanged(EventPayload):
    """18 Nov (client decision): the product workbook is the master for product details. After an upload is
    applied, the content of each product sent to the website is saved in the CMS **as a draft**; a manager
    previews and publishes it there. Descriptive fields only: this payload has no price, tier, minimum or cost
    field. `fields` holds only what the workbook set (a blank cell is not sent); `cleared` names fields the
    workbook cleared ("-")."""

    code: str
    name: str
    category_code: str | None = None
    category_name: str | None = None
    fields: dict[str, str | int | bool] = {}
    cleared: list[str] = []
    cms_product_id: str | None = None  # D61: the website product this CRM variant belongs to (ac-8325)


class ErpPackingsChanged(EventPayload):
    """4 Dec (the owner: "after the ERP import in the CRM the CMS is not updated"): the packings the ERP lists
    for one website product's sellable items (`1*1000 PCS`, `1*1.400 KG`), after an ERP import. The CMS puts
    them in the product's packing text as a DRAFT (a manager publishes it). Never a price, cost or stock."""

    cms_product_id: str
    packings: list[str]


class MessageTextChanged(EventPayload):
    """18 Nov: the English text of `key` (kx.core.texts) is now `english` (edit number `en_version`); the
    translation job writes the other languages from it. `english` is None after a reset to the built-in
    text."""

    key: str
    english: str | None
    en_version: int


class QuoteNotDelivered(EventPayload):
    """D32: a priced WhatsApp message was not delivered within the wait. Automation reports the exact content
    it sent (body, subject, PDF key, content hash) so the CRM can grant the same bytes on email.
    #382 (27 Dec): also a priced chat message (WhatsApp, Telegram) that never left; `why` says why (a closed
    WhatsApp window, no account for the channel, the provider's words)."""

    message_ref: uuid.UUID
    grant_ref: uuid.UUID
    deal_ref: uuid.UUID | None
    contact_ref: uuid.UUID | None
    kind: Literal["quote", "final_quote", "counter_offer"]
    status: str
    body: str | None
    subject: str | None
    pdf_s3_key: str | None
    content_sha256: str
    why: str | None = None  # None = it left, and was not delivered within the wait (D32)


class QuoteResendRequested(EventPayload):
    """D32: the CRM granted the same approved quote on email; automation sends it (nothing else reacts).
    #148 (16 Dec): also the copy a buyer asked for "here and by email" (`why` also_email). 27 Dec: also for a
    buyer who chose Telegram and opened our link after the approval (`why` telegram_linked)."""

    grant_ref: uuid.UUID
    deal_ref: uuid.UUID
    contact_ref: uuid.UUID
    kind: Literal["quote", "final_quote", "counter_offer"]
    channel: Literal["email", "telegram"]
    to_address: str
    body: str | None
    subject: str | None
    pdf_s3_key: str | None
    content_sha256: str
    buyer_timezone: str | None = None
    language: str | None = None
    why: Literal["not_delivered", "also_email", "telegram_linked"] = "not_delivered"


class ConversationSummaryUpdated(EventPayload):
    """§7A.2: the short AI summary shown at the top of the deal page."""

    deal_ref: uuid.UUID
    summary: str
    at: datetime


class MessageStatus(EventPayload):
    message_ref: uuid.UUID  # automation.outbound_messages.id
    status: Literal["queued", "sent", "delivered", "read", "failed", "bounced", "complained"]
    provider_message_id: str | None
    # "blocked:<reason>" / "cancelled:<reason>": our own gate stopped it; "not_sent:<detail>": the provider
    # refused it. Nothing left, so the CRM tells the salesperson (#382). "unknown:<why>": nobody knows whether
    # it arrived (D6). Anything else: the provider's words about a message that did leave
    error: str | None = None
    at: datetime
    # §8.2: which buyer and channel the status is about (phone status is read from WhatsApp signals)
    contact_ref: uuid.UUID | None = None
    deal_ref: uuid.UUID | None = None
    channel: str | None = None
    kind: str | None = None  # an OutboundKind, or "buyer_reminder": the reminder the buyer asked for (#378)


class PriceProposed(EventPayload):
    """Scraper found a new raw-material price; CRM stores it as a *proposed* material_rate."""

    observation_ref: uuid.UUID
    price_source_ref: uuid.UUID
    material_code: str
    price: Decimal
    currency: str
    unit: str
    observed_at: datetime
    source_url: str


class PriceStale(EventPayload):
    material_code: str
    days_since_approval: int
    level: Literal["warn", "block"]


class OrderStatusChanged(EventPayload):
    order_ref: uuid.UUID
    deal_ref: uuid.UUID
    contact_ref: uuid.UUID
    status: str
    note: str = ""
    # §15.3 / §17: the optional buyer WhatsApp update (client choice: notifications.order_status_to_buyer)
    notify_buyer: bool = False
    buyer_channel: BuyerChannel = "whatsapp"  # the buyer's chat: WhatsApp, or Telegram (#116)
    buyer_address: str | None = None
    order_number: str = ""
    language: str | None = None
    buyer_timezone: str | None = None


class DealWon(EventPayload):
    """§17 "Payment recorded / WON": manager and MD notified; the buyer gets a thank-you message."""

    deal_ref: uuid.UUID
    deal_number: str
    contact_ref: uuid.UUID
    notify: tuple[StaffContact, ...]
    salesperson_name: str | None = None
    buyer_channel: BuyerChannel | None = None
    buyer_address: str | None = None
    language: str | None = None
    buyer_timezone: str | None = None


class ContactAnonymised(EventPayload):
    contact_ref: uuid.UUID
    recipient_hashes: tuple[str, ...]  # automation/agents delete or blank their copies


class SettingsChanged(EventPayload):
    key: str
    changed_by: uuid.UUID | None


class LaneRiskAssessed(EventPayload):
    lane_ref: uuid.UUID
    risk_score: int
    buffer_pct: Decimal
    buffer_days: int
    summary: str


class KbContentPublished(EventPayload):
    collection: str
    doc_id: str
    locale: str
    url: str | None = None


class ContentPublished(EventPayload):
    """D54: one CMS document went live (or was taken down). The website re-renders the pages named here
    (Next.js `revalidateTag` / `revalidatePath`), so an editor's change shows within about a minute (§7)."""

    collection: str
    key: str
    version: int | None  # the published version; None after an unpublish
    operation: Literal["publish", "unpublish"]
    locales: list[str] = []
    tags: list[str] = []
    paths: list[str] = []


class AgentRunCompleted(EventPayload):
    run_ref: uuid.UUID
    graph: str
    deal_ref: uuid.UUID | None
    status: Literal["ok", "guard_blocked", "error", "handoff"]


PAYLOADS: dict[str, type[EventPayload]] = {
    ev.DEAL_QUALIFIED: DealQualified,
    ev.DEAL_STAGE_CHANGED: DealStageChanged,
    ev.DEAL_NEXT_ACTION_SET: DealNextActionSet,
    ev.DEAL_FOLLOWUPS_STOPPED: FollowUpsStopped,
    ev.NEGOTIATION_PAUSED: NegotiationPaused,
    ev.QUOTE_SUBMITTED: QuoteSubmitted,
    ev.QUOTE_APPROVED: QuoteApproved,
    ev.QUOTE_REJECTED: QuoteRejected,
    ev.QUOTE_CORRECTION_REQUESTED: QuoteCorrectionRequested,
    ev.APPROVAL_OVERDUE: ApprovalOverdue,
    ev.MESSAGE_RECEIVED: MessageReceived,
    ev.MESSAGE_STATUS: MessageStatus,
    ev.PRICE_PROPOSED: PriceProposed,
    ev.PRICE_STALE: PriceStale,
    ev.ORDER_STATUS_CHANGED: OrderStatusChanged,
    ev.CONTACT_ANONYMISED: ContactAnonymised,
    ev.SETTINGS_CHANGED: SettingsChanged,
    ev.LANE_RISK_ASSESSED: LaneRiskAssessed,
    ev.KB_CONTENT_PUBLISHED: KbContentPublished,
    ev.AGENT_RUN_COMPLETED: AgentRunCompleted,
    ev.CHANGE_REQUESTED: ChangeRequested,
    ev.CHANGE_REQUEST_CLOSED: ChangeRequestClosed,
    ev.SPECIAL_PRICE_SET: SpecialPriceSet,
    ev.DEAL_ASSIGNED: DealAssigned,
    ev.DEAL_WON: DealWon,
    ev.CONSENT_OPTED_OUT: OptedOut,
    ev.CONSENT_STOP_UNCLEAR: StopUnclear,
    ev.STAFF_NOTICE: StaffNotice,
    ev.STAFF_TELEGRAM_LINKED: StaffTelegramLinked,
    ev.DEAL_REQUIREMENT_SUMMARY: RequirementSummary,
    ev.CATALOGUE_PRODUCT_PUBLISHED: ProductPublished,
    ev.PRICE_LIST_CHANGED: PriceListChanged,
    ev.CATALOGUE_PRODUCT_CONTENT: ProductContentChanged,
    ev.ERP_PACKINGS_CHANGED: ErpPackingsChanged,
    ev.MESSAGE_TEXT_CHANGED: MessageTextChanged,
    ev.CONVERSATION_SUMMARY_UPDATED: ConversationSummaryUpdated,
    ev.QUOTE_NOT_DELIVERED: QuoteNotDelivered,
    ev.QUOTE_RESEND_REQUESTED: QuoteResendRequested,
    ev.CONTENT_PUBLISHED: ContentPublished,
    ev.MESSAGE_RECORDED: MessageRecorded,
    ev.DEAL_WINBACK_DUE: WinbackDue,
    ev.STAFF_REPLIED: StaffReplied,
}


def make_event(
    event_type: str,
    aggregate_type: str,
    aggregate_id: object,
    payload: EventPayload,
    correlation_id: uuid.UUID | None = None,
) -> ev.Event:
    """Build an Event, checking the payload model matches the event name."""
    expected = PAYLOADS[event_type]
    if not isinstance(payload, expected):
        raise TypeError(f"{event_type} needs {expected.__name__}, got {type(payload).__name__}")
    return ev.Event(
        event_type=event_type,
        aggregate_type=aggregate_type,
        aggregate_id=str(aggregate_id),
        correlation_id=correlation_id,
        payload=payload.model_dump(mode="json"),
    )


def parse_payload[T: EventPayload](event: ev.Event, model: type[T]) -> T:
    return model.model_validate(event.payload)
