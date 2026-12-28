"""Dates as people read them (28 Dec, Hamthan, fix.md 31): "Saturday 9 January 2027", never "next Saturday"
and never 2027-01-09. English and Arabic; every other language reads the English one, like the fixed texts."""

from __future__ import annotations

from datetime import date
from typing import Final

_DAYS: Final[dict[str, tuple[str, ...]]] = {
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
    "ar": ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"),
}
_MONTHS: Final[dict[str, tuple[str, ...]]] = {
    "en": (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ),
    "ar": (
        "يناير",
        "فبراير",
        "مارس",
        "أبريل",
        "مايو",
        "يونيو",
        "يوليو",
        "أغسطس",
        "سبتمبر",
        "أكتوبر",
        "نوفمبر",
        "ديسمبر",
    ),
}


def _names(table: dict[str, tuple[str, ...]], language: str | None) -> tuple[str, ...]:
    return table.get((language or "en").split("-", 1)[0].lower(), table["en"])


def long_date(day: date, language: str | None = "en") -> str:
    """ "9 January 2027"."""
    return f"{day.day} {_names(_MONTHS, language)[day.month - 1]} {day.year}"


def full_date(day: date, language: str | None = "en") -> str:
    """ "Saturday 9 January 2027"."""
    return f"{_names(_DAYS, language)[day.weekday()]} {long_date(day, language)}"
