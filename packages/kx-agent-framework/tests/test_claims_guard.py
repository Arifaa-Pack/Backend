"""Live test 20 Nov: the model named certificates and a capacity no tool had given it. A claim stands only when
a tool result of the turn contains it; website replies are plain text."""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from kx.agents.guard.claims import facts_of, unsupported, without_claims
from kx.agents.guard.service import clip_for_channel, plain_text

LIVE_REPLY = (
    "Our factory meets international food-safety and quality standards. We hold ISO 9001 (quality management), "
    "ISO 14001, BRC Global Standard for Food Safety, HACCP certification, and CE marking for our equipment. "
    "We run high-speed forming lines that can handle up to 2,000,000 containers a month. "
    "Would you like our catalogue?"
)


def test_the_live_answer_loses_every_invented_claim() -> None:
    claims = unsupported(LIVE_REPLY, facts="")
    assert {"ISO 9001", "ISO 14001", "BRC", "HACCP", "CE marking"} <= set(claims)
    assert any("2,000,000" in c for c in claims)
    text = without_claims(LIVE_REPLY, "", "en")
    assert "ISO" not in text and "HACCP" not in text and "2,000,000" not in text
    assert text.startswith("Our factory meets") and "Would you like our catalogue?" in text
    # 4 Dec: the confirm line goes before the closing question, so the reply still ends with the question
    assert text.endswith(
        "Our team will confirm the certificates and production details for you. Would you like our catalogue?"
    )


def test_one_confirm_line_whichever_guards_fire_and_lines_are_kept() -> None:
    """4 Dec ("grammatically bad"): the claims and spec guards each appended a confirm line, and both glued a
    list into one line. Now the reply keeps its line breaks and gets one confirm line."""
    from kx.agents.guard.specs import without_specs

    reply = "Here are two options:\nThe 8325 holds 750 ml.\nWe are ISO 9001 certified.\nWhich one suits you?"
    once = without_claims(reply, "", "en")
    assert "ISO" not in once and "\nThe 8325 holds 750 ml.\n" in once
    twice = without_specs(once, "", "en")
    assert twice.count("will confirm") == 1 and twice.endswith("Which one suits you?")


def test_the_confirm_line_can_be_taken_out_when_the_buyer_did_not_ask_about_it() -> None:
    """WP-H3 (live website test, 15 Dec): "hi i need to know about foil 30cm" got "... Our team will confirm the
    certificates and production details for you." because the model called the foil food-grade. Whether the
    buyer asked is read once at the end of the turn (28 Dec, fix.md 7: a word list on their message took "per
    day 5kg" for a question), and then the line goes (`AgentService._ask_team`)."""
    from kx.agents.guard.promises import promised_answer, without_sentence
    from kx.agents.guard.specs import without_specs

    foil = "Our 30 cm foil is food-grade and ideal for takeaway. How many kg do you need?"
    size = "The 8325 holds 750 ml. Shall I add the lid?"
    for guarded, line, rest in (
        (
            without_claims(foil, "foil 30cm", "en"),
            "Our team will confirm the certificates and production details for you.",
            "How many kg do you need?",
        ),
        (without_specs(size, "", "en"), "Our team will confirm.", "Shall I add the lid?"),
    ):
        assert guarded == f"{line} {rest}" and promised_answer(guarded) == line
        assert without_sentence(guarded, line) == rest


def test_a_claim_the_tools_gave_stands() -> None:
    facts = facts_of(
        [
            HumanMessage("do you have ISO?"),
            AIMessage(content="", tool_calls=[{"name": "search_knowledge", "args": {}, "id": "1"}]),
            ToolMessage("[Certificates] Arifa Pack holds ISO 22000 and HACCP.", tool_call_id="1"),
        ]
    )
    assert unsupported("Yes, we hold ISO 22000 and HACCP certification.", facts) == []
    assert unsupported("We also hold BRC.", facts) == ["BRC"]


