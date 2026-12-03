"""#116 (1 Dec, WP-D16 piece 4): a Telegram buyer is a CRM contact exactly like a WhatsApp buyer. Pure rules, no
database: the identity, where the quote goes, the stop rules, what anonymising blanks, what staff and the AI see,
and that the ORM and the crm_0028 migration hash the same addresses."""

from __future__ import annotations

import pathlib
import re
import uuid
from typing import get_args

import pytest
from sqlalchemy import inspect

from kx.core.contracts import ContactView
from kx.core.errors import RuleViolation
from kx.core.identity import recipient_hash
from kx.core.optout import Scope
from kx.crm._shared.buyer_channels import WRITTEN_CHANNELS, address_on
from kx.crm._shared.schemas import ContactOut, OptOutIn, StaffMessageIn
from kx.crm.contacts import consent
from kx.crm.deals.service import first_preference, parse_identity
from kx.crm.gateway import contact_view
from kx.crm.models import Contact
from kx.crm.quotes.grants import recipient, recipient_on
from kx.crm.records.router import ContactEditIn, ContactRow
from kx.crm.retention.service import IDENTIFYING, contact_hashes

CHAT = "971501234567"  # a buyer's private chat id with the bot (the same digits as PHONE, another identity)
PHONE, EMAIL = "+971501234567", "omar@buyer.ae"
MIGRATION = (
    pathlib.Path(__file__).resolve().parents[3]
    / "apps/arifaa-pack/src/arifaa_pack/migrations/crm/versions/0028_telegram_contacts.py"
)


def buyer(**fields: object) -> Contact:
    return Contact(id=uuid.uuid4(), language="en", timezone="Asia/Dubai", phone_status="unknown", **fields)


# ---------------------------------------------------------------- identity
@pytest.mark.parametrize("raw", [CHAT, f"  {CHAT} "])
def test_a_telegram_address_is_the_private_chat_id(raw: str) -> None:
    assert parse_identity("telegram", raw) == ("telegram", CHAT)


@pytest.mark.parametrize("raw", ["-1001234567890", PHONE, "@arifapack", "0", ""])
def test_a_group_a_channel_or_a_phone_number_is_never_a_telegram_buyer(raw: str) -> None:
    with pytest.raises(RuleViolation, match="Telegram"):
        parse_identity("telegram", raw)


def test_a_new_contact_is_reached_on_the_chat_they_wrote_on() -> None:
    assert first_preference("telegram", "telegram") == "telegram"
    assert first_preference("whatsapp", "phone") == "whatsapp"
    assert first_preference("email", "email") == "email"
    assert first_preference("web_chat", None) is None
    assert first_preference("phone", "phone") is None  # a typed phone proves nothing


def test_the_telegram_address_comes_from_the_contact_record() -> None:
    c = buyer(telegram_chat_id=CHAT, phone_e164=PHONE, email=EMAIL)
    assert [address_on(c, ch) for ch in WRITTEN_CHANNELS] == [PHONE, EMAIL, CHAT]
    assert address_on(c, "phone") is None  # a call is not a written channel


# ---------------------------------------------------------------- where the quote (and the thank-you) goes
def test_a_telegram_buyer_is_quoted_on_telegram() -> None:
    assert recipient(buyer(preferred_channel="telegram", telegram_chat_id=CHAT)) == ("telegram", CHAT)
    # the phone or email a Telegram buyer gives to be quoted (#116, 2 Dec) does not move the quote off Telegram
    both = buyer(preferred_channel="telegram", telegram_chat_id=CHAT, phone_e164=PHONE, email=EMAIL)
    assert recipient(both) == ("telegram", CHAT)
    assert recipient_on(both, "email") == ("email", EMAIL)
    assert recipient_on(both, "whatsapp") == ("whatsapp", PHONE)


def test_without_a_usable_preference_telegram_then_whatsapp_then_email() -> None:
    """Live Telegram test, 3 Dec: a Telegram buyer's "phone" preference (a number given, not a channel) sent
    the quote to a WhatsApp the buyer never used, where it was blocked."""
    assert recipient(buyer(telegram_chat_id=CHAT, email=EMAIL)) == ("telegram", CHAT)
    assert recipient(buyer(telegram_chat_id=CHAT, phone_e164=PHONE)) == ("telegram", CHAT)
    assert recipient(buyer(preferred_channel="phone", telegram_chat_id=CHAT, phone_e164=PHONE)) == (
        "telegram",
        CHAT,
    )
    assert recipient(buyer(preferred_channel="email", telegram_chat_id=CHAT)) == ("telegram", CHAT)
    assert recipient(buyer(preferred_channel="email", email=EMAIL, telegram_chat_id=CHAT)) == ("email", EMAIL)
    # WhatsApp buyers as before
    assert recipient(buyer(preferred_channel="whatsapp", whatsapp_e164=PHONE, email=EMAIL)) == (
        "whatsapp",
        PHONE,
    )
    assert recipient(buyer(preferred_channel="phone", phone_e164=PHONE)) == ("whatsapp", PHONE)


def test_no_address_no_quote() -> None:
    with pytest.raises(RuleViolation, match="Telegram chat"):
        recipient(buyer())
    with pytest.raises(RuleViolation) as refused:
        recipient_on(buyer(email=EMAIL), "telegram")
    assert refused.value.extra["reason"] == "no_address"


# ---------------------------------------------------------------- §8.1 stops
def test_every_stop_scope_has_its_consent_rows_and_its_timeline_line() -> None:
    """A stop said on Telegram (scope "telegram", kx.core.optout.where_said) used to raise KeyError here."""
    scopes = set(get_args(Scope))
    assert "telegram" in scopes
    assert set(consent._CONSENT_CHANNELS) == scopes == set(consent._SCOPE_TEXT)
    assert consent._CONSENT_CHANNELS["telegram"] == ("telegram",)
    assert "telegram" in consent._CONSENT_CHANNELS["all"]  # a full stop stops Telegram too


