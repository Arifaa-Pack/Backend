"""29 Dec, the last review of the AI's turn (fix.md): what a message says besides its main point is never lost, a
figure is judged for the line it was meant for, and a reply says nothing we cannot prove. The parts that need a
database are in `test_one_turn_at_a_time_db.py`."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal as D
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from test_quotation_changes import REG, ctx_for, names, quoted, quoted_two, say

from kx.agents.graphs.deal import BuyerAsk
from kx.agents.graphs.reading import settled
from kx.agents.guard.claims import facts_of, proof_of, unsupported
from kx.agents.guard.lids import lid_claims, without_lid_claims
from kx.agents.guard.promises import left_to_team, promised_answer, without_approval_claim
from kx.agents.guard.text import without_inner_notes
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.language import written_in
from kx.agents.roles.registry import ModelTier
from kx.agents.router.service import route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.next_step import questions_in
from kx.agents.runtime.questions import without_closing_question, without_repeats
from kx.agents.runtime.service import RECURSION_LIMIT, GraphRunner
from kx.agents.runtime.tidy import without_questions
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel
from kx.core.contracts import CounterVerdict, CounterVerdictKind
from kx.core.money import grouped
from kx.core.visible_text import pieces

PAYS = "Sara from our sales team will go through the payment details with you."


async def turn(
    gw: FakeCrmGateway, text: str, ask: BuyerAsk, *script: Any, history: tuple[BaseMessage, ...] = ()
) -> tuple[str, AgentContext, ScriptedChatModel]:
    """One message through both graphs: the reading is given, the fast model writes `script`."""
    fast = ScriptedChatModel(script=list(script))
    models = ModelRouter.static(fast)
    models._cache[ModelTier.SMART] = ModelSet(ScriptedChatModel(script=[ask]))
    ctx = ctx_for(gw)
    reply, _ = await GraphRunner(models, REG).run(
        route(gw.deal, channel="whatsapp"), ctx, text, list(history), {"recursion_limit": RECURSION_LIMIT}
    )
    return reply or "", ctx, fast


# ---------------------------------------------------------------------- payment beside something else
@pytest.mark.parametrize(
    ("text", "ask"),
    [
        (
            "Please stop messaging me, I can't pay an advance.",
            BuyerAsk(intent="stop", payment="I can't pay an advance"),
        ),
        (
            "I want the 8389 instead, and can we get 30 days credit?",
            BuyerAsk(
                intent="change",
                change_type="product",
                requested="the 8389 instead",
                payment="can we get 30 days credit?",
            ),
        ),
        (
            "Do you have a lid for it? And can we pay by LC?",
            BuyerAsk(intent="other", payment="can we pay by LC?"),
        ),
        ("有盖子吗？能用信用证付款吗？", BuyerAsk(intent="other", payment="能用信用证付款吗")),
    ],
)
async def test_the_payment_part_never_swallows_the_rest(text: str, ask: BuyerAsk) -> None:
    gw = FakeCrmGateway(quoted())
    reply, ctx, fast = await turn(gw, text, ask, "Here is my answer. Which size do you need?")
    assert reply == f"Here is my answer. {PAYS} Which size do you need?"
    assert "raise_change_request" in names(gw)  # the salesperson has the payment part
    assert PAYS in str(fast.calls[-1][0].content)  # the AI knows that it is said already
    assert ctx.log.passed_on is False  # what the AI leaves to our team besides it needs its own card


@pytest.mark.parametrize(
    ("text", "paid"),
    [
        ("Can we pay by LC?", "Can we pay by LC?"),
        ("Hi! What are your payment terms?", "payment terms"),
        ("能用信用证付款吗？", "能用信用证付款吗"),
    ],
)
async def test_a_message_about_payment_alone_gets_our_line_alone(text: str, paid: str) -> None:
    gw = FakeCrmGateway(quoted())
    reply, _, fast = await turn(gw, text, BuyerAsk(intent="other", payment=paid))
    assert reply == PAYS and fast.calls == []


# ---------------------------------------------------------------------- a price per piece, several lines
def _per_piece(line: int | None) -> BuyerAsk:
    number = None if line is None else D(line)
    return BuyerAsk(intent="counter", ask_unit_price=D("0.08"), price_per="piece", price_line=number)


@pytest.mark.parametrize(("line", "price"), [(1, D(80)), (2, D(32)), (None, D("0.08"))])
def test_a_price_per_piece_counts_the_pack_of_its_own_line(line: int | None, price: D) -> None:
    """ "0.08 per piece for the containers" (1,000 pcs a unit) reached the CRM as AED 0.08 a unit."""
    read = settled(_per_piece(line), "0.08 per piece", ctx_for(FakeCrmGateway(quoted_two())), ())
    assert read.ask.ask_unit_price == price


async def test_the_card_for_the_other_line_says_the_price_and_the_product() -> None:
    gw = FakeCrmGateway(quoted_two())
    before = [
        HumanMessage("can you do 0.08 per piece?"),
        AIMessage("Is that for the containers or for the lids?"),
    ]
    await say(gw, "the lids", _per_piece(2), history=before)
    (card,) = [c for c in gw.calls if c[0] == "raise_change_request"]
    assert "AED 32.00 per unit of 400 pcs for 8325 lid" in str(card)


# ---------------------------------------------------------------------- an order they confirmed
FIVE_MORE = BuyerAsk(
    intent="change", change_type="quantity", ask_quantity=D(105), quantity_in="unit", change_is_firm=True
)
SHALL_I = "Your order stands as you confirmed it. Shall I change it to 105 units?"


def test_a_yes_to_our_own_figure_is_a_clear_request() -> None:
    """ "5 more units please" -> "Shall I change it to 105 units?" -> "yes" -> the same question, for ever."""
    ctx = ctx_for(FakeCrmGateway(quoted(agreement="locked")))
    assert settled(FIVE_MORE, "5 more units please", ctx, ()).worked_out
    before = (HumanMessage("5 more units please"), AIMessage(SHALL_I))
    assert not settled(FIVE_MORE, "yes", ctx, before).worked_out
    priced = (AIMessage("Our price is AED 105.00 per unit."),)
    assert settled(FIVE_MORE, "5 more", ctx, priced).worked_out  # an amount is no quantity


async def test_a_price_on_a_confirmed_order_reaches_the_salesperson_with_its_quantity() -> None:
    """ "110 per unit for the 100 units" got "your order already says 100 units", and nobody heard of it."""
    gw = FakeCrmGateway(quoted(agreement="locked"))
    ask = BuyerAsk(intent="counter", ask_unit_price=D(110), price_per="unit", ask_quantity=D(100))
    said = await say(gw, "Can you do 110 per unit for the 100 units?", ask)
    assert "raise_change_request" in names(gw) and "evaluate_counter" not in names(gw)
    assert "confirmed" in said.reply and "110" not in said.reply


# ---------------------------------------------------------------------- a change beside a question
@pytest.mark.parametrize(
    ("text", "ask"),
    [
        (
            "Is VAT included? Make it 120 units please.",
            BuyerAsk(intent="question", ask_quantity=D(120), quantity_in="unit", change_is_firm=True),
        ),
        (
            "Did you send the final quotation already? We need the goods by 10 January 2027.",
            BuyerAsk(intent="question", needed_by=date(2027, 1, 10)),
        ),
        (
            "Thanks, please deliver to Al Ain",
            BuyerAsk(intent="closing", to_city="Al Ain", to_country="AE", change_is_firm=True),
        ),
    ],
)
def test_a_change_beside_a_question_is_a_change(text: str, ask: BuyerAsk) -> None:
    read = settled(ask, text, ctx_for(FakeCrmGateway(quoted())), ()).ask
    assert read.intent == "change"
    assert read.other_question == (text if ask.intent == "question" else None)  # it is answered as well


@pytest.mark.parametrize(
    "ask",
    [
        BuyerAsk(
            intent="question", ask_quantity=D(500), quantity_in="piece"
        ),  # "is it enough for 500 boxes?"
        BuyerAsk(intent="other", ask_quantity=D(500), change_is_firm=True),  # may be another product
        BuyerAsk(intent="question"),
    ],
)
def test_a_question_alone_changes_nothing(ask: BuyerAsk) -> None:
    read = settled(ask, "is that enough for 500 boxes?", ctx_for(FakeCrmGateway(quoted())), ()).ask
    assert read.intent == ask.intent


async def test_a_second_question_is_answered_too() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="question", other_question="do you have lids for it?")
    text = "Is VAT included? And do you have lids for it?"
    reply, _, fast = await turn(gw, text, ask, "The price is without VAT.", "Yes, the 8325 lid fits.")
    assert reply == "The price is without VAT. Yes, the 8325 lid fits." and len(fast.calls) == 2


async def test_one_question_is_answered_once() -> None:
    gw = FakeCrmGateway(quoted())
    ask = BuyerAsk(intent="question", other_question="is VAT included in the price?")
    reply, _, fast = await turn(gw, "And is VAT included in the price?", ask, "The price is without VAT.")
    assert reply == "The price is without VAT." and len(fast.calls) == 1
    assert "Do not answer their question" not in str(fast.calls[0][0].content)


# ---------------------------------------------------------------------- never quiet, never invented
async def test_an_empty_draft_is_no_silence() -> None:
    reply, _, _ = await turn(
        FakeCrmGateway(quoted()), "Is VAT included?", BuyerAsk(intent="question"), "", ""
    )
    assert reply.startswith("Let me check that for you.")


def test_an_expired_quotation_is_not_being_renewed_by_itself() -> None:
    told = deal_facts(ctx_for(FakeCrmGateway(quoted(quote_expired=True))))
    assert "No new one is being prepared yet" in told and "is prepared for them" not in told


def test_the_buyers_question_is_no_proof_of_a_certificate() -> None:
    asked = [HumanMessage("Are you ISO 22000 and HACCP certified?")]
    facts, proof = facts_of(asked), proof_of(asked)
    assert unsupported("Yes, we are ISO 22000 and HACCP certified.", facts, proof=proof) == [
        "ISO 22000",
        "HACCP",
    ]
    for fine in (
        "I'll have our team confirm ISO 22000 for you.",
        "Do you need ISO 22000 for your tender?",
        "سيؤكد فريقنا شهادة ISO 22000 لك.",
        "Our information doesn't mention HACCP.",
    ):
        assert unsupported(fine, facts, proof=proof) == [], fine
    known = [*asked, ToolMessage("Arifa Pack holds ISO 22000.", tool_call_id="1")]
    said = "Yes, we are ISO 22000 certified."
    assert unsupported(said, facts_of(known), proof=proof_of(known)) == []


async def test_a_deal_reply_names_no_certificate_and_promises_no_day() -> None:
    gw = FakeCrmGateway(quoted())
    drafted = "The price is without VAT. We are HACCP certified. We will deliver by 5 January 2027."
    said = await say(gw, "Is VAT included? Are you HACCP certified?", BuyerAsk(intent="question"), drafted)
    assert said.reply.startswith("The price is without VAT.")
    assert "HACCP" not in said.reply and "5 January" not in said.reply


async def test_a_reply_in_the_wrong_script_is_written_again() -> None:
    gw = FakeCrmGateway(quoted())
    model = ScriptedChatModel(
        script=[BuyerAsk(intent="question"), "The price is without VAT.", "السعر بدون ضريبة."]
    )
    from kx.agents.graphs.deal import build_deal_graph

    ctx = replace(ctx_for(gw), language="ar")
    out = await build_deal_graph(ModelSet(model)).ainvoke(
        {"text": "هل الضريبة مشمولة؟", "history": []}, context=ctx
    )
    assert out["reply"] == "السعر بدون ضريبة."


# ---------------------------------------------------------------------- the six languages
@pytest.mark.parametrize(
    ("text", "shows"),
    [
        ("10", False),
        ("ok", False),
        ("👍", False),
        ("8325", False),
        ("ahmed.ali@example.com", False),
        ("yes please", False),
        ("I need ten units", True),
        ("أحتاج", True),
        ("我要报价", True),
    ],
)
def test_a_message_without_words_shows_no_language(text: str, shows: bool) -> None:
    assert (written_in(text) is not None) is shows


ZH = "是的，我们可以送货到迪拜。盖子需要单独购买。您用这些容器做什么？"
HI = "हाँ, हम दुबई भेजते हैं। ढक्कन अलग से हैं। आप इनका उपयोग किस लिए करते हैं?"


@pytest.mark.parametrize("text", [ZH, HI])
def test_only_the_question_goes_out_of_a_chinese_or_hindi_reply(text: str) -> None:
    said = pieces(text)
    assert len(said) == 3 and "".join(said) == text
    assert questions_in(text) == [said[2].strip()]
    for cut in (without_questions(text), without_closing_question(text)):
        assert cut == "".join(said[:2]).strip()


@pytest.mark.parametrize(
    "promise",
    [
        "سوف يتحقق فريقنا ويخبرك قريباً.",
        "हमारी टीम जाँच करके आपको बताएगी।",
        "எங்கள் குழு சரிபார்த்து உங்களுக்குத் தெரிவிக்கும்.",
        "我们的团队会核实并尽快回复您。",
        "අපගේ කණ්ඩායම පරීක්ෂා කර ඔබට දන්වනු ඇත.",
    ],
)
def test_a_promise_is_seen_in_every_language(promise: str) -> None:
    assert promised_answer(promise) == promise and left_to_team(promise)


@pytest.mark.parametrize(
    "said",
    ["我们的团队正在准备您的报价。", "हमारी टीम आपका कोटेशन तैयार कर रही है।", "الشحن من عجمان.", "谢谢您！"],
)
def test_a_plain_sentence_is_no_promise(said: str) -> None:
    assert promised_answer(said) is None


@pytest.mark.parametrize(
    ("claim", "kept"),
    [
        ("وافق فريقنا على السعر.", False),
        ("我们的经理已经批准了您的价格。", False),
        ("हमारे मैनेजर ने आपकी कीमत मंज़ूर कर दी है।", False),
        ("经理批准后，我们会发送报价。", True),
    ],
)
def test_an_approval_nobody_gave_is_taken_out_in_every_language(claim: str, kept: bool) -> None:
    assert bool(without_approval_claim(claim)) is kept


# ---------------------------------------------------------------------- 30 Dec: what the real AI wrote
def _container_only() -> Any:
    deal = quoted()
    assert deal.latest_quote is not None and not any(
        "lid" in ln.description for ln in deal.latest_quote.lines
    )
    return deal


@pytest.mark.parametrize(
    ("said", "wrong"),
    [
        ("Yes, the 8325 comes with its own lid, so you get the container and lid together.", True),
        ("It is made in our Ajman factory with the lid included.", True),
        ("The price includes the matching lid.", True),
        ("Noted: 12 units of the 8325 aluminium container (with its matching lid), by Friday.", True),
        ("Noted: 5 units of the 8325, which is an aluminium container with its matching lid.", True),
        ("There is a matching lid for it: shall I add it?", False),
        ("The lid is a separate item with its own price.", False),
        ("I can add the matching lid to your order.", False),
        ("Would you like the container together with its lid?", False),
        ("Our range includes containers, lids and foil rolls.", False),
        ("Each unit comes in 1,000 pcs.", False),
    ],
)
def test_a_lid_is_included_only_when_the_order_holds_one(said: str, wrong: bool) -> None:
    deal = _container_only()
    assert bool(lid_claims(said, deal)) is wrong
    assert lid_claims(said, quoted_two()) == []  # the container and its lid are both on the order
    if wrong:
        left = without_lid_claims(f"{said} Which date suits you?", deal, "en")
        assert left == "The lid is an item of its own and is not on this order yet. Which date suits you?"


async def test_the_price_reply_never_gives_the_lid_away() -> None:
    gw = FakeCrmGateway(quoted())
    gw.verdicts.append(
        CounterVerdict(
            kind=CounterVerdictKind.COUNTER, offer_unit_price=D("120.00"), currency="AED", concessions_left=2,
            pieces_per_unit=500,
        )
    )  # fmt: skip
    ask = BuyerAsk(intent="counter", ask_unit_price=D(110), price_per="unit")
    said = await say(
        gw, "110?", ask, "I can do AED 120.00 per unit of 500 pcs with the lid included. Shall we?"
    )
    assert "included" not in said.reply and "120.00" in said.reply


def test_a_sentence_of_ours_is_said_once() -> None:
    noted = "Noted, Sophina: 60 kg instead of 40 kg."
    reply = f"{noted} \N{SMILING FACE WITH SMILING EYES} At 60 kg, we can offer AED 322.50 per kg."
    assert "instead of" not in without_repeats(reply, noted) and "322.50" in without_repeats(reply, noted)
    twice = (
        "Your payment question is with Sara from our sales team, who will go through the details with you."
    )
    assert without_repeats(f"Yes, there is a lid. {twice}", PAYS) == "Yes, there is a lid."


def test_the_ai_knows_whether_vat_is_included() -> None:
    quote = quoted().latest_quote
    assert quote is not None
    for rate, words in ((D("5.00"), "without VAT, and 5% VAT is added"), (D(0), "no VAT is charged")):
        deal = quoted(latest_quote=quote.model_copy(update={"vat_rate": rate}))
        assert words in deal_facts(ctx_for(FakeCrmGateway(deal)))


def test_a_large_amount_is_written_as_on_the_quotation() -> None:
    assert (grouped(D("19350.0000")), grouped(D("0.0925")), grouped(D(300))) == (
        "19,350.00",
        "0.0925",
        "300.00",
    )


def test_a_note_about_our_system_never_reaches_the_buyer() -> None:
    note = "The system will ask for your name next, so you can answer it there."
    assert without_inner_notes(f"Your email is saved. {note}") == "Your email is saved."


@pytest.mark.parametrize(
    ("ask", "taken"),
    [
        (BuyerAsk(intent="accept"), True),  # "ok i take it at your price, send the final one"
        (BuyerAsk(intent="change", takes_our_price=True, change_lines=[], ask_quantity=D(20)), True),
        (
            BuyerAsk(intent="accept", ask_unit_price=D("84.60"), price_per="unit", price_line=D(1)),
            True,
        ),  # our own
        (BuyerAsk(intent="counter", ask_unit_price=D(80), price_per="unit", price_line=D(1)), False),
        (BuyerAsk(intent="question"), False),
    ],
)
async def test_a_buyer_who_goes_on_with_our_price_waits_for_nobody(ask: BuyerAsk, taken: bool) -> None:
    """The lid's price waited for our team although the buyer had taken ours."""
    deal = quoted_two()
    assert deal.order is not None
    waits = deal.order.model_copy(update={"waiting": ("price: AED 200.00 for 8325 lid",), "complete": False})
    gw = FakeCrmGateway(deal.model_copy(update={"order": waits, "open_request": "change_request"}))
    gw.verdicts.append(
        CounterVerdict(
            kind=CounterVerdictKind.NEEDS_MANAGER, offer_unit_price=None, currency="AED", concessions_left=0
        )
    )
    said = await say(gw, "their words", ask, "Lovely.", "Lovely.")
    assert ("take_our_price" in names(gw)) is taken
    if ask.intent == "accept":
        assert said.log.show_order == "confirm"  # the whole order, and the question for their clear yes
