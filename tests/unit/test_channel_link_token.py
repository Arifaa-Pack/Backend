"""4 Dec: the website's t.me link token (kx.core.signed): fits Telegram's start parameter, names its deal, refused
when forged, cut or older than 24 hours."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta

from kx.core.signed import link_token, read_link_token

NOW = datetime(2026, 12, 4, 23, 0, tzinfo=UTC)


def test_the_token_fits_telegram_and_names_its_deal() -> None:
    deal = uuid.uuid4()
    token = link_token("s3cret", deal, now=NOW)
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", token)
    assert read_link_token("s3cret", token, now=NOW + timedelta(hours=23)) == deal


def test_forged_cut_or_old_tokens_are_refused() -> None:
    token = link_token("s3cret", uuid.uuid4(), now=NOW)
    assert read_link_token("other", token, now=NOW) is None
    assert read_link_token("s3cret", token[:-2], now=NOW) is None
    assert read_link_token("s3cret", token, now=NOW + timedelta(hours=25)) is None
    assert read_link_token("s3cret", "not-a-token!!", now=NOW) is None
    flipped = ("A" if token[5] != "A" else "B").join((token[:5], token[6:]))
    assert read_link_token("s3cret", flipped, now=NOW) is None
