"""WP6: what the PDF prints and what the message says (the SRS §10, §11.2, §11.4, §13.3; D9-D11).

Done when: the PDF renders the new fields, and the guard still passes on the generated message.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal as D

import pytest

from kx.core.contracts import AllowedPrice
from kx.core.price_guard import check_prices
from kx.core.texts import TEXTS
from kx.crm.quotes.pdf import (
    OPEN_TO_DISCUSS,
    DocLine,
    Letterhead,
    QuoteDocument,
    QuoteRenderer,
    SalesContact,
    greeted,
    quote_message,
    weasyprint_available,
)

COVER = "If you can grow the order or plan repeat runs, reply and we'll look at the price together."
DOC = QuoteDocument(
    number="Q-2026-00012",
    version_no=1,
    issued_on=date(2026, 11, 5),
    valid_until=date(2026, 11, 12),
    currency="USD",
    language="en",
    buyer_name="Ahmed",
    buyer_company="Gulf Catering",
    lines=(
        DocLine(
            1,
            "Aluminium container 750 ml + lid (ALC-750-L) — lid: yes",
            D(50_000),
            "pcs",
            D("0.068074"),
            D("3403.6760"),
        ),
    ),
    subtotal=D("3403.6760"),
    vat_rate=D(0),
    vat_amount=D(0),
    total=D("3403.6760"),
    incoterm="DAP",
    clauses=("Advance payment is required before production starts.",),
    estimated_delivery=None,
    letterhead=Letterhead(name="Arifa Pack"),
    delivery_time_text="10–14 working days after advance payment",
    delivery_place="Riyadh warehouse",
    payment_terms_text="50% advance, balance before dispatch",
    fx_rate=D("3.67250000"),
    fx_rate_date=date(2026, 11, 5),
    salesperson=SalesContact(name="Sara", phone="+971501110003", email="sara@arifapack.ae"),
    cover_note=COVER,
)
ALLOWED = (
    AllowedPrice(amount=D("3403.6760"), currency="USD", label="total"),
    AllowedPrice(amount=D("0.068074"), currency="USD", label="unit"),
)


def test_pdf_html_prints_delivery_terms_fx_and_the_salesperson_but_not_the_cover_line() -> None:
    html = QuoteRenderer().html(DOC)
    for text in (
        "Delivery time",
        "10–14 working days after advance payment",
        "Riyadh warehouse",
        "Payment terms",
        "50% advance, balance before dispatch",
        "1 USD = 3.6725 AED (2026-11-05)",  # §10: the rate and its date are printed
        "Sara",
        "+971501110003",
        "DAP",
    ):
        assert text in html, text
    assert COVER not in html  # D9: message only
    for variant in OPEN_TO_DISCUSS["en"]:
        assert variant not in html


def test_a_quote_line_names_the_brand_of_the_item() -> None:
    """#109 (1 Dec): Arifa may quote another company's brand when its own has no stock; the line says so."""
    line = replace(DOC.lines[0], brand="NJM")
    html = QuoteRenderer().html(replace(DOC, lines=(line,)))
    assert "Brand: NJM" in html
    assert "العلامة التجارية: NJM" in QuoteRenderer().html(replace(DOC, lines=(line,), language="ar"))
    assert "Brand:" not in QuoteRenderer().html(DOC)  # no brand, no line


def test_a_line_in_units_prints_the_units_the_price_per_unit_and_the_pieces_beside() -> None:
    """#362 (26 Dec, Hamthan: "6 units (6,000 pcs) x AED 320.00 per unit", no piece price on the PDF): a line
    counted in units of 500 pcs. 26 Dec review: the template's "per unit of 500" passed an int to the qty
    filter, which failed for every such line."""
    line = DocLine(
        1, "Aluminium container 750 ml + lid", D(100), "pcs", D("125.00"), D("12500.00"), None, "ARF", 500
    )
    html = QuoteRenderer().html(replace(DOC, lines=(line,)))
    assert "100 units" in html and "(50,000 pcs)" in html and "per unit of 500 pcs" in html
    assert "0.25" not in html  # never a price per piece
    arabic = QuoteRenderer().html(replace(DOC, lines=(line,), language="ar"))
    assert "100 وحدة" in arabic and "للوحدة من 500 pcs" in arabic


def test_the_quote_prints_the_order_reference_the_ai_tells_the_buyer() -> None:
    """19 Dec (Hamthan: "tell the buyer this deal is 003 and has this product"): one order per product, and
    its reference (the deal number) is on its quotation."""
    html = QuoteRenderer().html(replace(DOC, order_ref="D-2026-00003"))
    assert "Enquiry reference ID" in html and "D-2026-00003" in html  # #374: the name the chat uses
    assert "رقم مرجع الاستفسار" in QuoteRenderer().html(replace(DOC, order_ref="D-2026-00003", language="ar"))
    assert "Enquiry reference ID" not in QuoteRenderer().html(DOC)  # none known: no empty row


def test_arabic_pdf_is_right_to_left_with_arabic_labels() -> None:
    html = QuoteRenderer().html(replace(DOC, language="ar"))
    assert 'dir="rtl"' in html and "مدة التسليم" in html and "شروط الدفع" in html and "سعر الصرف" in html


@pytest.mark.skipif(not weasyprint_available(), reason="WeasyPrint system libraries not installed")
async def test_pdf_renders() -> None:
    assert (await QuoteRenderer().pdf(DOC)).startswith(b"%PDF")


