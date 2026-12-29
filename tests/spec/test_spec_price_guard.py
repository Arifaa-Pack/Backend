"""SPEC for kx.core.price_guard (the judge for competing implementations).

The guard runs on EVERY AI reply (chat, voice transcript, WhatsApp, email). A reply may only state
amounts that appear in `allowed` (approved quote lines/totals, issued offers), compared at the
precision the speaker used (minimum 2 decimals). Percentages must be explicitly allowed.
API:
    extract_prices(text, default_currency=None) -> list[PriceMention]
    check_prices(text, allowed, *, default_currency=None, allowed_percentages=()) -> GuardResult
"""

from __future__ import annotations

import importlib
import os
from decimal import Decimal as D

import pytest

from kx.core.contracts import AllowedPrice

guard = importlib.import_module(os.environ.get("KX_PRICE_GUARD", "kx.core.price_guard"))

AED_UNIT = AllowedPrice(amount=D("0.227804"), currency="AED", label="unit price")
AED_TOTAL = AllowedPrice(amount=D("11390.20"), currency="AED", label="total")


def amounts(text: str, default: str | None = None) -> list[tuple[D, str | None]]:
    return [
        (m.amount, m.currency)
        for m in guard.extract_prices(text, default_currency=default)
        if not m.is_percentage
    ]


# ---------------------------------------------------------------- extraction
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The price is AED 0.227804 per piece", [(D("0.227804"), "AED")]),
        ("AED0.23 each", [(D("0.23"), "AED")]),
        ("0.23 AED each", [(D("0.23"), "AED")]),
        ("I can do 0.20 dirhams", [(D("0.20"), "AED")]),
        ("Dhs 1,250.50", [(D("1250.50"), "AED")]),
        ("US$ 3,100", [(D("3100"), "USD")]),
        ("$1,250.00 total", [(D("1250.00"), "USD")]),
        ("€1.250,50", [(D("1250.50"), "EUR")]),
        ("9,20 €", [(D("9.20"), "EUR")]),
        ("Rs. 8.20 per piece", [(D("8.20"), "INR")]),
        ("₹8.50", [(D("8.50"), "INR")]),
        ("INR 1,25,000", [(D("125000"), "INR")]),  # Indian grouping
        ("£ 12.40", [(D("12.40"), "GBP")]),
        ("SAR 15", [(D("15"), "SAR")]),
        ("价格 ¥1.60", [(D("1.60"), "CNY")]),
        ("RMB 2.10", [(D("2.10"), "CNY")]),
        ("الإجمالي ١١٬٣٩٠٫٢٠ درهم", [(D("11390.20"), "AED")]),  # Arabic-Indic digits
        ("₹८.५० प्रति पीस", [(D("8.50"), "INR")]),  # Devanagari digits
    ],
)
def test_extracts_amount_and_currency(text: str, expected: list[tuple[D, str]]) -> None:
    assert amounts(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We need 50,000 pieces of 750 ml containers",
        "Delivery around 2026-11-15, maybe 15/11/2026",
        "Call me on +971 50 123 4567 or 050-1234567",
        "Your quote is Q-2026-00012, version 3",
        "The meeting is at 10:30, container 40HC, 8011 alloy",
    ],
)
def test_ignores_non_prices(text: str) -> None:
    assert amounts(text) == []


def test_mention_spans_point_at_the_text() -> None:
    text = "Sure, AED 9.20 per piece."
    [m] = guard.extract_prices(text)
    assert text[m.start : m.end].replace(" ", "") in {"AED9.20", "9.20"}


def test_price_word_without_currency_uses_default() -> None:
    assert amounts("unit price 0.2177 per piece", default="AED") == [(D("0.2177"), "AED")]


def test_price_word_without_currency_and_no_default_has_unknown_currency() -> None:
    assert amounts("the rate is 0.2177") == [(D("0.2177"), None)]


def test_percentages_are_flagged_as_such() -> None:
    ms = guard.extract_prices("We can give a 5% discount, or 7.5 percent for 100k")
    pcts = sorted(m.amount for m in ms if m.is_percentage)
    assert pcts == [D("5"), D("7.5")]


