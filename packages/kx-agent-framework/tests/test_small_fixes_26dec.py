"""26 Dec (#380, Hamthan: the small fixes): the AI never picks a product for the buyer, one bad detail never
costs the others, the first name stays on record, a stop carries no Telegram link, and hidden characters never
reach the model."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext, ToolCallRecord
from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.service import AgentService
from kx.agents.site.models import SiteContext
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.choice import ProductChoice, only_chosen
from kx.core.contracts import AiRole, ContactOutcome, ContactPatch, DealStage, RequirementPatch

REG = AgentRegistry()
THREE = AIMessage("We have the 83120, the 83185 and the 83190. Which one do you need?")
PICKED = RequirementPatch(product_sku="83120-01", product_text="83120 container", unit="pcs")


def _gateway(stage: DealStage = DealStage.NEW, **deal: Any) -> FakeCrmGateway:
    return FakeCrmGateway(make_deal(stage).model_copy(update={"requirements": (), **deal}))


def _ctx(gw: FakeCrmGateway, *, channel: str = "whatsapp", **more: Any) -> AgentContext:
    return AgentContext(
        deal=gw.deal,
        spec=REG.get(AiRole.LEAD_QUALIFICATION),
        channel=channel,  # type: ignore[arg-type]
        language="en",
        gateway=gw,
        prompts=DefaultPromptStore(),
        **more,
    )


async def _turn(gw: FakeCrmGateway, said: list[Any], tool: str, args: dict[str, Any]) -> str:
    model = ScriptedChatModel(script=[tool_call(tool, args), "Noted."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke({"messages": said}, context=_ctx(gw))
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    return told


# ---------------------------------------------------------------- choosing a product
async def test_the_ai_never_picks_one_of_the_products_it_offered() -> None:
    """Live test Q-04 (23 Dec): "999999999999 pieces" became 83120, the first of three we had offered."""
    gw = _gateway()
    said = [HumanMessage("I want containers"), THREE, HumanMessage("999999999999 pieces")]
    args = PICKED.model_dump(mode="json", exclude_none=True) | {"quantity": 999999999999}
    told = await _turn(gw, said, "update_requirement", {"requirement": args})
    (patch,) = [p for name, p in gw.calls if name == "update_requirement"]
    assert patch.product_sku is None and patch.product_text is None and patch.quantity == 999999999999
    assert "NOT saved: the buyer has not chosen it" in told and "ask which one" in told


@pytest.mark.parametrize(
    ("said", "site"),
    [
        (["the 83120, 20 units"], None),  # its number
        (["٨٣١٢٠ من فضلك"], None),  # also in Arabic digits
        (["20 units of this one"], SiteContext(page="products", product_id="ac-83120")),
        (["a quote for my list"], SiteContext(page="contact", enquiry_list=["ac-83120"])),
    ],
)
async def test_a_product_the_buyer_named_or_has_on_the_screen_is_theirs(
    said: list[str], site: SiteContext | None
) -> None:
    messages = [HumanMessage("containers?"), THREE, *(HumanMessage(s) for s in said)]
    kept, asks = await only_chosen(_ctx(_gateway(), site=site), PICKED, {"messages": messages})
    assert kept == PICKED and asks is None


async def test_the_only_one_we_offered_is_chosen_with_a_yes() -> None:
    offer = AIMessage("Our 83120 container fits: 1 unit is 400 pcs, from 1,000 pcs. How many units?")
    messages = [HumanMessage("a big container"), offer, HumanMessage("yes, 5")]
    assert await only_chosen(_ctx(_gateway()), PICKED, {"messages": messages}) == (PICKED, None)


@pytest.mark.parametrize(("answer", "saved"), [(True, True), (False, False)])
async def test_a_choice_in_words_is_read_by_the_ai(answer: bool, saved: bool) -> None:
    """ "The first one" chooses, "for biryani" does not: no word list decides (#301)."""
    reader = ModelSet(ScriptedChatModel(script=[ProductChoice(chosen=answer)]))
    messages = [
        HumanMessage("containers?"),
        THREE,
        HumanMessage("the first one" if answer else "for biryani"),
    ]
    kept, asks = await only_chosen(_ctx(_gateway(), specialist_model=reader), PICKED, {"messages": messages})
    assert (kept.product_sku is not None) is saved and (asks is None) is saved


async def test_words_of_the_buyers_own_are_kept_without_the_item() -> None:
    patch = RequirementPatch(product_sku="83185-01", product_text="big container")
    reader = ModelSet(ScriptedChatModel(script=[ProductChoice(chosen=False)]))
    kept, asks = await only_chosen(
        _ctx(_gateway(), specialist_model=reader),
        patch,
        {"messages": [HumanMessage("I need a big container for rice")]},
    )
    assert (kept.product_sku, kept.product_text) == (None, "big container") and asks is not None


# ---------------------------------------------------------------- the buyer's details
async def test_a_bad_number_never_costs_the_other_details() -> None:
    gw = _gateway()
    told = await _turn(
        gw,
        [HumanMessage("Ali, +971 123, ali@buyer.ae")],
        "set_contact",
        {"contact": {"name": "Ali", "phone": "+971 123", "email": "ali@buyer.ae"}},
    )
    (patch,) = [p for name, p in gw.calls if name == "set_contact"]
    assert (patch.name, patch.phone, patch.email) == ("Ali", None, "ali@buyer.ae")
    assert "+971 123 was NOT saved" in told and "too short" in told and "Ask once" in told
    gw.calls.clear()
    told = await _turn(gw, [HumanMessage("+971 123")], "set_contact", {"contact": {"phone": "+971 123"}})
    assert told.startswith("not saved.") and not [c for c in gw.calls if c[0] == "set_contact"]


async def test_a_saved_number_gets_a_short_thank_you() -> None:
    args = {"contact": {"phone": "+971501234567"}}
    told = await _turn(_gateway(), [HumanMessage("+971501234567")], "set_contact", args)
    assert "Thank them for the number" in told


async def test_another_name_is_called_but_not_kept() -> None:
    gw = _gateway()
    gw.outcome = ContactOutcome(name_kept=True)
    told = await _turn(gw, [HumanMessage("I'm Ali")], "set_contact", {"contact": {"name": "Ali"}})
    assert "The name is not changed" in told and "Call them Ali" in told


def test_the_tools_say_what_is_not_the_buyers_own() -> None:
    from kx.agents.tools.service import set_contact

    assert "someone else" in set_contact.description and "raise_change_request" in set_contact.description
    fields = ContactPatch.model_json_schema()["properties"]
    assert (
        "no consent" in fields["whatsapp"]["description"]
        and "wrong" in fields["name_corrected"]["description"]
    )


# ---------------------------------------------------------------- a stop, and hidden characters
@pytest.mark.parametrize("stopped", [False, True])
async def test_the_answer_to_a_stop_carries_no_telegram_link(stopped: bool) -> None:
    gw = _gateway()
    ctx = _ctx(gw, channel="web_chat", channel_links=ChannelLinks(secret="s" * 32, telegram_bot="ArifaBot"))
    if stopped:
        ctx.log.tool_calls.append(ToolCallRecord("record_stop", {}, "ok", "noted", 1))
    reply = "On Telegram, send /stop; in our emails, use the unsubscribe link."
    svc = AgentService(databases=None, gateway=gw, models=ModelRouter.static(ScriptedChatModel(script=[])))  # type: ignore[arg-type]
    said = await svc._with_promised_link(ctx, reply)
    assert ("t.me/" in said) is not stopped


async def test_hidden_characters_never_reach_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=_gateway(),
        models=ModelRouter.static(ScriptedChatModel(script=[])),
    )
    seen: list[str] = []

    async def handle(turn: Any, deliver: Any) -> Any:
        seen.append(turn.text)
        raise RuntimeError("enough")

    from kx.agents.runtime.service import InboundTurn

    monkeypatch.setattr(svc, "_handle_turn", handle)
    turn = InboundTurn(
        channel="whatsapp",
        text="AC\u200b-1 please",
        deal_id=uuid.uuid4(),
        thread_key="whatsapp:1",
        trigger_event="message.received",
        trigger_event_id=uuid.uuid4(),
    )
    with pytest.raises(RuntimeError):
        await svc.handle_turn(turn)
    assert seen == ["AC-1 please"]
