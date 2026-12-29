"""27 Dec (Hamthan, live test): Zara, one voice on every channel.

Her name and what she is, a sentence such as "our product information doesn't say" never reaches a buyer (the
salesperson gets the question), "I've alerted our team" is only said when it is true, the Telegram link comes
after the buyer's name and a phone or email (28 Dec, fix.md 25: the system asks, once, and once more for the rest),
and the enquiry reference ID is told from our third reply on, once.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.graphs.conversation import build_conversation_agent
from kx.agents.guard.promises import (
    not_known,
    promised_answer,
    with_passed_line,
    without_approval_claim,
)
from kx.agents.llm.service import ModelRouter, ModelSet
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.router.service import GraphName, Route
from kx.agents.runtime.context import AgentContext, numbers_told
from kx.agents.runtime.links import ChannelLinks
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.next_step import ask_before_link, missing_for_link
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AiRole, DealContext, DealStage, RequirementView

REG = AgentRegistry()
PROMPTS = DefaultPromptStore()
ROUTE = Route("reply", GraphName.CONVERSATION, AiRole.LEAD_QUALIFICATION, "pre_quote")
PASSED = "I've passed your question to Sara from our sales team, who will answer you within 4 working hours."


def _deal(*, name: str | None = "Ahmed", phone: bool = True, line: bool = True, **more: Any) -> DealContext:
    deal = make_deal(DealStage.NEW)
    contact = deal.contact.model_copy(
        update={"name": name, "has_phone": phone, "has_email": False, "preferred_channel": "whatsapp"}
    )
    box = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku="8325-01",
        product_text="8325 container",
        spec={},
        quantity=Decimal(1000),
        unit="pcs",
        application=None,
        delivery_country=None,
        delivery_city=None,
        needed_by=None,
        units=Decimal(1),
        pieces_per_unit=1000,
    )
    update = {"contact": contact, "requirements": (box,) if line else (), "salesperson_name": "Sara", **more}
    return deal.model_copy(update=update)


def _ctx(gw: FakeCrmGateway, **more: Any) -> AgentContext:
    return AgentContext(
        **{
            "deal": gw.deal,
            "spec": REG.get(AiRole.LEAD_QUALIFICATION),
            "channel": "web_chat",
            "language": "en",
            "gateway": gw,
            "prompts": PROMPTS,
            **more,
        }
    )


async def _finished(ctx: AgentContext, buyer: str, reply: str) -> str:
    """The reply as the buyer reads it, after the turn's last steps on the AI's own words."""
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=ctx.gateway,
        models=ModelRouter.static(ScriptedChatModel(script=[])),
        company_name="Arifa Pack",
    )
    history = [HumanMessage("hi"), AIMessage("Hi, I'm Zara, Arifa Pack's AI assistant!")]
    return (await svc._finished(ctx, ROUTE, buyer, reply, history))[0]


def test_every_role_is_zara_and_quotes_in_aed_or_dollars() -> None:
    for spec in REG:
        text = PROMPTS.system_prompt(spec, "en").text
        assert "You are Zara, the AI assistant" in text and "never pretend to be human" in text
        assert "We quote in AED" in text and "US dollars" in text
        assert "in kg only, never in rolls" in text


# ------------------------------------------------------------------- what we do not know
@pytest.mark.parametrize(
    "reply",
    [
        "Our product information doesn't say whether it is microwave safe.",
        "Our catalogue does not list a red version.",
        "I don't have that information right now.",
        "We do not have specific details on the coating.",
        "I don't know if it fits a 500 ml portion.",
        "The coating isn't mentioned in our documents.",
    ],
)
def test_a_sentence_about_what_we_do_not_know_is_seen(reply: str) -> None:
    assert not_known(reply) is not None


@pytest.mark.parametrize(
    "reply",
    [
        "I don't know your size yet: which one do you need?",
        "The 8325 doesn't leak and stacks well.",
        "Our containers come in 12 sizes.",
        "We don't have to decide today, take your time!",
    ],
)
def test_other_sentences_stay(reply: str) -> None:
    assert not_known(reply) is None


def test_the_passed_line_takes_its_place_once() -> None:
    reply = "The 8325 holds 1 kg! Our data doesn't say if it freezes. I don't have that detail. Which size?"
    assert with_passed_line(reply, "PASSED.") == "The 8325 holds 1 kg! PASSED. Which size?"
    assert with_passed_line("PASSED. Our data doesn't say it. Ok?", "PASSED.") == "PASSED. Ok?"
    assert with_passed_line("All good!", "PASSED.") == "All good!"


async def test_the_salesperson_gets_what_our_information_lacks_and_the_buyer_hears_it() -> None:
    gw = FakeCrmGateway(_deal())
    out = await _finished(
        _ctx(gw),
        "Can it go in the freezer?",
        "It is a sturdy one! Our product information doesn't say if it can be frozen. What will you pack?",
    )
    ((name, (kind, words, _)),) = [c for c in gw.calls if c[0] == "raise_change_request"]
    assert (name, kind, words) == ("raise_change_request", "question", "Can it go in the freezer?")
    assert out == f"It is a sturdy one! {PASSED} What will you pack?"


async def test_our_team_was_alerted_is_only_said_when_it_is_true() -> None:
    """Live test 27 Dec: "I alerted our team", and nobody had anything."""
    said = "I've alerted our sales team about your request! What will you pack?"
    assert promised_answer(said) is not None
    assert promised_answer("I passed your question to our team!") is not None
    assert promised_answer("I told you about our 8325 container!") is None
    gw = FakeCrmGateway(_deal())
    assert await _finished(_ctx(gw), "I need it tomorrow, special size", said) == said
    assert [c[0] for c in gw.calls if c[0] == "raise_change_request"] == ["raise_change_request"]


# ------------------------------------------------------------------- the Telegram link
LINKS = ChannelLinks("s" * 32, "@ArifaPackbot")
NAME_AND_CONTACT = (
    "May I have your name and a phone number or email first? Then our team knows who you are and nothing gets "
    "lost when we move."
)


async def _link(deal: DealContext, **more: Any) -> tuple[AgentContext, str]:
    ctx = _ctx(FakeCrmGateway(deal), channel_links=LINKS, **more)
    model = ScriptedChatModel(script=[tool_call("offer_telegram_link", {}), "Sure!"])
    out = await build_conversation_agent(ModelSet(model)).ainvoke(
        {"messages": [HumanMessage("Can we continue on Telegram?")]}, context=ctx
    )
    (told,) = [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)]
    return ctx, told


async def test_the_link_comes_after_the_name_and_a_contact_which_the_system_asks_for() -> None:
    ctx, told = await _link(_deal(name=None, phone=False))
    assert "t.me/" not in told and "we still need their name and a phone number or an email" in told
    assert ctx.log.link_held == ("name", "contact")
    said = "Telegram it is! I'll share the link in a second. Which size do you need?"
    assert await _finished(ctx, "telegram please", said) == f"Telegram it is! {NAME_AND_CONTACT}"
    assert ctx.log.link_question_sent  # the system notes that it asked: the AI's word for it does not count
    _, told = await _link(_deal(name=None, phone=False), link_asked=("name,contact",))
    assert "https://t.me/ArifaPackbot?start=" in told  # asked before: the buyer gets it whatever they said
    _, told = await _link(_deal())
    assert "https://t.me/ArifaPackbot?start=" in told and "their earlier ones" not in told  # fix.md 2


@pytest.mark.parametrize(
    ("deal", "asked", "asks_for"),
    [
        (_deal(line=False), (), ()),  # the product and the quantity never hold it back
        (_deal(name=None, phone=False), (), ("name", "contact")),
        (_deal(phone=False), (), ("contact",)),
        (_deal(phone=False), ("name,contact",), ("contact",)),  # only the name came: once more for the rest
        (_deal(name=None, phone=False), ("name,contact",), ()),  # nothing came: never a block
        (_deal(phone=False), ("contact",), ()),
        (_deal(phone=False), ("name,contact", "contact"), ()),  # at most twice
    ],
)
def test_what_is_asked_before_the_link(
    deal: DealContext, asked: tuple[str, ...], asks_for: tuple[str, ...]
) -> None:
    assert ask_before_link(deal, asked) == asks_for


def test_a_chat_on_a_saved_buyers_enquiry_is_never_asked_for_details() -> None:
    deal = _deal(name=None, phone=False)
    guest = deal.model_copy(update={"contact": deal.contact.model_copy(update={"guest": True})})
    assert missing_for_link(guest) == ()
    facts = deal_facts(_ctx(FakeCrmGateway(guest)))
    assert (
        "Never ask for a name, phone, email or company" in facts and "We already have the buyer" not in facts
    )


async def test_a_promised_link_waits_for_the_details_too() -> None:
    """The model promised the link without calling the tool: the same question, and the promise goes."""
    promise = "The 8325 is a great pick! Tap the link below and we go on in Telegram."
    ctx = _ctx(FakeCrmGateway(_deal(phone=False)), channel_links=LINKS)
    asked = "May I have a phone number or email too? Then our team can reach you if the chat gets lost."
    assert await _finished(ctx, "telegram?", promise) == f"The 8325 is a great pick! {asked}"
    ctx = _ctx(FakeCrmGateway(_deal()), channel_links=LINKS)
    assert "https://t.me/ArifaPackbot?start=" in await _finished(ctx, "telegram?", promise)


SHARE = (
    "The link works for 24 hours. Anyone who opens it can see this enquiry, so please share it only with people "
    "who may see it."
)


async def test_details_given_with_the_choice_of_telegram_are_not_asked_again() -> None:
    """29 Dec (live check): "telegram please, im Eddie, eddie@...": both tools ran in one step, the link's saw
    no name yet, and the buyer was asked for the name they had just given."""
    gw = FakeCrmGateway(_deal(name=None, phone=False))
    ctx = _ctx(gw, channel_links=LINKS)
    contact = {"contact": {"name": "Eddie", "email": "eddie@example.ae"}}
    link = tool_call("offer_telegram_link", {}, call_id="a")
    save = tool_call("set_contact", contact, call_id="b")
    both = AIMessage("", tool_calls=[*link.tool_calls, *save.tool_calls])
    await build_conversation_agent(ModelSet(ScriptedChatModel(script=[both, "Sure!"]))).ainvoke(
        {"messages": [HumanMessage("telegram please, im Eddie, eddie@example.ae")]}, context=ctx
    )
    ctx.log.link_held = ("name", "contact")  # whichever of the two was faster
    out = (await _finished(ctx, "telegram please", "Telegram it is, Eddie!")).splitlines()
    assert out[0] == (
        "Telegram it is, Eddie! Tap this link to open our Telegram; this enquiry goes on there:"
    )
    assert out[1].startswith("https://t.me/ArifaPackbot?start=") and out[2].startswith(SHARE)
    assert not ctx.log.link_question_sent


async def test_a_link_the_system_adds_says_who_may_see_it() -> None:
    """#365 (26 Dec) counts for every link, also for one the AI promised and forgot."""
    ctx = _ctx(FakeCrmGateway(_deal()), channel_links=LINKS)
    out = (await _finished(ctx, "telegram?", "Tap the link below for our Telegram!")).splitlines()
    assert out[0] == "Tap the link below for our Telegram!"
    assert out[1].startswith("https://t.me/ArifaPackbot?start=") and out[2].startswith(SHARE)


