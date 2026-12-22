"""D73 (WP-D11; OPEN_QUESTIONS #42, #124) with #302 / #303 (16 Dec): the one fixed stop rule is English and
Arabic only (exactly STOP or UNSUBSCRIBE, or the Arabic word); other languages and other wordings, deletion
requests included, are read by the AI, which asks the buyer once to confirm."""

from __future__ import annotations

import pytest

from kx.core import optout


@pytest.mark.parametrize("text", ["STOP", "Unsubscribe", "إيقاف"])
def test_english_and_arabic_stop_words_match(text: str) -> None:
    assert optout.match(text).kind == "opt_out"


@pytest.mark.parametrize("text", ["please stop messaging me", "रोको", "बंद करो", "मुझे मैसेज मत करो"])
def test_other_wordings_and_languages_are_no_rules(text: str) -> None:
    """#42 (1 Dec), #302 (16 Dec): the AI recognises a stop in any other wording or language."""
    assert optout.match(text).kind == "none"
    assert not any("ऀ" <= ch <= "ॿ" for w in optout.STOP_WORDS for ch in w)


def test_deletion_requests_are_read_by_the_ai_not_a_rule() -> None:
    """#303 (16 Dec): no fixed deletion phrases any more (the AI reads the request and asks to confirm)."""
    assert not hasattr(optout, "is_deletion_request")
    assert not hasattr(optout, "DELETION_PHRASES")
