"""WP-H2 / WP-H3 (live website test, 15 Dec): the chat never stops on a fixed line, and nothing is promised on
the website before the visitor has said how to reach them."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from kx.agents.roles.registry import DefaultPromptStore, Phrase
from kx.agents.runtime.next_step import channel_chosen, next_question, with_next_question
from kx.agents.testing import make_deal
from kx.core.contracts import DealContext, DealStage, RequirementView, SiteManifest

PROMPTS = DefaultPromptStore()


def _line(
    product: str | None = "8325 container",
    qty: str | None = None,
    country: str | None = None,
    needed_by: date | None = None,
    terms: str | None = None,
    use: str | None = "restaurant take-away",
    unit: str = "pcs",
) -> RequirementView:
    return RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text=product,
        spec={},
        quantity=Decimal(qty) if qty else None,
        unit=unit,
        application=use,
        delivery_country=country,
        delivery_city=None,
        needed_by=needed_by,
        delivery_terms=terms,  # type: ignore[arg-type]
    )


def _deal(
    *lines: RequirementView,
    phone: bool = False,
    email: bool = False,
    preferred: str | None = None,
    stage: DealStage = DealStage.NEW,
    name: str | None = None,
) -> DealContext:
    deal = make_deal(stage)
    contact = deal.contact.model_copy(
        update={"has_phone": phone, "has_email": email, "preferred_channel": preferred, "name": name}
    )
    return deal.model_copy(update={"requirements": lines, "contact": contact})


def ask(deal: DealContext, channel: str = "web_chat") -> str:
    return next_question(deal, channel, PROMPTS, "en")


def test_the_question_follows_what_the_quotation_still_needs() -> None:
    """#184 / #238 / #322 (15-16 Dec), 27 Dec: product and quantity; what it is for; the name once; where the
    quotation goes and that address; the delivery place; then by when, and collect or deliver; then a product
    that goes with it."""
    assert ask(_deal()) == "Which of our products are you looking for?"
    assert ask(_deal(_line())) == "How many units of the 8325 container do you need?"
    assert ask(_deal(_line("Aluminium Foil 30 cm", unit="kg"))) == (  # 27 Dec: foil in kg, never rolls
        "How many kg of the Aluminium Foil 30 cm do you need?"
    )
    assert ask(_deal(_line(qty="2000", use=None))).startswith("What will you be using the 8325 container for")
    sized = _line(qty="2000")
    assert ask(_deal(sized)) == "May I have your name?"  # 27 Dec: before the phone or email
    who = "Ahmed"
    assert "WhatsApp, email or Telegram" in ask(_deal(sized, phone=True, email=True, name=who))
    assert "email address" in ask(_deal(sized, preferred="email", name=who))  # the chosen channel's address
    # 19 Dec (Hamthan): writing on WhatsApp is no choice either; the buyer is asked once, then their words count
    assert "WhatsApp, email or Telegram" in ask(_deal(sized, phone=True, name=who), channel="whatsapp")
    assert ask(_deal(sized, phone=True, preferred="whatsapp"), channel="whatsapp") == "May I have your name?"
    named = {"email": True, "preferred": "email", "name": "Ahmed"}
    assert "Which city" in ask(_deal(sized, **named))  # type: ignore[arg-type]
    placed = _line(qty="2000", country="AE")
    assert ask(_deal(placed, **named)) == "By when do you need it?"  # type: ignore[arg-type]
    dated = _line(qty="2000", country="AE", needed_by=date(2027, 1, 20))
    assert "collect it from our Ajman factory" in ask(_deal(dated, **named))  # type: ignore[arg-type]
    done = _line(qty="2000", country="AE", needed_by=date(2027, 1, 20), terms="collect")
    assert ask(_deal(done, **named)) == (  # type: ignore[arg-type]
        "Which other packaging do you use along with the 8325 container, so I can suggest a good match?"
    )


def test_a_detail_asked_once_is_not_asked_again() -> None:
    """#183 (15 Dec): each detail at most once in a conversation; the next missing one comes instead."""
    deal = _deal(_line(qty="2000", country="AE"), phone=True, name="Ahmed", preferred="whatsapp")
    assert next_question(deal, "whatsapp", PROMPTS, "en") == "By when do you need it?"
    later = next_question(deal, "whatsapp", PROMPTS, "en", asked={"needed_by"})
    assert "collect it from our Ajman factory" in later
    # 19 Dec: on a chat the channel question too comes once (the chat still reaches the buyer); the website
    # asks again while it has nowhere to send the quotation
    open_ = _deal(_line(qty="2000", country="AE"), phone=True, name="Ahmed")
    assert next_question(open_, "telegram", PROMPTS, "en", asked={"channel"}) == "By when do you need it?"
    assert "WhatsApp, email or Telegram" in next_question(open_, "web_chat", PROMPTS, "en", asked={"channel"})


