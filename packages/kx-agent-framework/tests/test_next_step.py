"""WP-H2 / WP-H3 (live website test, 15 Dec): the chat never stops on a fixed line, and nothing is promised on
the website before the visitor has said how to reach them."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from kx.agents.roles.registry import DefaultPromptStore
from kx.agents.runtime.next_step import channel_chosen, next_question, with_next_question
from kx.agents.testing import make_deal
from kx.core.contracts import DealContext, DealStage, RequirementView, SiteManifest

PROMPTS = DefaultPromptStore()


def _line(
    product: str | None = "8325 container", qty: str | None = None, country: str | None = None
) -> RequirementView:
    return RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text=product,
        spec={},
        quantity=Decimal(qty) if qty else None,
        unit="pcs",
        application=None,
        delivery_country=country,
        delivery_city=None,
        needed_by=None,
    )


def _deal(
    *lines: RequirementView,
    phone: bool = False,
    email: bool = False,
    preferred: str | None = None,
    stage: DealStage = DealStage.NEW,
) -> DealContext:
    deal = make_deal(stage)
    contact = deal.contact.model_copy(
        update={"has_phone": phone, "has_email": email, "preferred_channel": preferred}
    )
    return deal.model_copy(update={"requirements": lines, "contact": contact})


def ask(deal: DealContext, channel: str = "web_chat") -> str:
    return next_question(deal, channel, PROMPTS, "en")


def test_the_question_follows_what_the_quotation_still_needs() -> None:
    assert ask(_deal()) == "Which of our products are you looking for?"
    assert ask(_deal(_line())) == "How many units of the 8325 container do you need?"
    assert "phone number or email" in ask(_deal(_line(qty="2000")))
    has_both = _deal(_line(qty="2000"), phone=True, email=True)
    assert "WhatsApp, email or Telegram" in ask(has_both)  # the website: the visitor chooses
    assert "Which city" in ask(has_both, channel="whatsapp")  # elsewhere the channel is where they wrote
    done = _deal(_line(qty="2000", country="AE"), email=True, preferred="email")
    assert ask(done) == "Is there anything else you would like to know about the 8325 container?"


def test_after_a_quote_it_offers_more_help() -> None:
    deal = _deal(_line(), stage=DealStage.NEGOTIATION)
    assert ask(deal).startswith("Is there anything else")


@pytest.mark.parametrize(
    ("preferred", "phone", "email", "chosen"),
    [
        (None, True, True, False),  # gave both, never chose (the live test: "we'll send it on WhatsApp")
        ("whatsapp", False, True, False),  # chose WhatsApp, no number yet
        ("whatsapp", True, False, True),
        ("email", False, True, True),
        ("telegram", False, False, True),  # the Telegram link joins them
    ],
)
def test_a_channel_counts_only_when_chosen_and_reachable(
    preferred: str | None, phone: bool, email: bool, chosen: bool
) -> None:
    assert channel_chosen(_deal(phone=phone, email=email, preferred=preferred)) is chosen


def test_the_safe_reply_never_stands_alone() -> None:
    line = with_next_question("Let me check that for you.", _deal(_line()), "web_chat", PROMPTS, "en")
    assert line == "Let me check that for you. How many units of the 8325 container do you need?"
    arabic = next_question(_deal(), "web_chat", PROMPTS, "ar")
    assert arabic.endswith("؟")


@pytest.mark.parametrize(
    ("words", "said"),
    [
        ("My name is Ismail and my email is ismail@gmail.com and phone is +91 7397737948", set()),
        ("i want in email", {"email"}),
        ("send it on WhatsApp please", {"whatsapp"}),
        ("i want the quatation in telegram", {"telegram"}),
        ("أرسله على الواتساب", {"whatsapp"}),
    ],
)
def test_a_channel_is_chosen_only_in_the_visitors_own_words(words: str, said: set[str]) -> None:
    """WP-H2 (live website test, 15 Dec): an address the visitor types is not a choice of channel."""
    from kx.agents.runtime.next_step import said_channels

    assert said_channels(words) == said


def test_the_model_cannot_choose_a_channel_or_give_consent_for_the_visitor() -> None:
    """WP-H2 (live test, 15 Dec): refused twice by request_quote, the model saved "email" and an email opt-in
    itself. D59: consent is the visitor's own yes."""
    from kx.agents.runtime.next_step import only_what_was_said
    from kx.core.contracts import ContactPatch

    guessed = ContactPatch(
        email="a@b.com", phone="+971501234567", preferred_channel="email", email_opt_in=True
    )
    kept, dropped = only_what_was_said(guessed, "my email is a@b.com and phone +971501234567")
    assert kept.preferred_channel is None and kept.email_opt_in is None and kept.email == "a@b.com"
    assert dropped == ["email_opt_in", "preferred_channel"]
    chosen, none = only_what_was_said(guessed, "please email it to me")
    assert chosen == guessed and none == []


