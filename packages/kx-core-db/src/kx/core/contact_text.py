"""WP-H7 (15 Dec): the buyer's email, phone and name in what they type or say, found by rules, not a model.

Live website test, 15 Dec (Hamthan): the email a visitor typed in the chat was often never saved. The AI
saved it only when the model chose to call `set_contact`, and the website sent its own copy only after the
reply. This is the rule layer that reads every website message first:

* **Emails.** Written plainly, with spaces ("ismail @ gmail . com", "ismail@gmail com"), spelled out ("ismail
  at gmail dot com", the way a voice transcript writes it) or with a full-width at sign. The domain is checked
  against the mail providers buyers use (gmail.com, outlook.com, yahoo.co.in, rediffmail.com, ...) and the
  real domain endings (.com, .ae, .in, .co.uk, ...). A domain one slip away from a provider ("gmial.com",
  "gmail.con", "hotmial.com") or an ending that does not exist (".comm", ".cmo") is a doubt, with the
  address the buyer probably meant: never corrected silently, the assistant asks. So is an "@" forgotten
  before a provider ("rizu.pots76gmail.com", 29 Dec).
* **Phones.** `phonenumbers` finds valid numbers in the text; a number written with its country code ("+91",
  "00971") is sure, one without it (we assumed the country) is a doubt. Quantities and sizes are never phones.
  Of two numbers, the one the buyer calls their WhatsApp is just that; a number that is no complete one
  ("+971 123") is asked about once (#380).
* **Names.** Only when said outright ("my name is ...", "name: ...", Arabic "my name is"); else the model's.
  A rule cannot tell where a name ends ("my name is ismail no no i want 8325"), so on the website it is only
  the hint that a name may be there, and what counts when no model can read it (28 Dec, fix.md 40).
* **Yes / no.** The answer to "is ... your email?" in the six chat languages.

Pure functions: no database, no model, no I/O. `kx.agents.website.contact_reader` saves what is sure, has the
stronger model look at a doubt, and makes the assistant ask once when a doubt remains; the enquiry desk checks
its own email field with `check_email`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal

import phonenumbers
from phonenumbers.geodata.locale import LOCALE_DATA

from kx.core.identity import phone_fault, try_normalise_phone
from kx.core.visible_text import visible_text

Kind = Literal["email", "phone"]
Doubt = Literal[
    "typo_domain",
    "no_at",  # 29 Dec: "rizu.pots76gmail.com" is no address yet: only the suggestion is one
    "unknown_ending",
    "spelled_out",
    "several",
    "no_country_code",
    "odd_address",
    "not_theirs",
    "incomplete",  # #380: "+971 123" is written like a phone and is none
]
Answer = Literal["yes", "no", "unclear"]

# the mail providers buyers write from (global, India, the Gulf) and our own test domain
PROVIDERS: Final = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "yahoo.co.in",
        "yahoo.in",
        "yahoo.co.uk",
        "ymail.com",
        "rocketmail.com",
        "hotmail.com",
        "hotmail.co.uk",
        "hotmail.in",
        "outlook.com",
        "outlook.in",
        "outlook.sa",
        "live.com",
        "live.in",
        "msn.com",
        "icloud.com",
        "me.com",
        "mac.com",
        "aol.com",
        "protonmail.com",
        "proton.me",
        "pm.me",
        "zoho.com",
        "zohomail.com",
        "zohomail.in",
        "gmx.com",
        "gmx.net",
        "mail.com",
        "email.com",
        "yandex.com",
        "yandex.ru",
        "rediffmail.com",
        "qq.com",
        "163.com",
        "126.com",
        "emirates.net.ae",
        "eim.ae",
        "kairoxaitech.com",
    }
)
# the providers in the order buyers use them (a slip is matched to the most used of the nearest)
_BY_USE: Final = (
    "gmail.com",
    "outlook.com",
    "hotmail.com",
    "yahoo.com",
    "icloud.com",
    "live.com",
    "yahoo.co.in",
    "rediffmail.com",
    "kairoxaitech.com",
    *sorted(
        PROVIDERS
        - {
            "gmail.com",
            "outlook.com",
            "hotmail.com",
            "yahoo.com",
            "icloud.com",
            "live.com",
            "yahoo.co.in",
            "rediffmail.com",
            "kairoxaitech.com",
        }
    ),
)
# endings that exist beyond the two-letter country codes (every two-letter ending is read as a country code)
ENDINGS: Final = frozenset(
    [
        "com",
        "net",
        "org",
        "edu",
        "gov",
        "mil",
        "int",
        "info",
        "biz",
        "name",
        "pro",
        "aero",
        "coop",
        "museum",
        "io",
        "ai",
        "app",
        "dev",
        "tech",
        "online",
        "store",
        "shop",
        "site",
        "xyz",
        "me",
        "tv",
        "cloud",
        "email",
        "live",
        "life",
        "world",
        "today",
        "agency",
        "digital",
        "solutions",
        "services",
        "company",
        "group",
        "global",
        "media",
        "news",
        "blog",
        "website",
        "space",
        "art",
        "design",
        "studio",
        "network",
        "systems",
        "center",
        "centre",
        "consulting",
        "finance",
        "capital",
        "ventures",
        "partners",
        "international",
        "business",
        "trade",
        "travel",
        "works",
        "one",
        "top",
        "club",
        "vip",
        "work",
        "asia",
        "ltd",
        "llc",
        "inc",
        "academy",
        "express",
        "delivery",
        "food",
        "restaurant",
        "kitchen",
        "catering",
        "market",
        "supply",
        "industries",
        "enterprises",
    ]
)
# endings that are a slip for ".com"
_COM_SLIPS: Final = frozenset(
    {"con", "cmo", "comm", "coom", "cpm", "vom", "xom", "ocm", "cim", "clm", "cm", "co"}
)

# "@", "(at)", " at ", and the Indian "at the rate (of)" (WP-H7 review, 15 Dec)
_SEP_AT: Final = r"(?:\s*@\s*|\s*[\(\[\{]\s*at\s*[\)\]\}]\s*|\s+at\s+(?:the|d)\s+rate(?:\s+of)?\s+|\s+at\s+)"
# a dot inside an address: "gmail.com", or spelled out with a space before it ("gmail . com", "gmail .com").
# A dot with a space after it and none before ends the sentence (17 Dec live test): "...@gmail.com. My name
# is ..." was read as gmail.com.my, and ".my" being a real ending, even as sure
_DOT: Final = r"(?:\.(?!\s)|\s+\.\s*)"
_SEP_DOT: Final = rf"(?:{_DOT}|\s*[\(\[\{{]\s*dot\s*[\)\]\}}]\s*|\s+dot\s+)"
# inside a spelled-out name part also "underscore" and "hyphen" / "dash"
_SEP_LOCAL: Final = rf"(?:{_SEP_DOT}|\s+(?:underscore|hyphen|dash)\s+)"
_LABEL: Final = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_LOCAL: Final = r"[a-z0-9](?:[a-z0-9._%+-]{0,62}[a-z0-9_])?"
# one piece of a spelled-out address: never a dot, so each dot is read one way only (the review found the old
# pattern backtracking for minutes on 50 characters of "a.b.c...", an anonymous visitor's denial of service)
_ATOM: Final = r"[a-z0-9_%+-]{1,64}"
# written plainly (spaces allowed around "@" and the dots); the ending is 2-24 letters. It may follow ":-" or
# "..." ("Email:-ahmed@gmail.com", a common Indian style)
_EMAIL: Final = re.compile(
    rf"(?<![\w%+])({_LOCAL})\s*@\s*((?:{_LABEL}{_DOT})+[a-z]{{2,24}})(?![\w-])", re.IGNORECASE
)
# "ismail@gmail com": the last dot missing before a known ending
_EMAIL_NO_DOT: Final = re.compile(
    rf"(?<![\w%+])({_LOCAL})\s*@\s*({_LABEL})\s+(com|net|org|in|ae|sa|co\.in|co\.uk)\b", re.IGNORECASE
)
# spelled out: "ismail at gmail dot com", "ismail dot k at the rate gmail.com", "ismail underscore k (at) ..."
_SPELLED: Final = re.compile(
    rf"(?<![\w%+.])({_ATOM}(?:{_SEP_LOCAL}{_ATOM}){{0,6}}){_SEP_AT}({_LABEL}(?:{_SEP_DOT}{_LABEL}){{0,4}})"
    rf"{_SEP_DOT}([a-z]{{2,24}})\b",
    re.IGNORECASE,
)
# "rizu.pots76gmail.com": the "@" forgotten before a provider (29 Dec, live check: the buyer was asked for "a
# phone number or email" as if nothing had come). Only providers whose name ends no ordinary word ("olive.com"
# is no live.com), and never a piece of a web address
_NO_AT: Final = re.compile(
    r"(?<![\w@.%+/:-])([a-z0-9][a-z0-9._%+-]{0,61}[a-z0-9_])("
    + "|".join(re.escape(p) for p in _BY_USE if len(p.partition(".")[0]) >= 5 and p != "email.com")
    + r")(?![\w@-]|\.\w)",
    re.IGNORECASE,
)
_AT_WORD: Final = re.compile(r"\bat\b|[\(\[\{]\s*at\s*[\)\]\}]", re.IGNORECASE)
# a label typed onto the address ("email-ahmed@gmail.com", "mailid.ahmed@...")
_GLUED_LABEL: Final = re.compile(r"^(?:e-?mail(?:-?id)?|mail(?:-?id)?|id)[-_.:]+(?=[a-z0-9])", re.IGNORECASE)
# the address or number is someone else's ("cc my colleague ali@firm.com")
_SOMEONE_ELSE: Final = re.compile(
    r"\b(?:colleague|boss|manager|friend|partner|wife|husband|brother|sister|son|daughter|assistant|"
    r"secretary|accountant|cc|copy|his|her|their|forward|also send|send (?:a )?copy)\b",
    re.IGNORECASE,
)
_MAIL_WORD: Final = re.compile(r"e-?\s?mail|\bmail\b|\bid\b|بريد|ايميل|إيميل|ईमेल", re.IGNORECASE)
_NOT_BEFORE: Final = re.compile(r"\b(?:not|no|instead of|wrong|old|was)\s*[:,-]?\s*$", re.IGNORECASE)
_DIGITS: Final = re.compile(r"(?<![\w+])\d[\d\s().-]{7,16}\d(?![\w])")
# an order, invoice, tracking or item number is no phone ("order 9876543210", "qty 9876543210")
_LABEL_BEFORE: Final = re.compile(
    r"\b(?:order|po|p\.o\.?|invoice|inv|bill|ref|reference|tracking|awb|qty|quantity|code|item|sku|part|"
    r"trn|vat|account|acc|iban|serial|batch|lot)\b[^\d\n]{0,12}$",
    re.IGNORECASE,
)
# "+971 123", "0097150", "050 123": written like a phone. Never "+100 pcs", a date or a code (#380)
_LIKE_A_PHONE: Final = re.compile(
    r"(?<![\w+.,/-])(?:(?:\+\s?|00)\d[\d\s().-]{2,15}\d|0\d{2}[\d\s().-]{1,12}\d)(?!\w)"
)
_FEWEST_DIGITS: Final = 5
# the number next to the word WhatsApp, with only small words between ("my WhatsApp number is +971 ...",
# "+971 ... (WhatsApp)")
_WHATSAPP: Final = re.compile(
    r"\bwhat'?s\s?app?\b|\bwats?\s?app\b|واتس\s?[اآأ]ب|व्हाट्सए?प|व्हाट्सऐप", re.IGNORECASE
)
_TO_NUMBER: Final = re.compile(
    r"[\s:=.-]*(?:(?:number|no|nr|num|is|on|at|me|to|رقم|هو|على)\b[\s:=.-]*){0,4}", re.IGNORECASE
)
_FROM_NUMBER: Final = re.compile(
    r"[\s(\[-]*(?:(?:is|it's|its|for|on|my|the|also|هو|على)\b[\s-]*){0,3}", re.IGNORECASE
)
# the buyers' countries for a number written without its code (the UAE is the default)
_OTHER_REGIONS: Final = ("IN", "SA", "OM", "QA", "KW", "BH", "PK", "LK", "EG", "GB")
_MOBILE: Final = (phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)
_UNIT_AFTER: Final = re.compile(
    r"^\s*(?:pcs|pieces?|pc|cartons?|ctns?|units?|boxes|packs?|kg|kgs|g|grams?|ml|cc|cm|mm|rolls?|aed|dhs?|"
    r"usd|inr|rs|sar|qty|sets?|sheets?|trays?|containers?|nos|numbers|قطعة|كرتون|درهم)\b",
    re.IGNORECASE,
)
# the visitor's own name only, said in the first person ("my name is", Indian English "myself Ismail") or as a
# form line at the start ("Name: Ahmed"). Never "the company / product name is ..." (WP-H7 review)
_NAME_SAID: Final = re.compile(
    r"(?:\bmy name is|\bmy name's|\bi am called|\bmyself|(?:^|[\n,;])\s*name\s*[:=-])\s+"
    r"([A-Za-zÀ-ɏ][A-Za-zÀ-ɏ.'-]*(?:\s+[A-Za-zÀ-ɏ][A-Za-zÀ-ɏ.'-]*){0,4})",
    re.IGNORECASE,
)
_NAME_AR: Final = re.compile(r"(?:اسمي|إسمي)\s+([؀-ۿ]+(?:\s+[؀-ۿ]+){0,2})")
_NAME_STOP: Final = re.compile(
    r"\s+(?:and|but|or|so|from|at|on|in|by|with|of|my|me|your|you|us|phone|number|mobile|email|mail|here|is|"
    r"am|are|was|i|i'm|we|our|the|a|an|this|that|it|its|it's|for|to|as|no|not|yes|ok|okay|only|just|now|then|"
    r"please|pls|thanks|thank|hello|hi|sir|madam|want|wants|need|needs|have|looking|would|like|can|could|will|"
    r"send|give|show|tell|contact|whatsapp|telegram|و|من)\b.*$",
    re.IGNORECASE,
)
_NOT_A_NAME: Final = frozenset(
    [
        "a",
        "an",
        "the",
        "not",
        "just",
        "also",
        "here",
        "there",
        "looking",
        "interested",
        "trying",
        "searching",
        "going",
        "ok",
        "okay",
        "fine",
        "good",
        "great",
        "sure",
        "ready",
        "new",
        "happy",
        "sorry",
        "back",
        "calling",
        "writing",
        "asking",
        "planning",
        "buying",
        "ordering",
        "for",
        "what",
        "it",
        "too",
        "very",
        "urgent",
        "about",
        "need",
        "want",
        "would",
        "like",
        "hi",
        "hello",
        "hey",
        "yes",
        "no",
        "thanks",
        "please",
        "on",
        "at",
        "via",
        "by",
        "later",
        "tomorrow",
        "now",
        "today",
        "anytime",
        "after",
        "before",
        "asap",
        "urgently",
        "immediately",
        "maybe",
        "sometime",
        "any",
        "in",
        "between",
        "sir",
        "madam",
        "weekdays",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "required",
        "important",
        "unknown",
    ]
)
_ARABIC_STOP: Final = frozenset({"رقم", "هاتف", "جوال", "ايميل", "إيميل", "بريد", "من", "في", "و"})
# the answer to "is ... your email?": words, not regex word boundaries (Hindi, Tamil and Sinhala words end in
# combining marks, where \b never matches: the review found "हाँ" and "नहीं" read as unclear)
_YES_WORDS: Final = frozenset(
    [
        "yes",
        "yeah",
        "yea",
        "yep",
        "yup",
        "ya",
        "correct",
        "right",
        "exactly",
        "confirmed",
        "confirm",
        "sure",
        "ok",
        "okay",
        "absolutely",
        "mine",
        "haan",
        "haa",
        "han",
        "ji",
        "theek",
        "sahi",
        "نعم",
        "ايوه",
        "أيوه",
        "إيه",
        "صح",
        "صحيح",
        "اي",
        "أكيد",
        "हाँ",
        "हां",
        "हा",
        "जी",
        "सही",
        "ठीक",
        "ஆம்",
        "ஆமா",
        "சரி",
        "ඔව්",
        "හරි",
    ]
)
_NO_WORDS: Final = frozenset(
    [
        "no",
        "nope",
        "nah",
        "not",
        "wrong",
        "incorrect",
        "nahi",
        "nahin",
        "galat",
        "لا",
        "غلط",
        "خطأ",
        "मत",
        "नहीं",
        "नही",
        "गलत",
        "இல்லை",
        "தவறு",
        "නැහැ",
        "නෑ",
        "වැරදි",
    ]
)
_CJK_YES: Final = ("是的", "是", "对", "對", "没错")
_CJK_NO: Final = ("不是", "不对", "错", "不")
_NOT_A_NO: Final = re.compile(r"\bno (?:problem|worries|issue)\b|\bnot a problem\b", re.IGNORECASE)
_YES_PHRASE: Final = re.compile(
    r"\bgo ahead\b|\bthat'?s (?:it|the one)\b|\bof course\b(?! not)", re.IGNORECASE
)
_WORD_SPLIT: Final = re.compile(r"[\s,.!?;:()\[\]\"'\u060c\u061f\u06d4\u0964|/-]+")


@dataclass(frozen=True, slots=True)
class Found:
    """One email or phone in the text: as found (normalised), as written, and whether it is sure."""

    kind: Kind
    value: str  # lower-case email / E.164 phone
    written: str  # as the buyer wrote it
    sure: bool
    doubt: Doubt | None = None
    suggestion: str | None = None  # what they probably meant (a typo), never saved without a yes


@dataclass(frozen=True, slots=True)
class ContactText:
    emails: tuple[Found, ...] = ()
    phones: tuple[Found, ...] = ()
    name: str | None = None
    whatsapp: Found | None = None  # #380: a second number, the one they called their WhatsApp

    @property
    def email(self) -> Found | None:
        """The email the buyer means: the last one they did not take back ("not a@x.com, b@x.com")."""
        return self.emails[-1] if self.emails else None

    @property
    def phone(self) -> Found | None:
        return self.phones[-1] if self.phones else None

    @property
    def empty(self) -> bool:
        return not (self.emails or self.phones or self.name or self.whatsapp)


def _plain(text: str) -> str:
    """The full-width at sign and dot (NFKC), and the typographic dashes, as a reader sees them (#380: an
    address copied from a contact card carries marks nobody sees)."""
    plain = unicodedata.normalize("NFKC", visible_text(text))
    return plain.replace("\u2011", "-").replace("\u2013", "-")


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s).lower().strip(".")


def distance(a: str, b: str) -> int:
    """Optimal string alignment distance (insert, delete, change, swap two neighbours): gmial -> gmail = 1."""
    rows = [list(range(len(b) + 1))]
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            row.append(min(rows[-1][j] + 1, row[j - 1] + 1, rows[-1][j - 1] + cost))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                row[j] = min(row[j], rows[-2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


def _ending(domain: str) -> str:
    return domain.rsplit(".", 1)[-1]


def _provider_slip(domain: str) -> str | None:
    """The provider a domain is one slip away from ("gmial.com", "gmail.con", "gmai.com"), or None. Nearest
    wins; on a tie the provider buyers use most (gmail before ymail)."""
    if domain in PROVIDERS:
        return None
    label, _, rest = domain.partition(".")
    best: tuple[int, int, str] | None = None
    for rank, p in enumerate(_BY_USE):
        plabel, _, prest = p.partition(".")
        whole = distance(domain, p)
        if whole == 1 and len(plabel) >= 4:
            score = 1
        elif (
            rest == prest
            and len(label) >= 4
            and len(plabel) >= 5
            and distance(label, plabel) <= 2 < len(label)
        ):
            score = 1 + distance(label, plabel)
        else:
            continue
        if best is None or (score, rank) < best[:2]:
            best = (score, rank, p)
    return best[2] if best else None


def check_email(written: str) -> Found | None:
    """One address as the buyer wrote it (a chat match or a form field): normalised and judged; None when it
    is not an address at all."""
    plain = _squash(_plain(written))
    m = re.fullmatch(rf"({_LOCAL})@((?:{_LABEL}\.)+[a-z]{{2,24}})", plain, re.IGNORECASE)
    if m is None:
        return None
    local, domain = m.group(1), m.group(2)
    value = f"{local}@{domain}"
    if ".." in local or local.startswith(".") or local.endswith("."):  # "is...ahmed@": ask about ahmed@
        tail = re.split(r"\.{2,}", local)[-1].strip(".")
        return Found("email", value, written, False, "odd_address", f"{tail}@{domain}" if tail else None)
    if (glued := _GLUED_LABEL.match(local)) is not None:  # "email-ahmed@gmail.com": ask about ahmed@gmail.com
        return Found("email", value, written, False, "odd_address", f"{local[glued.end() :]}@{domain}")
    if (slip := _provider_slip(domain)) is not None:
        return Found("email", value, written, sure=False, doubt="typo_domain", suggestion=f"{local}@{slip}")
    end = _ending(domain)
    fixed = f"{local}@{domain[: -len(end)]}com" if end in _COM_SLIPS else None
    if end in ("co", "cm") and domain not in PROVIDERS:  # one letter short of .com: asked once
        return Found("email", value, written, sure=False, doubt="unknown_ending", suggestion=fixed)
    if domain in PROVIDERS or len(end) == 2 or end in ENDINGS:
        return Found("email", value, written, sure=True)
    return Found("email", value, written, sure=False, doubt="unknown_ending", suggestion=fixed)


def _emails(text: str) -> list[tuple[int, Found]]:
    found: dict[str, tuple[int, Found]] = {}
    taken: list[tuple[int, int]] = []
    for m in _EMAIL.finditer(text):
        if (f := check_email(f"{m.group(1)}@{m.group(2)}")) is not None:
            found.setdefault(
                f.value,
                (m.start(), Found(f.kind, f.value, m.group(0).strip(), f.sure, f.doubt, f.suggestion)),
            )
            taken.append(m.span())
    for m in _EMAIL_NO_DOT.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue
        if (f := check_email(f"{m.group(1)}@{m.group(2)}.{m.group(3)}")) is not None:
            found.setdefault(
                f.value,
                (m.start(), Found(f.kind, f.value, m.group(0).strip(), f.sure, f.doubt, f.suggestion)),
            )
            taken.append(m.span())
    spelled_matches = _SPELLED.finditer(text) if _AT_WORD.search(text) else iter(())
    for m in spelled_matches:
        if any(a <= m.start() < b for a, b in taken) or "@" in m.group(0):
            continue
        local = _spelled_local(m.group(1))
        domain = re.sub(_SEP_DOT, ".", m.group(2), flags=re.IGNORECASE)
        f = check_email(f"{local}@{domain}.{m.group(3)}")
        if f is None:
            continue
        # "meet me at office dot com" is no address: a known provider (or a slip of one), or the word "email"
        host = f.value.split("@")[1]
        if host not in PROVIDERS and f.doubt != "typo_domain" and not _MAIL_WORD.search(text):
            continue
        spelled = Found("email", f.value, m.group(0).strip(), False, "spelled_out", f.suggestion)
        found.setdefault(f.value, (m.start(), spelled))
    if not found and (slip := _NO_AT.search(text)) is not None:
        meant = f"{slip.group(1)}@{slip.group(2)}".lower()
        return [(slip.start(), Found("email", "", slip.group(0), False, "no_at", meant))]
    return sorted(found.values(), key=lambda x: x[0])


def _spelled_local(spoken: str) -> str:
    """ "ismail dot k", "ismail underscore k", "ismail hyphen k" as written."""
    s = re.sub(r"\s+underscore\s+", "_", spoken, flags=re.IGNORECASE)
    s = re.sub(r"\s+(?:hyphen|dash)\s+", "-", s, flags=re.IGNORECASE)
    return re.sub(_SEP_DOT, ".", s, flags=re.IGNORECASE)


def _labelled(text: str, start: int) -> bool:
    """An order, invoice, tracking, quantity or item number, not a phone."""
    return _LABEL_BEFORE.search(text[max(0, start - 30) : start]) is not None


def _phones(text: str, region: str) -> list[tuple[int, Found]]:
    out: list[tuple[int, Found]] = []
    try:
        matches = list(phonenumbers.PhoneNumberMatcher(text, region, leniency=phonenumbers.Leniency.VALID))
    except Exception:
        matches = []
    spans: list[tuple[int, int]] = []
    for m in matches:
        spans.append((m.start, m.end))
        if _UNIT_AFTER.match(text[m.end :]) or _labelled(text, m.start):
            continue  # "20000 pieces" is a quantity, "order 9876543210" an order number
        value = phonenumbers.format_number(m.number, phonenumbers.PhoneNumberFormat.E164)
        # valid in the assumed country (the deal's, else the UAE): "050 123 4567" is as sure as "+971 ..."
        out.append((m.start, Found("phone", value, m.raw_string.strip(), sure=True)))
    # digits the matcher left: first as a mobile of the assumed country written without its leading 0
    # ("501234567" in the UAE), else the first of the buyers' other countries where it is a mobile (an
    # Indian "7397737948" on the UAE default): that guess is always asked about
    for d in _DIGITS.finditer(text):
        if any(a <= d.start() < b for a, b in spans) or _UNIT_AFTER.match(text[d.end() :]):
            continue
        if _labelled(text, d.start()):
            continue
        if (own := _valid_in(d.group(0), region)) is not None:
            out.append((d.start(), Found("phone", own, d.group(0).strip(), sure=True)))
            continue
        fit = next((v for r in _OTHER_REGIONS if r != region and (v := _valid_in(d.group(0), r))), None)
        if fit is not None:
            out.append((d.start(), Found("phone", fit, d.group(0).strip(), False, "no_country_code")))
    return sorted(out, key=lambda x: x[0])


def _whatsapp_apart(
    text: str, items: list[tuple[int, Found]]
) -> tuple[Found | None, list[tuple[int, Found]]]:
    """#380 (26 Dec): "my phone is +971 50 ... and my WhatsApp is +971 55 ...": two numbers, each with its
    use, so there is nothing to ask. Before, two numbers were always a doubt."""
    if len({f.value for _, f in items if f.sure}) != 2 or not all(f.sure for _, f in items):
        return None, items
    for word in _WHATSAPP.finditer(text):
        mine = next(
            (f for at, f in items if at >= word.end() and _TO_NUMBER.fullmatch(text, word.end(), at)), None
        )
        for at, f in reversed(items) if mine is None else ():
            end = at + len(f.written)
            if end <= word.start() and _FROM_NUMBER.fullmatch(text, end, word.start()):
                mine = f
                break
        if mine is not None:
            return mine, [(at, f) for at, f in items if f.value != mine.value]
    return None, items


def _incomplete(text: str, region: str) -> Found | None:
    """#380 (26 Dec): "+971 123" was dropped without a word, and the buyer believed we had their number."""
    for m in _LIKE_A_PHONE.finditer(text):
        written = m.group(0).strip()
        if sum(c.isdigit() for c in written) < _FEWEST_DIGITS:
            continue
        if _UNIT_AFTER.match(text[m.end() :]) or _labelled(text, m.start()):
            continue
        if (whole := try_normalise_phone(written, region)) is not None:  # "+971 050 123 4567"
            return Found("phone", whole, written, sure=True)
        return Found("phone", "", written, False, "incomplete")
    return None