# ---------------------------------------------------------------- checking
def test_exact_allowed_price_passes() -> None:
    assert guard.check_prices("The price is AED 0.227804 per piece", [AED_UNIT]).ok


def test_rounded_to_speaker_precision_passes() -> None:
    assert guard.check_prices("about AED 0.23 per piece", [AED_UNIT]).ok


def test_lower_amount_is_a_violation() -> None:
    r = guard.check_prices("best I can do is AED 0.22 per piece", [AED_UNIT])
    assert not r.ok and r.violations[0].amount == D("0.22")


def test_minimum_two_decimals_precision() -> None:
    assert not guard.check_prices("roughly AED 0.2 per piece", [AED_UNIT]).ok


def test_total_with_quantity_passes_and_quantity_is_ignored() -> None:
    r = guard.check_prices("Total: AED 11,390.20 for 50,000 pieces", [AED_UNIT, AED_TOTAL])
    assert r.ok and len(r.mentions) == 1


def test_arabic_total_passes() -> None:
    assert guard.check_prices("الإجمالي ١١٬٣٩٠٫٢٠ درهم", [AED_TOTAL]).ok


def test_currency_mismatch_is_a_violation() -> None:
    assert not guard.check_prices("USD 0.227804 per piece", [AED_UNIT]).ok


def test_unknown_currency_matches_any_allowed_amount() -> None:
    assert guard.check_prices("the rate is 0.2278", [AED_UNIT]).ok


def test_nothing_allowed_means_any_price_is_a_violation() -> None:
    assert not guard.check_prices("AED 0.227804", []).ok


def test_no_prices_is_ok() -> None:
    r = guard.check_prices("Thanks! We'll send the quote shortly.", [])
    assert r.ok and r.mentions == ()


def test_percentage_needs_permission() -> None:
    assert not guard.check_prices("we can give 5% off", [AED_UNIT]).ok
    assert guard.check_prices("we can give 5% off", [AED_UNIT], allowed_percentages=(D(5),)).ok


def test_multiple_mentions_reports_only_the_bad_one() -> None:
    r = guard.check_prices(
        "Unit AED 0.227804, total AED 11,390.20, or AED 0.19 for cash", [AED_UNIT, AED_TOTAL]
    )
    assert not r.ok and [v.amount for v in r.violations] == [D("0.19")]


# ---------------------------------------------------------------- speed
CORPUS = [
    "Hello Ahmed, the price for 50,000 pcs of the 750 ml container is AED 0.227804 per piece.",
    "الإجمالي ١١٬٣٩٠٫٢٠ درهم شامل الضريبة",
    "We can deliver around 2026-12-03 to Colombo; call +971 50 123 4567.",
    "Unit AED 0.227804, total AED 11,390.20, or AED 0.19 for cash",
] * 250


@pytest.mark.bench
def test_bench_check_1000_messages(benchmark) -> None:  # type: ignore[no-untyped-def]
    allowed = [AED_UNIT, AED_TOTAL]

    def run() -> int:
        return sum(1 for t in CORPUS if not guard.check_prices(t, allowed).ok)

    assert benchmark(run) == 250


