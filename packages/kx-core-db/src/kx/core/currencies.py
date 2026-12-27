"""The two currencies Arifa quotes in (27 Dec, the user; it replaces #6 / D72, the buyer's country currency).

AED is the standard: every price, chat message and quotation. US dollars are the only other one, when the
buyer asks for another currency; a request for any third currency is offered in dollars. Reading a buyer's
own message still knows every currency (`kx.core.price_guard`): they may write rupees, we never quote them.
"""

from __future__ import annotations

from typing import Final, Literal

QuoteCurrency = Literal["AED", "USD"]
STANDARD: Final[QuoteCurrency] = "AED"
QUOTE_CURRENCIES: Final[tuple[QuoteCurrency, ...]] = ("AED", "USD")


def quote_currency(wanted: str | None) -> QuoteCurrency:
    """The currency a new quotation is written in: dollars when they were asked for, else AED (also for a deal
    that still carries another currency from before 27 Dec)."""
    return "USD" if (wanted or "").strip().upper() == "USD" else STANDARD
