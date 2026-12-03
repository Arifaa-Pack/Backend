"""D73 (WP-D11; OPEN_QUESTIONS #42, #124): the stop-word rules are English and Arabic only; other languages
reach the AI's stop tool. A request to delete the buyer's data is recognised by rule in both languages."""

from __future__ import annotations

import pytest

from kx.core import optout


@pytest.mark.parametrize("text", ["STOP", "Unsubscribe", "إيقاف", "please stop messaging me"])
def test_english_and_arabic_stops_still_match(text: str) -> None:
    assert optout.match(text).kind != "none"


@pytest.mark.parametrize("text", ["रोको", "बंद करो", "मुझे मैसेज मत करो"])
def test_hindi_words_are_no_longer_rules(text: str) -> None:
    """#42 (1 Dec): the Hindi entries came out; the AI recognises a stop in any other language."""
    assert optout.match(text).kind == "none"
    assert not any("ऀ" <= ch <= "ॿ" for w in optout.STOP_WORDS for ch in w)


@pytest.mark.parametrize(
    ("text", "deletion"),
    [
        ("Please delete my data and don't contact me again", True),
        ("احذف بياناتي من فضلك", True),
        ("Can you remove my details from your list?", True),
        ("delete the second line from the quote", False),
        ("stop", False),
    ],
)
def test_deletion_requests(text: str, deletion: bool) -> None:
    assert optout.is_deletion_request(text) is deletion