def test_a_detail_our_earlier_reply_asked_counts_as_asked() -> None:
    """#183: our own earlier replies tell which details were asked (never the buyer's words)."""
    from kx.agents.runtime.next_step import asked_details

    earlier = ["Thanks, Ahmed! By when do you need it?", "Great, the 8325 it is."]
    assert asked_details(earlier, PROMPTS, "en") == {"needed_by"}
    use = "Good choice! " + PROMPTS.phrase(Phrase.NEXT_USE, "en").format(product="8325 container")
    assert asked_details([use], PROMPTS, "en") == {"use"}  # 27 Dec: once, whatever the product is called
    assert asked_details([], PROMPTS, "en") == frozenset()


def test_on_whatsapp_a_missing_email_is_asked_once_after_the_summary() -> None:
    """#298 (16 Dec): with the reason, once, after the Requirement Summary went out; never on the website."""
    deal = _deal(_line(qty="2000", country="AE"), phone=True, name="Ahmed", stage=DealStage.QUOTATION)
    assert "send you documents by email" in next_question(deal, "whatsapp", PROMPTS, "en")
    assert next_question(deal, "whatsapp", PROMPTS, "en", asked={"email"}).startswith("Which other packaging")


def test_after_a_quote_it_asks_about_their_use_and_what_goes_with_it() -> None:
    deal = _deal(_line(), stage=DealStage.NEGOTIATION)
    assert ask(deal).startswith("Which other packaging")  # 27 Dec: never "anything else about the 8325?"
    assert ask(_deal(_line(use=None), stage=DealStage.NEGOTIATION)).startswith("What will you be using")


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


def test_the_buyers_own_words_go_with_a_channel_choice() -> None:
    """#306 / #177 (16 Dec): the AI reads the choice of channel itself, with negation and context (no word
    list); the buyer's own message goes with the choice, word for word, as the consent proof the CRM keeps."""
    from kx.agents.runtime.next_step import only_what_was_said
    from kx.core.contracts import ContactPatch

    chose = ContactPatch(email="a@b.com", preferred_channel="email", email_opt_in=True)
    kept, dropped = only_what_was_said(chose, "please email the quotation to a@b.com")
    assert kept.consent_wording == "please email the quotation to a@b.com" and dropped == []
    assert kept.preferred_channel == "email" and kept.email_opt_in is True
    details = ContactPatch(email="a@b.com", phone="+971501234567")
    assert only_what_was_said(details, "my email is a@b.com")[0].consent_wording is None  # no choice made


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


def test_no_contact_card_and_no_enquiry_form_in_the_chat() -> None:
    """#176 (15 Dec): the visitor types their details in the chat; the AI never shows a contact card or fills
    the enquiry form for them, so neither tool is offered on the website any more."""
    from kx.agents.roles.registry import SITE_TOOLS

    assert "ask_for_contact" not in SITE_TOOLS and "fill_enquiry_desk" not in SITE_TOOLS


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
