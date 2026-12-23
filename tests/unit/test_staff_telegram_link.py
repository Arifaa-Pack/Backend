"""#149 (16 Dec, Hamthan): a staff member's link to the company's Telegram bot."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from kx.core.signed import STAFF_LINK_PREFIX, link_token, read_staff_link, staff_link_token

SECRET = "s3cret-for-tests"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def test_the_link_names_the_user_fits_telegram_and_lasts_a_day() -> None:
    user = uuid.uuid4()
    payload = staff_link_token(SECRET, user, now=NOW)
    assert payload.startswith(STAFF_LINK_PREFIX) and len(payload) <= 64
    assert all(c.isalnum() or c in "_-" for c in payload)  # Telegram's start-parameter alphabet
    assert read_staff_link(SECRET, payload, now=NOW + timedelta(hours=23)) == user
    assert read_staff_link(SECRET, payload, now=NOW + timedelta(hours=25)) is None


def test_a_forged_or_a_buyers_link_is_refused() -> None:
    user = uuid.uuid4()
    assert read_staff_link("another-secret", staff_link_token(SECRET, user, now=NOW), now=NOW) is None
    buyer = link_token(SECRET, user, now=NOW)  # a buyer's deep link never stands in for a staff link
    assert read_staff_link(SECRET, STAFF_LINK_PREFIX + buyer, now=NOW) is None
    assert read_staff_link(SECRET, "st_not-base64!", now=NOW) is None
