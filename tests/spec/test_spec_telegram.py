"""#116 (1 Dec): Telegram is a buyer channel in v1, next to WhatsApp and email. The shared rules: a buyer's
Telegram address is their private chat id, hashed in its own namespace; a stop on Telegram is a stop (§8.1)
and "use email instead" there stops Telegram; the platform field is the free Telegram Bot API in both
versions."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kx.core.identity import normalise_address, normalise_telegram, recipient_hash
from kx.core.optout import StopMatch, match, where_said
from kx.core.platform import PAID_ONLY, Field, order, resolve_modes


@pytest.mark.parametrize("chat_id", ["1", "  123456789 ", "7012345678", "999999999999999"])
def test_a_private_chat_id_is_the_buyers_telegram_address(chat_id: str) -> None:
    assert normalise_telegram(chat_id) == chat_id.strip()
    assert normalise_address("telegram", chat_id) == chat_id.strip()


@pytest.mark.parametrize(
    "chat_id", ["0", "-1001234567890", "-42", "12a", "", "+971501234567", "@arifapack", "1" * 17]
)
def test_a_group_channel_or_non_number_is_never_a_buyer(chat_id: str) -> None:
    """A group or channel chat id is negative: the bot never answers one as a buyer."""
    with pytest.raises(ValueError, match="Telegram"):
        normalise_telegram(chat_id)


def test_the_telegram_hash_has_its_own_namespace() -> None:
    """A chat id is not a phone number: the same digits on WhatsApp are another person."""
    tg = recipient_hash("telegram", "971501234567")
    assert tg == recipient_hash("telegram", " 971501234567 ")
    assert tg != recipient_hash("whatsapp", "+971501234567")
    assert tg != recipient_hash("phone", "+971501234567")
    assert len(tg) == 64


@given(st.integers(min_value=1, max_value=10**16 - 1))
def test_every_positive_chat_id_round_trips(chat_id: int) -> None:
    assert normalise_telegram(str(chat_id)) == str(chat_id)


@pytest.mark.parametrize("text", ["/stop", "STOP", "/STOP", "unsubscribe", "إيقاف"])
def test_a_stop_word_or_the_stop_command_on_telegram_stops_telegram(text: str) -> None:
    """3 Dec (Hamthan): a stop counts only on the channel it is said on."""
    stop = where_said(match(text), "telegram")
    assert stop.kind == "opt_out" and stop.scope == "telegram"


def test_a_stop_counts_on_the_chat_the_buyer_is_in() -> None:
    """Step 6 (3 Dec): a stop counts only where it is said. #302 (16 Dec): "use email instead" is a channel
    preference the AI reads, never a rule; a stop the AI reads is scoped by `where_said` the same way."""
    assert match("Please use email instead, thanks").kind == "none"
    said = StopMatch("channel_stop", "whatsapp")
    assert where_said(said, "telegram").scope == "telegram"
    assert where_said(said, "whatsapp") == said
    assert where_said(said, "email").kind == "none"  # "use email instead" written in an e-mail stops nothing
    calls = StopMatch("channel_stop", "phone")
    assert where_said(calls, "telegram").kind == "none"  # calls stop on a call (3 Dec), not from a chat
    assert where_said(calls, "voice").scope == "phone"
    assert where_said(match("STOP"), "web_chat").kind == "none"  # the website chat is never stopped
    assert where_said(match("/stop"), "telegram").scope == "telegram"


def test_the_platform_field_is_the_bot_api_in_both_versions() -> None:
    assert Field.TELEGRAM not in PAID_ONLY
    for plan in ("paid", "free"):
        modes = resolve_modes(plan, {})  # type: ignore[arg-type]
        assert order(Field.TELEGRAM, modes, {"telegram"}) == ("telegram",)
        assert order(Field.TELEGRAM, modes, set()) == ()  # no bot token: no Telegram channel
