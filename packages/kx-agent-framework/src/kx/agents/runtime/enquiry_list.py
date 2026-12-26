"""26 Dec (Hamthan, #365): the message a phone gets when it opens the website's Telegram link.

Up to five earlier enquiries, one line each, then the latest one in full: products, delivery, date and the
quotation they were sent. The backend writes it from the CRM; the model writes no part of it, so no price or
number can be wrong. The caller still runs it through the price guard."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Final

from kx.core.contracts import AllowedPrice, BuyerEnquiries, DealStage, EnquiryView, QuoteView
from kx.core.money import plain

# every line of the list, English and Arabic (another language reads the English one, like every fixed line)
_WORDS: Final[dict[str, dict[str, str]]] = {
    "earlier": {"en": "Your earlier enquiries:", "ar": "استفساراتك السابقة:"},
    "more": {"en": "and {count} older", "ar": "و{count} أقدم"},
    "latest": {"en": "Your latest enquiry", "ar": "استفسارك الأخير"},
    "reference": {"en": "Enquiry reference ID", "ar": "رقم مرجع الاستفسار"},
    "products": {"en": "Products", "ar": "المنتجات"},
    "delivery": {"en": "Delivery to", "ar": "التوصيل إلى"},
    "needed_by": {"en": "Needed by", "ar": "مطلوب بحلول"},
    "quotation": {"en": "Quotation", "ar": "عرض السعر"},
    "total": {"en": "Total", "ar": "الإجمالي"},
    "status": {"en": "Status", "ar": "الحالة"},
    "open": {"en": "in progress", "ar": "قيد المتابعة"},
    "quoted": {"en": "quotation sent", "ar": "تم إرسال عرض السعر"},
    "confirming": {"en": "order being confirmed", "ar": "جارٍ تأكيد الطلب"},
    "won": {"en": "order confirmed", "ar": "تم تأكيد الطلب"},
    "closed": {"en": "closed", "ar": "مغلق"},
}
_PRODUCTS_IN_LINE: Final = 3
# what the AI is told in the same turn, so its own answer neither repeats the list nor asks for it
ENQUIRY_LIST_SENT: Final = (
    "The buyer just opened our Telegram link from the website. A message with their earlier enquiries and "
    "the latest one in full went out right before your answer (it is your last message in the history): "
    "never repeat it. Welcome them in one short line and ask one relevant question that moves the latest "
    "enquiry on."
)


def _w(key: str, language: str) -> str:
    words = _WORDS[key]
    return words.get(language.split("-", 1)[0].lower(), words["en"])


def _status(e: EnquiryView, language: str) -> str:
    """Where the enquiry stands in the buyer's words; the CRM's stage names stay inside."""
    key = {
        DealStage.READY_TO_CLOSE: "confirming",
        DealStage.WON: "won",
        DealStage.LOST: "closed",
    }.get(e.stage, "quoted" if e.quote is not None else "open")
    return _w(key, language)


def _day(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def _amount(value: Decimal, currency: str) -> str:
    return f"{currency} {Decimal(plain(value)):,f}"


def _one_line(position: int, e: EnquiryView, language: str) -> str:
    products = "; ".join(e.products[:_PRODUCTS_IN_LINE])
    if len(e.products) > _PRODUCTS_IN_LINE:
        products += "; ..."
    total = f", {_amount(e.quote.total, e.quote.currency)}" if e.quote is not None else ""
    return f"{position}. {e.number} ({_day(e.opened_on)}): {products} - {_status(e, language)}{total}"


def _quote_lines(quote: QuoteView, language: str) -> list[str]:
    lines = [f"{_w('quotation', language)} {quote.quote_number}:"]
    lines += [
        f"- {ln.description}: {ln.quantity.normalize():,f} {ln.unit} x "
        f"{_amount(ln.unit_price, quote.currency)} = {_amount(ln.line_total, quote.currency)}"
        for ln in quote.lines
    ]
    return [*lines, f"{_w('total', language)}: {_amount(quote.total, quote.currency)}"]


def _in_full(e: EnquiryView, language: str) -> list[str]:
    lines = [_w("latest", language), f"{_w('reference', language)}: {e.number} ({_day(e.opened_on)})"]
    lines += [f"{_w('products', language)}:", *(f"- {p}" for p in e.products)]
    if e.delivery:
        lines.append(f"{_w('delivery', language)}: {e.delivery}")
    if e.needed_by is not None:
        lines.append(f"{_w('needed_by', language)}: {_day(e.needed_by)}")
    if e.quote is not None:
        lines += _quote_lines(e.quote, language)
    return [*lines, f"{_w('status', language)}: {_status(e, language)}"]


def enquiry_list(found: BuyerEnquiries, language: str) -> str | None:
    """The whole message, or None when there is no enquiry with a product yet (the AI just greets)."""
    if found.latest is None:
        return None
    blocks: list[str] = []
    if found.earlier:
        lines = [_w("earlier", language)]
        lines += [_one_line(i, e, language) for i, e in enumerate(found.earlier, start=1)]
        if found.more:
            lines.append(_w("more", language).format(count=found.more))
        blocks.append("\n".join(lines))
    blocks.append("\n".join(_in_full(found.latest, language)))
    return "\n\n".join(blocks)


def sent_prices(found: BuyerEnquiries) -> tuple[AllowedPrice, ...]:
    """The amounts the list may show: only what the buyer was already sent."""
    quotes = [e.quote for e in (found.latest, *found.earlier) if e is not None and e.quote is not None]
    return tuple(
        AllowedPrice(amount=amount, currency=q.currency)
        for q in quotes
        for amount in (q.total, *(x for ln in q.lines for x in (ln.unit_price, ln.line_total)))
    )


def without_prices(found: BuyerEnquiries) -> BuyerEnquiries:
    """Fail closed: the same list with no amount in it."""

    def bare(e: EnquiryView) -> EnquiryView:
        return e.model_copy(update={"quote": None})

    return found.model_copy(
        update={
            "latest": bare(found.latest) if found.latest is not None else None,
            "earlier": tuple(bare(e) for e in found.earlier),
        }
    )
