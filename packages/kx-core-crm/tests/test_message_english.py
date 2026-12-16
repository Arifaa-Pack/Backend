"""WP-H12d (step 13, 16 Dec): which message lines ask the agents for their English (#323).

The CRM's first look is cheap and deterministic: a letter outside ASCII, or a buyer whose stored language is
not English. The agents then decide with the text's script and make no model call for an English line.
"""

from __future__ import annotations

from kx.crm._shared.english import maybe_foreign


def test_a_line_with_letters_outside_ascii_or_from_a_non_english_buyer_asks_for_its_english() -> None:
    assert maybe_foreign("نحتاج ٥٠٠٠٠ زجاجة", "en")
    assert maybe_foreign("எனக்கு விலை வேண்டும்", None)
    assert maybe_foreign("aap ka rate kya hai", "hi")
    assert maybe_foreign("hello", "ar-AE")
    assert maybe_foreign("Café: 5 000 pièces", "en")  # an accent: the agents decide


def test_an_ascii_line_from_an_english_or_unknown_buyer_asks_for_nothing() -> None:
    assert not maybe_foreign("What is the price for 50,000 bottles?", "en")
    assert not maybe_foreign("OK, send it 👍", None)  # an emoji is not a letter
    assert not maybe_foreign("Thanks", "EN")
