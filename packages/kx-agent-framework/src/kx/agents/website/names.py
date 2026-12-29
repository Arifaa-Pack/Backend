"""The visitor's own name and company, read from their message by the stronger model (28 Dec, fix.md 40; #186:
"a strong model, never the smallest").

"Say my name" stood on an enquiry as the buyer's name, beside "Ismail No No I" and "Lopozo I Want The". Fixed
rules cannot tell a name from the words around it, nor the answer to "could I have your name?" from a question
(#301: the AI reads what a buyer writes). It is asked only when a message may hold a name: the rules saw one,
or we asked for it last and have none. What it answers counts only when the visitor really wrote those words.
Pure: the call itself is the contact reader's.
"""

from __future__ import annotations

import re
from typing import Final

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kx.agents.runtime.next_step import asks_for_name
from kx.core.contact_text import tidy_name
from kx.core.contracts import ContactView

_WORDS: Final = re.compile(r"\w+")
_MOST_WORDS: Final = 6  # "Abdul Rahman bin Khalid Al Maktoum"
_COMPANY_CHARS: Final = 80
_MESSAGE_CHARS: Final = 1000
_OURS_CHARS: Final = 600

NAME_PROMPT: Final = (
    "You read ONE message a website visitor wrote in a chat with our sales assistant, in any language. Give "
    "the name and the company they say are THEIR OWN, copied exactly as they wrote them.\n"
    "- name: the person's name only, without a title and without the words before or after it: 'my name is "
    "ismail no no i want 8325 only' gives 'ismail'; 'lopozo i want it on telegram' gives 'lopozo'. Empty "
    "when they give no name of their own: they ask us to say, tell or guess it ('say my name'), they answer "
    "or ask something else, or it is the name of a product, a company or another person.\n"
    "- company: only when they say it is theirs or that they are from it ('ali from abc trading' gives 'abc "
    "trading'). A city or a country is no company.\n"
    "- on_record_is_wrong: true when the name we have on record is plainly no person's name ('Say My Name', "
    "'Ismail No No I'), or when the visitor says it is wrong or misspelled. False when we have none, and "
    "when it may be a person's name and they only give another one."
)


class NameReading(BaseModel):
    """What one message says about who the visitor is."""

    name: str | None = Field(default=None, description="their own name, as they wrote it; empty when none")
    company: str | None = Field(default=None, description="their own company, as they wrote it")
    on_record_is_wrong: bool = Field(default=False, description="the name we have is none, or they say so")


def may_hold_a_name(by_rule: str | None, contact: ContactView, last_reply: str | None) -> bool:
    """Is this message worth a reading? The rules saw another name than the one on record, or we asked for
    the name last and have none. A chat on a saved buyer's enquiry (`guest`) is never asked for one."""
    if by_rule is not None:
        return contact.name is None or by_rule.casefold() != contact.name.casefold()
    return not contact.name and not contact.guest and asks_for_name(last_reply or "")


def question(text: str, contact: ContactView, last_reply: str | None) -> list[BaseMessage]:
    return [
        SystemMessage(NAME_PROMPT),
        HumanMessage(
            f"Our last message: {(last_reply or '(none)')[-_OURS_CHARS:]}\n"
            f"The name on record: {contact.name or '(none)'}\n"
            f"The visitor's message: {text[:_MESSAGE_CHARS]}"
        ),
    ]


def to_save(reading: NameReading, text: str, contact: ContactView) -> dict[str, str | bool]:
    """The reading as contact details: only words the visitor wrote, and nothing that says what we have."""
    out: dict[str, str | bool] = {}
    name = tidy_name(reading.name or "")
    if name is not None and len(name.split()) <= _MOST_WORDS and _wrote(name, text):
        on_record = contact.name or ""
        if reading.on_record_is_wrong and name.casefold() != on_record.casefold():
            out = {"name": name, "name_corrected": True}
        elif not _said(name) <= _said(on_record):  # "Ahmed" on "Ahmed Khan" is the same name
            out = {"name": name}
    company = " ".join((reading.company or "").split()).strip(" .,;:!?-'\"")
    if (
        company
        and not contact.company
        and len(company) <= _COMPANY_CHARS
        and company.casefold() != str(out.get("name", contact.name or "")).casefold()
        and _wrote(company, text)
    ):
        out["company"] = company
    return out


def _said(text: str) -> set[str]:
    return set(_WORDS.findall(text.casefold()))


def _wrote(value: str, text: str) -> bool:
    """The visitor's own words: word for word, or as written in a script without spaces."""
    return _said(value) <= _said(text) or value.casefold() in " ".join(text.split()).casefold()
