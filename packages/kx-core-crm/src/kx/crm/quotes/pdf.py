"""Quote PDF and Requirement Summary PDF: jinja2 HTML (RTL-capable) -> PDF, plus the buyer messages.

Engines (11 Nov, D37; platform docs Recommendation "Quote PDFs in Arabic"): headless Chromium on the
worker first, WeasyPrint as the backup. Every switch is logged and counted (`Kairox/VendorSwitch`,
field `pdf`).

The PDF bytes and the message body are hashed together into the send grant (see services.grants),
so what the MD approved is exactly what leaves the platform. Numbers are formatted from Decimal via
kx.core.money.display only: no float ever touches a printed price.
"""

from __future__ import annotations

import asyncio
import pathlib
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field, fields
from datetime import date
from decimal import Decimal
from functools import cached_property
from importlib.resources import files
from typing import Any, Final, Protocol, runtime_checkable

from jinja2 import Environment, PackageLoader, StrictUndefined
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from kx.core.causes import with_why
from kx.core.dates import long_date
from kx.core.logging import get_logger
from kx.core.metrics import emit_metric
from kx.core.money import display
from kx.core.texts import CATALOG, TEXTS
from kx.core.units import quantity_words
from kx.crm._shared.spec_words import plain_spec as plain_spec  # noqa: PLC0414 - part of this module's interface

log = get_logger(__name__)

RTL_LANGUAGES: Final = frozenset({"ar", "fa", "ur", "he"})

LABELS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "title": "Quotation",
        "to": "To",
        "date": "Date",
        "valid": "Valid until",
        "no": "#",
        "item": "Description",
        "qty": "Quantity",
        "unit_price": "Unit price",
        "amount": "Amount",
        "subtotal": "Subtotal",
        "vat": "VAT",
        "total": "Total",
        "terms": "Terms",
        "incoterm": "Incoterm",
        "delivery": "Estimated delivery",
        "delivery_note": "estimated, confirmed by our team",
        "version": "Version",
        "order_ref": "Enquiry reference ID",  # the deal number, as the AI calls it to the buyer (#374)
        "delivery_time": "Delivery time",
        "place": "Delivery place",
        "payment": "Payment terms",
        "bank": "Bank details",
        "account": "Account name",
        "bank_name": "Bank",
        "fx": "Exchange rate",
        "contact": "Your contact",
        "cartons": "units of",  # 4 Dec: an ERP pack is a "unit" (1 unit = 1*1000 PCS), not a carton
        "per_carton": "per unit of",
        "units_word": "units",  # #362 (26 Dec): a line counted in units ("6 units (6,000 pcs)")
        "brand": "Brand",
        "aed_ref": "For reference",
        "valid_on": "Prices are valid on {date}. Reading this later? "
        "Please check with our team before ordering",
        "valid_on_mobile": "on {mobile}",
    },
    "ar": {
        "title": "عرض سعر",
        "to": "إلى",
        "date": "التاريخ",
        "valid": "صالح حتى",
        "no": "#",
        "item": "الوصف",
        "qty": "الكمية",
        "unit_price": "سعر الوحدة",
        "amount": "المبلغ",
        "subtotal": "المجموع الفرعي",
        "vat": "ضريبة القيمة المضافة",
        "total": "الإجمالي",
        "terms": "الشروط",
        "incoterm": "شروط التسليم",
        "delivery": "موعد التسليم التقديري",
        "delivery_note": "تقديري، يؤكده فريقنا",
        "version": "الإصدار",
        "order_ref": "رقم مرجع الاستفسار",
        "delivery_time": "مدة التسليم",
        "place": "مكان التسليم",
        "payment": "شروط الدفع",
        "bank": "البيانات المصرفية",
        "account": "اسم الحساب",
        "bank_name": "البنك",
        "fx": "سعر الصرف",
        "contact": "جهة الاتصال",
        "cartons": "وحدة من",
        "per_carton": "للوحدة من",
        "units_word": "وحدة",
        "brand": "العلامة التجارية",
        "aed_ref": "للمرجع",
        "valid_on": "الأسعار صالحة بتاريخ {date}. إذا قرأت هذا العرض لاحقاً، يرجى التأكد مع فريقنا قبل الطلب",
        "valid_on_mobile": "على الرقم {mobile}",
    },
}

