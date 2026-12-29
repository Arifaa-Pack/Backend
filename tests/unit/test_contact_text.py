"""WP-H7 (15 Dec): the buyer's email, phone and name found by rules in what they type (`kx.core.contact_text`).

Live website test, 15 Dec (Hamthan): "email extraction is not happening correctly; many times not at all". The
rules read every website message before the AI answers; what they doubt is asked about once, never guessed."""

from __future__ import annotations

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from kx.core.contact_text import (
    answer_to_check,
    check_email,
    country_code,
    distance,
    read_contact,
    tidy_name,
)


@pytest.mark.parametrize(
    ("text", "email", "phone", "name"),
    [
        (  # the live test, word for word
            "my name is ismail and my email is muhammadhamthan660@gmail.com and phone is +91 7397737948 only "
            "contact me through email only",
            "muhammadhamthan660@gmail.com",
            "+917397737948",
            "Ismail",
        ),
        (
            "My name is Ismail Test AND my email is workspacekaizen@gmail.com and phone is +91 7397737948",
            "workspacekaizen@gmail.com",
            "+917397737948",
            "Ismail Test",
        ),
        ("change my email into workspacekaizen@gmail.com", "workspacekaizen@gmail.com", None, None),
        ("hamthan@kairoxaitech.com", "hamthan@kairoxaitech.com", None, None),
        ("my email is ismail @ gmail . com", "ismail@gmail.com", None, None),
        ("ismail@gmail com please", "ismail@gmail.com", None, None),
        ("ISMAIL＠GMAIL．COM", "ismail@gmail.com", None, None),
        ("my email: john.doe@sub.company.co.uk.", "john.doe@sub.company.co.uk", None, None),
        ("sales@gmx.de and my whatsapp is +971 50 123 4567", "sales@gmx.de", "+971501234567", None),
        ("not old@x.com, use new@x.com", "new@x.com", None, None),
        ("اسمي محمد وبريدي m.ali@gmail.com", "m.ali@gmail.com", None, "محمد"),
        (  # 17 Dec live test: the sentence's full stop is not a dot of the address (was gmail.com.my, "sure")
            "Please send the quotation to ahmed.k@gmail.com. My name is Ahmed Khan.",
            "ahmed.k@gmail.com",
            None,
            "Ahmed Khan",
        ),
        (
            "Email me at karim@beanstreet.ae. Karim Nasser, Bean Street Cafes.",
            "karim@beanstreet.ae",
            None,
            None,
        ),
        ("ali@arifa.co.ae. Thanks", "ali@arifa.co.ae", None, None),
        ("my email is ismail @ gmail .com", "ismail@gmail.com", None, None),
    ],
)
def test_what_is_clear_is_sure(text: str, email: str | None, phone: str | None, name: str | None) -> None:
    found = read_contact(text)
    assert (found.email.value if found.email else None) == email
    assert (found.phone.value if found.phone else None) == phone
    assert found.name == name
    assert all(f.sure for f in (found.email, found.phone) if f is not None)


@pytest.mark.parametrize(
    ("written", "meant"),
    [
        ("ismail@gmial.com", "ismail@gmail.com"),
        ("ismail@gamil.com", "ismail@gmail.com"),
        ("ismail@gmai.com", "ismail@gmail.com"),
        ("ismail@gmail.con", "ismail@gmail.com"),
        ("ismail@hotmial.com", "ismail@hotmail.com"),
        ("ismail@outlok.com", "ismail@outlook.com"),
        ("ismail@yahooo.com", "ismail@yahoo.com"),
    ],
)
def test_a_slip_of_a_provider_is_a_doubt_with_what_they_meant(written: str, meant: str) -> None:
    """Never corrected silently: the assistant asks "did you mean ...?"."""
    (f,) = read_contact(f"my email is {written}").emails
    assert (f.value, f.sure, f.doubt, f.suggestion) == (written, False, "typo_domain", meant)


