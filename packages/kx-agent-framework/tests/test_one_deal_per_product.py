"""#115 (D6b, decided 1 Dec) in the agents: one deal per product.

open_new_deal opens a new deal for a new product and the turn moves to it; a second product the CRM refused
tells the AI what to do instead; switch_deal moves only to the buyer's other open deals; and the reply goes with
the deal the turn ended on, so the buyer's thread follows it.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.service import Deliver, _follow_moves
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, DealStage, OtherDeal, RequirementPatch, RequirementView

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()


def ctx_for(gw: FakeCrmGateway) -> AgentContext:
    return AgentContext(
        deal=gw.deal,
        spec=REG.get(AiRole.LEAD_QUALIFICATION),
        channel="whatsapp",
        language="en",
        gateway=gw,
        prompts=PROMPTS,
    )


async def _turn(gw: FakeCrmGateway, *script: Any, replies: int = 0) -> tuple[AgentContext, list[str]]:
    """One conversation turn with a scripted model; returns the context and what each tool answered.
    `replies`: how many the AI already wrote in this conversation."""
    ctx = ctx_for(gw)
    ctx.replies = replies
    model = ScriptedChatModel(script=list(script))
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("I also need cling film")]}, context=ctx
    )
    return ctx, [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]


def test_the_conversation_agents_have_the_deal_tools() -> None:
    tools = REG.get(AiRole.LEAD_QUALIFICATION).tools
    assert "open_new_deal" in tools and "switch_deal" in tools


async def test_a_new_product_opens_a_new_deal_and_the_turn_moves_to_it() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    first = gw.deal.deal_id
    film = {"product_text": "cling film", "quantity": 50, "unit": "rolls"}
    ctx, results = await _turn(gw, tool_call("open_new_deal", {"requirement": film}), "Noted.", replies=2)
    ((name, patch),) = gw.calls
    assert (name, patch.product_text) == ("open_deal", "cling film")
    assert ctx.log.moved_to is not None and ctx.log.moved_to != first
    assert ctx.deal_id == ctx.log.moved_to and ctx.deal.number == "D-NEW-1"
    assert results[0].startswith("opened enquiry D-NEW-1")  # 19 Dec: the buyer hears its number,
    assert "enquiry reference ID D-NEW-1" in results[0]  # #374 (26 Dec): never as an "order number"
    assert "cling film: 50 rolls (as the buyer said it)" in results[0]  # #372: what is on file, to be said


async def test_the_first_product_on_an_order_tells_the_ai_to_give_the_buyer_its_reference() -> None:
    """19 Dec (Hamthan): the buyer hears the number with its product once, when the enquiry gets its product
    (#374, 26 Dec: as "enquiry reference ID"); later saves give only what is on file now (#372). 27 Dec: not
    in the first moments of a chat, from our third reply on."""
    gw = FakeCrmGateway(make_deal(DealStage.NEW))  # no line names a product yet
    box = {"product_text": "8325 container", "units": 20}
    _, early = await _turn(gw, tool_call("update_requirement", {"requirement": box}), "Noted.")
    assert "Do not give an enquiry reference ID yet" in early[0] and gw.deal.number not in early[0]
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    _, results = await _turn(gw, tool_call("update_requirement", {"requirement": box}), "Noted.", replies=2)
    assert results[0].startswith("saved. On file now: 8325 container: 20 units")
    assert f"This is the buyer's enquiry {gw.deal.number}: tell them this enquiry reference ID" in results[0]
    line = RequirementView(
        requirement_id=uuid.uuid4(),
        product_sku=None,
        product_text="8325 container",
        spec={},
        quantity=Decimal(20000),
        unit="PCS",
        application=None,
        delivery_country=None,
        delivery_city=None,
        needed_by=None,
    )
    named = make_deal(DealStage.NEW).model_copy(update={"requirements": (line,)})  # already has its product
    _, again = await _turn(
        FakeCrmGateway(named), tool_call("update_requirement", {"requirement": box}), "Ok."
    )
    assert "enquiry reference ID" not in again[0] and again[0].startswith("saved. On file now: ")
    unchanged = make_deal(DealStage.NEW).model_copy(update={"requirements": (line,)})
    use = {"requirement_id": str(line.requirement_id), "application": "biryani"}
    _, quiet = await _turn(
        FakeCrmGateway(unchanged), tool_call("update_requirement", {"requirement": use}), "Ok."
    )
    assert quiet == ["saved."]  # no figure changed: none to repeat


def test_the_prompt_keeps_every_other_product_apart_and_names_the_enquiry_reference() -> None:
    prompt = PROMPTS.system_prompt(REG.get(AiRole.LEAD_QUALIFICATION), "en").text
    assert "even when the buyer asks to keep them together" in prompt
    assert "only the matching lid" in prompt and "enquiry reference ID" in prompt


async def test_a_separate_order_of_the_same_product_opens_its_own_deal() -> None:
    """#223 (16 Dec): the buyer says this is a separate order (another branch): the AI passes it, and the CRM
    opens a new deal even though the product already has one."""
    gw = FakeCrmGateway(make_deal(DealStage.QUOTATION))
    args = {"requirement": {"product_text": "8325 container"}, "separate_order": True}
    await _turn(gw, tool_call("open_new_deal", args), "Noted.")
    assert [c[0] for c in gw.calls if c[0].startswith("open_deal")] == ["open_deal_separate"]


async def test_a_second_product_the_crm_refused_tells_the_ai_what_to_do() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    gw.refuse_update = "new_product"
    ctx, results = await _turn(
        gw, tool_call("update_requirement", {"requirement": {"product_text": "cling film"}}), "Noted."
    )
    assert results[0].startswith("not saved") and "open_new_deal" in results[0] and "same_deal" in results[0]
    assert ctx.log.moved_to is None


async def test_switch_deal_moves_only_to_the_buyers_other_open_deals() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    other = await gw.open_deal(gw.deal.deal_id, RequirementPatch(product_text="cling film"), AiRole.CONCIERGE)
    ctx, results = await _turn(
        gw,
        tool_call("switch_deal", {"number": "D-NEW-1"}),
        tool_call("switch_deal", {"number": "D-2026-99999"}),
        "Sure.",
    )
    assert results[0] == "moved to enquiry D-NEW-1 (cling film); answer about it"
    assert results[1].startswith("not moved")
    assert ctx.log.moved_to == other and ctx.deal_id == other


async def test_the_reply_goes_with_the_deal_the_turn_moved_to() -> None:
    ctx = ctx_for(FakeCrmGateway(make_deal(DealStage.NEW)))
    sent: list[tuple[str, str]] = []

    async def deliver(body: str, language: str) -> None:
        sent.append(("first deal", body))

    def retarget(deal_id: uuid.UUID) -> Deliver:
        async def send(body: str, language: str) -> None:
            sent.append((str(deal_id), body))

        return send

    send = _follow_moves(ctx, deliver, retarget)
    assert send is not None
    await send("one", "en")
    moved = ctx.log.moved_to = uuid.uuid4()
    await send("two", "en")
    assert sent == [("first deal", "one"), (str(moved), "two")]
    assert _follow_moves(ctx, deliver, None) is deliver  # no retarget (a website turn): the reply as before


_WHEN: Any = {"requirement": {"product_text": "cling film", "needed_by": "2099-01-31"}}  # the last detail


async def test_the_save_that_completes_the_deal_moves_it_in_the_same_turn() -> None:
    """Live test 2 Dec (Claude): "please prepare the quotation" qualified the deal, but the turn still saw stage
    NEW and nothing happened until the buyer wrote again. 28 Dec (fix.md 45): deal 097 had everything and
    stayed in NEW, because the AI had to ask for the move; the last detail does it now."""
    gw = FakeCrmGateway(make_deal(DealStage.NEW, missing=("needed_by",)))
    ctx, (told,) = await _turn(gw, tool_call("update_requirement", _WHEN), "On its way.")
    assert ctx.deal.stage is DealStage.QUALIFIED and ctx.log.quote_requested
    assert "Everything needed is on file" in told and "Our team prepares and reviews the quotation" in told
    assert [name for name, _ in gw.calls] == ["update_requirement"]


def _with_contact(gw: FakeCrmGateway, **contact: Any) -> None:
    gw.deal = gw.deal.model_copy(update={"contact": gw.deal.contact.model_copy(update=contact)})


async def test_the_answer_says_the_one_channel_the_quotation_goes_to() -> None:
    """Live Telegram test, 3 Dec: the AI promised the quotation by email; the CRM sent it to Telegram only
    (one channel: the buyer's preferred one). The tool now names that channel; #148 (16 Dec): an email copy
    only through quote_by_email_too, never promised on the AI's own word."""

    async def told(**contact: Any) -> str:
        gw = FakeCrmGateway(make_deal(DealStage.NEW, missing=("needed_by",)))
        _with_contact(gw, **contact)
        return (await _turn(gw, tool_call("update_requirement", _WHEN), "On its way."))[1][0]

    here = await told(quote_channel="whatsapp")  # the CRM's answer; this turn is on WhatsApp
    assert "then it goes out here in this chat" in here and "call quote_by_email_too" in here
    # never the AI's own guess
    assert "then it goes out by email" in await told(quote_channel="email", preferred_channel="phone")
    assert "once we have a way to reach them" in await told(quote_channel=None)


async def test_a_consent_is_recorded_on_the_channel_the_buyer_said_yes_on() -> None:
    """Live Telegram test, 3 Dec: the AI wrote consent_via "web_chat" for a yes given on Telegram; the
    proof of consent (D59) now takes the conversation's channel, whatever the model passed."""
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    yes = {"contact": {"email": "buyer@example.com", "email_opt_in": True, "consent_via": "web_chat"}}
    await _turn(gw, tool_call("set_contact", yes), "Thanks.")
    ((_, patch),) = gw.calls
    assert patch.consent_via == "whatsapp" and patch.email_opt_in is True


async def test_unmatched_catalogue_items_are_ours_to_match_never_the_buyers() -> None:
    """Live test 2 Dec (Claude): product and quantity known, the exact item not matched (the 8325 has several
    items, all priced by the sales team); the AI asked the buyer for "a photo or a link". The answer to a save
    says to match the item from its codes, or to leave it to our salesperson with price_by_hand."""
    gw = FakeCrmGateway(make_deal(DealStage.NEW, missing=("product_details", "needed_by")))
    _, (told,) = await _turn(gw, tool_call("update_requirement", _WHEN), "Thank you.")
    assert "item code" in told and "call price_by_hand" in told
    assert "Never ask the buyer for a code, a photo or a link" in told


async def test_an_order_that_cannot_be_completed_is_reported_to_our_salesperson() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW, missing=("quantity", "needed_by")))
    report = tool_call("price_by_hand", {"why": "a custom print; does not want to say how many"})
    _, (told,) = await _turn(gw, report, "Thank you.")
    assert told.startswith("not passed on yet") and "which product" in told  # nobody could price nothing
    line = tool_call("update_requirement", {"requirement": {"product_text": "printed lunch box"}})
    ctx, (_, told) = await _turn(gw, line, report, "Our salesperson prepares it.")
    assert told.startswith("passed on: our salesperson prepares this quotation by hand")
    assert "the quantity, the delivery date" in told and "never press the buyer" in told
    assert ctx.deal.stage is DealStage.QUALIFIED and ctx.log.quote_requested