# §11.4: short and natural, the PDF attached, inviting a reply, signed with the salesperson's name (D11).
# The wording is editable by the manager / MD (kx.core.texts "buyer.quote_*", 18 Nov); built-ins there.
_WHAT_KEY: Final = {"final": "buyer.quote_what_final", "revision": "buyer.quote_what_revision"}
# D9 fallback when the AI wrote no cover line before approval: approved, natural, varied per quote.
OPEN_TO_DISCUSS_KEYS: Final = (
    "buyer.open_to_discuss_1",
    "buyer.open_to_discuss_2",
    "buyer.open_to_discuss_3",
)
OPEN_TO_DISCUSS: Final[dict[str, tuple[str, ...]]] = {  # the built-in lines (tests, reference)
    lang: tuple(
        t
        for k in OPEN_TO_DISCUSS_KEYS
        if (t := CATALOG[k].en if lang == "en" else CATALOG[k].builtin.get(lang))
    )
    for lang in ("en", "ar")
}


@dataclass(frozen=True, slots=True)
class Letterhead:
    """Seller identity printed on quotes: company.yaml, overlaid with the details staff set in the CRM
    (`kx.crm.company.service`, 18 Nov)."""

    name: str = "Kairox"
    address: str = ""
    trn: str = ""
    phone: str = ""
    email: str = ""
    logo: str = ""  # data:image/png|jpeg;base64,...
    bank_account_name: str = ""
    bank_name: str = ""
    iban: str = ""
    swift: str = ""
    team_mobile: str = ""  # #125: printed on the quote to check prices with the team


# D12(b): the letterhead fields every quote must print; empty or "REPLACE ..." is a placeholder
_REQUIRED_LETTERHEAD: Final = ("name", "address", "trn", "phone", "email")


def placeholder_fields(lh: Letterhead) -> list[str]:
    """CRM-18: the printed fields that still hold a placeholder: a required field that is empty, or any field
    that still says REPLACE (company.yaml ships with them until Arifa gives the real values). The bank details
    and the team mobile are printed only when set, so an empty one is not a placeholder."""
    text = {f.name: str(getattr(lh, f.name)) for f in fields(lh) if f.name != "logo"}
    empty = {k for k in _REQUIRED_LETTERHEAD if not text[k].strip()}
    return sorted(empty | {k for k, v in text.items() if "REPLACE" in v.upper()})


@dataclass(frozen=True, slots=True)
class SalesContact:
    """§11.2 "Contact: assigned salesperson's name, WhatsApp, email"."""

    name: str
    phone: str | None = None
    email: str | None = None


@dataclass(frozen=True, slots=True)
class DocLine:
    line_no: int
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    line_total: Decimal
    carton_qty: int | None = None  # #114: pieces per carton (the quantity is in whole cartons)
    brand: str | None = None  # #109: the item's brand (ARF is Arifa's own; NJM, NESTO ... other companies')
    # #362 (26 Dec): pieces in one unit of the line. Above 1, the quantity is in units and the price is per
    # unit ("6 units (6,000 pcs)", "320.00 per unit of 1,000 pcs"); 1 = a line in pieces (or kg), as before
    pieces_per_unit: int = 1


def carton_figures(
    quantity: Decimal,
    unit_price: Decimal,
    carton_qty: int | None,
    currency: str,
    *,
    pieces_per_unit: int = 1,
) -> tuple[Decimal | None, Decimal | None]:
    """The number of units and the price of one unit exactly as quote.html.j2 prints them, so the CRM's
    approval screen (CRM-03) and the buyer's PDF cannot disagree. #362 (26 Dec): a line in units already
    holds both (its quantity and its price). #114 (1 Dec), a line in pieces issued before then: "50,000 pcs =
    100 units of 500" and "AED 125.00 per unit of 500". (None, None) when the item is sold loose."""
    if pieces_per_unit > 1:
        return quantity, unit_price
    if not carton_qty:
        return None, None
    return quantity / carton_qty, display(unit_price * carton_qty, currency)


