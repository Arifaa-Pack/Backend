"""#87 / #117 (WP-D13): the spec guard, and model numbers are not claims.

A product specification (size, capacity, weight, thickness, dimension, packing) stands only when a tool result or
the visitor's own words contain it; otherwise the model answers again without it, and if it still states it the
sentence becomes "Our team will confirm." and a knowledge gap for the content team. Model numbers (AC-8325, 8325,
22) are never a specification or a production capacity, and no claims or spec block pauses the deal."""

from __future__ import annotations

import uuid
from dataclasses import replace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_graphs import _converse, ctx_for

from kx.agents.guard.claims import facts_of
from kx.agents.guard.claims import unsupported as unsupported_claims
from kx.agents.guard.specs import claims_in, unsupported, without_specs
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.agents.tools.site import _line
from kx.core.contracts import AiRole, DealStage, ManifestProduct


@pytest.mark.parametrize(
    ("text", "canon"),
    [
        ("1000 ml", ["1000ml"]),
        ("1,000ml", ["1000ml"]),
        ("500 cc", ["500ml"]),  # #92: cc = ml
        ("1 litre", ["1000ml"]),
        ("0.5 ltr", ["500ml"]),
        ("45 cm", ["450mm"]),
        ("450 mm", ["450mm"]),
        ("1.5 kg", ["1500g"]),
        ("1.500 KG", ["1500g"]),
        ("12 microns", ["12mic"]),
        ("250 gsm", ["250gsm"]),
        ("210 x 150 x 55 mm", ["210x150x55mm"]),
        ("21 x 15 cm", ["210x150mm"]),
        ("1 x 1000 pcs", ["1x1000pcs"]),
        ("1*1000 PCS", ["1x1000pcs"]),
        ("500 مل", ["500ml"]),
        ("30 سم", ["300mm"]),
    ],
)
def test_specifications_are_read_in_one_form(text: str, canon: list[str]) -> None:
    assert [c for _, c in claims_in(text)] == canon


@pytest.mark.parametrize(
    "text",
    [
        "the AC-8325 and the 8389 L",  # model numbers; a bare L is not litres
        "83120 L - ALU CONTAINER",
        "50,000 pcs a month",
        "AED 0.25 per piece",
        "10-14 working days",
        "2 x 3",
        "the 22 pot in size XS",
        "quote Q-2026-00012",
    ],
)
def test_model_numbers_quantities_and_prices_are_not_specifications(text: str) -> None:
    assert claims_in(text) == []


def test_a_specification_the_tools_gave_or_the_visitor_said_stands() -> None:
    facts = facts_of(
        [
            HumanMessage("Do you have a 1 litre container?"),
            AIMessage(content="", tool_calls=[{"name": "find_products", "args": {}, "id": "1"}]),
            ToolMessage(
                "ac-8325 | Aluminium Container & Lid | ref 8325 | containers | capacity 1000 ml; "
                "dimensions 210 x 150 x 55 mm",
                tool_call_id="1",
            ),
        ]
    )
    assert unsupported("Yes: the 8325 holds 1000 ml and measures 210 x 150 x 55 mm.", facts) == []
    assert unsupported("Yes, a 1 litre container: the 8325.", facts) == []  # the visitor's words (= 1000 ml)
    assert unsupported("It is 60 mm deep.", facts) == ["60 mm"]


def test_an_invented_size_becomes_our_team_will_confirm() -> None:
    reply = "The 8325 holds 1,200 ml. Would you like the lid too?"
    assert without_specs(reply, "", "en") == "Would you like the lid too? Our team will confirm."
    assert without_specs("سعتها 1200 مل.", "", "ar") == "سيؤكد فريقنا ذلك لك."


def test_a_model_number_after_manufacture_is_not_a_capacity() -> None:
    """#117 (live, 1 Dec): "we manufacture the AC-8325 ..." was blocked as a capacity and paused the deal."""
    assert unsupported_claims("We manufacture the AC-8325 container in Ajman.", "") == []
    refs = frozenset({"8325", "83120", "22"})
    assert (
        unsupported_claims("We manufacture the 8325 and the 83120 in our own factory.", "", refs=refs) == []
    )
    assert unsupported_claims("We produce the 22 pot for hotels.", "", refs=refs) == []
    assert unsupported_claims("We produce 8325 containers a day.", "", refs=refs) != []  # a quantity: checked
    assert unsupported_claims("Our capacity is 5,000,000 pieces a month.", "", refs=refs) != []


def test_find_products_returns_the_approved_specifications() -> None:
    """#87: the AI may state only specifications a tool returned: find_products carries the CMS specs (#88)."""
    p = ManifestProduct(
        id="ac-8325",
        ref="8325",
        family="containers",
        name="Aluminium Container & Lid",
        specs={"capacity": "1000 ml", "dimensions": "210 x 150 x 55 mm", "material": "aluminium"},
    )
    line = _line(p)
    assert (
        "capacity 1000 ml" in line and "dimensions 210 x 150 x 55 mm" in line and "material aluminium" in line
    )
    assert unsupported("The 8325 holds 1000 ml.", line.lower()) == []


class _Gaps:
    def __init__(self) -> None:
        self.questions: list[str] = []

    async def record_gap(self, question: str, language: str, conversation_id: uuid.UUID | None) -> None:
        self.questions.append(question)


async def test_an_invented_capacity_is_asked_again_then_replaced_without_pausing() -> None:
    deal = make_deal(DealStage.NEW)
    gw = FakeCrmGateway(deal)
    gaps = _Gaps()
    ctx = replace(ctx_for(deal, AiRole.COMMUNICATION, gw), knowledge=gaps)  # type: ignore[arg-type]
    model = ScriptedChatModel(script=["The 8325 holds 1,200 ml.", "It holds 1,200 ml, certainly."])
    reply = await _converse(model, ctx, "what does the 8325 hold?")
    assert reply == "Our team will confirm."
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("citation", "blocked")]
    assert ctx.log.guard_events[0].detail == {"spec": ["1,200 ml"]}
    assert gaps.questions == ["what does the 8325 hold?"]  # #87: the content team adds the spec
    assert not ctx.log.handoff and not any(c[0] == "pause_ai" for c in gw.calls)  # #117: never pauses


async def test_a_spec_free_second_answer_is_kept() -> None:
    deal = make_deal(DealStage.NEW)
    ctx = ctx_for(deal, AiRole.COMMUNICATION, FakeCrmGateway(deal))
    model = ScriptedChatModel(
        script=["The 8325 holds 1,200 ml.", "Our team will confirm the exact capacity of the 8325 for you."]
    )
    reply = await _converse(model, ctx, "what does the 8325 hold?")
    assert reply == "Our team will confirm the exact capacity of the 8325 for you."
    assert [(g.guard, g.action) for g in ctx.log.guard_events] == [("citation", "rewritten")]
    notes: Any = model.calls[1][0].content
    assert "product size, capacity" in str(notes)
