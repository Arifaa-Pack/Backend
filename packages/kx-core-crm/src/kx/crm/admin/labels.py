"""BE-27 (19 Dec, the frontend list): a short screen label and the unit of each business setting, and a label
for each part of the settings that hold several values (business hours, terms).

Usability only: the keys, values and rules of the settings do not change (`_shared/settings.py` checks them).
A key that is not listed here keeps its description as its only text.
"""

from __future__ import annotations

from typing import Final

# key -> (label, unit or None)
SETTING_LABELS: Final[dict[str, tuple[str, str | None]]] = {
    "ai.assistant_name": ("AI assistant's name", None),
    "ai.max_concessions_default": ("Price steps the AI may offer per deal", "steps"),
    "approval.alert_hours": ("Hours for approval alerts", None),
    "approval.call_attempts": ("Calls to the approver before the next person", "calls"),
    "approval.call_gap_minutes": ("Time between approval calls", "minutes"),
    "approval.md_value_limit_aed": ("Quotes above this total also need the MD (empty: off)", "AED"),
    "approval.reminder_minutes": ("Approval reminders after", "minutes"),
    "approval.window_minutes": ("Time to approve before escalating", "minutes"),
    "assignment.rules": ("Deal assignment rules", None),
    "auth.account_lock_failures": ("Wrong sign-ins before the whole account is locked", "attempts"),
    "auth.lockout_minutes": ("Lock time after too many wrong sign-ins", "minutes"),
    "auth.max_failed_attempts": ("Wrong sign-ins from one PC before it is locked", "attempts"),
    "change_request.sla_working_hours": ("Time to answer a change request", "working hours"),
    "company.profile": ("Company details on quotations", None),
    "contact.hours": ("Hours we contact buyers", None),
    "features.delivery_calc": ("Delivery time calculator", "on / off"),
    "features.news_digest": ("News digest", "on / off"),
    "features.scraping": ("Lead search on the web", "on / off"),
    "followup.weekend_days_by_country": ("Weekend days per country (1 = Monday ... 7 = Sunday)", None),
    "grant.ttl_hours": ("How long an approved quotation may still be sent", "hours"),
    "negotiation.below_range_reply_minutes": ("Answer promised to a buyer below the price range", "minutes"),
    "negotiation.free_samples_allowed": ("Free samples allowed", "yes / no"),
    "negotiation.max_steps": (
        "Price moves per negotiation (6 at most, 0 = no discount)",
        "moves",
    ),
    "notifications.order_status_to_buyer": ("Tell the buyer each order step", "yes / no"),
    "optout.ask_reason": ("Ask the buyer why they stop", "yes / no"),
    "optout.live_minutes": ("A reply within this time counts as a live chat", "minutes"),
    "optout.unclear_answer_hours": ("Wait for an unclear stop answer", "hours"),
    "pricing.big_change_pct": ("Price-list change that needs a confirmation", "%"),
    "pricing.digest_time": ("Time of the daily price digest", "time (HH:MM)"),
    "pricing.mode": ("Pricing mode", None),
    "pricing.stale_block_days": ("Block quotes when material prices are older than", "days"),
    "pricing.stale_warn_days": ("Warn when material prices are older than", "days"),
    "quote.currency_by_country": ("Quotation currency per country", None),
    "quote.default_incoterm": ("Default delivery term (Incoterm)", None),
    "quote.extra_terms": ("Extra terms on quotations", None),
    "quote.payment_terms_text": ("Payment terms on quotations", None),
    "quote.validity_days": ("Quotation validity", "days"),
    "quote.vat_pct_domestic": ("VAT inside the UAE", "%"),
    "quote.vat_pct_export": ("VAT on exports", "%"),
    "reports.daily_time": ("Time of the daily report", "time (HH:MM)"),
    "reports.recipients": ("Who receives the reports", None),
    "reports.weekly_day": ("Day of the weekly report (1 = Monday ... 7 = Sunday)", "weekday"),
    "reports.weekly_time": ("Time of the weekly report", "time (HH:MM)"),
    "retention.lost_lead_months": ("Anonymise lost leads after (0: never)", "months"),
    "retention.open_lead_chat_months": (
        "Delete open leads' chats after the last contact (0: never)",
        "months",
    ),
    "retention.won_customer_years": ("Keep won customers' records for (0: no limit)", "years"),
    "takeover.ai_fallback_hours": (
        "No staff reply on a taken-over chat: AI holding line after",
        "working hours",
    ),
    "winback.enabled": ("Win-back message after a lost deal", "on / off"),
    "winback.template": ("WhatsApp template of the win-back message", None),
}

# key -> {part: label}: the settings that hold several values
SETTING_PARTS: Final[dict[str, dict[str, str]]] = {
    "approval.alert_hours": {"start": "From", "end": "To", "tz": "Time zone"},
    "contact.hours": {"start": "From", "end": "To"},
    "quote.extra_terms": {"en": "English", "ar": "Arabic"},
}
