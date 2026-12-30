"""30 Dec: what the second round of chats with the real AI showed, on the AI's side. Each test names the chat."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal as D
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from test_order_shown import JAN_20, asked, finished, names, quoted, turn

from kx.agents.graphs.deal import build_deal_graph
from kx.agents.graphs.reading import BuyerAsk
from kx.agents.llm.service import ModelSet
from kx.agents.runtime.next_step import once_asked
from kx.agents.runtime.service import ConfirmAnswer
from kx.agents.runtime.tidy import (
    beneath,
    beside_payment,
    one_detail,
    said_once,
    without_asking,
    without_questions,
    without_summary_below,
)
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, tool_call
from kx.agents.tools.channel import ChannelAnswer
from kx.core.contact_text import country_name, in_country
from kx.core.contracts import ContactPatch, DealStage, ManifestProduct, SiteManifest

PAYS = "rizwan from our sales team will go through the payment details with you."


# ---------------------------------------------------------------- the last look at our own words
@pytest.mark.parametrize(
    ("text", "left"),
    [
        (
            "Welcome! Could you share your email? That way we can also send you documents by email.",
            "Welcome!",
        ),
        ("How many units? \U0001f60a Then I can go on.\nWe are in Ajman.", "We are in Ajman."),
        ("How many units? The 8325 holds 1,000 pcs.", "The 8325 holds 1,000 pcs."),
        ("كم وحدة تحتاج؟ نحن في عجمان.", "نحن في عجمان."),
    ],
)
def test_what_leans_on_a_question_goes_with_it(text: str, left: str) -> None:
    assert without_questions(text) == left


@pytest.mark.parametrize(
    ("text", "left"),
    [
        (
            "For food safety, our salesperson Rizwan can confirm the details for this cling film. You can reach "
            "Rizwan on +918754477767. For food safety questions on this cling film, please contact our "
            "salesperson Rizwan, who can confirm the details for you. You can reach Rizwan on +918754477767.",
            "For food safety, our salesperson Rizwan can confirm the details for this cling film. You can reach "
            "Rizwan on +918754477767.",
        ),
        (  # another product, another figure and another detail are never the same thing
            "I added 6 units of the 8325 container. I added 6 units of the 8325 lid.",
            "I added 6 units of the 8325 container. I added 6 units of the 8325 lid.",
        ),
        (
            "Rizwan will confirm the price for you. Rizwan will confirm the date for you.",
            "Rizwan will confirm the price for you. Rizwan will confirm the date for you.",
        ),
        (
            "Unit price: AED 336.00 per unit of 1,000 pcs\nUnit price: AED 300.00 per unit of 1,000 pcs",
            "Unit price: AED 336.00 per unit of 1,000 pcs\nUnit price: AED 300.00 per unit of 1,000 pcs",
        ),
    ],
)
def test_nothing_is_said_twice_in_one_reply(text: str, left: str) -> None:
    assert said_once(text) == left


def test_a_link_keeps_its_own_line() -> None:
    assert beneath("Here it is:\nhttps://t.me/x?start=1", "Which one?") == (
        "Here it is:\nhttps://t.me/x?start=1\n\nWhich one?"
    )
    assert beneath("Noted.", "Which one?") == "Noted. Which one?"


def test_our_own_question_for_the_name_is_the_only_one() -> None:
    said = "Telegram is a great choice! Please share your name and a phone number first, and I'll set it up."
    assert without_asking(said) == "Telegram is a great choice!"


def test_the_payment_is_our_salespersons_line_alone() -> None:
    said = "Yes, there is a lid. For payment by LC, Rizwan from our sales team is the right person to speak with."
    assert beside_payment(said, PAYS, "rizwan") == "Yes, there is a lid."
    assert beside_payment(said, "I've passed it on.", "rizwan") == said  # no line about the payment beside it


def test_no_summary_is_announced_that_is_not_there() -> None:
    said = (
        "Thanks, Rizu! Your final quotation is prepared once you give a clear yes to the order summary shown "
        "below this message. It covers 10 units delivered to Doha."
    )
    assert without_summary_below(said) == "Thanks, Rizu!"
    link = "Your order goes on there: tap the link below.\nhttps://t.me/x?start=1"
    assert without_summary_below(link) == link


async def test_one_question_for_a_detail_in_a_reply() -> None:
    """ "How would you like to receive the quotation? And where should we deliver it?": the buyer answered one."""
    gw = asked(DealStage.NEW, delivery_city=None, delivery_country=None, needed_by=None)
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None})
    gw.deal = gw.deal.model_copy(update={"contact": contact, "missing_fields": ("preferred_channel",)})
    channel = "How would you like to receive the quotation: on WhatsApp, by email or on Telegram?"
    text, _ = await finished(gw, f"Thank you! {channel} And where should we deliver it, which city?")
    assert text == f"Thank you! {channel}"
    svc, ctx = turn(gw)
    two = "Which city should we deliver to? By when do you need it?"
    assert one_detail(two, svc._open(ctx, gw.deal)) == "Which city should we deliver to?"
    lid = "There is a matching lid too. Which city should we deliver to?"
    assert one_detail(lid, svc._open(ctx, gw.deal)) == lid


# ---------------------------------------------------------------- what the buyer says is never lost
async def _by_agent(
    gw: FakeCrmGateway, buyer: str, before: str, *script: Any, **more: Any
) -> tuple[str, Any]:
    svc, ctx = turn(gw, *script, **more)
    history = [HumanMessage("12"), AIMessage(before)]
    return await svc.runner._by_agent(ctx, buyer, history, {}), ctx


async def test_a_yes_to_our_own_question_is_saved() -> None:
    """Khalid: "12" - "Do you mean 12 units instead of 10?" - "ok" - "Great!", and the order still said 40."""
    ours = "Do you mean 45 units instead of 40 of the 8325 container?"
    gw = asked(DealStage.NEW)
    save = tool_call("update_requirement", {"requirement": {"units": 45}})
    script = ("Great!", ConfirmAnswer(answer="yes"), save, "Noted: 45 units.")
    reply, ctx = await _by_agent(gw, "ok", ours, *script)
    assert reply == "Noted: 45 units." and any(c.tool == "update_requirement" for c in ctx.log.tool_calls)

    for text, read in (("no", ConfirmAnswer(answer="no")), ("ok, and make it 50 units", None)):
        script = ("Of course.", *([read] if read else []))
        reply, _ = await _by_agent(asked(DealStage.NEW), text, ours, *script)
        assert (
            reply == "Of course."
        )  # a no, and a message with figures of its own, stay as the agent took them
    reply, _ = await _by_agent(asked(DealStage.NEW), "ok", "Shall I note 40 units?", "Lovely.")
    assert reply == "Lovely."  # nothing new was asked
    site = SiteManifest(
        revision=1,
        built_at=datetime(2026, 12, 30, tzinfo=UTC),
        products=(
            ManifestProduct(id="ac-8357", ref="8357", name="Aluminium Container", family="containers"),
        ),
    )
    which = "How many units of the 8357 container do you need?"
    reply, _ = await _by_agent(asked(DealStage.NEW), "for biryani", which, "Lovely.", manifest=site)
    assert reply == "Lovely."  # a model number is no figure of the order: no model is asked


async def test_the_first_yes_on_telegram_answers_the_summary_of_the_website() -> None:
    """Omid: the summary stood under the website's answer, "yes correct" came on Telegram, and it was asked again."""
    from kx.agents.runtime.contact_check import CheckAnswer

    gw = asked(order={"state": "shown", "asks": 1})
    read = CheckAnswer(answered=False, wrong=[], order_confirmed=True)
    svc, ctx = turn(gw, read, channel="telegram")
    moved = [HumanMessage("/start"), AIMessage("Your latest enquiry ..."), AIMessage("Hello again, Omid!")]
    await svc._read_check_answer(ctx, "yes correct", moved)
    assert names(gw) == ["mark_agreed"]

    gw = asked(order={"state": "shown", "asks": 1})
    svc, ctx = turn(gw, channel="telegram")
    long_ago = [*moved, *(AIMessage(f"Message {n}.") for n in range(5))]
    await svc._read_check_answer(ctx, "yes", long_ago)  # a yes to something else by now
    assert names(gw) == []