@pytest.mark.parametrize(
    ("start", "stopped", "after"),
    [
        # "use email instead" written on Telegram stops Telegram: email next, else the phone they gave
        ({"preferred_channel": "telegram", "telegram_chat_id": CHAT, "email": EMAIL}, "telegram", "email"),
        (
            {"preferred_channel": "telegram", "telegram_chat_id": CHAT, "phone_e164": PHONE},
            "telegram",
            "whatsapp",
        ),
        # a Telegram buyer who stops email keeps Telegram
        (
            {"preferred_channel": "telegram", "telegram_chat_id": CHAT, "phone_e164": PHONE, "email": EMAIL},
            "email",
            "telegram",
        ),
        # WhatsApp buyers as before: a WhatsApp stop moves to email, an email stop to WhatsApp
        ({"preferred_channel": "whatsapp", "whatsapp_e164": PHONE, "email": EMAIL}, "whatsapp", "email"),
        ({"preferred_channel": "email", "phone_e164": PHONE, "email": EMAIL}, "email", "whatsapp"),
        ({"phone_e164": PHONE, "email": EMAIL}, "whatsapp", "email"),
        # no email, but a Telegram chat: Telegram
        (
            {"preferred_channel": "whatsapp", "whatsapp_e164": PHONE, "telegram_chat_id": CHAT},
            "whatsapp",
            "telegram",
        ),
        # nowhere else to go: the preference stays (automation's suppression list blocks the stopped channel)
        ({"preferred_channel": "telegram", "telegram_chat_id": CHAT}, "telegram", "telegram"),
        # a stop on calls, or on everything, changes no written preference
        ({"preferred_channel": "telegram", "telegram_chat_id": CHAT, "email": EMAIL}, "phone", "telegram"),
        ({"preferred_channel": "telegram", "telegram_chat_id": CHAT, "email": EMAIL}, "all", "telegram"),
    ],
)
def test_a_channel_stop_moves_the_buyer_to_a_channel_that_still_reaches_them(
    start: dict[str, object], stopped: str, after: str
) -> None:
    contact = buyer(**start)
    consent.switch_channel(contact, stopped)
    assert contact.preferred_channel == after


# ---------------------------------------------------------------- anonymising (§22, #124)
def test_anonymising_blanks_the_telegram_chat_and_the_whatsapp_profile_name() -> None:
    blanked = set(IDENTIFYING)
    assert {"telegram_chat_id", "whatsapp_profile_name", "phone_e164", "whatsapp_e164", "email"} <= blanked
    assert blanked <= {c.name for c in inspect(Contact).columns}


def test_the_hashes_handed_on_include_the_telegram_chat() -> None:
    hashes = contact_hashes(buyer(telegram_chat_id=CHAT, email=EMAIL))
    assert hashes == tuple(sorted({recipient_hash("telegram", CHAT), recipient_hash("email", EMAIL)}))
    # the same digits on WhatsApp are another person: their own hash namespace
    assert recipient_hash("whatsapp", PHONE) not in hashes


# ---------------------------------------------------------------- what staff and the AI see
def test_staff_see_the_chat_id_and_the_ai_does_not() -> None:
    c = buyer(full_name="Omar", preferred_channel="telegram", telegram_chat_id=CHAT, source="telegram")
    assert ContactOut.model_validate(c).telegram_chat_id == CHAT
    assert "telegram_chat_id" in ContactRow.model_fields
    view = contact_view(c, None)  # DealContext.contact: no more than a WhatsApp buyer shows
    assert (view.preferred_channel, view.has_phone, view.has_email) == ("telegram", False, False)
    assert "telegram_chat_id" not in ContactView.model_fields and CHAT not in view.model_dump_json()


def test_the_ai_is_told_where_the_quote_really_goes() -> None:
    """Live Telegram test, 3 Dec: the AI said "by email", then "to your phone"; the CRM's rule decides."""
    on_telegram = buyer(preferred_channel="phone", telegram_chat_id=CHAT, phone_e164=PHONE)
    assert contact_view(on_telegram, None).quote_channel == "telegram"
    assert contact_view(buyer(preferred_channel="email", email=EMAIL), None).quote_channel == "email"
    assert contact_view(buyer(), None).quote_channel is None  # no address yet


def test_staff_reply_stop_and_preference_accept_telegram() -> None:
    assert StaffMessageIn(client_key="k" * 8, text="Hello", channel="telegram").channel == "telegram"
    assert OptOutIn(scope="telegram", words="no more Telegram please").scope == "telegram"
    assert ContactEditIn(preferred_channel="telegram").preferred_channel == "telegram"


# ---------------------------------------------------------------- the ORM and crm_0028 agree
def _expression(sql: str) -> str:
    found = re.search(r"SET EXPRESSION AS \((.*?)\);", sql, re.S)
    assert found, "no SET EXPRESSION in the script"
    return " ".join(found.group(1).split())


def test_the_orm_and_the_migration_hash_the_same_addresses() -> None:
    up, down = MIGRATION.read_text(encoding="utf-8").split('DOWN = r"""')
    computed = inspect(Contact).columns["recipient_hashes"].computed
    assert computed is not None
    assert _expression(up) == " ".join(str(computed.sqltext).split())
    assert "crm.recipient_hash_of('telegram', telegram_chat_id)" in _expression(up)
    assert "telegram" not in _expression(down)  # the downgrade puts the crm_0002 expression back
