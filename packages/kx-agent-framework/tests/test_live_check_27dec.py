"""27 Dec, the live check with a real model (Zara on the website and on Telegram): the small faults it showed.

A friendly emoji after our question hid the question, so a second one followed; an email the buyer had just
confirmed "still needs your confirmation"; "send the quotation once, by email" to a buyer who had just chosen
Telegram; "15 rolls noted" of a foil we sell by weight.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, ToolMessage
from test_quotation_changes import ctx_for

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.graphs.quotation import COVER_NOTE, cover_line
from kx.agents.guard.text import foil_in_kg
from kx.agents.llm.service import ModelSet
from kx.agents.runtime.middleware import EMOJI_REMINDER, buyer_zone, deal_facts, in_the_right_year
from kx.agents.runtime.next_step import (
    asks_to_confirm,
    questions_in,
    quote_destination,
    without_last_emojis,
)
from kx.agents.runtime.questions import without_closing_question
from kx.agents.runtime.service import with_confirm_question
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.agents.tools.enquiries import line_words
from kx.core.contracts import AiRole, DealStage, RequirementView
from kx.core.identity import recipient_hash


# ---------------------------------------------------------------- an emoji after the question
@pytest.mark.parametrize("end", ["", " 😊", "😊", " 🍛 🎉", " 👨‍🍳\n"])
def test_an_emoji_after_the_question_hides_nothing(end: str) -> None:
    text = f"The 8325 suits biryani. Shall I add the lid?{end}"
    assert questions_in(text) == ["Shall I add the lid?"]
    assert without_closing_question(text) == "The 8325 suits biryani."
    asked = with_confirm_question(text, "Is a@b.co your email address?", "a@b.co")
    assert asked == "The 8325 suits biryani. Is a@b.co your email address?"


def test_an_emoji_inside_or_after_a_statement_stays() -> None:
    text = "Biryani to go? Lovely! 😄 It is on its way 🚚"
    assert without_closing_question(text) == text
    assert without_last_emojis(text) == "Biryani to go? Lovely! 😄 It is on its way"
    assert questions_in(text) == ["Biryani to go?"]


# ---------------------------------------------------------------- what the model reads last
@pytest.mark.parametrize(("channel", "asked"), [("web_chat", True), ("telegram", True), ("email", False)])
def test_the_emoji_rule_is_the_last_line_the_model_reads(channel: Any, asked: bool) -> None:
    ctx = ctx_for(FakeCrmGateway(make_deal()))
    ctx.channel = channel
    assert deal_facts(ctx).endswith(EMOJI_REMINDER) is asked


def test_the_cover_line_knows_that_the_quotation_is_there() -> None:
    assert "together with the finished quotation" in COVER_NOTE
    assert cover_line("Tell us your plans! 🎉 We listen. 😊\n") == "Tell us your plans! We listen."


# ---------------------------------------------------------------- the tools' answers
async def _tools(
    gw: FakeCrmGateway,
    words: str,
    *calls: tuple[str, dict[str, Any]],
    role: AiRole = AiRole.COMMUNICATION,
) -> list[str]:
    ctx = ctx_for(gw, role)
    ctx.channel = "web_chat"
    model = ScriptedChatModel(script=[*(tool_call(n, a) for n, a in calls), "Lovely, thank you."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage(words)]}, context=ctx
    )
    return [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]


async def test_an_email_they_confirmed_is_never_in_doubt_again() -> None:
    odd = "asha@biryani.test"  # an ending the rules doubt, until the buyer says it is right
    save = ("set_contact", {"contact": {"email": odd}})
    (before,) = await _tools(FakeCrmGateway(make_deal()), "yes", save)
    assert "NOT the email" in before
    deal = make_deal()
    on_file = deal.contact.model_copy(update={"has_email": True, "email_ref": recipient_hash("email", odd)})
    (after,) = await _tools(FakeCrmGateway(deal.model_copy(update={"contact": on_file})), "yes", save)
    assert after.startswith("saved") and "doubt" not in after


@pytest.mark.parametrize(
    ("wanted", "goes_to", "said"),
    [
        ("telegram", "email", "on Telegram once they open the Telegram link (until then by email)"),
        ("telegram", None, "on Telegram once they open the Telegram link"),
        ("telegram", "telegram", "on Telegram"),
        ("email", "email", "by email"),
    ],
)
def test_the_telegram_they_chose_is_named_before_its_link_is_opened(
    wanted: str, goes_to: str | None, said: str
) -> None:
    contact = make_deal().contact.model_copy(update={"preferred_channel": wanted, "quote_channel": goes_to})
    assert quote_destination(contact, "web_chat") == said


@pytest.mark.parametrize(("unit", "weighed"), [("rolls", True), ("pcs", False)])
async def test_rolls_of_foil_are_asked_in_kg_while_the_foil_is_still_open(unit: str, weighed: bool) -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    line = {"product_text": "aluminium foil 30 cm", "quantity": 15, "unit": unit}
    (told,) = await _tools(gw, f"15 {unit} of foil", ("update_requirement", {"requirement": line}))
    assert ("how many kg they need" in told) is weighed
    assert ("Say exactly these figures" in told) is not weighed


async def test_the_choice_left_to_us_is_not_asked_again() -> None:
    gw = FakeCrmGateway(make_deal(DealStage.NEW))
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None, "has_email": True})
    gw.deal = gw.deal.model_copy(update={"contact": contact})
    said = "whatsapp or email, whatever is easy"
    report = ("price_by_hand", {"why": "a tray we do not have"})
    (told,) = await _tools(gw, said, report, role=AiRole.LEAD_QUALIFICATION)
    assert "left the choice to us" in told and "do not ask" in told


# ---------------------------------------------------------------- the year of a date, and fewer model rounds
@pytest.mark.parametrize(
    ("said", "read", "meant"),
    [
        ("by {d} {m}", -300, 1),  # a day that has passed this year: they mean the next one
        ("by {d} {m} {y}", -300, 0),  # they wrote the year themselves: it has passed, and we say so
        ("by {d} {m}", 20, 0),
    ],
)
def test_a_date_without_its_year_is_the_next_one(said: str, read: int, meant: int) -> None:
    deal = make_deal()
    today = datetime.now(buyer_zone(deal)).date()
    day = today + timedelta(days=read)
    if day.year != today.year and meant == 1:
        day = today.replace(month=1, day=1)
        if day == today:
            pytest.skip("1 January: no day of this year has passed yet")
    words = said.format(d=day.day, m=f"{day:%B}", y=day.year)
    got = in_the_right_year(day, words, deal)
    assert got is not None and (got.month, got.day) == (day.month, day.day)
    assert got.year - day.year == meant


def _by_email(*missing: str) -> FakeCrmGateway:
    """8325 containers on the enquiry, the quotation by email; `missing`: what the CRM still waits for."""
    line = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text="8325 container",
        spec={"website_product": "ac-8325"},
        quantity=Decimal(14_000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city="Dubai",
        needed_by=None,
    )
    deal = make_deal(DealStage.NEW, missing=missing)
    by_email = {"preferred_channel": "email", "quote_channel": "email", "has_email": True}
    contact = deal.contact.model_copy(update=by_email)
    return FakeCrmGateway(deal.model_copy(update={"requirements": (line,), "contact": contact}))


def _saves(gw: FakeCrmGateway, **detail: Any) -> tuple[str, dict[str, Any]]:
    (line,) = gw.deal.requirements
    return "update_requirement", {"requirement": {"requirement_id": str(line.requirement_id), **detail}}


async def test_the_save_that_completes_the_order_says_what_follows() -> None:
    """27 Dec: the quotation was requested in the same step, one round of the model less. 28 Dec (fix.md 45):
    nobody requests it any more; the CRM moves the deal at this save and the answer says so."""
    gw = _by_email("needed_by")
    when = _saves(gw, needed_by="2099-01-31")
    (told, again) = await _tools(gw, "by 31 January 2099", when, when, role=AiRole.LEAD_QUALIFICATION)
    assert gw.deal.stage is DealStage.QUALIFIED
    assert "Everything needed is on file" in told and "goes out by email" in told
    assert "do not ask again for the product" in told and "qualified" not in told.lower()
    assert "Everything needed is on file" not in again  # said once a turn
    assert [name for name, _ in gw.calls] == ["update_requirement", "update_requirement"]


async def test_the_items_to_choose_from_come_with_the_last_detail_but_that_one() -> None:
    gw = _by_email("product_details", "needed_by")
    when = _saves(gw, needed_by=date(2099, 1, 31).isoformat())
    (told,) = await _tools(gw, "by 31 January 2099", when, role=AiRole.LEAD_QUALIFICATION)
    assert "product_variants of ac-8325" in told and str(gw.deal.requirements[0].requirement_id) in told
    assert gw.deal.stage is DealStage.NEW


@pytest.mark.parametrize(
    ("reply", "said"),
    [
        (
            "Your quotation for 15 rolls of foil is on its way.",
            "Your quotation for 22.5 kg of foil is on its way.",
        ),
        ("15 rolls of foil come to 22.5 kg.", "15 rolls of foil come to 22.5 kg."),  # both: it explains
        ("Cling film comes in 6 rolls a carton.", "Cling film comes in 6 rolls a carton."),
    ],
)
def test_foil_on_the_enquiry_is_said_in_kg(reply: str, said: str) -> None:
    assert foil_in_kg(reply, {Decimal(15): Decimal("22.500")}) == said
    assert foil_in_kg(reply, {}) == reply


@pytest.mark.parametrize("stage", [DealStage.QUALIFIED, DealStage.NEGOTIATION])
async def test_a_price_before_the_quotation_is_talked_about_later(stage: DealStage) -> None:
    """ "150 per unit and I order today" while the quotation waited for approval: both drafts repeated the figure,
    and the buyer read "Our team will confirm pricing shortly."."""
    gw = FakeCrmGateway(make_deal(stage))
    ctx = ctx_for(gw, AiRole.QUOTATION)
    model = ScriptedChatModel(script=["AED 150 per unit is low.", "I see your AED 150."])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("150 per unit and I order today")]}, context=ctx
    )
    early = stage is DealStage.QUALIFIED
    assert ("The price comes with your quotation" in out["messages"][-1].text) is early
    assert ctx.log.blocked is not early  # nobody is alerted about a price nobody can answer yet


# ---------------------------------------------------------------- an upset buyer who also orders
async def test_a_hand_over_saves_the_order_first() -> None:
    """ "I still need 20 units for Sharjah, but I am angry": the units never reached the deal, the reply said
    they were noted, and our own question then asked how many units."""
    ctx = ctx_for(FakeCrmGateway(make_deal()))
    model = ScriptedChatModel(
        script=[tool_call("handoff_to_human", {"reason": "crushed cartons"}), "I am sorry."]
    )
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("two cartons were crushed! I still need 20 units")]}, context=ctx
    )
    told = next(m.text for m in out["messages"] if isinstance(m, ToolMessage))
    assert "save it with update_requirement now, before you answer" in told


# ---------------------------------------------------------------- the line holds one item
def test_a_line_names_our_item_so_no_lid_is_promised() -> None:
    """ "5 units of the 8325 container with its lid" was noted; the order and the quotation held the container."""
    line = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku="8325-01-ARF-1X1000-PCS",
        product_text="8325 container with lid",
        item_name="8325 ALUMINIUM CONTAINER",
        spec={},
        quantity=Decimal(5_000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city="Dubai",
        needed_by=None,
        units=Decimal(5),
        pieces_per_unit=1000,
    )
    assert line_words(line).startswith(
        "8325 container with lid (our item, and nothing else: 8325 ALUMINIUM CONTAINER): "
    )
    same = line.model_copy(update={"product_text": "8325 Aluminium Container"})
    assert line_words(same).startswith("8325 Aluminium Container: ")


# ---------------------------------------------------------------- the AI's own confirm question counts
@pytest.mark.parametrize(
    ("reply", "asked"),
    [
        ("Lovely, Rosa! Could you confirm your email address is rosa@shop.kitchen?", True),
        ("Lovely, Rosa! Could you confirm your email address is Rosa@shop.kitchen? 😊", True),
        ("Lovely! Just to confirm, is rosa@shop.kitchen your email address?", True),
        ("Noted: rosa@shop.kitchen.", False),
        ("Lovely, Rosa! Which size do you need?", False),
    ],
)
def test_the_ais_own_question_about_the_address_is_the_confirmation(reply: str, asked: bool) -> None:
    """The buyer said yes to it and read "our system still hasn't accepted your email"."""
    question = "Just to confirm, is rosa@shop.kitchen your email address?"
    assert asks_to_confirm(reply, question, "rosa@shop.kitchen") is asked
    assert (with_confirm_question(reply, question, "rosa@shop.kitchen") == reply) is asked
