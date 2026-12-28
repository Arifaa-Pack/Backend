"""4 Dec (the owner): the AI talks quantity in the item's ERP unit (1 unit = 1*1000 PCS), never "cartons of
1,000"; cartons are only the shipping packing, suggested by the AI and counted by the backend."""

from __future__ import annotations

import uuid
from decimal import Decimal

from langchain_core.messages import HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.site import describe_variants
from kx.core.contracts import AiRole, DealStage, VariantView

REG = AgentRegistry()


def _variant(packing: str, size: str, unit: str = "pcs") -> VariantView:
    return VariantView(
        sku="8325-01-ARF-1X1000-PCS",
        description="8325 ALUMINIUM CONTAINER",
        packing=packing,
        unit=unit,
        availability="in_stock",
        moq=5,  # #362: in units
        unit_size=Decimal(size),
    )


def test_a_pack_is_a_unit_never_a_carton() -> None:
    text = describe_variants((_variant("1*1000 PCS", "1000"),))
    assert "sold by the unit: 1 unit = 1*1000 PCS (1,000 pcs)" in text
    assert "minimum order 5 units (5,000 pcs)" in text
    assert "Never call a unit a carton" in text and "shipping_cartons" in text
    assert "sold by the kg" in describe_variants((_variant("KILO GRAM", "1", "kg"),))


async def test_the_backend_counts_the_cartons() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    ctx = AgentContext(
        deal=gw.deal,
        spec=REG.get(AiRole.LEAD_QUALIFICATION),
        channel="web_chat",
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
    )
    line = str(uuid.uuid4())
    model = ScriptedChatModel(
        script=[
            tool_call("shipping_cartons", {"requirement_id": line}),
            tool_call("shipping_cartons", {"requirement_id": line, "units_per_carton": 3}),
            "Seven cartons.",
        ]
    )
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("how is it packed?")]}, context=ctx
    )
    results = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    assert results[0].startswith("no carton size on file")
    # #284 (16 Dec): counted in units: 20 units at 3 units a carton = 7 cartons (rounded up)
    assert results[1].startswith("7 cartons of 3 units for 20 units (20,000 pieces) (suggested")


async def test_the_website_gives_a_telegram_link_that_names_this_deal() -> None:
    from kx.agents.runtime.links import ChannelLinks

    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    links = ChannelLinks("s3cret", "@ArifaPackbot")
    for channel, expect in (("web_chat", "https://t.me/ArifaPackbot?start="), ("whatsapp", "not available")):
        ctx = AgentContext(
            deal=gw.deal,
            spec=REG.get(AiRole.CONCIERGE),
            channel=channel,
            language="en",
            gateway=gw,
            prompts=DefaultPromptStore(),
            channel_links=links,
            link_asked=("name,contact",),  # 27 Dec: the details come first, asked for once
        )
        model = ScriptedChatModel(script=[tool_call("offer_telegram_link", {}), "Here you go."])
        out = await build_conversation_agent(ModelSet(model)).ainvoke(
            {"messages": [HumanMessage("telegram?")]}, context=ctx
        )
        result = next(str(m.content) for m in out["messages"] if isinstance(m, ToolMessage))
        assert expect in result
        if channel == "web_chat":
            token = result.split("start=")[1].split()[0]
            assert links.read(token) == gw.deal.deal_id


def test_the_ai_reads_quantities_from_the_context_and_says_units_with_pieces() -> None:
    """#331 (16 Dec, Hamthan): a quantity in figures or words is read from the conversation; when unclear the
    AI asks to clarify; it says "20 units (20,000 pcs)", never "20 units of 1,000 pieces"; #284: shipping
    cartons are counted in units."""
    import uuid as _uuid

    from kx.agents.runtime.middleware import _line_fact
    from kx.core.contracts import RequirementView

    rules = DefaultPromptStore().system_prompt(REG.get(AiRole.LEAD_QUALIFICATION), "en").text
    assert "in figures or in words" in rules and "ask one short question to clarify" in rules
    assert "20 units (20,000 pcs)" in rules
    line = RequirementView(
        requirement_id=_uuid.uuid4(),
        product_sku="8325-01-ARF-1X1000-PCS",
        product_text="8325 container",
        spec={},
        quantity=Decimal(20_000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city=None,
        needed_by=None,
        units=Decimal(20),
        unit_label="1*1000 PCS",
        cartons=1,
        carton_units=Decimal(20),
        carton_pcs=20_000,
        carton_plan="suggested",
    )
    fact = _line_fact(line)
    assert "qty 20 units (20,000 pcs), 1 unit = 1*1000 PCS" in fact and "units of" not in fact
    assert "Shipping: 1 cartons of 20 units (suggested)." in fact