async def _web_turn(
    gw: object, *script: object, said: str = "please prepare the quotation"
) -> tuple[list[str], object]:
    """One website turn with a scripted model; what each tool answered, and the context."""
    from langchain_core.messages import HumanMessage, ToolMessage

    from kx.agents.graphs.conversation import build_conversation_agent
    from kx.agents.llm.service import ModelSet
    from kx.agents.roles.registry import AgentRegistry
    from kx.agents.runtime.context import AgentContext
    from kx.agents.testing import ScriptedChatModel
    from kx.core.contracts import AiRole

    ctx = AgentContext(
        deal=gw.deal,  # type: ignore[attr-defined]
        spec=AgentRegistry().get(AiRole.LEAD_QUALIFICATION),
        channel="web_chat",
        language="en",
        gateway=gw,  # type: ignore[arg-type]
        prompts=PROMPTS,
        manifest=SiteManifest(
            revision=1, built_at=datetime.now(UTC), pages=(), families=(), products=(), chapters=()
        ),
    )
    out = await build_conversation_agent(ModelSet(ScriptedChatModel(script=list(script)))).ainvoke(
        {"messages": [HumanMessage(said)]}, context=ctx
    )
    return [str(m.content) for m in out["messages"] if isinstance(m, ToolMessage)], ctx


async def test_on_the_website_nothing_is_qualified_or_requested_before_the_channel() -> None:
    """WP-H2 (live website test, 15 Dec): "our team will send it on WhatsApp" for a visitor who had typed a
    phone and an email but never chosen; the Requirement Summary went to WhatsApp the same moment."""
    from kx.agents.testing import FakeCrmGateway, tool_call

    deal = _deal(_line(qty="2000", country="AE"), phone=True, email=True, stage=DealStage.QUALIFIED)
    gw = FakeCrmGateway(deal)
    results, _ = await _web_turn(gw, tool_call("try_qualify"), tool_call("request_quote"), "Which one?")
    assert all("WhatsApp, by email or on Telegram" in r for r in results)
    assert not [c for c in gw.calls if c[0] in ("try_qualify", "request_quote")]


async def test_the_contact_card_is_not_shown_once_we_have_their_details() -> None:
    """WP-H2: the visitor typed name, email and phone in the chat and was still sent to the card."""
    from kx.agents.testing import FakeCrmGateway, tool_call

    gw = FakeCrmGateway(_deal(_line(qty="2000"), email=True, preferred="email"))
    (result,), ctx = await _web_turn(gw, tool_call("ask_for_contact"), "Noted.")
    assert result.startswith("Not shown") and not ctx.log.site_actions  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        # one sentence that ends with a question: the answer stays, the fixed question follows (the review:
        # the whole answer was thrown away, every Arabic reply too)
        (
            "We make foil rolls in 30 cm and 45 cm widths, which width do you need?",
            "We make foil rolls in 30 cm and 45 cm widths, which width do you need? Q?",
        ),
        ("Thanks Ismail! Which width do you need?", "Thanks Ismail! Q?"),  # the closing question gives way
        ("Noted, Ismail.", "Noted, Ismail. Q?"),
        ("", "Q?"),
        ("Is ismail@gmail.com right?", "Is ismail@gmail.com right?"),  # it asks about the value already
        ("Hello! Q?", "Hello! Q?"),  # the model asked it word for word: never twice (live replay)
    ],
)
def test_the_confirm_question_never_loses_the_answer(reply: str, expected: str) -> None:
    from kx.agents.runtime.service import with_confirm_question

    assert with_confirm_question(reply, "Q?", "ismail@gmail.com") == expected
    assert with_confirm_question(reply, None, None) == reply


async def test_the_model_cannot_save_a_doubtful_email_on_the_website() -> None:
    """WP-H7: the model saved "ismail@gmial.com" as typed while the visitor was being asked about it."""
    from kx.agents.testing import FakeCrmGateway, tool_call

    gw = FakeCrmGateway(_deal())
    contact = {"contact": {"name": "Ismail", "email": "ismail@gmial.com"}}
    (result,), _ = await _web_turn(gw, tool_call("set_contact", contact), "Noted.", said="ismail@gmial.com")
    ((_, patch),) = [c for c in gw.calls if c[0] == "set_contact"]
    assert patch.email is None and patch.name == "Ismail" and "NOT the email" in result