def test_capacity_needs_its_number_in_the_facts() -> None:
    assert unsupported("Our monthly production capacity is 5,000,000 pieces.", "") != []
    assert (
        unsupported("Our monthly production capacity is 5,000,000 pieces.", "capacity: 5,000,000 a month")
        == []
    )
    assert unsupported("The 8325 holds 1000 ml and comes 1 x 1000 pcs.", "") == []  # not a capacity claim


def test_arabic_reply_gets_the_arabic_confirmation() -> None:
    assert without_claims("لدينا شهادة الأيزو.", "", "ar") == "سيؤكد فريقنا لك الشهادات وتفاصيل الإنتاج."


def test_website_replies_are_plain_text() -> None:
    md = "Here is our foil:\n- **Aluminium Foil 30 cm** for everyday use\n1. **45 cm** for trays\n## Next"
    assert plain_text(md) == "Here is our foil:\nAluminium Foil 30 cm for everyday use\n45 cm for trays\nNext"
    assert "**" not in clip_for_channel(md, "web_chat")
    assert "**" in clip_for_channel(md, "whatsapp")  # WhatsApp renders *bold*; left as the model wrote it


def test_the_reply_must_be_in_the_visitors_script() -> None:
    from kx.agents.guard.language import wrong_language

    assert wrong_language("The 8325 is our classic container.", "ar")
    assert not wrong_language("الحاوية 8325 هي الأكثر طلبا.", "ar")
    assert not wrong_language("The 8325 is our classic container.", "en")  # Latin languages are not checked


LIVE_2DEC = (
    "The AC-8325 is a sturdy, food-grade container ideal for bulk storage and transport. It features a "
    "tight-fitting lid, is stackable, and meets the standard hygiene certifications for packaging. Could you "
    "let me know the approximate quantity you're looking to order?"
)


def test_a_certification_claimed_without_a_name_is_a_claim_too() -> None:
    """Live test 2 Dec: no certificate was named, but the reply said the container is food grade and meets
    certifications that no tool had given."""
    assert len(unsupported(LIVE_2DEC, "")) == 2
    text = without_claims(LIVE_2DEC, "", "en")
    assert "food-grade" not in text and "certification" not in text.replace("certificates", "")
    assert text.endswith("Could you let me know the approximate quantity you're looking to order?")
    assert unsupported("All our trays are certified for oven use.", "") == ["are certified"]
    # the second live answer wrote it with a non-breaking hyphen (U+2011): still a claim
    assert unsupported("The AC‑8325 is our robust, food‑grade container.", "") == ["food-grade"]
    assert unsupported("We manufacture the AC‑8325 in Ajman.", "") == []  # a product code, not a capacity


def test_a_question_or_an_offer_to_check_is_not_a_certification_claim() -> None:
    for text in (
        "Do you need food-grade containers?",
        "Let me check whether we have the certifications you need.",
        "The team will also be able to provide details on the machines and certifications involved.",
        "Our factory meets international food-safety and quality standards.",  # 20 Nov: kept, as before
    ):
        assert unsupported(text, "") == [], text


def test_a_certification_the_tools_or_the_buyer_gave_stands() -> None:
    assert unsupported("Our containers are food grade.", "aluminium containers, food grade, 1000 ml") == []
    assert unsupported("Yes, they are certified.", "[certificates] the factory is certified by sgs") == []
    buyer = facts_of([HumanMessage("Are your containers food-grade?")])
    assert unsupported("Yes, they are food-grade aluminium.", buyer) == []  # the buyer's own words


def test_the_buyers_own_words_may_be_repeated() -> None:
    """Live test 20 Nov: the guard cut "...for 20,000 pieces a month..." although the buyer had said it."""
    facts = facts_of([HumanMessage("We need about 20,000 pieces a month for our restaurants in Dubai.")])
    assert unsupported("Noted: 20,000 pieces a month for Dubai. May I have your name?", facts) == []
    assert unsupported("Noted: 20,000 pieces a month for Dubai.", "") == []  # demand, not our capacity
