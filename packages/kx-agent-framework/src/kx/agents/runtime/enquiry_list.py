"""26 Dec (Hamthan, #365): the message a phone gets when it opens the website's Telegram link.

Up to five earlier enquiries, one line each, then the enquiry of the link in full: products, delivery, date
and the quotation they were sent. The backend writes it from the CRM; the model writes no part of it, so no
price or number can be wrong. The caller still runs it through the price guard. 28 Dec (fix.md 2): "your
latest enquiry" is only ever the one whose link was opened; without a product yet it is not listed, and the AI
goes on with what was said on the website."""

from __future__ import annotations

from decimal import Decimal
from typing import Final

from kx.agents.runtime.order_summary import in_arabic, lang
from kx.core.contact_text import country_name
from kx.core.contracts import AllowedPrice, BuyerEnquiries, DealStage, EnquiryView, QuoteView
from kx.core.dates import full_date, long_date
from kx.core.money import plain

# every line of the list, English and Arabic (another language reads the English one, like every fixed line)
_WORDS: Final[dict[str, dict[str, str]]] = {
    "earlier": {"en": "Your earlier enquiries:", "ar": "استفساراتك السابقة:"},
    "more": {"en": "and {count} older", "ar": "و{count} أقدم"},
    "latest": {"en": "Your latest enquiry", "ar": "استفسارك الأخير"},
    "reference": {"en": "Enquiry reference ID", "ar": "رقم مرجع الاستفسار"},
    "products": {"en": "Products", "ar": "المنتجات"},
    "delivery": {"en": "Delivery to", "ar": "التوصيل إلى"},
    "collect": {
        "en": "You collect the order from our Ajman factory.",
        "ar": "تستلم الطلب من مصنعنا في عجمان.",
    },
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
# what the AI is told in the same turn: why the buyer is here, what they have just read, what comes next
_OPENED: Final = (
    "The buyer just opened our Telegram link from the website: this chat goes on with the conversation they "
    "had there. "
)
_SAID_YES: Final = (
    "The buyer just told us that they have ordered with us before, and this enquiry is on their record now. "
)
_LIST_SENT: Final = (
    "A message with {what} went out right before your answer (it is your last message in the history): never "
    "repeat it. "
)
_GO_ON: Final = "Welcome them in one short line and go on with this enquiry."
_NO_PRODUCT_YET: Final = (
    "This enquiry has no product on file yet: when they named one in the website chat, save it now with "
    "update_requirement in their own words and go on with that product, never with one of an earlier "
    "enquiry. Welcome them in one short line; never start again and never ask what they already told us."
)
LINK_GONE: Final = (
    "The buyer just opened a link of ours that does not work any more (it is older than 24 hours, or it was "
    "not copied whole), so this chat could not go on with the enquiry they came from. Say so kindly in one "
    "short sentence: the website chat gives them a new link, and here you help them at once with what they "
    "need. Do not greet them by the name of an earlier enquiry."
)
SAID_YES_OTHER: Final = (
    "The buyer just told us that they have ordered with us before, but this Telegram account stands under "
    "another name with us. Our team looks it up: thank them in one short line and go on with this enquiry. "
    "Never mention another buyer's name or enquiry."
)
SAID_NO: Final = (
    "The buyer just told us that they have not ordered with us before: they are a new buyer. Welcome them in "
    "one short line and go on with this enquiry."
)


def link_note(found: BuyerEnquiries, *, listed: bool, said_yes: bool = False) -> str:
    """What the AI knows about the link its buyer opened, or about their yes to "have you ordered before?"
    (then only the earlier enquiries were sent)."""
    note = _SAID_YES if said_yes else _OPENED
    if listed:
        earlier, latest = bool(found.earlier), found.latest is not None and not said_yes
        what = "their earlier enquiries" if earlier else "this enquiry in full"
        if earlier and latest:
            what += " and this one in full"
        note += _LIST_SENT.format(what=what)
    return note + (_GO_ON if found.latest is not None else _NO_PRODUCT_YET)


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


def _amount(value: Decimal, currency: str) -> str:
    return f"{currency} {Decimal(plain(value)):,f}"


def _product(line: str, language: str) -> str:
    """ "8325 container x 10 units (10,000 pcs)": the amount in Arabic for an Arabic reader."""
    name, by, amount = line.rpartition(" x ")
    return f"{name}{by}{in_arabic(amount)}" if by and lang(language) == "ar" else line


def _place(delivery: str, language: str) -> str:
    """ "Dubai, United Arab Emirates" of the CRM's "Dubai, AE" (30 Dec, live check)."""
    *city, last = delivery.split(", ")
    country = country_name(last, language) if len(last) == 2 and last.isupper() else last
    return ", ".join([*city, country])


def _one_line(position: int, e: EnquiryView, language: str) -> str:
    products = "; ".join(_product(p, language) for p in e.products[:_PRODUCTS_IN_LINE])
    if len(e.products) > _PRODUCTS_IN_LINE:
        products += "; ..."
    total = f", {_amount(e.quote.total, e.quote.currency)}" if e.quote is not None else ""
    opened = long_date(e.opened_on, language)
    return f"{position}. {e.number} ({opened}): {products} - {_status(e, language)}{total}"


def _quote_lines(quote: QuoteView, language: str) -> list[str]:
    lines = [f"{_w('quotation', language)} {quote.quote_number}:"]
    lines += [
        f"- {ln.description}: {ln.quantity.normalize():,f} {ln.unit} x "
        f"{_amount(ln.unit_price, quote.currency)} = {_amount(ln.line_total, quote.currency)}"
        for ln in quote.lines
    ]
    return [*lines, f"{_w('total', language)}: {_amount(quote.total, quote.currency)}"]


def _in_full(e: EnquiryView, language: str) -> list[str]:
    opened = long_date(e.opened_on, language)
    lines = [_w("latest", language), f"{_w('reference', language)}: {e.number} ({opened})"]
    lines += [f"{_w('products', language)}:", *(f"- {_product(p, language)}" for p in e.products)]
    if e.collect:
        lines.append(_w("collect", language))
    elif e.delivery:
        lines.append(f"{_w('delivery', language)}: {_place(e.delivery, language)}")
    if e.needed_by is not None:
        lines.append(f"{_w('needed_by', language)}: {full_date(e.needed_by, language)}")
    if e.quote is not None:
        lines += _quote_lines(e.quote, language)
    return [*lines, f"{_w('status', language)}: {_status(e, language)}"]


def enquiry_list(found: BuyerEnquiries, language: str) -> str | None:
    """The whole message, or None when there is no enquiry with a product yet (the AI just greets)."""
    blocks: list[str] = []
    if found.earlier:
        lines = [_w("earlier", language)]
        lines += [_one_line(i, e, language) for i, e in enumerate(found.earlier, start=1)]
        if found.more:
            lines.append(_w("more", language).format(count=found.more))
        blocks.append("\n".join(lines))
    if found.latest is not None:
        blocks.append("\n".join(_in_full(found.latest, language)))
    return "\n\n".join(blocks) or None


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
