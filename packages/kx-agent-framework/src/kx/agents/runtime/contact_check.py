"""#179 / #187 (15-16 Dec, Hamthan): the contact check, on the agent side.

Once the CRM holds the buyer's name, a phone or an email, and the country the order goes to, the backend
shows those details back in one message and asks the buyer to confirm: a check in words, never a button or a
form, and the quotation never waits for it. The values come from the CRM (`CrmGateway.contact_check`) and go
only into the message the buyer reads; the AI's history keeps a line naming the details shown, never their
values.

On the buyer's next message the AI reads their answer (one FAST reading with that line, #301: no word list
decides): which details they confirmed and which they said are wrong. A full confirmation is the double tick
(✓✓) in the CRM. A correction is saved like any other detail (`set_contact`), and the CRM then shows only the
changed detail again.

28 Dec (fix.md 28): when the order's summary goes out in the same reply, the details stand under its rows and
its one question asks for both (`check_rows`); and the same one reading takes the buyer's yes to the summary
before the first quotation, which goes to the salesperson whether or not they answer (decision 12).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, Field

from kx.agents.roles.registry import Phrase, PromptStore
from kx.core.contact_text import country_name
from kx.core.contracts import CheckKind

# the channels a written check fits (on a call the details are not read out)
CHECK_CHANNELS: Final = frozenset({"web_chat", "whatsapp", "telegram", "email"})
CHECK_MARK: Final = "[Contact check shown to the buyer:"
_LABELS: Final[dict[str, Phrase]] = {
    "name": Phrase.CHECK_NAME,
    "email": Phrase.CHECK_EMAIL,
    "phone": Phrase.CHECK_PHONE,
    "country": Phrase.CHECK_COUNTRY,
}

_READ: Final = (
    "We showed the buyer something and asked whether it is right. Read their reply, in any language."
)
_CONTACT_READ: Final = (
    "The contact details we hold for them ({kinds}). answered: true when the reply says whether those "
    "details are right (a yes, 'correct', a thumbs up, or a correction of one of them); false when it is "
    "about something else. wrong: the details the buyer says are wrong or gives anew (name, email, phone or "
    "country); empty when they agree."
)
_NO_CONTACT: Final = "No contact details were shown: answered is false and wrong is empty."
_ORDER_READ: Final = (
    "Their order, before our quotation: {order}. order_confirmed: true only when the reply says that this "
    "order is right as it stands (a yes to our question, 'correct', 'go ahead', a thumbs up); false when "
    "they change, add or ask something, or speak about something else."
)
_NO_ORDER: Final = "No order was shown: order_confirmed is false."


class CheckAnswer(BaseModel):
    """The one reading of the buyer's answer to what we showed them."""

    answered: bool
    wrong: list[CheckKind] = Field(default_factory=list)
    order_confirmed: bool = False


def check_reading(kinds: str | None, order: str | None) -> str:
    """The instruction of that reading. `kinds`: the contact details our last reply showed; `order`: the
    summary before the first quotation, in words, while it waits for their yes."""
    contact = _NO_CONTACT if kinds is None else _CONTACT_READ.format(kinds=kinds)
    return "\n\n".join((_READ, contact, _NO_ORDER if order is None else _ORDER_READ.format(order=order)))


def check_rows(
    details: Sequence[tuple[CheckKind, str]], prompts: PromptStore, language: str, *, country: bool = True
) -> tuple[str, ...]:
    """The stored details, one per line. `country` False: the order's own row above them names it."""
    return tuple(
        f"{prompts.phrase(_LABELS[kind], language)}: "
        f"{country_name(value, language) if kind == 'country' else value}"
        for kind, value in details
        if country or kind != "country"
    )


def check_message(details: Sequence[tuple[CheckKind, str]], prompts: PromptStore, language: str) -> str:
    """The message the buyer reads: the stored details, one per line, then the question."""
    lines = check_rows(details, prompts, language)
    return prompts.phrase(Phrase.CONTACT_CHECK, language).format(details="\n".join(lines))


def history_line(details: Sequence[tuple[CheckKind, str]]) -> str:
    """What the AI's history keeps of the check: which details were shown, never their values."""
    kinds = ", ".join(kind for kind, _ in details)
    return (
        f"{CHECK_MARK} {kinds}. Their values are not shown here. We asked only whether these contact details "
        "are correct: a yes confirms them and nothing else.]"
    )


def shown_in(text: str) -> str | None:
    """The details a check in this earlier reply of ours showed ("name, email, phone, country"), or None."""
    at = text.find(CHECK_MARK)
    if at < 0:
        return None
    rest = text[at + len(CHECK_MARK) :]
    return rest.split(".", 1)[0].strip() or None
