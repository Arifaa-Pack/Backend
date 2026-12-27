"""19 Dec final live test (run 2, w02): two products in one chat must not lose the first product's order.

The buyer asked for the 650 ml container with its lid and the 3180 tray, then "please prepare the quotations";
the AI qualified the tray's order only and the container's order, complete in the CRM, stayed NEW. When a
quotation is requested, the buyer's other NEW orders go through the CRM's own qualification too.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from kx.agents.tools.service import _other_orders_too
from kx.core.contracts import DealStage, OtherDeal, QualifyResult
from kx.core.errors import RuleViolation


class _Gateway:
    def __init__(self, complete: set[str], refuse: set[str] = frozenset()) -> None:  # type: ignore[assignment]
        self.complete, self.refuse = complete, refuse
        self.ids: dict[uuid.UUID, str] = {}
        self.quoted: list[str] = []

    async def other_deal(self, deal_id: uuid.UUID, number: str) -> uuid.UUID:
        if number in self.refuse:
            raise RuleViolation("not one of this buyer's other open deals", reason="other_deal")
        oid = uuid.uuid4()
        self.ids[oid] = number
        return oid

    async def try_qualify(self, deal_id: uuid.UUID, actor: Any, accept_basic: bool = False) -> QualifyResult:
        number = self.ids[deal_id]
        if number in self.complete:
            return QualifyResult(qualified=True, missing_fields=(), level="full")
        return QualifyResult(qualified=False, missing_fields=("needed_by",))

    async def request_quote(self, deal_id: uuid.UUID, actor: Any) -> None:
        self.quoted.append(self.ids[deal_id])


def _ctx(gateway: _Gateway, *, past_opening: bool = True) -> Any:
    role = SimpleNamespace(role="lead_qualification")
    return SimpleNamespace(gateway=gateway, deal_id=uuid.uuid4(), spec=role, past_opening=past_opening)


def _other(number: str, stage: DealStage = DealStage.NEW) -> OtherDeal:
    return OtherDeal(number=number, stage=stage, products="650 ml container x 40,000 pcs")


@pytest.mark.asyncio
async def test_a_complete_other_order_gets_its_quotation_and_the_buyer_hears_its_reference() -> None:
    gw = _Gateway(complete={"D-2026-00066"})
    text = await _other_orders_too(_ctx(gw), (_other("D-2026-00066"),))
    assert gw.quoted == ["D-2026-00066"]
    assert "D-2026-00066" in text and "enquiry reference ID" in text
    # 27 Dec: in the first moments of a chat only the products are named
    text = await _other_orders_too(_ctx(gw, past_opening=False), (_other("D-2026-00066"),))
    assert "enquiry reference ID" not in text and "naming the products" in text


@pytest.mark.asyncio
async def test_an_incomplete_order_is_named_with_what_it_still_needs_and_never_quoted() -> None:
    gw = _Gateway(complete=set())
    text = await _other_orders_too(_ctx(gw), (_other("D-2026-00070"),))
    assert gw.quoted == []
    assert "D-2026-00070" in text and "needed by" in text


@pytest.mark.asyncio
async def test_orders_past_new_and_refusals_are_left_alone() -> None:
    gw = _Gateway(complete={"D-2026-00071"}, refuse={"D-2026-00072"})
    others = (_other("D-2026-00071", DealStage.QUOTATION), _other("D-2026-00072"))
    assert await _other_orders_too(_ctx(gw), others) == ""
    assert gw.quoted == []
