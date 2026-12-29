"""Pure business rules (no I/O). Services call these; unit tests pin them down.

Kept separate from the services so a rule reads as one table or one function a reviewer can check
against the signed requirements, without wading through SQL.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, Literal, get_args
from zoneinfo import ZoneInfo

from kx.core import followups
from kx.core.contracts import CounterVerdict, CounterVerdictKind, DealStage
from kx.core.errors import RuleViolation

S = DealStage

# Allowed stage moves (#319, 16 Dec: the automatic flow). LOST is reachable from every open stage; WON and
# LOST are terminal (a returning buyer gets a new deal). The one backward move: a buyer reopening talks
# before closing (READY_TO_CLOSE -> NEGOTIATION). #327: a revised quote keeps the deal in NEGOTIATION (with
# the "Quotation in progress" badge) instead of going back to QUOTATION. #321: no PAYMENT stage.
TRANSITIONS: Final[Mapping[DealStage, frozenset[DealStage]]] = {
    S.NEW: frozenset({S.QUALIFIED, S.LOST}),
    S.QUALIFIED: frozenset({S.QUOTATION, S.LOST}),
    S.QUOTATION: frozenset({S.NEGOTIATION, S.READY_TO_CLOSE, S.LOST}),
    S.NEGOTIATION: frozenset({S.READY_TO_CLOSE, S.LOST}),
    S.READY_TO_CLOSE: frozenset({S.NEGOTIATION, S.WON, S.LOST}),
    S.WON: frozenset(),
    S.LOST: frozenset(),
}
OPEN_STAGES: Final = frozenset(s for s, nxt in TRANSITIONS.items() if nxt)
CLOSED_AS_LOST: Final = "deal closed as LOST"  # why the open requests of a lost deal are declined
QUOTABLE_STAGES: Final = frozenset({S.QUALIFIED, S.QUOTATION, S.NEGOTIATION})

# §15.4: price, delivery time, specification not available, chose a competitor, no response, budget,
# duplicate, other (the first five keep their 4 Nov codes); §8.1 step 8 adds *Opted out*
LostReason = Literal[
    "price_too_high",
    "delivery_not_suitable",
    "bought_competitor",
    "product_unavailable",
    "no_response_postponed",
    "budget",
    "duplicate",
    "other",
    "opted_out",
]
LOST_REASONS: Final[frozenset[str]] = frozenset(get_args(LostReason))


@dataclass(frozen=True, slots=True)
class StageFacts:
    """What the deal can prove when it changes stage (§5 stage rules, §7A.1). Every fact starts False, so a
    caller that forgets one is refused (fail closed): the stage button, the AI and the jobs all pass the same
    check, and nobody moves a deal to a stage it has not earned (WP-E28, 4 Dec)."""

    qualified: bool = False  # §8 (#103): at least the BASIC level (`qualification_level`)
    quote_sent: bool = False  # #319 / #198: a quote approved (Approval 1) AND sent to the buyer
    final_quote: bool = False  # #104 / #319: the latest version is the final quote, approved and sent


# What each stage needs (fact, refusal). Every stage a deal can move to has a gate here; LOST is gated by
# its reason (below). A test pins that no stage is ever added to TRANSITIONS without one.
STAGE_GATES: Final[Mapping[DealStage, tuple[str, str]]] = {
    S.QUALIFIED: (
        "qualified",
        "QUALIFIED needs the product and one way to reach the buyer (WhatsApp, email or Telegram) (§8)",
    ),
    S.QUOTATION: (
        "quote_sent",
        "QUOTATION needs the quote approved and sent to the buyer: until then the deal shows 'Quotation in "
        "progress' (#319, #320)",
    ),
    S.NEGOTIATION: ("quote_sent", "NEGOTIATION needs a quote approved and sent to the buyer first (#198)"),
    S.READY_TO_CLOSE: (
        "final_quote",
        "READY_TO_CLOSE needs the final quote approved (Approval 2) and sent to the buyer (#319)",
    ),
    S.WON: ("final_quote", "WON needs the final quote approved and sent (READY_TO_CLOSE)"),
}
NOTHING_PROVEN: Final = StageFacts()
# WON has its own action ("Mark WON" creates the order and may record the advance, #193), so the generic
# stage move never offers or makes it: it would skip that record.
OWN_ACTION_STAGES: Final = frozenset({S.WON})


def check_transition(
    current: DealStage,
    target: DealStage,
    facts: StageFacts = NOTHING_PROVEN,
    *,
    lost_reason: str | None = None,
) -> None:
    """Raise RuleViolation unless `current -> target` is on the stage map AND the deal proves what the target
    stage needs (`STAGE_GATES`). #104 (1 Dec): READY_TO_CLOSE only once Approval 2 approved the final quote;
    WP-E28 (4 Dec): the same for QUALIFIED, QUOTATION and NEGOTIATION; #319 (16 Dec): a quote counts only
    once it was sent."""
    if target not in TRANSITIONS[current]:
        raise RuleViolation(f"deal cannot move from {current} to {target}", current=current, target=target)
    if target is S.LOST:
        if lost_reason not in LOST_REASONS:
            raise RuleViolation(  # #312: what is missing and where to choose it
                "choose why the deal was lost (lost_reason) before moving it to LOST",
                reason="needs_lost_reason",
                allowed=sorted(LOST_REASONS),
            )
        return
    fact, refusal = STAGE_GATES[target]
    if not getattr(facts, fact):
        raise RuleViolation(refusal, reason=f"needs_{fact}", current=current, target=target)


def next_stages(current: DealStage, facts: StageFacts) -> list[DealStage]:
    """The moves the deal page may offer now (WP-E28): on the stage map, earned, and not one of the stages
    that have their own action. LOST is always offered on an open deal (the reason is asked on the move)."""
    out: list[DealStage] = []
    for target in sorted(TRANSITIONS[current], key=list(S).index):
        if target in OWN_ACTION_STAGES:
            continue
        if target is S.LOST or getattr(facts, STAGE_GATES[target][0]):
            out.append(target)
    return out


# ---------------------------------------------------------------- qualification
# what is missing before we can write where the buyer wants to hear from us: their choice, or its address
ChannelGap = Literal["preferred_channel", "whatsapp_number", "email_address"]


@dataclass(frozen=True, slots=True)
class QualificationFacts:
    """What the deal knows (D68; OPEN_QUESTIONS #103, decided 1 Dec, name rule 2 Dec; fix.md 45, 28 Dec).
    Every requirement line counts, not only the first."""

    has_product: bool  # some line names a product, even unclear
    lines_matched: bool  # every line is a catalogue item (the automatic quotation needs it)
    has_quantity: bool  # every line has a quantity
    has_contact_name: bool
    has_phone_or_email: bool
    channel_verified: bool = False  # the buyer wrote from it, or the Requirement Summary reached it (§8.2)
    has_needed_by: bool = False  # #319 (16 Dec): the delivery date
    has_place: bool = False  # fix.md 45: a city, or they collect it from our factory
    channel_gap: ChannelGap | None = "preferred_channel"  # fix.md 45; None = chosen, with its address
    for_a_person: bool = False  # fix.md 45: the AI reported that the rest will not come ("Pricing needed")


QualificationLevel = Literal["basic", "full"]

# every detail the automatic move waits for, as our staff read it (the "Pricing needed" task, the history)
DETAILS: Final[Mapping[str, str]] = {
    "product": "which product",
    "product_details": "the exact catalogue item",
    "quantity": "the quantity",
    "contact_name": "the buyer's name",
    "preferred_channel": "where to send it (WhatsApp, email or Telegram)",
    "whatsapp_number": "the WhatsApp number",
    "email_address": "the email address",
    "contact_phone_or_email": "a phone number or an email",
    "delivery_place": "the delivery place (a city, or that they collect it)",
    "needed_by": "the delivery date",
}


def missing_fields(facts: QualificationFacts) -> tuple[str, ...]:
    """What is still missing, in the order the AI asks for it. Empty: the system moves the deal to QUALIFIED
    by itself and the quotation is prepared (fix.md 45, 28 Dec, Hamthan). The name, the delivery place and the
    channel were optional before (#103, #319)."""
    out: list[str] = []
    if not facts.has_product:
        out.append("product")
    elif not facts.lines_matched:
        out.append("product_details")  # match each product to a catalogue item
    if not facts.has_quantity:
        out.append("quantity")
    if not facts.has_contact_name:
        out.append("contact_name")
    if facts.channel_gap is not None:
        out.append(facts.channel_gap)
    if not facts.has_phone_or_email and facts.channel_gap in (None, "preferred_channel"):
        out.append("contact_phone_or_email")  # else the number or address of their channel is asked for
    if not facts.has_place:
        out.append("delivery_place")
    if not facts.has_needed_by:
        out.append("needed_by")
    return tuple(out)


def in_words(details: Iterable[str]) -> str:
    """`missing_fields` as our staff read them: "the quantity, the delivery date"."""
    return ", ".join(DETAILS[d] for d in details)


def missing_for_a_person(facts: QualificationFacts) -> tuple[str, ...]:
    """The least a salesperson can price by hand and answer: a product, and a phone or an email."""
    out: list[str] = []
    if not facts.has_product:
        out.append("product")
    if not facts.has_phone_or_email:
        out.append("contact_phone_or_email")
    return tuple(out)


def missing_for_basic(facts: QualificationFacts) -> tuple[str, ...]:
    """WP-E28: what still keeps the deal below the BASIC level (what a person must add before moving it to
    QUALIFIED): the product, a channel, and the name while no channel is verified. Empty = BASIC reached.
    fix.md 45: a buyer who will not give their name is no reason to hold a deal the AI reported."""
    named = facts.has_contact_name or facts.channel_verified or facts.for_a_person
    return (*missing_for_a_person(facts), *(() if named else ("contact_name",)))


def qualification_level(facts: QualificationFacts) -> QualificationLevel | None:
    """#103: BASIC = `missing_for_basic` is empty: QUALIFIED for a manual quotation, by the judgement of a
    salesperson or on the AI's report (fix.md 45). FULL = besides, every line a catalogue item with its
    quantity, and (#319, 16 Dec) the delivery date: the automatic quotation. None = not yet."""
    if missing_for_basic(facts):
        return None
    if facts.for_a_person and missing_fields(facts):
        return "basic"  # a person prices it, with what is missing in front of them
    return "full" if facts.lines_matched and facts.has_quantity and facts.has_needed_by else "basic"


def lost_proposal_due(sent_at: datetime) -> datetime:
    """§16 / D62: no reply 14 days after the last follow-up (day 24) → LOST is proposed on day 38, a task for
    the salesperson, never a move. The days are constants in `kx.core.followups` (#99)."""
    return followups.lost_proposal_due(sent_at)


def next_working_day(at: datetime, weekend: frozenset[int], tz: str) -> datetime:
    """§16: a follow-up that falls on the buyer country's weekend moves to the next working day, same time
    (scenario 9: day 5 is a Saturday in Riyadh -> Sunday)."""
    if not weekend or len(weekend) >= 7:
        return at
    zone = ZoneInfo(tz)
    local = at.astimezone(zone)
    while local.isoweekday() in weekend:
        local = (local + timedelta(days=1)).replace(tzinfo=zone)
    return local.astimezone(at.tzinfo)


# ---------------------------------------------------------------- price staleness (T12)
Staleness = Literal["ok", "warn", "block"]


def staleness(last_approved_at: datetime | None, now: datetime, warn_days: int, block_days: int) -> Staleness:
    """Material prices not reviewed for `warn_days` warn the manager; after `block_days` no new quote
    may be built (enforced at quote time, not by a job flag, so a dead job can never unblock quotes)."""
    if last_approved_at is None:
        return "block"
    age = now - last_approved_at
    if age.total_seconds() >= block_days * 86_400:
        return "block"
    if age.total_seconds() >= warn_days * 86_400:
        return "warn"
    return "ok"


def days_since(at: datetime, now: datetime) -> int:
    return max((now - at).days, 0)


# ---------------------------------------------------------------- negotiation round mapping
RoundVerdict = Literal["within_range", "concession", "below_range", "exception", "accepted"]


def round_verdict(v: CounterVerdict) -> RoundVerdict:
    """Map an engine verdict to negotiation_rounds.verdict. A concession is any verdict that used one."""
    match v.kind:
        case CounterVerdictKind.NEEDS_MANAGER:
            return "below_range" if v.reason == "below_range" else "exception"
        case CounterVerdictKind.REQUOTE | CounterVerdictKind.CHANGE_REQUEST:
            return "exception"  # a human handles it: revised quote or change request (§12.2 rule 5, D12)
        case CounterVerdictKind.ACCEPT:
            return "accepted"
        case CounterVerdictKind.COUNTER if v.traded_for is not None:
            return "concession"
        case _:
            return "within_range"


PauseReason = Literal[
    "human_takeover",
    "below_range",
    "exception",
    "md_takeover",
    "opt_out",
    "handover",  # D13 / §14.6: final quote approved; the AI stops replying on the deal
    "concessions_exhausted",  # §12.2 rule 4: all steps used and the buyer still wants lower
]
PAUSE_REASONS: Final[frozenset[str]] = frozenset(get_args(PauseReason))


def pause_reason(reason: str) -> PauseReason:
    """Free-text pause reasons from agents map onto the DB's closed set ('exception' otherwise)."""
    return reason if reason in PAUSE_REASONS else "exception"  # type: ignore[return-value]
