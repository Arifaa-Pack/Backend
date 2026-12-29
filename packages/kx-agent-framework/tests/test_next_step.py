"""What the AI may ask at the end of a reply, and nothing is promised on the website before the visitor has
said how to reach them (WP-H2, 15 Dec).

28 Dec (Hamthan, fix.md 29): only what the order still needs, also when it was asked before and not answered;
when nothing is missing, no question at all. Before, every reply ended with one (WP-H3)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from kx.agents.roles.registry import DefaultPromptStore, Phrase
from kx.agents.runtime.next_step import (
    Topic,
    alike,
    channel_asked,
    channel_chosen,
    detail_of,
    lately_asked,
    likeness,
    needed,
    once_asked,
    to_ask,
    twice_running,
    with_buyer_words,
    with_next_question,
)
from kx.agents.testing import FakeCrmGateway, make_deal, tool_call
from kx.core.contracts import ContactPatch, DealContext, DealStage, RequirementView, SiteManifest

PROMPTS = DefaultPromptStore()
WHERE = "Where should we deliver it (city and country), or will you collect it from our Ajman factory?"
CITY = "Which city and country should we deliver to?"
WHEN = "By when do you need it?"


def _line(
    product: str | None = "8325 container",
    qty: str | None = None,
    country: str | None = None,
    needed_by: date | None = None,
    terms: str | None = None,
    use: str | None = "restaurant take-away",
    unit: str = "pcs",
    city: str | None = None,
    spec: dict[str, object] | None = None,
) -> RequirementView:
    return RequirementView(
        requirement_id=uuid.uuid7(),
        product_sku=None,
        product_text=product,
        spec=spec or {},
        quantity=Decimal(qty) if qty else None,
        unit=unit,
        application=use,
        delivery_country=country,
        delivery_city=city,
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
    guest: bool = False,
    agreement: str | None = None,
) -> DealContext:
    deal = make_deal(stage)
    contact = deal.contact.model_copy(
        update={
            "has_phone": phone,
            "has_email": email,
            "preferred_channel": preferred,
            "name": name,
            "guest": guest,
        }
    )
    return deal.model_copy(update={"requirements": lines, "contact": contact, "agreement": agreement})


def asks(deal: DealContext, channel: str = "web_chat", **more: object) -> list[str]:
    return [n.question for n in needed(deal, channel, PROMPTS, "en", **more)]  # type: ignore[arg-type]


def details(deal: DealContext, channel: str = "web_chat") -> list[Phrase]:
    return [n.phrase for n in needed(deal, channel, PROMPTS, "en")]


def _complete(**update: object) -> DealContext:
    """Everything the order needs is known; `update` takes something away."""
    line = {
        "qty": "2000",
        "city": "Dubai",
        "country": "AE",
        "needed_by": date(2027, 1, 20),
        "terms": "deliver",
    }
    who = {"phone": True, "name": "Ahmed", "preferred": "whatsapp"}
    given = {k: update.pop(k) for k in list(update) if k in line}
    return _deal(_line(**{**line, **given}), **{**who, **update})  # type: ignore[arg-type]


def test_what_the_order_still_needs_in_the_order_a_salesperson_asks() -> None:
    """#184 / #238 / 27 Dec: product and quantity; the name; where the quotation goes; where to deliver, or
    that they collect it, in one question (fix.md 42); by when."""
    assert details(_deal()) == [Phrase.NEXT_PRODUCT]  # nothing else before we know what they want
    assert asks(_deal(_line())) == [
        "How many units of the 8325 container do you need?",
        "May I have your name?",
        "How would you like to receive the quotation: WhatsApp, email or Telegram?",
        WHERE,
        WHEN,
    ]
    foil = _deal(_line("Aluminium Foil 30 cm", unit="kg"))  # 27 Dec: foil in kg, never rolls
    assert asks(foil)[0] == "How many kg of the Aluminium Foil 30 cm do you need?"
    # what it is for is no question of ours any more: it helps only while a product is being chosen
    assert details(_deal(_line(qty="2000", use=None)))[0] is Phrase.NEXT_NAME


def test_when_nothing_is_missing_nothing_is_asked() -> None:
    """fix.md 29: "If nothing is missing, ask nothing." No other packaging, no "anything else?"."""
    assert asks(_complete()) == []
    assert asks(_complete(), channel="email") == []
    collects = _complete(city=None, country=None, terms="collect")
    assert asks(collects) == []  # who collects needs no city
    line = with_next_question("Let me check that for you.", _complete(), "web_chat", PROMPTS, "en")
    assert line == "Let me check that for you."


@pytest.mark.parametrize("stage", [DealStage.QUOTATION, DealStage.NEGOTIATION])
def test_once_we_quoted_only_the_order_itself_is_asked_about(stage: DealStage) -> None:
    open_ = _deal(_line(qty="2000"), stage=stage)  # no name, no channel: our quotation went out all the same
    assert details(open_) == [Phrase.NEXT_DELIVERY, Phrase.NEXT_NEEDED_BY]
    agreed = open_.model_copy(update={"agreement": "locked"})
    assert details(agreed) == []  # the order is our salesperson's
    assert details(open_.model_copy(update={"stage": DealStage.WON})) == []


@pytest.mark.parametrize(
    ("preferred", "phone", "email", "first"),
    [
        ("whatsapp", False, True, "What is your WhatsApp number, so we can send the quotation there?"),
        ("email", True, False, "What is your email address, so we can send the quotation there?"),
    ],
)
def test_the_address_of_the_channel_they_just_chose_comes_first(
    preferred: str, phone: bool, email: bool, first: str
) -> None:
    """fix.md 46: "send it by email" is followed by the email address, before the quantity."""
    deal = _deal(_line(), preferred=preferred, phone=phone, email=email, name="Ahmed")
    assert asks(deal)[0] == first
    assert asks(_deal(preferred=preferred, phone=phone, email=email))[0] == first  # even with no product yet


def test_a_telegram_buyer_is_asked_for_a_phone_or_an_email_after_the_name() -> None:
    """fix.md 45: a Telegram chat alone gives our team no way to call or write."""
    contact = "What is your phone number or email, so our team can reach you about the quotation?"
    deal = _complete(preferred="telegram", phone=False, name=None)
    assert asks(deal, channel="telegram") == ["May I have your name?", contact]
    assert asks(_complete(preferred="telegram", phone=False, email=True), channel="telegram") == []


def test_a_guest_is_on_record_and_never_asked_who_they_are() -> None:
    """28 Dec (fix.md 3): a website chat on a saved buyer's enquiry."""
    guest = _deal(_line(qty="2000"), guest=True)
    assert details(guest) == [Phrase.NEXT_DELIVERY, Phrase.NEXT_NEEDED_BY]