@dataclass(frozen=True, slots=True)
class QuoteDocument:
    """Everything printed on a quote. Built from frozen DB rows; contains no cost data by construction."""

    number: str
    version_no: int
    issued_on: date
    valid_until: date | None  # None: a list-price quote, no end date (#129-#131, 3 Dec)
    currency: str
    language: str
    buyer_name: str
    buyer_company: str | None
    lines: tuple[DocLine, ...]
    subtotal: Decimal
    vat_rate: Decimal
    vat_amount: Decimal
    total: Decimal
    incoterm: str
    clauses: tuple[str, ...]
    estimated_delivery: date | None
    letterhead: Letterhead = field(default_factory=Letterhead)
    kind: str = "initial"
    # §11.2 delivery and terms (D10: product default, salesperson sets or confirms)
    delivery_time_text: str | None = None
    delivery_place: str | None = None
    payment_terms_text: str | None = None
    fx_rate: Decimal | None = None  # AED per 1 unit of `currency`, printed when converted (§10)
    aed_reference: Decimal | None = None  # #8: the total in AED at the printed rate, once, for reference
    fx_rate_date: date | None = None
    salesperson: SalesContact | None = None
    # message only, never printed on the PDF (D9, §13.3)
    cover_note: str | None = None
    # the "To" block when the buyer gave no name (live test 18 Nov: it was printed empty)
    buyer_email: str | None = None
    buyer_phone: str | None = None
    change_summary: str | None = None
    # 19 Dec (Hamthan: "tell the buyer this deal is 003"): the order reference, the deal number
    order_ref: str | None = None

    @property
    def lang(self) -> str:
        return self.language if self.language in LABELS else "en"

    @property
    def direction(self) -> str:
        return "rtl" if self.language.split("-")[0] in RTL_LANGUAGES else "ltr"


def fmt_money(amount: Decimal, currency: str) -> str:
    return f"{display(amount, currency):,}"


def fmt_unit_price(amount: Decimal) -> str:
    """Per-piece prices keep up to 6 places (as approved) but at least 2: 0.227804, 1.50."""
    text = f"{amount.normalize():f}"
    whole, _, frac = text.partition(".")
    return f"{int(whole):,}.{frac.ljust(2, '0')[:6]}"


def fmt_rate(rate: Decimal) -> str:
    """FX rate as printed: 3.6725 (no trailing zeros, at least 2 places)."""
    text = f"{rate.normalize():f}"
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(2, '0')}"


def fmt_qty(quantity: Decimal | int) -> str:
    """A quantity as printed: whole numbers with thousands separators. #362: the pieces in one unit (an int,
    "per unit of 1,000 pcs") use it too."""
    quantity = Decimal(quantity)
    return f"{quantity:,.0f}" if quantity == quantity.to_integral_value() else f"{quantity:,}"


def _summary(doc: QuoteDocument) -> str:
    if len(doc.lines) != 1:
        return f"{len(doc.lines)} items"
    line = doc.lines[0]
    # 27 Dec: "12 pcs 73365" for 12 units of 1,000 (#362); the units first, the pieces beside
    said = quantity_words(line.quantity, line.pieces_per_unit, line.unit)
    return f"{said} of {line.description.split(' — ')[0]}"


def open_to_discuss(doc: QuoteDocument) -> str:
    """D9: the AI's cover line, else one of the approved variants, picked per quote so it varies."""
    if doc.cover_note:
        return doc.cover_note
    # only lines written in the buyer's language (Arabic has two built-in lines, English three)
    keys = [k for k in OPEN_TO_DISCUSS_KEYS if TEXTS.has(k, doc.lang)] or list(OPEN_TO_DISCUSS_KEYS)
    return TEXTS.raw(keys[sum(map(ord, f"{doc.number}/{doc.version_no}")) % len(keys)], doc.lang)