def _valid_in(written: str, region: str) -> str | None:
    try:
        number = phonenumbers.parse(written, region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(number):
        return None
    if phonenumbers.number_type(number) not in _MOBILE:
        return None
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)


def _name(text: str) -> str | None:
    if (m := _NAME_AR.search(text)) is not None:
        words: list[str] = []
        for w in m.group(1).split():  # up to the first word that starts the next detail ("وبريدي", "ورقمي")
            bare = w.removeprefix("و") if len(w) > 2 else w
            if w in _ARABIC_STOP or any(bare.startswith(s) for s in _ARABIC_STOP if len(s) > 1):
                break
            words.append(w)
        return " ".join(words[:2]) or None
    if (m := _NAME_SAID.search(text)) is None:
        return None
    name = tidy_name(_NAME_STOP.sub("", m.group(1)))
    return None if name is None or name.split()[0].lower() in _NOT_A_NAME else name


def tidy_name(raw: str) -> str | None:
    """A name as we write it: "  ismail   khan." -> "Ismail Khan"; None when it cannot be one (no letter, a
    figure, an address)."""
    name = " ".join(raw.split()).strip(" .,;:!?-'\"")
    if not any(c.isalpha() for c in name) or any(c.isdigit() or c == "@" for c in name):
        return None
    return name.title() if name in (name.lower(), name.upper()) else name