@pytest.mark.parametrize(
    ("text", "written", "meant"),
    [
        ("rizu.pots76gmail.com", "rizu.pots76gmail.com", "rizu.pots76@gmail.com"),
        ("my mail is Omar_91Hotmail.com thanks", "Omar_91Hotmail.com", "omar_91@hotmail.com"),
        ("omaryahoo.co.in, call me later", "omaryahoo.co.in", "omar@yahoo.co.in"),
    ],
)
def test_a_forgotten_at_sign_is_a_doubt_with_what_they_meant(text: str, written: str, meant: str) -> None:
    """29 Dec (live check): it was read as nothing, and the buyer was asked for "a phone number or email"."""
    (f,) = read_contact(text).emails
    assert (f.value, f.written, f.sure, f.doubt, f.suggestion) == ("", written, False, "no_at", meant)


@pytest.mark.parametrize(
    "text",
    [
        "I use gmail.com",
        "see https://mail.gmail.com/inbox",
        "www.hotmail.com",
        "sales@olive.com",  # an address of its own
        "our site is olive.com",  # ends in live.com
        "rizu@gmail.com, not rizugmail.com",  # the right one is there
    ],
)
def test_a_web_address_or_a_whole_email_is_no_forgotten_at_sign(text: str) -> None:
    assert "no_at" not in [f.doubt for f in read_contact(text).emails]


@pytest.mark.parametrize(
    ("text", "doubt"),
    [
        ("ismail at gmail dot com", "spelled_out"),  # how a voice transcript writes it
        ("my mail id is ismail at kairoxaitech dot com", "spelled_out"),
        ("ismail@company.comm", "unknown_ending"),
        ("a@x.com and b@y.com", "several"),
    ],
)
def test_other_doubts_are_asked_about(text: str, doubt: str) -> None:
    f = read_contact(text).email
    assert f is not None and not f.sure and f.doubt == doubt


@pytest.mark.parametrize(
    "text",
    [
        "meet me at office dot com tomorrow",  # spelled-out words that are no address
        "I need 20000 pieces of 8325, 2 units",
        "we need 100000000 pcs",
        "deliver 5000 pcs to dubai by 25/12/2026",
        "order no 4500012345",
        "I am looking for foil",
        "call me on",
    ],
)
def test_nothing_is_invented(text: str) -> None:
    found = read_contact(text)
    assert not found.emails and not found.phones and found.name is None


def test_a_number_without_its_country_code_is_asked_about_only_outside_the_assumed_country() -> None:
    """WP-H7 review: a UAE buyer's "050 123 4567" (or "501234567") is as sure as "+971 ..." on the UAE default;
    only a number that fits another country is asked about."""
    for written in ("call me on 0501234567", "my number is 050 123 4567", "my mobile 501234567"):
        uae = read_contact(written).phone
        assert uae is not None and (uae.value, uae.sure) == ("+971501234567", True), written
    india = read_contact("my number 7397737948").phone  # not a UAE number: the buyers' other countries
    assert india is not None and (india.value, india.sure) == ("+917397737948", False)
    in_india = read_contact("my number 7397737948", region="IN").phone  # the deal is for India
    assert in_india is not None and in_india.value == "+917397737948"


def test_the_form_field_check() -> None:
    sure = check_email("  Ismail@Gmail.com ")
    assert sure is not None and (sure.value, sure.sure) == ("ismail@gmail.com", True)
    slip = check_email("ismail@gmial.com")
    assert slip is not None and slip.suggestion == "ismail@gmail.com"
    assert check_email("not an email") is None
    assert check_email("a..b@gmail.com") is not None and not check_email("a..b@gmail.com").sure  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("yes", "yes"),
        ("Yes that's right", "yes"),
        ("correct", "yes"),
        ("ok", "yes"),
        ("نعم", "yes"),
        ("no", "no"),
        ("nope", "no"),
        ("no, that's wrong", "no"),
        ("नहीं", "no"),  # Hindi / Tamil / Sinhala words end in combining marks (the review: read as unclear)
        ("हाँ", "yes"),
        ("ஆம்", "yes"),
        ("இல்லை", "no"),
        ("ඔව්", "yes"),
        ("haan", "yes"),
        ("nahi", "no"),
        ("是的", "yes"),
        ("No problem, go ahead", "yes"),
        ("yes but wrong", "unclear"),  # a yes and a no together is never a yes
        ("ok no", "unclear"),
        ("of course not", "no"),
        ("not sure", "unclear"),
        ("لا", "no"),
        ("maybe later", "unclear"),
    ],
)
def test_the_answer_to_is_this_your_email(text: str, answer: str) -> None:
    assert answer_to_check(text) == answer


