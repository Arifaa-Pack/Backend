"""26 Dec (Hamthan's picks): saving what the buyer wants.

#370 a corrected product stays on its enquiry; #371 several products named together are saved at once; #372
the AI repeats the CRM's figures instead of working them out; #373 a date that has passed never costs the rest;
#363 foil by weight is said in rolls and kg; #374 the buyer hears an "enquiry reference ID", never an order
number, and none before a product is saved (#367).
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.text import enquiry_reference
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts, line_figures
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.enquiries import refusal
from kx.core.contracts import AiRole, DealStage, OtherDeal, RequirementPatch, RequirementView
from kx.core.errors import RuleViolation

REG = AgentRegistry()


def _line(**fields: Any) -> RequirementView:
    blank: dict[str, Any] = {
        "requirement_id": uuid.uuid4(),
        "product_sku": None,
        "product_text": "8325 container",
        "spec": {},
        "quantity": None,
        "unit": "pcs",
        "application": None,
        "delivery_country": None,
        "delivery_city": None,
        "needed_by": None,
    }
    return RequirementView(**(blank | fields))


def _gateway(*lines: RequirementView, stage: DealStage = DealStage.NEW, **deal: Any) -> FakeCrmGateway:
    return FakeCrmGateway(make_deal(stage).model_copy(update={"requirements": lines, **deal}))


def _ctx(gw: FakeCrmGateway) -> AgentContext:
    return AgentContext(
        deal=gw.deal,
        spec=REG.get(AiRole.LEAD_QUALIFICATION),
        channel="web_chat",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )


async def _turn(gw: FakeCrmGateway, tool: str, args: dict[str, Any]) -> tuple[AgentContext, str]:
    ctx = _ctx(gw)
    model = ScriptedChatModel(script=[tool_call(tool, args), "Noted."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("the buyer's words")]}, context=ctx
    )
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    return ctx, told


# ---------------------------------------------------------------- #371
async def test_products_named_together_are_saved_at_once_each_on_its_own_enquiry() -> None:
    """Live tests H-01, H-04 (23 Dec): container and foil in one message; the foil waited, then was lost."""
    gw = _gateway()
    first = gw.deal.deal_id
    products = [
        {"product_text": "8325 container", "units": 5, "delivery_city": "Dubai"},
        {"product_text": "8325 lid", "units": 5, "same_deal": True},
        {"product_text": "cling film", "quantity": 50, "unit": "rolls", "delivery_city": "Dubai"},
        {"product_text": "foil 45 cm"},
    ]
    ctx, told = await _turn(gw, "save_products", {"products": products})
    assert [c[0] for c in gw.calls] == ["update_requirement"] * 2 + ["open_deal"] * 2
    assert [r.product_text for r in gw.deal.requirements] == ["8325 container", "8325 lid"]
    assert [d.requirements[0].product_text for d in gw.others.values()] == ["cling film", "foil 45 cm"]
    assert "- D-1001: 8325 container: 5 units" in told and "8325 lid: 5 units" in told
    assert "- D-NEW-1: cling film: 50 rolls" in told and "- D-NEW-2: foil 45 cm: no quantity yet" in told
    assert "No quantity yet for foil 45 cm" in told and "enquiry reference ID" in told
    assert ctx.deal_id == first and ctx.log.moved_to is None  # the chat stays where it was
    assert ctx.deal.requirements  # the next tool of this turn sees what was saved


async def test_one_refused_product_never_costs_the_others() -> None:
    gw = _gateway()
    gw.refuse_update = "past_date"
    products = [
        {"product_text": "8325 container", "units": 5, "needed_by": "2026-01-01"},
        {"product_text": "cling film", "quantity": 50, "unit": "rolls"},
    ]
    _, told = await _turn(gw, "save_products", {"products": products})
    assert gw.deal.requirements[0].units == 5 and gw.deal.requirements[0].needed_by is None
    assert "delivery date was not saved" in told and "- D-NEW-1: cling film: 50 rolls" in told


async def test_a_delivery_that_is_the_same_for_all_is_saved_on_every_open_enquiry() -> None:
    gw = _gateway(_line(units=Decimal(5), quantity=Decimal(5)))
    film = await gw.open_deal(gw.deal.deal_id, RequirementPatch(product_text="cling film"), AiRole.CONCIERGE)
    others = (
        OtherDeal(number="D-NEW-1", stage=DealStage.NEW, products="cling film"),
        OtherDeal(
            number="D-2026-00009", stage=DealStage.QUOTATION, products="8345 x 9"
        ),  # quoted: left alone
    )
    gw.deal = gw.deal.model_copy(update={"other_open_deals": others})
    line = str(gw.deal.requirements[0].requirement_id)
    args = {"requirement": {"requirement_id": line, "delivery_city": "Dubai"}, "all_enquiries": True}
    _, told = await _turn(gw, "update_requirement", args)
    assert gw.others[film].requirements[0].delivery_city == "Dubai"
    assert "Also saved on their other enquiries: D-NEW-1." in told and "D-2026-00009" not in told


# ---------------------------------------------------------------- #370
async def test_a_corrected_product_goes_to_the_crm_as_a_correction_of_its_line() -> None:
    """Live test P-13b: "actually 45 cm" opened a second order and left the first one open."""
    line = _line(product_text="foil 30 cm", quantity=Decimal(5))
    gw = _gateway(line)
    fix = {"requirement_id": str(line.requirement_id), "product_text": "foil 45 cm", "corrects": True}
    _, told = await _turn(gw, "update_requirement", {"requirement": fix})
    ((_, patch),) = gw.calls
    assert patch.corrects is True and patch.product_text == "foil 45 cm"
    assert told.startswith("saved. On file now: foil 45 cm: 5 pcs") and gw.others == {}


@pytest.mark.parametrize(
    ("reason", "says"),
    [("new_product", "corrects true"), ("quote_sent", "raise_change_request with type product")],
)
async def test_what_the_ai_does_when_the_crm_refuses_another_product(reason: str, says: str) -> None:
    gw = _gateway(_line())
    gw.refuse_update = reason
    _, told = await _turn(gw, "update_requirement", {"requirement": {"product_text": "cling film"}})
    assert told.startswith("not saved") and says in told


# ---------------------------------------------------------------- #372 / #373 / #363
@pytest.mark.parametrize(
    ("line", "said"),
    [
        ({"units": Decimal(3), "quantity": Decimal(1200)}, "3 units (1,200 pcs)"),
        ({"units": Decimal(1), "quantity": Decimal(1000)}, "1 unit (1,000 pcs)"),
        ({"units": Decimal(5), "quantity": Decimal("7.50"), "unit": "kg"}, "7.5 kg"),
        ({"quantity": Decimal(50), "unit": "rolls"}, "50 rolls"),
        ({}, ""),
    ],
)
def test_the_figures_the_ai_repeats(line: dict[str, Any], said: str) -> None:
    assert line_figures(_line(**line)) == said


async def test_a_part_unit_is_said_to_be_rounded_up() -> None:
    line = _line(product_sku="KFC8325", units=Decimal(2), quantity=Decimal(800), pieces_per_unit=400)
    gw = _gateway(line)

    async def rounding(deal_id: uuid.UUID, patch: RequirementPatch, actor: AiRole) -> None:
        whole = line.model_copy(update={"units": Decimal(3), "quantity": Decimal(1200)})
        gw.deal = gw.deal.model_copy(update={"requirements": (whole,)})

    gw.update_requirement = rounding  # type: ignore[method-assign]
    args = {"requirement": {"requirement_id": str(line.requirement_id), "quantity": 1100, "unit": "pcs"}}
    _, told = await _turn(gw, "update_requirement", args)
    assert "8325 container: 3 units (1,200 pcs)" in told and "rounded up" in told


@pytest.mark.parametrize(
    ("reason", "patch", "asks", "kept"),
    [
        ("past_date", {"units": 5, "needed_by": "2026-01-01"}, "which date they mean", Decimal(5)),
        (
            "carton_unknown",
            {"quantity": 3, "unit": "cartons", "delivery_city": "Dubai"},
            "units or pieces",
            None,
        ),
    ],
)
async def test_what_cannot_be_saved_is_asked_and_the_rest_is_saved(
    reason: str, patch: dict[str, Any], asks: str, kept: Decimal | None
) -> None:
    line = _line()
    gw = _gateway(line)
    gw.refuse_update = reason
    body = {"requirement_id": str(line.requirement_id), **patch}
    _, told = await _turn(gw, "update_requirement", {"requirement": body})
    saved = gw.deal.requirements[0]
    assert told.startswith("saved.") and asks in told
    assert (saved.units, saved.needed_by) == (kept, None)
    assert saved.delivery_city == patch.get("delivery_city")


@pytest.mark.parametrize(
    ("cartons", "extra", "asks"),
    [
        # live check 27 Dec: "5 cartons" of the 8325 (1 unit = 1*1000 PCS), which has no carton size on file
        (5, {"unit": "pcs", "pieces_per_unit": 1000}, "Ask once whether they mean 5 units (5,000 pcs)"),
        (2.5, {"unit": "pcs", "pieces_per_unit": 1000}, "Ask once how many units or pieces"),
        (4, {"unit": "kg", "pieces_per_unit": 1}, "Ask once how many kg they need"),
        (4, {}, "Ask once how many units or pieces"),
    ],
)
async def test_cartons_nobody_can_count_get_a_question_that_is_easy_to_answer(
    cartons: float, extra: dict[str, Any], asks: str
) -> None:
    line = _line()
    gw = _gateway(line)
    save = gw.update_requirement

    async def refused(deal_id: uuid.UUID, patch: RequirementPatch, actor: AiRole) -> None:
        if patch.quantity is not None:
            raise RuleViolation("no carton size", reason="carton_unknown", **extra)
        await save(deal_id, patch, actor)

    gw.update_requirement = refused  # type: ignore[method-assign]
    body = {"requirement_id": str(line.requirement_id), "quantity": cartons, "unit": "cartons"}
    ctx, told = await _turn(gw, "update_requirement", {"requirement": body | {"delivery_city": "Dubai"}})
    assert asks in told and "never guess what a carton holds" in told
    assert ctx.log.ask_again  # its question is not swapped for another one (#375)


async def test_when_nothing_else_was_said_nothing_is_saved() -> None:
    line = _line()
    gw = _gateway(line)
    gw.refuse_update = "past_date"
    body = {"requirement_id": str(line.requirement_id), "needed_by": "2026-01-01"}
    _, told = await _turn(gw, "update_requirement", {"requirement": body})
    assert told.startswith("not saved.") and "which date they mean" in told


# ---------------------------------------------------------------- #374 / #367
async def test_the_ai_always_knows_the_number_and_offers_it_only_with_a_product() -> None:
    """28 Dec (fix.md 27): "I don't see an enquiry with reference D-2026-00091", on that very enquiry."""
    empty, named = _gateway(), _gateway(_line())
    empty.deal = empty.deal.model_copy(update={"number": "D-2026-00091"})
    facts = deal_facts(_ctx(empty))
    assert "This enquiry's reference ID: D-2026-00091." in facts and "do not offer the number" in facts
    assert "in short (091 or 91), they mean this very enquiry" in facts  # "you have the 091 enquiry?"
    assert "save it at once with update_requirement in their own words" in facts
    assert "do not offer the number" not in deal_facts(_ctx(named))
    for gw in (empty, named):
        _, known = await _turn(gw, "get_deal_context", {})
        assert json.loads(known)["enquiry_reference_id"] == gw.deal.number
        assert "guest" not in json.loads(known)["contact"] and "records" not in json.loads(known)["contact"]


async def test_a_quantity_without_a_product_is_saved_with_the_product_they_named() -> None:
    """28 Dec (fix.md 47): "Quantity: 200 pcs" stood alone on 091; the pizza boxes were only in the chat."""
    told = refusal(RuleViolation("which product is this for?", reason="no_product"))
    assert told is not None and "save both together now" in told and "switch_deal" in told


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("Your order number is D-2026-00012.", "Your enquiry reference ID is D-2026-00012."),
        ("Order reference: D-2026-00012", "Enquiry reference ID: D-2026-00012"),
        ("your deal reference number D-1", "your enquiry reference ID D-1"),
        ("I've noted this on order D-2026-00012.", "I've noted this on enquiry D-2026-00012."),
        ("The order no. is D-1", "The enquiry reference ID is D-1"),
        ("رقم الطلب هو D-2026-00012", "رقم مرجع الاستفسار هو D-2026-00012"),
        ("رقم طلبك D-2026-00012", "رقم مرجع استفسارك D-2026-00012"),
        ("Please share your purchase order number.", "Please share your purchase order number."),
        ("In order to help, which size?", "In order to help, which size?"),
        ("Your order is confirmed.", "Your order is confirmed."),
        ("We number each carton in order.", "We number each carton in order."),
        ("Your enquiry reference ID is D-1.", "Your enquiry reference ID is D-1."),
    ],
)
def test_a_buyer_never_reads_order_number(written: str, read: str) -> None:
    assert enquiry_reference(written) == read