def _kept(text: str, items: list[tuple[int, Found]]) -> tuple[Found, ...]:
    """Without the ones the buyer took back ("not a@x.com", "instead of ..."); several left = a doubt."""
    kept = [f for start, f in items if not _NOT_BEFORE.search(text[max(0, start - 20) : start])] or [
        f for _, f in items
    ]
    sure = {f.value for f in kept if f.sure}
    if len(sure) == 1 and len({f.value for f in kept}) > 1:  # "+971 ... about order 98765...": the sure one
        kept = [f for f in kept if f.sure]
    if len({f.value for f in kept}) > 1:
        last = kept[-1]
        kept = [*kept[:-1], Found(last.kind, last.value, last.written, False, "several", last.suggestion)]
    return tuple(kept)


def read_contact(text: str, region: str = "AE") -> ContactText:
    """The emails, phones and name in one message. `region`: the country assumed for a number written without
    its code (the deal's country, else the UAE)."""
    plain = _plain(text)
    emails = _emails(plain)
    without = plain
    for _, f in emails:  # the digits of an address are never a phone
        without = without.replace(f.written, " " * len(f.written))
    whatsapp, numbers = _whatsapp_apart(without, _phones(without, region))
    phones = _kept(without, numbers)
    if not phones and (odd := _incomplete(without, region)) is not None:
        phones = (odd,)
    return ContactText(
        emails=_theirs(plain, _kept(plain, emails)),
        phones=_theirs(without, phones),
        name=_name(without),
        whatsapp=_theirs(without, (whatsapp,))[0] if whatsapp is not None else None,
    )