def test_distance_counts_a_swap_as_one() -> None:
    assert distance("gmial", "gmail") == 1 and distance("gmail", "gmail") == 0 and distance("ab", "") == 2


_LOCAL = st.from_regex(r"[a-z][a-z0-9]{0,10}(?:[._][a-z0-9]{1,8})?", fullmatch=True)
_PROVIDER = st.sampled_from(["gmail.com", "outlook.com", "yahoo.co.in", "kairoxaitech.com", "rediffmail.com"])
_FILLER = st.sampled_from(["", "my email is ", "Hi, ", "reach me at ", "email: "])


@settings(max_examples=200, deadline=None)
@given(local=_LOCAL, domain=_PROVIDER, before=_FILLER, after=st.sampled_from(["", ".", " thanks", ", ok?"]))
def test_any_plain_provider_address_is_found_and_sure(
    local: str, domain: str, before: str, after: str
) -> None:
    found = read_contact(f"{before}{local}@{domain}{after}")
    assert found.email is not None and found.email.value == f"{local}@{domain}" and found.email.sure


@settings(max_examples=200, deadline=None)
@given(
    qty=st.integers(min_value=1, max_value=10**9),
    unit=st.sampled_from(["pcs", "pieces", "cartons", "units", "kg", "rolls", "AED"]),
)
def test_a_quantity_is_never_a_phone(qty: int, unit: str) -> None:
    assert not read_contact(f"we need {qty:,} {unit} of 8325").phones
    assert not read_contact(f"we need {qty} {unit}").phones


def test_a_dot_spelled_out_inside_the_name_part() -> None:
    """Live test, 15 Dec: "ismail dot 39805 at gmail dot com" was read as 39805@gmail.com."""
    f = read_contact("my mail id is ismail dot 39805 at gmail dot com").email
    assert f is not None and (f.value, f.doubt) == ("ismail.39805@gmail.com", "spelled_out")


def test_the_review_cases_15_dec() -> None:
    """WP-H7 adversarial review: names only in the first person, order numbers are no phones, the sure phone
    wins over a guess, a colleague's address is a doubt, the Indian 'at the rate', spelled underscores, glued
    labels and '...' before the address."""
    for not_a_name in (
        "call me asap",
        "company name is Al Noor Trading",
        "the item name is foil 8325",
        "your name is Kai right?",
        "my wife's name is Sara",
    ):
        assert read_contact(not_a_name).name is None, not_a_name
    # 28 Dec (fix.md 40), word for word: "Ismail No No" stood on the enquiry
    for said, name in (
        ("my name is ismail no no i want 8325 container only", "Ismail"),
        ("my name is lopozo i want the quatation in telegram", "Lopozo"),
        ("BUT MY NAME IS HARRY LIKE I SAID", "Harry"),
        ("my name is mohhamed and i want in telegram", "Mohhamed"),
        ("My name is Abdul Rahman bin Khalid", "Abdul Rahman bin Khalid"),
    ):
        assert read_contact(said).name == name, said
    assert tidy_name("  ismail   khan. ") == "Ismail Khan" and tidy_name("O'Neil") == "O'Neil"
    assert tidy_name("a@b.com") is None and tidy_name("...") is None and tidy_name("agent 47") is None
    assert read_contact("myself ismail from dubai").name == "Ismail"
    assert read_contact("Name: Ahmed").name == "Ahmed"
    for order in ("order 1234567890", "qty 9876543210", "I want 9876543210 nos", "invoice no 501234567"):
        assert not read_contact(order).phones, order
    both = read_contact("call me on +971501234567 about order 9876543210")
    assert [(f.value, f.sure) for f in both.phones] == [("+971501234567", True)]
    colleague = read_contact("send a copy to my colleague ali@firm.com").email
    assert colleague is not None and (colleague.sure, colleague.doubt) == (False, "not_theirs")
    rate = read_contact("my email is hamthan at the rate gmail.com").email
    assert rate is not None and rate.value == "hamthan@gmail.com"
    under = read_contact("email: ismail underscore k at gmail dot com").email
    assert under is not None and under.value == "ismail_k@gmail.com"
    glued = read_contact("email-ahmed@gmail.com").email
    assert glued is not None and (glued.sure, glued.suggestion) == (False, "ahmed@gmail.com")
    dashed = read_contact("Email:-ahmed@gmail.com").email
    assert dashed is not None and (dashed.value, dashed.sure) == ("ahmed@gmail.com", True)
    dots = read_contact("my email is...ahmed@gmail.com").email
    assert dots is not None and dots.suggestion == "ahmed@gmail.com"
    co = read_contact("my email is ahmed@gulfkitchens.co").email
    assert co is not None and (co.sure, co.suggestion) == (False, "ahmed@gulfkitchens.com")


