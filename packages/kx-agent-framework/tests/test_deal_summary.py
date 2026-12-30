"""§7A.2 (D23): when the deal-page AI summary is (re)written."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from test_order_shown import turn

from kx.agents.memory.service import deal_summary_due
from kx.agents.runtime.service import waits_for_us
from kx.agents.testing import FakeCrmGateway, make_deal
from kx.core.contracts import DealStage


@pytest.mark.parametrize(
    ("turns", "handoff", "due"),
    [
        (1, False, False),  # the buyer's first message alone: nothing to summarise yet
        (2, False, True),  # after the first exchange
        (4, False, False),
        (6, False, True),  # then every third exchange
        (8, False, False),
        (12, False, True),
        (9, True, True),  # always at hand-over, when the salesperson opens the deal
        (1, True, False),
    ],
)
def test_summary_schedule(turns: int, handoff: bool, due: bool) -> None:
    assert deal_summary_due(turns, handoff=handoff) is due


@pytest.mark.parametrize(
    ("before", "now", "renewed"),
    [
        ({"agreement": "to_confirm"}, {"agreement": "locked"}, True),  # their final yes
        ({}, {"open_request": "change_request"}, True),
        ({"open_request": "change_request"}, {"open_request": "special_price"}, True),
        ({"stage": DealStage.NEW}, {"stage": DealStage.QUALIFIED}, True),  # a quotation to approve
        ({"open_request": "change_request"}, {"open_request": "change_request"}, False),  # each message on it
        ({"agreement": "locked"}, {"agreement": "locked"}, False),
        ({"open_request": "special_price"}, {}, False),
        ({}, {}, False),
    ],
)
async def test_the_note_is_new_when_our_team_has_something_to_do(
    before: dict[str, Any], now: dict[str, Any], renewed: bool
) -> None:
    """Lena (fourth live round): our salesperson opened the deal to approve 20 units; the note on it said 15."""
    start = make_deal(DealStage.NEGOTIATION)
    was, is_now = start.model_copy(update=before), start.model_copy(update=now)
    assert waits_for_us(was, is_now) is renewed
    assert not waits_for_us(was, is_now.model_copy(update={"deal_id": uuid.uuid4()}))  # another enquiry now

    svc, _ = turn(FakeCrmGateway(is_now))
    asked: list[bool] = []

    async def deal_summary(*_: Any, handoff: bool, **__: Any) -> None:
        asked.append(handoff)

    svc.turns.deal_summary = deal_summary  # type: ignore[method-assign, assignment]
    await svc._refresh_deal_summary(uuid.uuid4(), is_now.deal_id, force=False, before=was)
    await svc._refresh_deal_summary(uuid.uuid4(), is_now.deal_id, force=True)
    assert asked == [renewed, True]