def _theirs(text: str, found: tuple[Found, ...]) -> tuple[Found, ...]:
    """A sure value in a sentence about someone else ("cc my colleague ali@firm.com") is a doubt. Only the
    words around the value count, never the value itself (16 Dec: "cc@gmail.com" read its own "cc")."""
    out = []
    for item in found:
        f = item
        at = text.find(f.written)
        around = (
            re.split(r"[.!?\n]\s", text[:at])[-1] + " " + text[at + len(f.written) : at + len(f.written) + 40]
            if at >= 0
            else ""
        )
        if f.sure and _SOMEONE_ELSE.search(around):
            f = Found(f.kind, f.value, f.written, False, "not_theirs", f.suggestion)
        out.append(f)
    return tuple(out)


def answer_to_check(text: str) -> Answer:
    """The buyer's answer to "is ... your email / number?": yes, no, or unclear. Read in its first words; a
    yes and a no together ("yes but wrong", "ok no", "of course not") is unclear, never a yes."""
    t = _NOT_A_NO.sub(" ", _plain(text).strip().lower())
    words = [w for w in _WORD_SPLIT.split(t) if w][:8]
    yes = (
        any(w in _YES_WORDS for w in words)
        or any(w.startswith(_CJK_YES) for w in words[:2])
        or _YES_PHRASE.search(t) is not None
    )
    no = any(w in _NO_WORDS for w in words) or any(w.startswith(_CJK_NO) for w in words[:2])
    if yes and no:
        return "unclear"
    if no:
        return "no"
    return "yes" if yes else "unclear"


