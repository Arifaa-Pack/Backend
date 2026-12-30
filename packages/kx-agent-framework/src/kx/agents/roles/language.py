"""Buyer languages. Arifaa Pack sells worldwide in English, Arabic, Hindi, Tamil, Chinese and Sinhala;
the AI must answer in the language the buyer writes in (T17), and voice picks its speech vendor by it.

Script detection is deterministic and cheap: the five non-Latin languages each have their own Unicode
block, so the buyer's script tells us the language without an LLM call. Latin-script text is English when it
reads as English, else (transliterated Hindi ...) it goes on in the language of the chat, or the one stored on
the contact.
"""

from __future__ import annotations

import re
from typing import Final

DEFAULT_LANGUAGE: Final = "en"

LANGUAGE_NAMES: Final[dict[str, str]] = {
    "en": "English",
    "ar": "Arabic",
    "hi": "Hindi",
    "ta": "Tamil",
    "zh": "Chinese (Simplified)",
    "si": "Sinhala",
}

# (first code point, last code point, language) - checked in order
_SCRIPTS: Final = (
    (0x0600, 0x06FF, "ar"),
    (0x0750, 0x077F, "ar"),
    (0xFB50, 0xFDFF, "ar"),
    (0xFE70, 0xFEFF, "ar"),
    (0x0900, 0x097F, "hi"),
    (0x0B80, 0x0BFF, "ta"),
    (0x0D80, 0x0DFF, "si"),
    (0x4E00, 0x9FFF, "zh"),
    (0x3400, 0x4DBF, "zh"),
)
_FIRST_SCRIPT: Final = 0x0600  # no letter of the five languages stands before it
_MIN_SHARE: Final = 0.2  # a few foreign letters (a product name) do not switch the language
_LATIN: Final = re.compile(r"[a-z]+")
# Words of an English sentence somebody says to us, which Hindi or Arabic in Latin letters does not have ("aap
# ka price kya hai"): one of them, and a second one or two that prove little alone. An address is no such
# sentence ("Warehouse 12, behind the Oasis Mall and next to the ENOC station"): the chat stays in Arabic
_SAID_TO_US: Final = frozenset(
    {"i", "you", "your", "my", "we", "our", "what", "how", "when", "which", "please", "need", "want", "send"}
    | {"can", "could", "would"}
)
_ENGLISH: Final = frozenset(
    {"the", "have", "has", "will", "with", "for", "this", "that", "are", "not", "from", "it", "and"}
    | _SAID_TO_US
)
_FOOTER: Final = re.compile(r"\bconfidential|\bintended recipient|\bdisclaimer\b", re.IGNORECASE)
_PERHAPS: Final = frozenset(
    {"to", "me", "in", "on", "at", "of", "or", "if", "be", "by", "but", "all", "any", "now", "get", "give"}
    | {"make", "write", "more", "there", "after", "before", "only", "also", "just", "still"}
)


def normalise_language(tag: str | None, default: str = DEFAULT_LANGUAGE) -> str:
    """'ar-AE' / 'AR' / 'zh_Hans' -> 'ar' / 'ar' / 'zh'. Unknown or empty -> `default`."""
    if not tag:
        return default
    base = tag.replace("_", "-").split("-", 1)[0].strip().lower()
    return base or default


def detect_script_language(text: str) -> str | None:
    """The language implied by the dominant non-Latin script, or None for Latin / no letters."""
    counts: dict[str, int] = {}
    letters = 0
    for ch in text:
        if not ch.isalpha():
            continue
        letters += 1
        cp = ord(ch)
        if cp < _FIRST_SCRIPT:
            continue
        for lo, hi, lang in _SCRIPTS:
            if lo <= cp <= hi:
                counts[lang] = counts.get(lang, 0) + 1
                break
    if not counts or not letters:
        return None
    lang, n = max(counts.items(), key=lambda kv: kv[1])
    return lang if n / letters >= _MIN_SHARE else None


def written_in(text: str) -> str | None:
    """The language the buyer's own words are in: their script, or English when they read as English (30 Dec:
    a buyer on record as Arabic who goes on in English is answered in English). None: the words do not say
    ("8325 aluminium container", "10", "ok", an email address): 29 Dec, a buyer who writes Arabic answered
    so, and the next reply came in English."""
    if (script := detect_script_language(text)) is not None:
        return script
    if any(c.isalpha() and ord(c) >= _FIRST_SCRIPT for c in text):  # "احتاج" beside English product words
        return None
    own = _FOOTER.split(text, maxsplit=1)[0]  # the English small print under a company's email
    words = set(_LATIN.findall(own.casefold()))
    if not words & _SAID_TO_US:
        return None
    return "en" if len(words & _ENGLISH) > 1 or len(words & _PERHAPS) > 1 else None


def reply_language(text: str, contact_language: str | None) -> str:
    """Language to answer in: the buyer's own first, then the contact record, then English."""
    return written_in(text) or normalise_language(contact_language)


def language_name(code: str) -> str:
    return LANGUAGE_NAMES.get(normalise_language(code), code)
