"""A detail of the buyer counts for all their enquiries, and they hear what became of each.

19 Dec, final live test (run 2, w02): the buyer asked for the 650 ml container with its lid and the 3180 tray,
then "please prepare the quotations"; only the tray's order went on and the container's order, complete in the
CRM, stayed NEW. 28 Dec (Hamthan, fix.md 45): the CRM moves every order of the buyer that a save completes, and
the answer to that save tells the AI about all of them.
"""

from __future__ import annotations

from typing import Any

from test_one_deal_per_product import _turn, ctx_for

from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, make_deal, tool_call
from kx.agents.tools.saved import what_it_started
from kx.core.contracts import DealStage, OtherDeal


def _other(number: str, *missing: str, stage: DealStage = DealStage.NEW) -> OtherDeal:
    return OtherDeal(number=number, stage=stage, products="650 ml container x 40 units", missing=missing)


async def _name_given(
    *others: OtherDeal, missing: tuple[str, ...] = ("contact_name",), replies: int = 5
) -> tuple[str, AgentContext]:
    """The buyer says their name; what the AI reads back."""
    deal = make_deal(DealStage.NEW, missing=missing).model_copy(update={"other_open_deals": others})
    save = tool_call("set_contact", {"contact": {"name": "Rohi"}})
    ctx, (told,) = await _turn(FakeCrmGateway(deal), save, "Thank you, Rohi.", replies=replies)
    return told, ctx


async def test_one_name_completes_both_orders_and_the_buyer_hears_both() -> None:
    told, ctx = await _name_given(_other("D-2026-00066", "contact_name"))
    assert "Everything needed is on file" in told and ctx.log.quote_requested
    assert "D-2026-00066 (650 ml container x 40 units)" in told and "enquiry reference ID" in told
    # 27 Dec: in the first moments of a chat only the products are named
    told, _ = await _name_given(_other("D-2026-00066", "contact_name"), replies=0)
    assert "naming the products" in told and "enquiry reference ID" not in told


async def test_only_the_other_order_is_complete() -> None:
    told, ctx = await _name_given(
        _other("D-2026-00066", "contact_name"), missing=("contact_name", "quantity")
    )
    assert "With this, the buyer's other enquiries are complete as well" in told and "D-2026-00066" in told
    assert "Everything needed is on file" not in told and ctx.deal.stage is DealStage.NEW


async def test_an_incomplete_order_is_named_with_what_it_still_needs() -> None:
    told, _ = await _name_given(_other("D-2026-00070", "contact_name", "needed_by"))
    assert "D-2026-00070 (650 ml container x 40 units): still needs the delivery date" in told
    assert "their quotations are being prepared too" not in told


async def test_orders_that_have_their_quotation_are_left_alone() -> None:
    told, _ = await _name_given(_other("D-2026-00071", stage=DealStage.QUOTATION))
    assert "Everything needed is on file" in told and "D-2026-00071" not in told


def test_an_old_enquiry_we_only_now_see_is_no_news() -> None:
    """A typed phone may show who the buyer is: their earlier enquiries appear, nothing happened to them."""
    before: Any = make_deal(DealStage.NEW, missing=("contact_name",))
    ctx = ctx_for(FakeCrmGateway(before))
    old = _other("D-2026-00012", stage=DealStage.QUALIFIED)
    ctx.deal = before.model_copy(update={"other_open_deals": (old,)})
    assert what_it_started(ctx, before, new_too=False) == "" and not ctx.log.quote_requested
    assert "D-2026-00012" in what_it_started(ctx, before)  # opened complete in this very save