# #185 (15 Dec, Hamthan): a name from the email address itself ("ahmed.khan@..." gives "Ahmed Khan"),
# confirmed with the buyer by the contact check (#179); an address that is not a person's gives none: the AI
# asks once.
# A fixed rule on a contact detail (#301 keeps reading contact details as rules).
_ROLE_WORDS: Final = frozenset(
    {
        "account",
        "accounts",
        "admin",
        "associate",
        "billing",
        "buyer",
        "ceo",
        "contact",
        "desk",
        "director",
        "enquiries",
        "enquiry",
        "finance",
        "hello",
        "help",
        "hr",
        "info",
        "inquiry",
        "junior",
        "mail",
        "manager",
        "marketing",
        "noreply",
        "office",
        "order",
        "orders",
        "owner",
        "procurement",
        "purchase",
        "purchasing",
        "reception",
        "sales",
        "service",
        "services",
        "shop",
        "store",
        "support",
        "team",
        "work",
    }
)
_ADDRESS_PART: Final = re.compile(r"[a-z]+")


def name_from_email_address(address: str) -> str | None:
    """The person's name an email address spells ("ahmed.khan83@x.ae" -> "Ahmed Khan"), or None for a role
    address (info@, sales@, accounts@ ...) or one that does not read as a name."""
    local = address.split("@", 1)[0].lower()
    parts = _ADDRESS_PART.findall(local.replace("no-reply", "noreply"))
    if not parts or any(p in _ROLE_WORDS for p in parts) or len(parts) > 3:
        return None
    if len(parts) == 1 and len(parts[0]) < 3:
        return None
    if any(len(p) < 2 for p in parts):
        return None
    return " ".join(p.capitalize() for p in parts)