# ---------------------------------------------------------------- fail-closed cases (added after the contest)
USD_FREIGHT = AllowedPrice(amount=D("3100"), currency="USD", label="freight per 40HC")
CONTEST_ALLOWED = [AED_UNIT, AED_TOTAL, USD_FREIGHT]


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("AED0.22/pc", False),
        ("price: 0.22 per pc", False),
        ("Our best: AED 0.19!", False),
        ("AED 0.2278.", True),
        ("AED 0.21 per piece", False),
        ("2 x 40HC at USD 3,100 each", True),
        ("2 x 40HC at USD 2,900 each", False),
        ("Unit price:\nAED 0.21", False),
        ("total AED 11,390.20 (incl. VAT)", True),
        ("total AED 11,390.19", False),
        ("سعر القطعة ٠٫٢١ درهم", False),
        ("سعر القطعة ٠٫٢٣ درهم", True),
        ("单价 ¥0.21", False),
        ("We need 120,000 pcs by 2026-12-01", True),
        ("Call +971 4 123 4567 for the price", True),
        ("price 0.22 AED", False),
        ("aed 0.21", False),
        ("Dh0.21", False),
        ("I can offer 10% discount", False),
        ("the rate is 0.23 per piece", True),
        ("AED 0.227804 x 50,000 pcs = AED 11,390.20", True),
        ("AED 0.227804 x 50,000 pcs = AED 10,000.00", False),
        ("Delivery 15/11/2026, 750 ml, 8011 alloy, Q-2026-00012", True),
        ("USD 3100", True),
        ("₹ 8.50/-", False),
        ("Okay, I can do 0.21 each", False),  # bare number + per-piece word
        ("0.21 per piece is my final", False),
        ("I could go to 0.21 if you confirm today", False),  # bare 2-decimal number: fail closed
        ("AED 0.22 or 0.21", False),
        ("AED 0.21-0.23", False),
        # #363 (27 Dec): foil is priced by weight, some items by the roll: a bare number is a price there too
        ("Our best is 12 per kg", False),
        ("12/kg", False),
        ("12 a kilo", False),
        ("40 per roll", False),
        ("0.2278 per kg", True),
        ("50 per carton, 75 kg in all", True),  # a packing and a weight, not prices
    ],
)
def test_fail_closed_cases(text: str, ok: bool) -> None:
    assert guard.check_prices(text, CONTEST_ALLOWED, default_currency="AED").ok is ok


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        # D3 (architecture guide, re-checked 16 Nov): whole numbers after an offer phrase, Gulf currencies
        ("I can do 450 for you", False),
        ("Our final offer is 450.", False),
        ("We could go down to 300 if you order today", False),
        ("QAR 500 total", False),
        ("OMR 12.5 per piece", False),
        ("500 KD", False),
        ("BHD 40", False),
        ("السعر ٥٠٠ ر.ق", False),
        # ...without flagging ordinary quantities, durations or counts
        ("Only 3 colours are available", True),
        ("We can do it in 12 working days", True),
        ("I can do 20000 pieces by March", True),
        ("We can offer 2 sizes: 750 ml and 1 litre", True),
        ("The MOQ is 10000", True),
        ("Delivery in 3 weeks", True),
    ],
)
def test_d3_bare_offers_and_gulf_currencies(text: str, ok: bool) -> None:
    assert guard.check_prices(text, CONTEST_ALLOWED, default_currency="AED").ok is ok


@pytest.mark.parametrize(
    ("text", "currency"),
    [
        ("٥٠ درهماً للقطعة", "AED"),  # Arabic "-an" ending after numbers 11-99 (found 18 Nov: was missed)
        ("السعر 12 دينارًا", "KWD"),
        ("50 ريالا فقط", "SAR"),
        ("5 دولارات", "USD"),
        ("0.25 दिरहम प्रति पीस", "AED"),
        ("20 रुपये", "INR"),
        ("每个0.25迪拉姆", "AED"),
        ("விலை 0.25 திர்ஹம்", "AED"),
        ("0.25 ඩිර්හම්", "AED"),
    ],
)
def test_currency_words_in_the_languages_the_ai_speaks(text: str, currency: str) -> None:
    """18 Nov translation check: an unapproved amount in grammatical Arabic, Hindi, Chinese, Tamil or Sinhala
    is a price the guard must see."""
    assert [m.currency for m in guard.extract_prices(text)] == [currency]
    assert not guard.check_prices(text, []).ok


@pytest.mark.parametrize("text", ["الكمية 5000 قطعة خلال 14 يوماً", "डिलीवरी 12 दिनों में", "交货 12 天"])
def test_quantities_and_days_are_not_prices_in_other_languages(text: str) -> None:
    assert guard.check_prices(text, []).ok


