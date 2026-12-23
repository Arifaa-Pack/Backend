"""#354 (19 Dec, Hamthan): the one rich-text format of the CMS, checked on save and drawn by the website.

A small Markdown: paragraphs (a blank line), `**bold**`, `*italic*`, lists (`- item`, `1. item`),
headings `## ...` and `### ...` (the page title is the only level-1 heading), and links `[label](target)`
whose target is a site path (`/contact`), `https://` / `http://`, `mailto:` or `tel:`. Plain text is valid
rich text, so every text saved before stays valid. Refused: HTML tags, images (they belong in the media
fields) and any other link target (`javascript:`, `data:` ...). Prices stay refused everywhere
(`kx.core.no_prices`).

The AI's knowledge base gets the same words without the formatting (`plain`), so its replies stay plain text.
"""

from __future__ import annotations

import re
from typing import Final

_TAG: Final = re.compile(r"<\s*/?\s*[A-Za-z][^>]*>")
_IMAGE: Final = re.compile(r"!\[[^\]]*\]\(")
_LINK: Final = re.compile(r"\[([^\]\n]*)\]\(([^)\s]*)\)")
_SAFE_TARGET: Final = re.compile(r"^(https?://\S+|/[^\s]*|mailto:\S+|tel:[+\d][\d\s-]*)$")
_BAD_HEADING: Final = re.compile(r"^(#|#{4,})\s", re.MULTILINE)
_BOLD: Final = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_ITALIC: Final = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])")
_HEADING: Final = re.compile(r"^#{2,3}\s+", re.MULTILINE)
_BULLET: Final = re.compile(r"^\s*(?:[-*]|\d+\.)\s+", re.MULTILINE)


def problem(text: str) -> str | None:
    """Why the text is not in the format (None: it is)."""
    if _TAG.search(text):
        return "HTML is not allowed in content: use bold, italic, lists, headings and links"
    if _IMAGE.search(text):
        return "images go in the media fields, not inside the text"
    for _, target in _LINK.findall(text):
        if not _SAFE_TARGET.match(target):
            return (
                f"a link must go to a site path (/contact), https://, mailto: or tel: (not {target[:40]!r})"
            )
    if _BAD_HEADING.search(text):
        return "use ## or ### for a heading inside the text (the page title is the main heading)"
    return None


def check(text: str) -> str:
    """The text, or ValueError naming the problem (pydantic turns it into the 422 `cms_invalid`)."""
    why = problem(text)
    if why is not None:
        raise ValueError(why)
    return text


def plain(text: str) -> str:
    """The same words without the formatting (for the AI's knowledge base and search)."""
    out = _LINK.sub(lambda m: m.group(1) or m.group(2), text)
    out = _BOLD.sub(r"\1", out)
    out = _ITALIC.sub(r"\1", out)
    out = _HEADING.sub("", out)
    return _BULLET.sub("", out)