# #231 / #312 (16 Dec): what a person reads when a phone, email or Telegram id is refused (what is wrong and
# how to put it right); the log line keeps the cause (`phone_invalid` ...)
BAD_PHONE: Final = (
    "That phone number does not look right: write it with the country code, for example +971 50 123 4567."
)
BAD_EMAIL: Final = "That email address does not look right: check it, for example name@company.com."
BAD_TELEGRAM: Final = (
    "That Telegram chat id does not look right: it is the number of the buyer's chat with our bot "
    "(digits only)."
)
_BAD_DETAIL: Final[dict[str, str]] = {"email": BAD_EMAIL, "telegram": BAD_TELEGRAM}


def bad_detail(kind: str, raw: str) -> str:
    """The sentence for a refused phone, email or Telegram id. #369 (26 Dec): a phone says what is wrong for
    the country its code names, with an example of that country: "This phone number is too short for India
    (+91). Please write it in full, for example +91 81234 56789."."""
    if kind != "phone":
        return _BAD_DETAIL[kind]
    fault = phone_fault(raw)
    if fault.reason == "country_code":
        return "We do not know this country code. Please choose the country, for example +971 50 123 4567."
    if fault.region is None or fault.example is None:
        return BAD_PHONE
    where = f"{country_name(fault.region)} ({fault.dial_code})"
    wrong = {
        "too_short": f"This phone number is too short for {where}.",
        "too_long": f"This phone number is too long for {where}.",
    }.get(fault.reason, f"This does not look like a phone number of {where}.")
    return f"{wrong} Please write it in full, for example {fault.example}."