def quote_message(doc: QuoteDocument) -> tuple[str, str]:
    """(subject, body) of the message that carries the PDF, in the buyer's language (§11.4).

    The "open to discuss" line is in the message only, not in the PDF (D9); a revised quote says what
    changed (§13.3); the final quote has no discuss line (the price is agreed, §14)."""
    extra = ""
    if doc.change_summary:
        extra += f"\n\n{doc.change_summary}"
    if doc.kind != "final":
        extra += f"\n\n{open_to_discuss(doc)}"
    seller = doc.letterhead.name
    # 28 Dec (Hamthan): the buyer finds their enquiry from the message too, not only on the PDF (#374)
    reference = (
        " " + TEXTS.get("buyer.quote_reference", doc.lang, reference=doc.order_ref) if doc.order_ref else ""
    )
    values = {
        "number": doc.number,
        "reference": reference,
        "seller": seller,
        "name": doc.buyer_name.strip(),  # no "Hi Customer" (live test 18 Nov): an unknown name is left out
        "what": TEXTS.raw(_WHAT_KEY.get(doc.kind, "buyer.quote_what_other"), doc.lang),
        "summary": _summary(doc),
        "currency": doc.currency,
        "total": fmt_money(doc.total, doc.currency),
        "valid_until": long_date(doc.valid_until, doc.lang) if doc.valid_until else "",
        "issued_on": long_date(doc.issued_on, doc.lang),  # 30 Dec: "at our prices of 2026-12-29"
        "extra": extra,
        "signer": f"{doc.salesperson.name}, {seller}" if doc.salesperson else seller,
    }
    # #129-#131 (3 Dec): a list-price quote has no end date, so its message names the day of its prices
    key = "buyer.quote_body" if doc.valid_until else "buyer.quote_body_open"
    body = greeted(key, doc.lang, **values)
    return TEXTS.get("buyer.quote_subject", doc.lang, **values), body


_NAMELESS: Final = re.compile(r"\s+([,،:!])")
# the opening words up to the name: "Hi {name}," / "مرحباً {name}،" (a few words; no punctuation, no
# placeholder)
_GREETING: Final = re.compile(
    r"^(?P<greet>[^\n{,،:;!.?—]*?)(?P<gap>\s*)\{name\}(?P<gap2>\s*)(?P<mark>[,،:!]?)"
)


def greeted(key: str, lang: str, **values: str) -> str:
    """#133 (decided 3 Dec): when the buyer's name is not known the message opens with the plain greeting
    (`buyer.greeting_nameless`: "Hello," / "مرحباً،") instead of "Hi ," (live test 18 Nov: "Hi Customer";
    the summary caption said "Hi , here's"). Works on an edited text too; when the name is not in its
    opening words it is simply left out."""
    text = TEXTS.get(key, lang, **values)
    if values.get("name", "").strip():
        return text
    m = _GREETING.match(TEXTS.raw(key, lang))
    if m is None or len(m["greet"].split()) > 3:  # the name is not in a greeting: just leave it out
        first, sep, rest = text.partition("\n")
        return _NAMELESS.sub(r"\1", first) + sep + rest
    opening = len(m["greet"]) + len(m["gap"]) + len(m["gap2"]) + len(m["mark"])
    return TEXTS.raw("buyer.greeting_nameless", lang) + (m["mark"] or ",") + text[opening:]


class PdfEngine(Protocol):
    name: str

    async def render(self, html: str) -> bytes: ...


# infra M7: the quote HTML is ours, with the logo inline (data: URI) and system fonts, so the page may run no
# script and load nothing from anywhere; a buyer-typed field that slipped through escaping still cannot fetch
PDF_CSP: Final = (
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; img-src data:; '
    "style-src 'unsafe-inline'; font-src data:\">"
)
_HEAD: Final = re.compile(r"<head(\s[^>]*)?>", re.IGNORECASE)


def _locked(html: str) -> str:
    """The page with PDF_CSP as the first thing in its <head> (a CSP meta only applies inside <head>)."""
    head = _HEAD.search(html)
    if head is None:
        raise ValueError("PDF HTML has no <head>: the content security policy cannot be applied")
    return f"{html[: head.end()]}{PDF_CSP}{html[head.end() :]}"


