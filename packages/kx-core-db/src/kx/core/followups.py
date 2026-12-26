"""§16 buyer follow-ups: the fixed cadence, the weekly cap and the LOST delay (D62; questions 32, 97, 99).

Hamthan decided on 1 Dec that these are **constants in code**, not `.env` values and not CRM settings: a
developer changes them when Arifa asks. The CRM (scheduling, the LOST proposal) and automation (the weekly
cap, the job keys) both read them from here, so the two packages can never disagree.

Each follow-up has its own job key (`followup:<deal>:<reason>`): before 1 Dec one shared key meant every new
follow-up cancelled the one before, so only one was ever sent (#97, proven on live data).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Final, Literal, get_args

# Days after the quote is sent (or after the buyer's last message for the one fresh sequence, D63).
FOLLOWUP_DAYS: Final[tuple[int, ...]] = (2, 5, 10, 17, 24)
# Never more than this many proactive messages to one buyer in any rolling 7 days (#99).
MAX_PER_WEEK: Final = 2
# LOST is proposed this many days after the last follow-up (day 24 + 14 = day 38), never moved automatically.
LOST_AFTER_DAYS: Final = 14

CadenceReason = Literal["followup_d2", "followup_d5", "followup_d10", "followup_d17", "followup_d24"]
CADENCE_REASONS: Final[tuple[str, ...]] = get_args(CadenceReason)
FollowUpReason = Literal[
    "followup_d2", "followup_d5", "followup_d10", "followup_d17", "followup_d24", "reorder", "custom"
]
REASONS: Final[tuple[str, ...]] = get_args(FollowUpReason)

# The approved WhatsApp template behind each reason (each day has its own theme: questions on the quote, the
# expiry reminder, samples, a related product, a last check). Automation settings may override them.
DEFAULT_TEMPLATES: Final[dict[str, str]] = {
    "followup_d2": "followup_1",
    "followup_d5": "followup_2",
    "followup_d10": "followup_3",
    "followup_d17": "followup_4",
    "followup_d24": "followup_5",
    "reorder": "reorder_reminder",
    "custom": "followup_1",
    "quote_expiry": "quote_expiry_reminder",  # D64: the theme of the day-before-expiry follow-up
}


def reason_for_day(day: int) -> FollowUpReason:
    """`followup_d<day>` for a cadence day; anything else is a bug in the caller."""
    reason = f"followup_d{day}"
    if day not in FOLLOWUP_DAYS:
        raise ValueError(f"{day} is not a follow-up day {FOLLOWUP_DAYS}")
    return reason  # type: ignore[return-value]


def expiry_reminder_day(start: date, valid_until: date | None) -> int | None:
    """D64 (#100): the follow-up that reminds the buyer 2 days before the quote expires: the last cadence day
    on or before `valid_until - 2 days` (for a 7-day quote sent on day 0: day 5). None when no day fits."""
    if valid_until is None:
        return None
    last = valid_until - timedelta(days=2)
    fits = [d for d in FOLLOWUP_DAYS if start + timedelta(days=d) <= last]
    return fits[-1] if fits else None


def as_reason(reason: str) -> FollowUpReason:
    """A free reason (the AI's `schedule_follow_up` tool) maps to `custom`."""
    return reason if reason in REASONS else "custom"  # type: ignore[return-value]


def job_key(deal_ref: uuid.UUID, reason: str) -> str:
    """One pending job per deal AND reason: day 2 never cancels day 5 (#97). A re-sent quote replaces the
    same day of the old sequence."""
    return f"followup:{deal_ref}:{reason}"


def message_key(deal_ref: uuid.UUID, reason: str, due_at: datetime) -> str:
    """The idempotency key of the follow-up message itself: one per deal, reason and day."""
    return f"{job_key(deal_ref, reason)}:{due_at:%Y%m%d}"


def buyer_asked(idempotency_key: str) -> bool:
    """#378: the message is the reminder the buyer asked for ("call me on the 12th"), not our own sequence.
    Read from its key, so it holds for a stored message as well as for one still being sent."""
    parts = idempotency_key.split(":")
    return len(parts) == 4 and parts[0] == "followup" and parts[2] == "custom"


def job_prefix(deal_ref: uuid.UUID) -> str:
    """Cancels every follow-up of a deal. No trailing colon, so jobs written before 1 Dec under the old
    single key `followup:<deal>` are cancelled too (a UUID has a fixed length: no other deal matches)."""
    return f"followup:{deal_ref}"


def lost_proposal_due(last_sequence_start: datetime) -> datetime:
    """§16: no reply 14 days after the last follow-up (day 24) → the system proposes LOST (day 38), a task
    for the salesperson, never an automatic move."""
    return last_sequence_start + timedelta(days=FOLLOWUP_DAYS[-1] + LOST_AFTER_DAYS)