def test_message_is_signed_by_the_salesperson_and_invites_a_reply() -> None:
    subject, body = quote_message(DOC)
    assert subject == "Quotation Q-2026-00012 from Arifa Pack"
    assert body.startswith("Hi Ahmed,")
    assert "50,000 pcs of Aluminium container 750 ml + lid (ALC-750-L)" in body
    assert COVER in body and body.rstrip().endswith("— Sara, Arifa Pack")
    assert check_prices(body, ALLOWED, default_currency="USD").ok  # the guard passes on the generated message


@pytest.mark.parametrize("valid_until", [None, date(2026, 11, 12)])
@pytest.mark.parametrize("kind", ["quote", "revision", "final"])
def test_the_message_gives_the_enquiry_reference_beside_the_quotation_number(
    kind: str, valid_until: date | None
) -> None:
    """28 Dec (Hamthan): "quotation Q-2026-00066, along with this provide the enquiry reference ID"."""
    doc = replace(DOC, kind=kind, valid_until=valid_until, order_ref="D-2026-00090")
    subject, body = quote_message(doc)
    assert "Q-2026-00012 (enquiry reference ID D-2026-00090) for 50,000 pcs" in body
    assert subject == "Quotation Q-2026-00012 from Arifa Pack"
    assert check_prices(body, ALLOWED, default_currency="USD").ok  # the reference is never read as a price
    _, arabic = quote_message(replace(doc, language="ar"))
    assert "Q-2026-00012 (رقم مرجع الاستفسار D-2026-00090) لـ" in arabic
    _, unknown = quote_message(replace(doc, order_ref=None))
    assert "Q-2026-00012 for 50,000 pcs" in unknown and "reference" not in unknown


def test_no_cover_line_from_the_ai_falls_back_to_varied_approved_lines() -> None:
    lines = {quote_message(replace(DOC, cover_note=None, number=f"Q-2026-{n:05d}"))[1] for n in range(1, 9)}
    used = {v for v in OPEN_TO_DISCUSS["en"] for body in lines if v in body}
    assert len(used) >= 2  # different wording on different quotes (§11.4 "never like a template")


def test_final_quote_has_no_discuss_line_and_a_revision_says_what_changed() -> None:
    final = quote_message(replace(DOC, kind="final"))[1]
    assert "final quotation" in final and COVER not in final
    revised = quote_message(
        replace(DOC, kind="revision", change_summary="Updated: delivery in 5 working days from stock.")
    )[1]
    assert "updated quotation" in revised and "Updated: delivery in 5 working days from stock." in revised


def test_no_hi_customer_and_the_to_block_shows_the_email_without_a_name() -> None:
    """Live test 18 Nov: "Hi Customer" when no name was known, and an empty "To" block on the PDF."""
    nameless = replace(DOC, buyer_name="", buyer_company=None, buyer_email="ahmed@gulfcatering.ae")
    _, body = quote_message(nameless)
    assert body.startswith("Hello,\n") and "Customer" not in body  # #133 (3 Dec): the plain greeting
    _, body_ar = quote_message(replace(nameless, language="ar"))
    assert body_ar.startswith("مرحباً،\n")
    assert "<strong>ahmed@gulfcatering.ae</strong>" in QuoteRenderer().html(nameless)
    named = QuoteRenderer().html(replace(DOC, buyer_email="ahmed@gulfcatering.ae"))
    assert "<strong>Ahmed</strong> — Gulf Catering" in named and "ahmed@gulfcatering.ae" in named
    assert quote_message(DOC)[1].startswith("Hi Ahmed,\n")


def test_the_summary_caption_greets_plainly_without_a_name() -> None:
    """#133 (3 Dec): the Requirement Summary caption said "Hi , here's the summary" with no name."""
    assert greeted("buyer.summary_caption", "en", name="", summary="5,000 boxes").startswith(
        "Hello, here's the summary of what we discussed — 5,000 boxes"
    )
    assert greeted("buyer.summary_caption", "ar", name="", summary="5,000").startswith("مرحباً، إليك")
    assert greeted("buyer.summary_caption", "en", name="Ali", summary="x").startswith("Hi Ali, here's")


def test_an_edited_text_without_a_greeting_only_drops_the_empty_name() -> None:
    """A staff edit may put the name later in the sentence: then nothing but the empty name changes."""
    TEXTS.replace({("buyer.summary_caption", "en"): "Your summary, {name}: {summary}."})
    try:
        assert greeted("buyer.summary_caption", "en", name="", summary="x") == "Your summary,: x."
    finally:
        TEXTS.replace({})


def test_a_list_price_quote_shows_the_day_of_its_prices_and_no_end_date() -> None:
    """#129-#131 (rule A, 3 Dec): a list-price quote has no end date: no "Valid until" row, and the message
    names the day of its prices; the PDF keeps "Prices are valid on <date> ... check with our team" (#125)."""
    open_quote = replace(DOC, valid_until=None)
    html = QuoteRenderer().html(open_quote)
    assert "Valid until" not in html and "Prices are valid on 2026-11-05" in html
    _, body = quote_message(open_quote)
    assert "at our prices of 5 November 2026" in body and "valid until" not in body
    assert "Valid until" in QuoteRenderer().html(DOC)  # a negotiated quote keeps its 7-day end date
