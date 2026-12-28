"""WP-H9 b (step 3, 16 Dec): how a chat reply reads.

* #295, 27 Dec: at most two friendly emojis in a website, WhatsApp or Telegram reply, none in an email.
* #229, 27 Dec: the first reply of every conversation says her name, Zara, and that she is the company's AI
  assistant.
* #238 / #322: the AI sees today's date, the needed-by date and how the order reaches the buyer, so it never
  asks for them again and works out "within 3 weeks" as the right day.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from kx.agents.guard.text import few_emojis
from kx.agents.llm.service import ModelRouter
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.middleware import deal_facts
from kx.agents.runtime.service import AgentService
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal
from kx.core.contracts import AiRole, DealStage, RequirementView


@pytest.mark.parametrize(
    ("reply", "channel", "expected"),
    [
        (
            "Great choice! 😊 We have 3 sizes 👍. Which one fits? 🙂",
            "whatsapp",
            "Great choice! 😊 We have 3 sizes 👍. Which one fits?",
        ),
        (
            "Hello 👋🏽 there 👨‍👩‍👧 friend 🎉",
            "web_chat",
            "Hello 👋🏽 there 👨‍👩‍👧 friend",
        ),  # a family is one emoji
        ("Thanks 🙏 for your email 🇦🇪.", "email", "Thanks for your email."),  # none in an email
        ("مرحباً 😊 كيف 🎉 أساعدك؟ 👍", "telegram", "مرحباً 😊 كيف 🎉 أساعدك؟"),
        ("No emoji here. Which size?", "whatsapp", "No emoji here. Which size?"),
        # 28 Dec (fix.md 31): a calendar shows a day of its own ("17" beside "next Saturday")
        ("By Saturday \U0001f4c5. Great \U0001f44d!", "telegram", "By Saturday. Great \U0001f44d!"),
        ("Noted \U0001f5d3\ufe0f \U0001f4c6", "web_chat", "Noted"),
    ],
)
def test_two_friendly_emojis_at_most_and_none_in_email(reply: str, channel: str, expected: str) -> None:
    assert few_emojis(reply, channel) == expected


def _service() -> tuple[AgentService, AgentContext]:
    deal = make_deal(DealStage.NEW)
    svc = AgentService(
        databases=None,  # type: ignore[arg-type]  # never reached
        gateway=FakeCrmGateway(deal),
        models=ModelRouter.static(ScriptedChatModel(script=[])),
        company_name="Arifa Pack",
    )
    ctx = AgentContext(
        deal=deal,
        spec=AgentRegistry().get(AiRole.CONCIERGE),
        channel="whatsapp",
        language="en",
        gateway=svc.gateway,
        prompts=DefaultPromptStore(),
    )
    return svc, ctx


def test_the_first_reply_says_it_is_the_ai_assistant() -> None:
    svc, ctx = _service()
    intro = "I'm Zara, Arifa Pack's AI assistant!"
    assert svc._with_intro(ctx, "Hello Ahmed! Which size do you need?", []) == (
        f"Hello Ahmed! {intro} Which size do you need?"  # after a short greeting
    )
    long_first = "We make aluminium containers in 12 sizes for restaurants and caterers. Which one?"
    assert svc._with_intro(ctx, long_first, []) == f"{intro} {long_first}"
    yes = "Yes, we make them. Which size?"
    assert svc._with_intro(ctx, yes, []) == f"{intro} {yes}"  # no greeting: the intro goes first
    said = "Hi, I'm Zara, the AI assistant of Arifa Pack! Which size?"
    assert svc._with_intro(ctx, said, []) == said  # it said so already: no second line
    nameless = "I'm Arifa Pack's AI assistant. Which size?"  # 27 Dec: her name too, never a second line
    assert svc._with_intro(ctx, nameless, []) == f"{intro} Which size?"
    later = [HumanMessage("hi"), AIMessage("Hello! I'm Arifa Pack's AI assistant. How can I help?")]
    assert svc._with_intro(ctx, "Which size?", later) == "Which size?"  # only the first reply


def test_the_intro_is_in_the_buyers_language() -> None:
    svc, ctx = _service()
    ctx.language = "ar"
    out = svc._with_intro(ctx, "أهلاً بك في متجرنا ونحن سعداء بخدمتك دائماً. ما المنتج الذي تحتاجه؟", [])
    assert out.startswith("أنا زارا، المساعدة الذكية لشركة Arifa Pack!")


def test_the_ai_sees_today_the_needed_by_date_and_the_delivery_terms() -> None:
    deal = make_deal(DealStage.NEW)
    line = RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text="8325 container",
        spec={},
        quantity=Decimal(2000),
        unit="pcs",
        application=None,
        delivery_country="AE",
        delivery_city=None,
        needed_by=date(2027, 1, 20),
        delivery_terms="deliver",
    )
    ctx = AgentContext(
        deal=deal.model_copy(update={"requirements": (line,)}),
        spec=AgentRegistry().get(AiRole.LEAD_QUALIFICATION),
        channel="whatsapp",
        language="en",
        gateway=FakeCrmGateway(deal),
        prompts=DefaultPromptStore(),
    )
    facts = deal_facts(ctx)
    assert re.search(r"Today is \w+ \d{4}-\d{2}-\d{2}, \d{2}:\d{2} \(the buyer's time\)\.", facts)
    # fix.md 31 (28 Dec): the full date, never the database's "2027-01-20"
    assert "Needed by Wednesday 20 January 2027." in facts and "delivered or shipped" in facts


def test_a_status_line_names_the_product_never_a_price() -> None:
    """#313 (16 Dec): the live line names what the visitor asked for; words with a price give no name (the
    line becomes the general "Checking the details for you…")."""
    from kx.agents.runtime.middleware import _status_product

    ctx = AgentContext(
        deal=make_deal(DealStage.NEW),
        spec=AgentRegistry().get(AiRole.CONCIERGE),
        channel="web_chat",
        language="en",
        gateway=FakeCrmGateway(make_deal(DealStage.NEW)),
        prompts=DefaultPromptStore(),
    )
    assert _status_product(ctx, {"query": "aluminium containers"}) == "aluminium containers"
    assert _status_product(ctx, {"query": "containers at AED 0.25"}) is None
    assert _status_product(ctx, {}) is None


def test_a_detail_of_another_buyer_is_checked_once_then_the_fixed_line_never_whose() -> None:
    """#175 / #188 / #297 / #300 (15-16 Dec)."""
    from kx.agents.tools.service import _registered_answer
    from kx.core.contracts import ContactOutcome

    deal = make_deal(DealStage.NEW).model_copy(update={"salesperson_name": "Sara"})
    ctx = AgentContext(
        deal=deal,
        spec=AgentRegistry().get(AiRole.CONTACT_CAPTURE),
        channel="web_chat",
        language="en",
        gateway=FakeCrmGateway(deal),
        prompts=DefaultPromptStore(),
    )
    assert _registered_answer(ctx, ContactOutcome(phone="saved", email="saved")) is None
    assert (
        _registered_answer(ctx, ContactOutcome(phone="registered", email="registered", known_buyer=True))
        is None
    )
    phone = _registered_answer(ctx, ContactOutcome(phone="registered", email="saved"))
    assert phone is not None and "check the phone" in phone
    assert "already registered with us with a different email" in phone and "we'll use your email" in phone
    both = _registered_answer(
        ctx,
        ContactOutcome(
            phone="registered",
            email="registered",
            salesperson_phone="+971501110003",
            salesperson_email="sara@arifapack.com",
        ),
    )
    assert (
        both is not None
        and "+971501110003, sara@arifapack.com" in both
        and "Sara from our sales team" in both
    )


def test_the_wa_me_link_carries_a_signed_reference_the_inbound_side_reads_back() -> None:
    """#165 (16 Dec): the website gives a wa.me link; the buyer's first WhatsApp message carries the reference,
    which only this deal's link can produce."""
    from urllib.parse import unquote

    from kx.agents.runtime.links import ChannelLinks

    links = ChannelLinks("secret", None, whatsapp_number="+971 50 111 0000")
    deal = make_deal(DealStage.QUALIFIED).deal_id
    url = links.whatsapp_url(deal)
    assert url is not None and url.startswith("https://wa.me/971501110000?text=")
    message = unquote(url.split("text=", 1)[1])
    ref = message.rsplit("Ref: ", 1)[1]
    assert links.read(ref) == deal
    assert ChannelLinks("secret", None).whatsapp_url(deal) is None  # no number set: no link