@pytest.mark.parametrize(
    ("city", "country", "terms", "asked"),
    [
        (None, None, None, Phrase.NEXT_DELIVERY),  # "where to, or will you collect it", in one question
        (None, "IN", None, Phrase.NEXT_CITY_IN),  # 30 Dec: "send to qatar": which city there
        (None, None, "deliver", Phrase.NEXT_CITY),
        ("Salem", "IN", None, None),  # a city means that we deliver there
        ("Ajman", "AE", None, Phrase.NEXT_AJMAN),  # our factory is there too
        ("Ajman", "AE", "deliver", None),
        (None, None, "collect", None),
    ],
)
def test_the_one_question_about_the_delivery(
    city: str | None, country: str | None, terms: str | None, asked: Phrase | None
) -> None:
    """fix.md 42: "deliver, or collect?" came after the buyer had named the city."""
    assert details(_complete(city=city, country=country, terms=terms)) == ([asked] if asked else [])


def test_a_quantity_in_cartons_that_waits_for_its_item_is_no_missing_quantity() -> None:
    waits = _complete(qty=None)
    assert details(waits) == [Phrase.NEXT_QUANTITY]
    line = waits.requirements[0].model_copy(update={"spec": {"cartons_pending": "5"}})
    assert details(waits.model_copy(update={"requirements": (line,)})) == []