@pytest.mark.parametrize("said", ["actually send everything on telegram", "can we talk on telegram?"])
async def test_who_asks_for_telegram_has_chosen_it(said: str) -> None:
    """Dina: she got the link, and both quotations still went by email."""
    from kx.agents.runtime.links import ChannelLinks
    from kx.agents.tools.service import offer_telegram_link

    gw = asked(DealStage.NEW)
    gw.deal = gw.deal.model_copy(
        update={"contact": gw.deal.contact.model_copy(update={"preferred_channel": None, "name": "Dina"})}
    )
    _, ctx = turn(gw, channel="web_chat")
    ctx.channel_links = ChannelLinks("s", telegram_bot="ArifaPackbot")

    runtime = SimpleNamespace(context=ctx, state={"messages": [HumanMessage(said)]})
    assert offer_telegram_link.coroutine is not None
    told = await offer_telegram_link.coroutine(runtime)
    saved = [c[1] for c in gw.calls if c[0] == "set_contact"]
    assert len(saved) == 1 and isinstance(saved[0], ContactPatch)
    assert saved[0].preferred_channel == "telegram" and "https://t.me/ArifaPackbot?start=" in told
    await offer_telegram_link.coroutine(runtime, write_there=False)
    assert sum(c[0] == "set_contact" for c in gw.calls) == 1


ASKED = "Would you like the quotation sent on WhatsApp, by email, or on Telegram?"


