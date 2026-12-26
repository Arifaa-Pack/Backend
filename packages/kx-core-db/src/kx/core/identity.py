"""Identifiers, hashing and contact normalisation shared by CRM and automation.

The CRM issues send grants with `recipient_hash(...)`; automation consumes them with the same
function. Keeping both in one place is what makes the grant check meaningful.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from typing import Final, Literal

import phonenumbers

from kx.core.visible_text import visible_text

Channel = Literal["whatsapp", "email", "phone", "sms", "telegram"]
# #116: a buyer's Telegram address is their private chat id, a positive whole number (a group or channel id is
# negative and is never a buyer)
_TELEGRAM_CHAT: Final = re.compile(r"[1-9][0-9]{0,15}")


def new_id() -> uuid.UUID:
    """Time-ordered UUIDv7 (index-friendly primary keys)."""
    return uuid.uuid7()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def priced_content_sha256(body: str, pdf_sha256_hex: str | None = None) -> str:
    """Canonical hash a send grant is bound to. CRM computes it when issuing the grant, automation
    recomputes it from what it is about to send; any edit to the body or the PDF breaks the match.
    Form: sha256(body) without a PDF, else sha256(body + "\n" + sha256_hex(pdf))."""
    if pdf_sha256_hex is None:
        return sha256_hex(body.encode())
    return sha256_hex(body.encode() + b"\n" + pdf_sha256_hex.encode())


def normalise_phone(raw: str, default_region: str = "AE") -> str:
    """Return E.164 ('+971501234567') or raise ValueError for an invalid number. #369 (26 Dec): the forms send
    the country code chosen in the picker and the digits as typed, so a leading 0 ("+971 050 ...") and a code
    typed again after it ("+91 917397 ...") are read as the one number they can only mean."""
    try:
        parsed = phonenumbers.parse(raw, default_region)
        if not phonenumbers.is_valid_number(parsed):
            parsed = _without_second_code(parsed)
    except phonenumbers.NumberParseException as exc:
        raise ValueError(f"invalid phone number: {raw!r}") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValueError(f"invalid phone number: {raw!r}")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def _without_second_code(number: phonenumbers.PhoneNumber) -> phonenumbers.PhoneNumber:
    digits, code = str(number.national_number), str(number.country_code)
    return phonenumbers.parse(f"+{digits}", None) if digits.startswith(code) else number


@dataclass(frozen=True, slots=True)
class PhoneFault:
    """#369 (26 Dec): why a typed phone number is refused, for the sentence the person reads."""

    reason: Literal["too_short", "too_long", "country_code", "invalid"]
    region: str | None = None  # the country its code names ("IN"); None = no such code
    dial_code: str | None = None  # "+91"
    example: str | None = None  # a mobile of that country, written out: "+91 81234 56789"


_LENGTHS: Final[dict[int, Literal["too_short", "too_long"]]] = {
    phonenumbers.ValidationResult.TOO_SHORT: "too_short",
    phonenumbers.ValidationResult.TOO_LONG: "too_long",
}


def phone_fault(raw: str, default_region: str = "AE") -> PhoneFault:
    """What is wrong with a number `normalise_phone` refused: too short or too long for its country, an
    unknown country code, or simply no number of that country."""
    short = False
    try:
        number = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException as exc:
        if exc.error_type == phonenumbers.NumberParseException.INVALID_COUNTRY_CODE:
            return PhoneFault("country_code")
        if not any(c.isdigit() for c in raw):
            return PhoneFault("invalid")
        try:  # one or two digits only: filled up, just to read which country the code names
            number, short = phonenumbers.parse(f"{raw}00000", default_region), True
        except phonenumbers.NumberParseException:
            return PhoneFault("invalid")
    region = phonenumbers.region_code_for_country_code(number.country_code or 0)
    if region in (phonenumbers.UNKNOWN_REGION, phonenumbers.REGION_CODE_FOR_NON_GEO_ENTITY):
        return PhoneFault("invalid")
    kind = phonenumbers.PhoneNumberType.MOBILE
    length = phonenumbers.is_possible_number_for_type_with_reason(number, kind)
    sample = phonenumbers.example_number_for_type(region, kind)
    written = phonenumbers.PhoneNumberFormat.INTERNATIONAL
    return PhoneFault(
        "too_short" if short else _LENGTHS.get(length, "invalid"),
        region,
        f"+{number.country_code}",
        None if sample is None else phonenumbers.format_number(sample, written),
    )


def try_normalise_phone(raw: str, default_region: str = "AE") -> str | None:
    """`normalise_phone` without the exception: None for a number that cannot be parsed or is not valid.
    Webhook parsers use it so one odd sender id never turns a whole delivery into HTTP 500 (Meta then
    retries the batch for days; bench R1)."""
    try:
        return normalise_phone(raw, default_region)
    except ValueError:
        return None


PhoneKind = Literal["mobile", "landline", "invalid", "unknown"]
_MOBILE_TYPES = (phonenumbers.PhoneNumberType.MOBILE, phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)


def phone_kind(raw: str, default_region: str = "AE") -> PhoneKind:
    """§8.2 step 1, the silent format check: mobile (can be on WhatsApp), landline, invalid, or unknown
    (valid but the numbering plan does not say). A landline or invalid number makes the AI ask, naturally,
    "Is that a mobile number on WhatsApp? I'd like to send you the summary there."."""
    try:
        parsed = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        return "invalid"
    if not phonenumbers.is_valid_number(parsed):
        return "invalid"
    kind = phonenumbers.number_type(parsed)
    if kind in _MOBILE_TYPES:
        return "mobile"
    if kind == phonenumbers.PhoneNumberType.FIXED_LINE:
        return "landline"
    return "unknown"


def phone_region(e164: str | None) -> str | None:
    """The ISO country of an E.164 number ("+966..." -> "SA"), None when unknown."""
    if not e164:
        return None
    try:
        region = phonenumbers.region_code_for_number(phonenumbers.parse(e164, None))
    except phonenumbers.NumberParseException:
        return None
    return region if region and region != "ZZ" else None


def normalise_email(raw: str) -> str:
    email = visible_text(raw).strip().lower()  # #380: pasted from a contact card with hidden marks
    local, sep, domain = email.partition("@")
    if not sep or not local or "." not in domain:
        raise ValueError(f"invalid email: {raw!r}")
    return email


def normalise_telegram(raw: str) -> str:
    """#116: the Telegram chat id of a buyer's private chat with the bot, as digits; ValueError otherwise."""
    value = raw.strip()
    if not _TELEGRAM_CHAT.fullmatch(value):
        raise ValueError(f"invalid Telegram chat id: {raw!r}")
    return value


def normalise_address(channel: Channel, address: str) -> str:
    if channel == "email":
        return normalise_email(address)
    if channel == "telegram":
        return normalise_telegram(address)
    return normalise_phone(address)


def recipient_hash(channel: Channel, address: str) -> str:
    """Stable hash of a normalised recipient; whatsapp/phone/sms share the phone namespace, email and Telegram
    (a chat id, never a phone number) have their own."""
    namespace = channel if channel in ("email", "telegram") else "phone"
    return sha256_hex(f"{namespace}:{normalise_address(channel, address)}".encode())


def hmac_sha256_hex(secret: bytes, payload: bytes) -> str:
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
