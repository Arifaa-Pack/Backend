"""WP-H12d (step 13, 16 Dec): the day-10 follow-up's reason line (#330), automation's part.

* The day-10 follow-up carries the AI's line as its template value; the other days carry none.
* Without a line (no writer, the AI says nothing, the writer fails) the fixed `buyer.followup_reason` goes.
* An approved template gets only as many values as its text has placeholders, each on one line: a day-10
  template registered before its reason variable still goes (Meta refuses extra values and line breaks).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from kx.automation._shared.settings import AutomationSettings
from kx.automation.followups.service import FollowUps
from kx.automation.outbound.service import template_values
from kx.core.event_payloads import DealNextActionSet
from kx.core.texts import TEXTS

FIXED = TEXTS.get("buyer.followup_reason", "en")


class Writer:
    def __init__(self, line: str | None = None, *, fail: bool = False) -> None:
        self.line, self.fail, self.asked = line, fail, []

    async def followup_line(self, deal_ref: uuid.UUID, language: str) -> str | None:
        self.asked.append((deal_ref, language))
        if self.fail:
            raise RuntimeError("model down")
        return self.line


def _action(reason: str = "followup_d10") -> DealNextActionSet:
    return DealNextActionSet(
        deal_ref=uuid.uuid4(),
        contact_ref=uuid.uuid4(),
        due_at=datetime.now(UTC),
        reason=reason,
        buyer_timezone="Asia/Dubai",
    )


def _followups(writer: Writer | None) -> FollowUps:
    return FollowUps(None, AutomationSettings(), None, writer=writer)  # type: ignore[arg-type]  # no send here


@pytest.mark.asyncio
async def test_the_day_10_line_is_the_ais_in_the_template_language_else_the_fixed_line() -> None:
    writer = Writer("Is the 750 ml jar still the size you need?")
    action = _action()
    assert await _followups(writer)._line(action) == "Is the 750 ml jar still the size you need?"
    assert writer.asked == [(action.deal_ref, "en")]

    assert await _followups(None)._line(_action()) == FIXED
    assert await _followups(Writer(None))._line(_action()) == FIXED
    assert await _followups(Writer(fail=True))._line(_action()) == FIXED


def test_a_template_gets_as_many_values_as_its_placeholders_each_on_one_line() -> None:
    body = "Hello {{1}}, following up on your quotation. {{2}} Reply here any time."
    assert template_values(body, ("Omar", "Did the size\nsuit you?", "extra")) == (
        "Omar",
        "Did the size suit you?",
    )
    assert template_values("Hello, following up on your quotation.", ("a line",)) == ()
    assert template_values("{{name}} and {{name}} again", ("Omar", "x")) == ("Omar",)