@pytest.mark.parametrize(
    ("before", "said", "read", "saved"),
    [
        ("Hello!", "12 units to Dubai, email me at ravi@buyers.ae", "email", "email"),
        (ASKED, "ravi@buyers.ae", "email", "email"),
        (ASKED, "here is fine", "this_chat", "telegram"),
        (ASKED, "what does it cost?", "none", None),
        ("Hello!", "Dina Farouk, dina@buyers.ae", "none", None),  # who she is, not where to send it
        ("Hello!", "12 units to Dubai please", None, None),  # nothing to read: no model is asked
    ],
)
async def test_the_system_saves_where_the_quotation_goes(
    before: str, said: str, read: str | None, saved: str | None
) -> None:
    """Ravi: "email me at ravi.two@gmail.com" was now and then kept as an address only, and his complete order
    stayed in New, waiting for a channel he had already chosen."""
    gw = asked(DealStage.NEW)
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None})
    gw.deal = gw.deal.model_copy(update={"contact": contact})
    svc, ctx = turn(gw, *([ChannelAnswer(channel=read)] if read else []))  # type: ignore[arg-type]
    choice = await svc._channel_read(ctx, said, [HumanMessage("hi"), AIMessage(before)])
    assert (choice, names(gw)) == (saved, [])  # read beside the answer: nothing is saved yet
    left = await svc._channel_kept(ctx, said, choice, f"Noted! {ASKED}")
    assert left == ("Noted!" if saved else f"Noted! {ASKED}")  # not asked in the reply to the very answer
    patches = [c[1] for c in gw.calls if c[0] == "set_contact"]
    assert [p.preferred_channel for p in patches] == ([saved] if saved else [])
    if saved:
        assert patches[0].consent_wording == said  # their own words, for the history of the deal

    chosen = gw.deal.contact.model_copy(update={"preferred_channel": "telegram"})
    gw.deal = gw.deal.model_copy(update={"contact": chosen})
    svc, ctx = turn(gw)  # already chosen: a change is read when the AI saves one
    assert await svc._channel_read(ctx, said, [AIMessage(ASKED)]) is None
    await svc._channel_kept(ctx, said, "email", "Noted!")  # or the AI saved it meanwhile
    assert len([c for c in gw.calls if c[0] == "set_contact"]) == len(patches)


@pytest.mark.parametrize("log", [{"stopped": True}, {"confirm": "stop"}])
async def test_no_channel_is_saved_for_a_buyer_who_stops(log: dict[str, Any]) -> None:
    gw = asked(DealStage.NEW)
    contact = gw.deal.contact.model_copy(update={"preferred_channel": None})
    gw.deal = gw.deal.model_copy(update={"contact": contact})
    svc, ctx = turn(gw)
    for field, value in log.items():
        setattr(ctx.log, field, value)
    assert await svc._channel_kept(ctx, "stop, ravi@buyers.ae", "email", "Ok.") == "Ok." and names(gw) == []


async def test_what_they_did_not_want_to_give_is_not_asked_again() -> None:
    """Ravi: "No date needed! ... By when do you need it?" in one message, and again in the next."""
    gw = asked(DealStage.QUALIFIED, needed_by=None, order={"complete": False})
    text, _ = await finished(gw, "No date needed!", log={"no_question": True})
    assert text == "No date needed!"
    when = "By when do you need it?"
    once = once_asked([when], turn(gw)[1].prompts, "en", DealStage.QUALIFIED)
    svc, ctx = turn(gw)
    ctx.asked_once = once
    assert [n.question for n in svc._open(ctx, gw.deal)] == []
    assert once_asked([when], ctx.prompts, "en", DealStage.NEW) == frozenset()  # before that it stays open


# ---------------------------------------------------------------- a change of the quotation
def test_only_the_city_is_asked_when_the_country_is_known() -> None:
    """Rizu: "send to qatar" - "Which city and country should we deliver to?"."""
    gw = asked(DealStage.NEW, delivery_city=None, delivery_country="QA", needed_by=JAN_20)
    svc, ctx = turn(gw)
    (open_,) = [n for n in svc._open(ctx, gw.deal) if "city" in n.question]
    assert open_.question == "Which city in Qatar should we deliver to?"
    assert (in_country("AE"), in_country("QA"), in_country("AE", "ar")) == (
        "the United Arab Emirates",
        "Qatar",
        country_name("AE", "ar"),
    )


async def test_a_quantity_in_pieces_says_why_it_is_rounded() -> None:
    """Rizu: "10 pots" became "1 unit (76 pcs)" without a word."""
    gw = quoted()  # 100 units of 500
    ask = BuyerAsk(
        intent="change",
        change_type="quantity",
        ask_quantity=D(10),
        quantity_in="piece",
        change_is_firm=True,
    )
    graph = build_deal_graph(
        ModelSet(ScriptedChatModel(script=["Noted!"])), ModelSet(ScriptedChatModel(script=[ask]))
    )
    _, ctx = turn(gw, channel="telegram")
    out = await graph.ainvoke({"text": "i want 10 pots", "history": []}, context=ctx)
    assert out["reply"] == (
        "Done, Omar! I changed the quantity from 100 to 1 unit. It is sold in whole units of 500 pcs, so 10 "
        "pcs make 1 unit (500 pcs). Here are the updated terms:"
    )
