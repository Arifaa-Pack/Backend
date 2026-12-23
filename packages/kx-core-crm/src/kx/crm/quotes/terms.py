"""The terms printed under "Terms" on a quotation (#219, 16 Dec, Hamthan).

The standard lines are editable texts (`kx.core.texts` "buyer.quote_terms_*"; the manager edits them in
Settings, in English, and the AI translates; Arabic is built in); Arifa's own extra terms or disclaimer are
the setting `quote.extra_terms` (English and Arabic). The validity line prints only on a quotation that has
an end date (a negotiated price, #129-#131). The quotation prints in English or Arabic.
"""

from __future__ import annotations

from typing import Final

from kx.core.texts import TEXTS

TERMS_VALIDITY: Final = "buyer.quote_terms_validity"
TERMS_DELIVERY: Final = "buyer.quote_terms_delivery"
TERMS_EXW: Final = "buyer.quote_terms_exw"


def terms_language(language: str | None) -> str:
    """The quotation's language: Arabic for an Arabic-speaking buyer, otherwise English (the PDF's two)."""
    return "ar" if (language or "").split("-")[0].lower() == "ar" else "en"


def clauses_for(
    language: str, validity_days: int, exw: bool, *, dated: bool = True, extra: str | None = None
) -> list[str]:
    """The validity line (only when `dated`), the delivery estimate, EXW when the buyer collects from the
    factory, then the extra terms."""
    lang = terms_language(language)
    keys = ([TERMS_VALIDITY] if dated else []) + [TERMS_DELIVERY] + ([TERMS_EXW] if exw else [])
    out = [TEXTS.get(k, lang, days=validity_days) for k in keys]
    return [*out, extra] if extra else out
