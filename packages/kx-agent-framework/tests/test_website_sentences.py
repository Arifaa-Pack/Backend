"""4 Dec: the website widget joins the SSE `delta` pieces as they arrive; the backend dropped the space between
sentences, so every reply read "Arifa Pack.Yes, we make ...". The pieces now give back the reply exactly."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from kx.agents.website.service import sentences


def test_pieces_keep_the_space_between_sentences() -> None:
    reply = "Hello, I'm the AI assistant. Yes, we make containers! Which size?\nThe 8325 fits 1 kg."
    pieces = sentences(reply)
    assert pieces == [
        "Hello, I'm the AI assistant. ",
        "Yes, we make containers! ",
        "Which size?\n",
        "The 8325 fits 1 kg.",
    ]
    assert "".join(pieces) == reply


@given(st.text(alphabet="ab .!?\n", max_size=80))
def test_joined_pieces_are_the_reply(text: str) -> None:
    assert "".join(sentences(text)) == text.strip()