def test_what_we_ask_only_once_in_a_conversation() -> None:
    """#298 (16 Dec): the email for documents, on WhatsApp and Telegram, after the summary; what "Ajman"
    means (fix.md 42)."""
    quoted = _complete(stage=DealStage.QUOTATION)
    email = "Could you also share your email address, so we can send you documents by email too?"
    assert asks(quoted, channel="whatsapp") == [email]
    assert asks(quoted) == asks(_complete(), channel="whatsapp") == []  # never on the website, nor before
    once = once_asked(["Thank you, Ahmed! " + email], PROMPTS, "en")
    assert once == {Phrase.NEXT_EMAIL_DOCUMENTS} and asks(quoted, channel="whatsapp", asked_once=once) == []
    ajman = "Will you collect it from our factory in Ajman, or should we deliver it to you in Ajman?"
    assert once_asked([f"Noted. {ajman}"], PROMPTS, "en") == {Phrase.NEXT_AJMAN}
    assert once_asked(["Would you like it on WhatsApp or by email?"], PROMPTS, "en") == frozenset()


def test_the_product_they_look_at_counts_until_one_is_saved() -> None:
    topic = Topic("Aluminium Foil (30 cm)", by_weight=True)
    assert asks(_deal(), topic=topic)[0] == "How many kg of the Aluminium Foil (30 cm) do you need?"
    assert asks(_deal(_line()), topic=topic)[0] == "How many units of the 8325 container do you need?"


# ------------------------------------------------------------------ asked before
def test_a_missing_detail_is_asked_again_but_never_in_three_replies_in_a_row() -> None:
    """Hamthan, 28 Dec: "ask only for something still missing that the order needs, even if it was asked before
    and not answered". What was not asked lately comes first."""
    open_ = needed(
        _deal(_line(qty="2000"), phone=True, name="Ahmed", preferred="whatsapp"), "whatsapp", PROMPTS, "en"
    )
    assert [n.question for n in open_] == [WHERE, WHEN]
    assert to_ask(open_, ()) == open_[0]
    assert to_ask(open_, (WHERE,)) == open_[1]
    assert to_ask(open_, (WHERE, WHEN)) == open_[0]  # both asked and still open: again
    said = ["Noted.", f"Sure. {WHERE}", "And which city should we deliver to?"]
    assert twice_running(said) == ("And which city should we deliver to?",)
    assert to_ask(open_, lately_asked(said), twice_running(said)) == open_[1]
    assert to_ask(open_[:1], lately_asked(said), twice_running(said)) is None  # rather nothing than nagging


def test_the_questions_of_our_last_three_replies_are_known() -> None:
    which = "Which container size would you like?"
    said = ["Hello! What do you need?", f"Sure. {which}", "Noted.", "We do both. By when? And where to?"]
    assert lately_asked(said) == (which, "By when?", "And where to?")
    assert channel_asked(["Would you like it on WhatsApp or by email?"])
    assert not channel_asked(["We are on WhatsApp and email.", "Is this your WhatsApp number?"])


def test_two_questions_are_alike_by_their_words_or_by_what_they_ask_for() -> None:
    which = "Which container size would you like?"
    assert likeness(which, "Which container size would you like") == 1.0
    assert likeness(which, WHEN) < 0.4
    assert (
        likeness(
            "\u60a8\u9700\u8981\u591a\u5c11\u4e2a\uff1f", "\u60a8\u9700\u8981\u591a\u5c11\u4e2a\u5462\uff1f"
        )
        > 0.8
    )
    assert alike("What date would suit you for the delivery?", WHEN)
    assert not alike(which, WHEN)