@pytest.mark.parametrize(
    "text",
    [
        "A.B.C.D.E.F.G.H.I.J.K.L.M.N.O.P.Q.R.S.T.U.V.W.X.Y.Z",
        "a." * 1000,
        "a.b" * 666 + "@",
        "x@" + "a." * 999,
        "a dot " * 300 + "at gmail dot com",
        "a at the rate " * 140,
    ],
)
def test_no_input_can_stall_the_website(text: str) -> None:
    """WP-H7 review: 50 characters of "a.b.c..." made the spelled-out pattern backtrack for minutes, freezing
    the API for every visitor. A website message (at most 2,000 characters) is read well under a second."""
    import time

    started = time.perf_counter()
    read_contact(text[:2000])
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    "text",
    [
        "+971 123",  # the live test: dropped without a word
        "my number is +971 50 123 45",
        "call 00971 50 12",
        "050 123 45",
    ],
)
def test_a_number_that_is_not_complete_is_asked_about(text: str) -> None:
    """#380 (26 Dec): the buyer believed we had their number."""
    found = read_contact(text)
    assert found.phone is not None
    assert (found.phone.value, found.phone.sure, found.phone.doubt) == ("", False, "incomplete")


@pytest.mark.parametrize(
    "text",
    [
        "we need +100 pcs",
        "deliver by 05-12-2026",
        "order 0045001",
        "0.25 mm foil",
        "8325 and 83120, 20,000 pieces",
        "the code is +971",
    ],
)
def test_figures_are_no_half_phone_number(text: str) -> None:
    assert read_contact(text).phone is None


def test_a_number_with_a_zero_too_many_is_the_number_it_means() -> None:
    found = read_contact("+971 050 123 4567").phone
    assert found is not None and (found.value, found.sure) == ("+971501234567", True)


@pytest.mark.parametrize(
    "text",
    [
        "my phone is +971501111111 and my WhatsApp is +971552222222",
        "+971552222222 (WhatsApp), office +971501111111",
        "WhatsApp number: +971552222222\nPhone: +971501111111",
        "+971552222222 is my whatsapp and +971501111111 is for calls",
        "رقم الواتساب هو +971552222222 والهاتف +971501111111",
    ],
)
def test_a_phone_and_a_whatsapp_number_are_two_details_not_a_doubt(text: str) -> None:
    """#380 (26 Dec): both are saved, with no question."""
    found = read_contact(text)
    assert [(f.value, f.sure) for f in found.phones] == [("+971501111111", True)]
    assert found.whatsapp is not None and (found.whatsapp.value, found.whatsapp.sure) == (
        "+971552222222",
        True,
    )


def test_one_number_or_two_without_the_word_are_read_as_before() -> None:
    one = read_contact("my whatsapp is +971501111111")
    assert one.whatsapp is None and one.phone is not None and one.phone.sure
    two = read_contact("+971501111111 or +971552222222")
    assert two.whatsapp is None and two.phone is not None and two.phone.doubt == "several"


@pytest.mark.parametrize(
    ("written", "code"),
    [
        ("AE", "AE"),
        ("qa", "QA"),
        ("Qatar", "QA"),
        ("united arab emirates", "AE"),
        ("U.A.E.", "AE"),
        ("UK", "GB"),
        (" ksa ", "SA"),
        ("Fezzan", None),
        ("XX", None),
        ("", None),
        (None, None),
    ],
)
def test_a_country_is_kept_as_its_two_letters(written: str | None, code: str | None) -> None:
    """28 Dec (fix.md 42): the AI is asked for the letters and sometimes gives the name; an unknown one is none."""
    assert country_code(written) == code
