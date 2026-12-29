"""28 Dec (Hamthan, fix.md 40): only a real name is saved, without the words after it, and "my name is ..."
replaces a wrong one. The messages are the ones of the 27-28 Dec live tests."""

from __future__ import annotations

from typing import Any

import pytest

from kx.agents.runtime.next_step import asks_for_name
from kx.agents.testing import make_deal
from kx.agents.website import names
from kx.agents.website.names import NameReading
from kx.core.contracts import ContactPatch, ContactView
from kx.core.texts import TEXTS


def _contact(name: str | None, **more: Any) -> ContactView:
    return make_deal().contact.model_copy(update={"name": name, "company": None, **more})


@pytest.mark.parametrize(
    ("ours", "asked"),
    [
        ("Could I have your name? I'll put it on the quotation so it reaches you properly.", True),
        ("To send your quotation, could you share your name first?", True),
        ("Could I take your name so we can personalise your quotation?", True),
        ("What should I call you?", True),
        ("Where should the foil go? You can also tell me your name, so I know who I'm talking to.", True),
        ("How many kg do you need?", False),
        ("Shall I call it the 45 cm Blue Line?", False),
    ],
)
def test_our_own_question_for_a_name_is_seen(ours: str, asked: bool) -> None:
    assert asks_for_name(ours) is asked


@pytest.mark.parametrize("language", ["en", "ar", "hi", "ta", "zh", "si"])
def test_our_fixed_question_for_a_name_is_seen_in_every_language(language: str) -> None:
    assert asks_for_name(TEXTS.raw("ai.link_details_name", language))


@pytest.mark.parametrize(
    ("by_rule", "contact", "ours", "worth"),
    [
        (None, _contact(None), "Could I have your name?", True),
        (None, _contact(None), "How many kg do you need?", False),
        (None, _contact(None, guest=True), "Could I have your name?", False),  # a saved buyer's enquiry
        ("Lopozo", _contact(None), None, True),
        ("Lopozo", _contact("Say My Name"), None, True),
        ("Lopozo", _contact("lopozo"), None, False),  # what we have already
        ("Ismail", _contact("Ismail No No I"), None, True),  # the same first word, but no name
    ],
)
def test_only_a_message_that_may_hold_a_name_is_read(
    by_rule: str | None, contact: ContactView, ours: str | None, worth: bool
) -> None:
    assert names.may_hold_a_name(by_rule, contact, ours) is worth


@pytest.mark.parametrize(
    ("text", "reading", "record", "saved"),
    [
        ("say my name", NameReading(), None, {}),
        ("say my name", NameReading(name="Zara"), None, {}),  # ours, never the visitor's own words
        ("lopozo", NameReading(name="lopozo"), None, {"name": "Lopozo"}),
        (
            "my name is lopozo i want the quatation in telegram",
            NameReading(name="lopozo", on_record_is_wrong=True),
            "Say My Name",
            {"name": "Lopozo", "name_corrected": True},
        ),
        (
            "my name is ismail no no i want 8325 container only",
            NameReading(name="ismail", on_record_is_wrong=True),
            "Ismail No No I",
            {"name": "Ismail", "name_corrected": True},
        ),
        ("I'm Ali from ABC Trading", NameReading(name="Ali"), "Robert", {"name": "Ali"}),  # #380: a note
        ("my name is ahmed", NameReading(name="ahmed"), "Ahmed Khan", {}),
        ("i am ahmed khan", NameReading(name="ahmed khan"), "Ahmed", {"name": "Ahmed Khan"}),
        (
            "ali from abc trading",
            NameReading(name="ali", company="abc trading"),
            None,
            {"name": "Ali", "company": "abc trading"},
        ),
        ("from ajman", NameReading(name="1234", company="Ajman Foods"), None, {}),  # not what they wrote
        ("اسمي محمد علي", NameReading(name="محمد علي"), None, {"name": "محمد علي"}),
        ("我叫李明", NameReading(name="李明"), None, {"name": "李明"}),
    ],
)
def test_what_a_reading_saves(
    text: str, reading: NameReading, record: str | None, saved: dict[str, Any]
) -> None:
    assert names.to_save(reading, text, _contact(record)) == saved


def test_a_company_on_record_is_not_renamed_by_a_reading() -> None:
    reading = NameReading(name="ali", company="abc trading")
    saved = names.to_save(reading, "ali from abc trading", _contact(None, company="ABC Trading LLC"))
    assert saved == {"name": "Ali"}


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("  Ismail   Khan ", "Ismail Khan"),
        ("developer@ptexports.com", None),
        ("0501234567", None),
        ("", None),
    ],
)
def test_what_cannot_be_a_name_is_dropped_from_the_contact_details(given: str, kept: str | None) -> None:
    assert ContactPatch(name=given).name == kept


def test_the_tool_says_what_a_name_is() -> None:
    fields = ContactPatch.model_json_schema()["properties"]
    assert "say my name" in fields["name"]["description"]
    assert "no person's name" in fields["name_corrected"]["description"]