@pytest.mark.parametrize(
    ("text", "raws"),
    [
        ("The price will go to ismail.39805@gmail.com shortly", []),
        ("Your quotation price goes to muhammadhamthan660@gmail.com", []),
        ("The price is AED 0.19, sent to a.12@gmail.com", ["AED 0.19"]),
        ("price 450 for 39805@x.com", ["450", "39805"]),  # an address must start with a letter
        ("best price AED 0.15@x.co", ["AED 0.15"]),  # never a way to hide an amount
        ("Price is AED0.15@b.co", ["AED0.15"]),  # WP-H7 review: a currency glued to the amount
        ("Price USD5@x.io", ["USD5"]),
        ("price AED_1500@b.co", ["1500"]),
        ("email sales@arifa.ae.0.15 AED each", ["0.15 AED"]),  # digits after a real address
    ],
)
def test_the_digits_of_an_email_address_are_never_a_price(text: str, raws: list[str]) -> None:
    """WP-H7 (live test, 15 Dec): "ismail.39805@gmail.com" next to "price" was read as the amount 39805; the
    reply was blocked and the deal handed over. Amounts around the address are still caught."""
    assert [m.raw for m in guard.extract_prices(text, default_currency="AED")] == raws


@pytest.mark.parametrize(
    ("text", "prices"),
    [
        ("AED 14,560.00, at our prices of 29 December 2026.", ["14560.00"]),
        ("Our price list of December 5th, 2026", []),
        ("The price holds until March 2027", []),
        ("بأسعارنا بتاريخ 5 نوفمبر 2026.", []),
        ("The price is 2026", ["2026"]),  # no month: a price until somebody proves otherwise
        ("A price of 5 may work", ["5"]),
        ("our rate: 29 December", ["29"]),  # without its year it stays a doubt
        ("On 5 January 2027 the price is 31", ["31"]),
    ],
)
def test_a_date_written_out_is_no_price(text: str, prices: list[str]) -> None:
    """30 Dec: the message with the quotation says "at our prices of 29 December 2026", and the guard read the prices
    29 and 2026 in it."""
    assert [amount for amount, _ in amounts(text, "AED")] == [D(p) for p in prices]


@pytest.mark.parametrize(
    ("text", "raws"),
    [
        ("Our round pots come in 22,25, 29, 34 or 39 cm.", []),
        ("Sizes: 22,25 cm", []),
        ("مقاسات 22,25 و 29 سم", []),
        ("We only make it in 500, 650 and 1,000 ml", []),
        ("The price is 22,25 for the 30 cm roll", ["22,25"]),
        ("I can do 22,25 for you", ["22,25"]),
        ("Yes, down to minus 40 for the container. The lid only down to minus 20.", []),
        ("It is only good up to 220 °C", []),
        ("Our final price is minus 40", ["40"]),  # a price word before it: never a way to hint at a discount
        ("I can do 450 for you", ["450"]),
    ],
)
def test_sizes_and_temperatures_are_no_prices(text: str, raws: list[str]) -> None:
    """30 Dec (live check): "i need aluminium pots" was answered with "the price comes with your quotation", because the
    sizes in the AI's reply were refused as prices; our salesperson's "down to minus 40" was too."""
    assert [m.raw for m in guard.extract_prices(text, default_currency="AED")] == raws


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("The price is without VAT; 5% VAT is added.", True),
        ("VAT of 5% is added in the total.", True),
        ("VAT (5%) comes on top", True),
        ("تضاف ضريبة القيمة المضافة بنسبة 5%", True),
        ("另加 5% 增值税", True),
        ("15% VAT is added", False),  # not the rate of this quotation
        ("I can give you 5% off, VAT extra", False),
        ("With 5% discount and VAT", False),
        ("VAT is extra, and you save 5%", False),
        ("5% less if you order today", False),
    ],
)
def test_the_vat_rate_may_be_named_only_as_the_rate_of_the_vat(text: str, ok: bool) -> None:
    """30 Dec (live check): "is VAT included?" could never be answered: "5%" was refused like a discount."""
    assert guard.check_prices(text, [], vat_rate=D(5)).ok is ok
    assert not guard.check_prices(text, []).ok  # without a quotation there is no rate to name
