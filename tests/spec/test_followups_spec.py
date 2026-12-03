"""D62 / WP-D1 (OPEN_QUESTIONS #32, #97, #99): the fixed follow-up cadence, its keys and the LOST delay."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.automation.outbound.contact_hours import cap_conflict
from kx.core import followups as f
from kx.core.event_payloads import DealNextActionSet

T0 = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


def test_the_cadence_hamthan_decided() -> None:
    assert f.FOLLOWUP_DAYS == (2, 5, 10, 17, 24)
    assert (f.MAX_PER_WEEK, f.LOST_AFTER_DAYS) == (2, 14)
    assert f.lost_proposal_due(T0) == T0 + timedelta(days=38)


def test_the_cadence_itself_never_breaks_the_weekly_cap() -> None:
    """Each day must fit the 2-in-7-days cap on its own, so the cap never delays a planned follow-up."""
    sent: list[datetime] = []
    for day in f.FOLLOWUP_DAYS:
        at = T0 + timedelta(days=day)
        assert cap_conflict(at, sent, f.MAX_PER_WEEK) is None, day
        sent.append(at)


def test_every_day_has_a_reason_and_its_own_template() -> None:
    reasons = [f.reason_for_day(d) for d in f.FOLLOWUP_DAYS]
    assert reasons == ["followup_d2", "followup_d5", "followup_d10", "followup_d17", "followup_d24"]
    templates = [f.DEFAULT_TEMPLATES[r] for r in reasons]
    assert templates == ["followup_1", "followup_2", "followup_3", "followup_4", "followup_5"]
    assert set(f.DEFAULT_TEMPLATES) == {*f.REASONS, "quote_expiry"}
    with pytest.raises(ValueError):
        f.reason_for_day(3)


def test_free_reasons_become_custom_and_the_event_accepts_every_reason() -> None:
    assert f.as_reason("call about samples") == "custom"
    for reason in f.REASONS:
        DealNextActionSet(
            deal_ref=uuid.uuid4(),
            contact_ref=uuid.uuid4(),
            due_at=T0,
            reason=f.as_reason(reason),
            buyer_timezone="UTC",
        )


@given(st.uuids(), st.uuids(), st.sampled_from(f.REASONS))
def test_keys_one_per_reason_and_the_prefix_never_reaches_another_deal(
    deal: uuid.UUID, other: uuid.UUID, reason: str
) -> None:
    key = f.job_key(deal, reason)
    assert key.startswith(f.job_prefix(deal))
    assert len({f.job_key(deal, r) for r in f.REASONS}) == len(f.REASONS)  # #97: no shared key
    if other != deal:
        assert not f.job_key(other, reason).startswith(f.job_prefix(deal))
    assert f"followup:{deal}".startswith(f.job_prefix(deal))  # the pre-1 Dec key is cancelled too


def test_the_expiry_reminder_is_the_last_follow_up_two_days_before_expiry() -> None:
    """D64 (#100): for a 7-day quote this is the day-5 follow-up; a 10-day quote's is day 5 too (day 8 is
    no follow-up day); a quote too short for one, or a fresh sequence started late, gets none."""
    from datetime import date

    sent = date(2026, 12, 7)
    assert f.expiry_reminder_day(sent, sent + timedelta(days=7)) == 5
    assert f.expiry_reminder_day(sent, sent + timedelta(days=10)) == 5
    assert f.expiry_reminder_day(sent, sent + timedelta(days=30)) == 24
    assert f.expiry_reminder_day(sent, sent + timedelta(days=3)) is None
    assert f.expiry_reminder_day(sent, None) is None
    assert f.DEFAULT_TEMPLATES["quote_expiry"] == "quote_expiry_reminder"