async def test_have_you_ordered_before_is_the_replys_one_question() -> None:
    """28 Dec (fix.md 1): the system asks, in fixed words; the AI never says that the account is known."""
    ctx = _ctx(FakeCrmGateway(_deal()), channel="telegram", ask_known=True)
    assert "Never say or hint that this account" in deal_facts(ctx)
    said = "Welcome to Telegram! \U0001f44b We go on with your 8325 containers. Where should they go?"
    assert await _finished(ctx, "hello", said) == (
        "Welcome to Telegram! \U0001f44b We go on with your 8325 containers. Have you ordered with us before?"
    )


# ------------------------------------------------------------------- the enquiry reference ID
def test_the_reference_is_told_from_the_third_reply_on_and_once() -> None:
    gw = FakeCrmGateway(_deal())
    number = gw.deal.number
    assert "too early in the chat" in deal_facts(_ctx(gw, replies=1))
    assert "tell it in this reply" in deal_facts(_ctx(gw, replies=2))
    told = numbers_told([f"Your enquiry reference ID is {number}.", "Noted!"])
    assert told == {number}
    assert "has it already" in deal_facts(_ctx(gw, replies=5, told_numbers=told))
    assert "tell it in this reply" in deal_facts(_ctx(gw, channel="email"))  # an email is a whole message


def test_the_work_number_is_there_for_when_a_person_helps() -> None:
    gw = FakeCrmGateway(_deal(salesperson_phone="+971501112233"))
    assert "Sara, work number +971501112233" in deal_facts(_ctx(gw))
    gw = FakeCrmGateway(_deal(salesperson_phone=None))
    assert "never give one" in deal_facts(_ctx(gw))


@pytest.mark.parametrize(
    ("said", "left"),
    [
        (
            "Thank you! Our sales team has approved it and will prepare the quotation. Is 541 the quantity?",
            "Thank you! Is 541 the quantity?",
        ),
        ("Good news: our manager approved your final offer. Shall we go ahead?", "Shall we go ahead?"),
        ("Your quotation follows once our salesperson has approved it.", None),
        ("Our manager has approved a special price of AED 100.00 per unit!", None),
        ("The 73365 is approved for food contact.", None),
    ],
)
def test_the_ai_never_says_our_team_approved_something(said: str, left: str | None) -> None:
    assert without_approval_claim(said) == (said if left is None else left)