@pytest.mark.parametrize(
    ("question", "detail"),
    [
        ("And where should we ship the containers to?", Phrase.NEXT_DELIVERY),
        ("Which city is it for?", Phrase.NEXT_DELIVERY),
        ("Will you collect them from our factory?", Phrase.NEXT_DELIVERY),
        ("What date do you have in mind?", Phrase.NEXT_NEEDED_BY),
        ("When would you like to receive the order?", Phrase.NEXT_NEEDED_BY),
        ("How many of them would you like?", Phrase.NEXT_QUANTITY),
        ("How many do you use in a day?", None),  # their use is no order quantity (fix.md 7)
        ("Shall I send it on WhatsApp or by email?", Phrase.NEXT_CHANNEL),
        ("What is your mobile number or email?", Phrase.NEXT_CONTACT),
        ("Could I have your email?", Phrase.NEXT_EMAIL),
        ("And may I know your name?", Phrase.NEXT_NAME),
        (
            "\u0645\u062a\u0649 \u062a\u062d\u062a\u0627\u062c \u0627\u0644\u0637\u0644\u0628\u061f",
            Phrase.NEXT_NEEDED_BY,
        ),
        ("Do you need all 4 pots on that day, or in batches?", None),
    ],
)
def test_what_one_of_our_own_questions_asks_for(question: str, detail: Phrase | None) -> None:
    assert detail_of(question) is detail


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


def test_a_fixed_line_is_followed_by_what_the_order_still_needs() -> None:
    line = with_next_question("Let me check that for you.", _deal(_line()), "web_chat", PROMPTS, "en")
    assert line == "Let me check that for you. How many units of the 8325 container do you need?"
    arabic = needed(_deal(), "web_chat", PROMPTS, "ar")[0].question
    assert arabic.endswith("\u061f")


def test_the_buyers_own_words_go_with_a_channel_choice() -> None:
    """#306 / #177 (16 Dec): the AI reads the choice of channel itself, with negation and context (no word
    list); the buyer's own message goes with the choice, word for word, as the consent proof the CRM keeps
    and (28 Dec, fix.md 46) as the reason in the history of their deals."""
    chose = ContactPatch(email="a@b.com", preferred_channel="email", email_opt_in=True)
    kept = with_buyer_words(chose, " please email the quotation to a@b.com ")
    assert kept.consent_wording == "please email the quotation to a@b.com"
    assert kept.preferred_channel == "email" and kept.email_opt_in is True
    details = ContactPatch(email="a@b.com", phone="+971501234567")
    assert with_buyer_words(details, "my email is a@b.com") == details  # no choice made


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


async def test_on_the_website_nothing_is_passed_on_before_the_channel() -> None:
    """WP-H2 (live website test, 15 Dec): "our team will send it on WhatsApp" for a visitor who had typed a
    phone and an email but never chosen; the Requirement Summary went to WhatsApp the same moment. 28 Dec: the
    CRM waits for the channel itself; only the AI's own report could still be too early."""
    gw = FakeCrmGateway(_deal(_line(qty="2000", country="AE"), phone=True, email=True))
    (told,) = (await _web_turn(gw, tool_call("price_by_hand", {"why": "a 40 cm tray"}), "Which one?"))[0]
    assert "WhatsApp, by email or on Telegram" in told and gw.calls == []


@pytest.mark.parametrize("given", [{"phone": "+971501234567"}, {"email": "asha@biryani.ae"}])
async def test_one_way_to_reach_them_is_enough(given: dict[str, str]) -> None:
    """28 Dec (Hamthan, fix.md 29): "ask only what is missing". The website asked every visitor who gave a phone
    for the email as well (D-4 of 18 Nov, when both were needed to know a buyer; since #366 one is enough)."""
    gw = FakeCrmGateway(_deal(_line(qty="2000", country="AE")))
    said = " ".join(given.values())
    (told,) = (await _web_turn(gw, tool_call("set_contact", {"contact": given}), "Thanks.", said=said))[0]
    assert told.startswith("saved.") and "email address" not in told and "mobile number" not in told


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
    gw = FakeCrmGateway(_deal())
    contact = {"contact": {"name": "Ismail", "email": "ismail@gmial.com"}}
    (result,), _ = await _web_turn(gw, tool_call("set_contact", contact), "Noted.", said="ismail@gmial.com")
    ((_, patch),) = [c for c in gw.calls if c[0] == "set_contact"]
    assert patch.email is None and patch.name == "Ismail" and "NOT the email" in result