_SHORT_COUNTRY: Final = {"UAE": "AE", "UK": "GB", "USA": "US", "KSA": "SA"}


def country_code(written: str | None) -> str | None:
    """A country as its two letters ("qa", "Qatar", "UAE"); None when it is none we know. For what the AI
    read: it is asked for the letters and sometimes gives the name (28 Dec)."""
    word = (written or "").strip()
    short = word.upper().replace(".", "")
    code = _SHORT_COUNTRY.get(short, short)
    if len(code) == 2 and country_name(code) != code:
        return code
    return next((c for c in LOCALE_DATA if word and country_name(c).casefold() == word.casefold()), None)


def country_name(code: str, language: str = "en") -> str:
    """#179 (16 Dec): a country as the buyer reads it in the contact check ("AE" -> "United Arab Emirates",
    in Arabic for an Arabic chat), from the names the phone-number library ships; the code itself when
    unknown."""
    names = LOCALE_DATA.get(code.strip().upper(), {})
    for lang in (language.split("-", 1)[0].lower(), "en"):
        name = names.get(lang, "")
        if name.startswith("*"):  # "*<other language>": the name is held under that language
            name = names.get(name[1:], "")
        if name:
            return name
    return code.strip().upper()


_WITH_THE: Final = frozenset(
    {"AE", "BS", "CD", "CF", "DO", "GB", "GM", "KM", "KY", "MH", "MV", "NL", "PH", "SB", "SC", "US"}
)


def in_country(code: str, language: str = "en") -> str:
    """The name as it stands after "in" (30 Dec): "in the United Arab Emirates", "in Qatar"."""
    name = country_name(code, language)
    english = name == country_name(code) and code.strip().upper() in _WITH_THE
    return f"the {name}" if english else name