class ChromiumEngine:
    """Headless Chromium `--print-to-pdf` (best Arabic shaping). Runs as a subprocess in /tmp, the only
    writable path on the read-only ECS task; `--no-sandbox` because the task runs as a non-root user
    without user namespaces, `--disable-dev-shm-usage` because Fargate's /dev/shm is small."""

    name = "chromium"

    def __init__(self, path: str, timeout_s: float = 30.0) -> None:
        self._path = path
        self._timeout = timeout_s

    async def render(self, html: str) -> bytes:
        with tempfile.TemporaryDirectory(prefix="kx-pdf-") as tmp:
            src, out = pathlib.Path(tmp) / "doc.html", pathlib.Path(tmp) / "doc.pdf"
            src.write_text(_locked(html), encoding="utf-8")
            proc = await asyncio.create_subprocess_exec(
                self._path,
                "--headless",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--no-pdf-header-footer",
                # infra M7: no remote font and no network (on top of the page's CSP, see _locked); not
                # --blink-settings=scriptEnabled=false: with it headless Chromium writes no PDF at all
                "--disable-remote-fonts",
                "--proxy-server=127.0.0.1:0",
                "--proxy-bypass-list=<-loopback>",
                "--disable-extensions",
                "--no-first-run",
                f"--print-to-pdf={out}",
                src.as_uri(),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            _, err = await asyncio.wait_for(proc.communicate(), self._timeout)
            if proc.returncode != 0 or not out.exists():
                raise RuntimeError(f"chromium exited {proc.returncode}: {err.decode(errors='replace')[:300]}")
            return out.read_bytes()


class WeasyPrintEngine:
    name = "weasyprint"

    async def render(self, html: str) -> bytes:
        def run() -> bytes:
            from weasyprint import HTML  # type: ignore[import-untyped]  # noqa: PLC0415 - heavy (Pango)

            data: bytes = HTML(string=html).write_pdf()
            return data

        return await asyncio.to_thread(run)


async def render_pdf(html: str, engines: Sequence[PdfEngine], company: str = "") -> bytes:
    """First engine that works wins (D37: Chromium -> WeasyPrint). A switch is logged and counted."""
    last: Exception | None = None
    for i, engine in enumerate(engines):
        try:
            data = await engine.render(html)
        except Exception as exc:
            last = exc
            log.warning("pdf.engine_failed", engine=engine.name, error=str(exc)[:300], **with_why({}, exc))
            continue
        if i > 0:
            emit_metric("VendorSwitch", 1, company=company or "unknown", field="pdf", vendor=engine.name)
        return data
    raise RuntimeError("no PDF engine could render the document") from last


class QuoteRenderer:
    """Renders QuoteDocument / SummaryDocument -> HTML -> PDF through the engine chain (D37)."""

    def __init__(self, engines: Sequence[PdfEngine] | None = None, company: str = "") -> None:
        self.engines: tuple[PdfEngine, ...] = tuple(engines) if engines else (WeasyPrintEngine(),)
        self._company = company

    @cached_property
    def _env(self) -> Environment:
        env = Environment(
            loader=PackageLoader("kx.crm", "templates"),
            autoescape=True,
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        env.filters.update(money=fmt_money, unit_price=fmt_unit_price, qty=fmt_qty, rate=fmt_rate)
        return env

    @cached_property
    def _css(self) -> str:
        return files("kx.crm").joinpath("templates/quote.css").read_text(encoding="utf-8")

    def html(self, doc: QuoteDocument) -> str:
        return self._env.get_template("quote.html.j2").render(doc=doc, t=LABELS[doc.lang], css=self._css)

    def summary_html(self, doc: SummaryDocument) -> str:
        return self._env.get_template("requirement_summary.html.j2").render(
            doc=doc, t=summary_labels(doc.lang), css=self._css
        )

    async def pdf(self, doc: QuoteDocument) -> bytes:
        return await render_pdf(self.html(doc), self.engines, self._company)

    async def summary_pdf(self, doc: SummaryDocument) -> bytes:
        return await render_pdf(self.summary_html(doc), self.engines, self._company)


# ---------------------------------------------------------------- §6.5 / §8.2 Requirement Summary (no prices)
SUMMARY_LABELS: Final[dict[str, dict[str, str]]] = {
    "en": {
        "title": "Requirement Summary",
        "to": "For",
        "date": "Date",
        "ref": "Reference",
        "item": "Product",
        "qty": "Quantity",
        "spec": "Specification",
        "delivery": "Delivery",
        "needed_by": "Needed by",
        "next": "Next steps",
        "next_text": "Our sales team is preparing your quotation. You'll receive it shortly.",
        "no_prices": "This summary lists what you asked for. Prices follow in your quotation.",
        # #286 (16 Dec): the quantity and the packing in plain words
        "units": "units",
        "packing": "Packing",
        "cartons_of": "{cartons} cartons of {pcs} pcs",
        "cartons_of_units": "{cartons} cartons of {units} units",  # #284: counted in units
    },
    "ar": {
        "title": "ملخص الطلب",
        "to": "إلى",
        "date": "التاريخ",
        "ref": "المرجع",
        "item": "المنتج",
        "qty": "الكمية",
        "spec": "المواصفات",
        "delivery": "التسليم",
        "needed_by": "مطلوب بحلول",
        "next": "الخطوات التالية",
        "next_text": "يقوم فريق المبيعات لدينا بإعداد عرض السعر. سيصلك قريباً.",
        "no_prices": "يعرض هذا الملخص ما طلبته. ستصلك الأسعار في عرض السعر.",
        "units": "وحدة",
        "packing": "التعبئة",
        "cartons_of": "{cartons} كرتونة، في كل منها {pcs} قطعة",
        "cartons_of_units": "{cartons} كرتونة، في كل منها {units} وحدة",
    },
}


def summary_labels(lang: str) -> dict[str, str]:
    """The PDF's labels; its two sentences are editable texts (kx.core.texts, 18 Nov)."""
    return {
        **SUMMARY_LABELS.get(lang, SUMMARY_LABELS["en"]),
        "next_text": TEXTS.raw("buyer.summary_next_text", lang),
        "no_prices": TEXTS.raw("buyer.summary_no_prices", lang),
    }


# §8.2 step 2, worded as service: "Hi Ahmed, here's the summary of what we discussed — 50,000 aluminium
# containers, 750 ml with lid, delivery to Riyadh. Our team is preparing your quotation."
# Editable (kx.core.texts "buyer.summary_*", 18 Nov).


@dataclass(frozen=True, slots=True)
class SummaryLine:
    description: str
    code: str | None
    quantity: Decimal | None
    unit: str
    spec: tuple[tuple[str, str], ...] = ()  # plain words only (`plain_spec`)
    units: Decimal | None = None  # #286: the item's units ("8 units (8,000 pcs)"), when sold in units
    cartons: int | None = None  # #286: the shipping cartons ("Packing: 25 cartons of 320 pcs")
    carton_pcs: int | None = None
    carton_units: Decimal | None = None  # #284: "Packing: 25 cartons of 20 units"


@dataclass(frozen=True, slots=True)
class SummaryDocument:
    """What the buyer asked for, never a price (§6.5 "It never includes prices")."""

    reference: str
    issued_on: date
    language: str
    buyer_name: str
    buyer_company: str | None
    lines: tuple[SummaryLine, ...]
    delivery_country: str | None
    delivery_city: str | None
    needed_by: date | None
    letterhead: Letterhead

    @property
    def lang(self) -> str:
        return self.language if self.language in SUMMARY_LABELS else "en"

    @property
    def direction(self) -> str:
        return "rtl" if self.lang in RTL_LANGUAGES else "ltr"


def _asked_for(ln: SummaryLine) -> str:
    """30 Dec (live check: "304 34 ALU POT ROUND"): the units first with the pieces beside, as the message
    with the quotation says it (`_summary`); a line in loose pieces stays "50,000 aluminium containers"."""
    if not ln.quantity:
        return ln.description
    if ln.unit == "kg":
        return f"{fmt_qty(ln.quantity.normalize())} kg of {ln.description}"
    if ln.units and ln.quantity > ln.units:
        return f"{quantity_words(ln.units, int(ln.quantity / ln.units), ln.unit)} of {ln.description}"
    if ln.unit == "units":  # not matched to an item yet: "4 Aluminium Pot & Lid, ref L" were 4 units
        return f"{quantity_words(ln.quantity, 1, ln.unit)} of {ln.description}"
    return f"{fmt_qty(ln.quantity)} {ln.description}"


def summary_phrase(doc: SummaryDocument) -> str:
    """ "50,000 Aluminium container 750 ml, delivery to Riyadh" (no prices)."""
    parts = [_asked_for(ln) for ln in doc.lines]
    place = doc.delivery_city or doc.delivery_country
    if place:
        parts.append(TEXTS.get("buyer.summary_delivery_to", doc.lang, place=place))
    return ", ".join(p for p in parts if p)


def summary_caption(doc: SummaryDocument) -> str:
    """The WhatsApp / email words that carry the summary (never a code, never "verify", §8.2 step 5)."""
    return greeted(
        "buyer.summary_caption", doc.lang, name=(doc.buyer_name or "").strip(), summary=summary_phrase(doc)
    )


def summary_key(company_code: str, reference: str, pdf_sha256: str) -> str:
    return f"{company_code}/summaries/{reference}-{pdf_sha256[:12]}.pdf"


def weasyprint_available() -> bool:
    """True when WeasyPrint and its system libraries (Pango, HarfBuzz) load."""
    try:
        from weasyprint import HTML  # noqa: PLC0415 - probe must not fail at import time

        HTML(string="<p>ok</p>").write_pdf()
    except Exception:
        return False
    return True


@runtime_checkable
class PdfUploader(Protocol):
    """Stores a rendered PDF under `key`. The app injects S3PdfUploader (MinIO in v1, R2 later); tests inject
    a fake."""

    async def upload(self, key: str, data: bytes, *, content_type: str = "application/pdf") -> None: ...


@runtime_checkable
class PdfReader(Protocol):
    """Reads a stored PDF back (CRM-16: staff open the exact quote PDF that was sent). A separate protocol so
    an uploader that only writes (a test fake) still satisfies PdfUploader."""

    async def fetch(self, key: str) -> bytes: ...


@runtime_checkable
class FileRemover(Protocol):
    """Deletes a stored file (#132, decided 3 Dec: a buyer's deletion request removes their quote PDFs and
    payment proofs too). Separate, like PdfReader, so a write-only fake still satisfies PdfUploader."""

    async def remove(self, key: str) -> None: ...


class S3PdfUploader:
    """Upload over the S3 API (#360: MinIO in v1, Cloudflare R2 before v2, D45; no SSE / KMS parameters) with
    jittered retries for transient errors. `s3` is the app's shared aioboto3 client."""

    def __init__(self, s3: Any, bucket: str, attempts: int = 4) -> None:
        self._s3 = s3  # aioboto3 client (untyped library)
        self._bucket = bucket
        self._attempts = attempts

    async def upload(self, key: str, data: bytes, *, content_type: str = "application/pdf") -> None:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8),
            retry=retry_if_exception_type((OSError, TimeoutError)),
            reraise=True,
        ):
            with attempt:
                await self._s3.put_object(Bucket=self._bucket, Key=key, Body=data, ContentType=content_type)

    async def fetch(self, key: str) -> bytes:
        """The stored object's bytes (the bucket stays private: the CRM checks who may see the deal, then
        streams it)."""
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8),
            retry=retry_if_exception_type((OSError, TimeoutError)),
            reraise=True,
        ):
            with attempt:
                response = await self._s3.get_object(Bucket=self._bucket, Key=key)
                async with response["Body"] as stream:
                    data: bytes = await stream.read()
                return data
        raise AssertionError("unreachable: AsyncRetrying re-raises the last error")  # pragma: no cover

    async def remove(self, key: str) -> None:
        """Delete the object (S3, MinIO and R2 answer success for a key that is already gone)."""
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self._attempts),
            wait=wait_exponential_jitter(initial=0.5, max=8),
            retry=retry_if_exception_type((OSError, TimeoutError)),
            reraise=True,
        ):
            with attempt:
                await self._s3.delete_object(Bucket=self._bucket, Key=key)


def pdf_key(company_code: str, quote_number: str, version_no: int, pdf_sha256: str) -> str:
    """Content-addressed key: a re-render never overwrites the PDF a grant was issued for."""
    return f"{company_code}/quotes/{quote_number}/v{version_no}-{pdf_sha256[:16]}.pdf"
