"""A phone, email or Telegram id typed by a buyer or a colleague, as the CRM stores it, or refused with the
reason in plain words (#231, #312; #369: for the country chosen in the form's picker)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from kx.core.contact_text import bad_detail
from kx.core.errors import RuleViolation
from kx.core.identity import normalise_email, normalise_phone, normalise_telegram

_NORMALISE: Final[dict[str, Callable[[str], str]]] = {
    "phone": normalise_phone,
    "email": normalise_email,
    "telegram": normalise_telegram,
}


def normalised(kind: str, raw: str) -> str:
    """The stored form; 422 `invalid` with `field` and a sentence that says what is wrong and how to write
    it."""
    try:
        return _NORMALISE[kind](raw)
    except ValueError as exc:
        raise RuleViolation(
            bad_detail(kind, raw), reason="invalid", field=kind, cause=f"{kind}_invalid"
        ) from exc
