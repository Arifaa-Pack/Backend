"""#369 (26 Dec, Hamthan): the forms send the country chosen in the picker with the digits as typed; the
backend checks the whole number and says what is wrong for that country."""

from __future__ import annotations

import phonenumbers
import pytest

from kx.core.contact_text import bad_detail
from kx.core.identity import normalise_phone, phone_fault


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("+971 501234567", "+971501234567"),
        ("+971 050 123 4567", "+971501234567"),  # the leading 0 people type in their own country
        ("+91 07397737948", "+917397737948"),
        ("+91 917397737948", "+917397737948"),  # the code chosen in the picker and typed again
        ("+971 971501234567", "+971501234567"),
        ("+1 (201) 555-0123", "+12015550123"),
        ("+86 131 2345 6789", "+8613123456789"),
        ("+39 06 6982 1234", "+390669821234"),  # Italy keeps its 0
        ("050 123 4567", "+971501234567"),  # no code: the UAE, as before
    ],
)
def test_the_whole_number_is_read(sent: str, stored: str) -> None:
    assert normalise_phone(sent) == stored


@pytest.mark.parametrize(
    ("sent", "said"),
    [
        (
            "+91 73977",
            "This phone number is too short for India (+91). Please write it in full, for example "
            "+91 81234 56789.",
        ),
        ("+971 501234567890", "This phone number is too long for United Arab Emirates (+971)."),
        ("+971 123", "too short for United Arab Emirates (+971)"),
        ("+86 999 9999 9999", "This does not look like a phone number of China (+86)."),
        ("+999 1234567", "We do not know this country code."),
        ("+221 1", "This phone number is too short for Senegal (+221)."),
        ("hello", "write it with the country code"),
    ],
)
def test_a_refused_number_says_what_is_wrong(sent: str, said: str) -> None:
    with pytest.raises(ValueError, match="invalid phone number"):
        normalise_phone(sent)
    assert said in bad_detail("phone", sent)


def test_every_country_of_the_picker_has_a_code_and_its_example_is_accepted() -> None:
    """The picker lists every country the phone library knows; an example of each is stored as typed."""
    for region in phonenumbers.SUPPORTED_REGIONS:
        code = phonenumbers.country_code_for_region(region)
        assert code > 0, region
        sample = phonenumbers.example_number_for_type(region, phonenumbers.PhoneNumberType.MOBILE)
        if sample is not None:
            typed = phonenumbers.national_significant_number(sample)
            assert normalise_phone(f"+{code} {typed}") == f"+{code}{typed}", region
            assert phone_fault(f"+{code} 1").region is not None