async def test_a_quotation_that_is_out_is_no_order_to_report() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.QUOTATION))
    _, (told,) = await _turn(gw, tool_call("price_by_hand", {"why": "wants it cheaper"}), "Let me ask.")
    assert "raise_change_request" in told and gw.calls == []


# ---------------------------------------------------------------- 4 Dec: the second product never replaces
async def test_a_product_on_another_deal_tells_the_ai_to_switch_there() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    gw.refuse_update = "other_deal"
    _, results = await _turn(
        gw, tool_call("update_requirement", {"requirement": {"product_text": "8325 container"}}), "Sure."
    )
    assert results[0].startswith("not saved") and "switch_deal" in results[0]


async def test_open_new_deal_for_a_product_already_on_this_deal_opens_nothing() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    first = gw.deal.deal_id

    async def same_deal(
        deal_id: uuid.UUID, first_line: RequirementPatch, actor: AiRole, *, separate_order: bool = False
    ) -> uuid.UUID:
        return deal_id

    gw.open_deal = same_deal  # type: ignore[method-assign]
    ctx, results = await _turn(
        gw, tool_call("open_new_deal", {"requirement": {"product_text": "8325 container"}}), "Noted."
    )
    assert results[0].startswith("not opened") and ctx.log.moved_to is None and ctx.deal_id == first


