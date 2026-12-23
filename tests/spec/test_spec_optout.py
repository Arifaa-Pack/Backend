"""WP14 spec: the SRS §8.1 STOP rules, one case per example sentence in the SRS (D18), as decided on 16 Dec
(#302 / #303): only a message that is exactly STOP or UNSUBSCRIBE (or the Arabic word) is a fixed rule, and it
is a stop WORD (the AI asks the buyer once to confirm; only a yes stops); every other wording is read by the AI
(no phrase list), deletion requests included."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.optout import (
    CONFIRMATION,
    FORBIDDEN_IN_CONFIRMATION,
    confirmation_text,
    match,
    match_voice,
)


@pytest.mark.parametrize("text", ["STOP", "Stop.", "stop", "unsubscribe", "UNSUBSCRIBE!", "إيقاف"])
def test_a_whole_message_stop_or_unsubscribe_is_the_one_fixed_rule(text: str) -> None:
    """Step 1 with #302: the word is the whole message: a stop word (the AI then asks to confirm)."""
    m = match(text)
    assert (m.kind, m.scope) == ("opt_out", "all") and m.rule.startswith("word:")


def test_the_stop_word_sets_the_confirmation_language() -> None:
    assert match("إيقاف").language == "ar" and match("STOP").language == "en"


@pytest.mark.parametrize(
    "text",
    [
        "CANCEL",
        "End",
        "QUIT",
        "don't message me",
        "Please remove me",
        "stop sending me messages",
        "stop, let me check",
        "stop, I meant 5,000 not 50,000",
        "use email instead",
        "email only please",
        "don't call me",
        "delete my information, don't contact me again",
        "احذف بياناتي ولا تراسلني",
    ],
)
def test_every_other_wording_is_read_by_the_ai_not_a_rule(text: str) -> None:
    """#302 / #303 (16 Dec): "cancel", "end", "quit", clear phrases, a stop inside a sentence, a channel
    preference and a deletion request are read by the AI with the conversation; no fixed rule decides."""
    assert match(text).kind == "none"


def test_ordinary_messages_are_not_stops() -> None:
    """Step 6: "too expensive" is negotiation (§12), not a stop."""
    for text in ("too expensive", "0.25 is high. Can you do 0.21?", "", "   ", "Can you deliver in 5 days?"):
        assert match(text).kind == "none"


def test_voice_stop_means_wait_and_the_call_ends_only_on_a_clear_request() -> None:
    """Step 10: on voice "stop" usually means "wait"; "stop calling me" stops calls; unclear -> ask."""
    assert match_voice("stop") == "wait" and match_voice("stop, let me talk") == "wait"
    assert match_voice("stop calling me") == "phone_stop" and match_voice("don't call me") == "phone_stop"
    assert match_voice("goodbye") == "end_call" and match_voice("I don't want this call") == "end_call"
    assert match_voice("hmm stop it there please") == "unclear"
    assert match_voice("what sizes do you have?") == "none"


@pytest.mark.parametrize("language", sorted(CONFIRMATION))
def test_the_confirmation_says_done_what_stops_and_how_to_restart_and_nothing_else(language: str) -> None:
    """Step 3: no apology, button, question, pause offer, discount or promotion; the company is named."""
    text = confirmation_text(language, "Arifa Pack")
    assert "Arifa Pack" in text and "{company}" not in text
    assert not any(word in text.casefold() for word in FORBIDDEN_IN_CONFIRMATION)


def test_unknown_language_falls_back_to_english() -> None:
    assert confirmation_text("fr", "Arifa Pack") == confirmation_text("en", "Arifa Pack")


@given(st.text(max_size=80))
def test_the_matcher_never_crashes_and_is_deterministic(text: str) -> None:
    assert match(text) == match(text)
