"""The AI's own notes of a long chat (28 Dec, Hamthan, fix.md 31).

They said "next Saturday (likely 2 Jan 2027, to confirm)" while the CRM held 9 January 2027, and the
overview of the order followed the notes. "The saved deal always wins over the AI's notes, and the notes never
hold a date, quantity or price of their own": they keep what the CRM has no field for (what the buyer asked,
what we promised, how they talk). The model is told so, and because these are our own words a fixed rule may
check them (#304): a sentence with such a figure is left out. Sizes and product numbers ("8325", "30 cm") are
no figures of an order.
"""

from __future__ import annotations

import re
from typing import Final

NOTES_PROMPT: Final = (
    "Update the running notes of a B2B sales chat, in English, in at most 5 short lines: the products they "
    "talked about, what they use them for, the questions that are still open, what we promised, and how the "
    "buyer likes to talk. Never write a date or a day, a quantity, a delivery place or a price, not even as "
    "'to confirm': our records hold them and are always given beside your notes. No phone numbers and no "
    "email addresses."
)

_MONTH: Final = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
    r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_MONEY: Final = r"(?:AED|USD|SAR|QAR|OMR|INR|EUR|GBP|dirhams?|dollars?|rupees?|[$€£₹])"
_COUNTED: Final = (
    r"(?:pcs|pieces?|units?|kgs?|kilos?|kilograms?|tons?|tonnes?|cartons?|boxes|rolls?|packs?|bags?|sets?)"
)
_NUMBER: Final = r"\d[\d,.]*\s*(?:k|thousand|million)?"
_OF_AN_ORDER: Final = re.compile(
    rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b"  # 9 January, the 9th of January
    rf"|\b{_MONTH}\s+\d{{1,2}}\b"  # January 9
    r"|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b"
    r"|\b(?:today|tomorrow|tonight|(?:this|next|coming)\s+(?:week|month|year)|(?:in|within)\s+\w+\s+(?:day|week|month)s?)\b"
    rf"|{_MONEY}\s*\d|\b{_NUMBER}\s*{_MONEY}"
    rf"|\b{_NUMBER}\s*{_COUNTED}\b",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.;!?])\s+")


def without_figures(notes: str) -> str:
    """The notes without the sentences that hold a date, a quantity or a price."""
    lines = []
    for line in notes.splitlines():
        kept = " ".join(s for s in _SENTENCE.split(line.strip()) if not _OF_AN_ORDER.search(s))
        if kept.strip("-*• "):
            lines.append(kept)
    return "\n".join(lines)


__all__ = ["NOTES_PROMPT", "without_figures"]
