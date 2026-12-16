"""#323 (16 Dec, Hamthan): the English of a conversation, for the salesperson.

Every buyer message, AI reply and staff message on the deal timeline that is not in English gets its English
translation, written once with the FAST model and stored by the CRM beside the original (which stays as
written), so the salesperson can read, check and update the deal. The CRM asks only for a line that may not be
English; here the text's script decides first, then the buyer's stored language (the same rule as the reply
language), and an English line costs no model call. The translation is for staff only: it never goes to the
buyer, so it needs no price guard; it must keep every number as written.
"""

from __future__ import annotations

from typing import Final

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kx.agents.llm.service import ModelSet
from kx.agents.roles.language import reply_language
from kx.agents.runtime.context import RunLog
from kx.agents.runtime.runs import UsageMeter

SOURCE_CHARS: Final = 4000
STAFF_ENGLISH: Final = (
    "You translate one message from a sales conversation of ARIFA Packing, a packaging manufacturer in "
    "Ajman, UAE, into English for the company's salesperson. Translate faithfully and completely. Keep "
    "every number, amount, currency, unit, quantity, product code, size, date, name, email address, phone "
    "number and link exactly as written. Do not add, explain, shorten, correct or answer anything. "
    "already_english: true when the message is already written in English (then leave english empty)."
)


class StaffEnglish(BaseModel):
    """The one translation of a message line."""

    already_english: bool = False
    english: str = Field(default="", description="The faithful English translation of the whole message.")


def wanted(text: str, language: str | None) -> bool:
    """A line to translate: some text, in a language other than English (its script, then the buyer's)."""
    return bool(text.strip()) and reply_language(text, language) != "en"


async def translate(models: ModelSet, text: str, log: RunLog) -> str | None:
    """The English of `text`, or None when the model says it is English already. Raises on a model failure
    (the caller logs it; the line stays untranslated). Cost and tokens go to `log`."""
    read = await models.structured(StaffEnglish).ainvoke(
        [SystemMessage(STAFF_ENGLISH), HumanMessage(text.strip()[:SOURCE_CHARS])],
        {"callbacks": [UsageMeter(log)], "run_name": "staff_english"},
    )
    english = read.english.strip()
    return None if read.already_english or not english else english