async def test_open_new_deal_for_a_product_with_its_own_deal_moves_there() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    film = await gw.open_deal(gw.deal.deal_id, RequirementPatch(product_text="cling film"), AiRole.CONCIERGE)
    number = gw.others[film].number
    gw.deal = gw.deal.model_copy(
        update={"other_open_deals": (OtherDeal(number=number, stage=DealStage.NEW, products="cling film"),)}
    )

    async def existing(
        deal_id: uuid.UUID, first_line: RequirementPatch, actor: AiRole, *, separate_order: bool = False
    ) -> uuid.UUID:
        return film

    gw.open_deal = existing  # type: ignore[method-assign]
    ctx, results = await _turn(
        gw, tool_call("open_new_deal", {"requirement": {"product_text": "cling film"}}), "Noted."
    )
    assert results[0].startswith(f"this product already has its own enquiry {number}")
    assert ctx.log.moved_to == film


def test_every_turn_shows_the_line_ids_and_the_buyers_other_deals() -> None:
    """4 Dec: the AI could only name a line (requirement_id) or see the other deals by calling
    get_deal_context; now both are in every turn's deal facts."""
    line = RequirementView(
        requirement_id=uuid.uuid4(),
        product_sku=None,
        product_text="8325 container",
        spec={},
        quantity=Decimal(20000),
        unit="PCS",
        application=None,
        delivery_country=None,
        delivery_city=None,
        needed_by=None,
    )
    other = OtherDeal(number="D-2026-00042", stage=DealStage.NEW, products="cling film x 50 rolls")
    gw = FakeCrmGateway(make_deal(DealStage.NEW).model_copy(update={"requirements": (line,)}))
    gw.deal = gw.deal.model_copy(update={"other_open_deals": (other,)})
    facts = deal_facts(ctx_for(gw))
    assert f"Requirement line {line.requirement_id}: 8325 container, qty 20,000 PCS" in facts
    assert "OTHER open enquiries" in facts and "D-2026-00042 (cling film x 50 rolls)" in facts


async def test_here_and_by_email_goes_through_the_crm() -> None:
    """#148 (16 Dec): "send it here and by email": the AI calls quote_by_email_too and may say what the CRM
    answered (the fake gateway answers on_approval: the email copy follows the approval)."""
    gw = FakeCrmGateway(make_deal(DealStage.QUOTATION))
    _, results = await _turn(gw, tool_call("quote_by_email_too", {}), "It will come by email too.")
    assert ("quote_by_email_too", None) in gw.calls
    assert results[0].startswith("Noted: once our team approves the quotation")


async def test_an_unconfirmed_email_is_never_promised_the_quotation() -> None:
    """#406 (27 Dec, Hamthan): "email always gets the double confirmation, after that we send"."""
    gw = FakeCrmGateway(make_deal(DealStage.QUOTATION))
    gw.email_copy = "unconfirmed"
    _, results = await _turn(gw, tool_call("quote_by_email_too", {}), "Once you confirm it, it goes there.")
    assert results[0].startswith("Not sent yet") and "do not ask it yourself" in results[0]
