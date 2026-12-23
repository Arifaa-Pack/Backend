"""WP-E7 (API-01, 2 Dec end-to-end test): a fresh install gets its channel accounts and templates without SQL.

The checks that need no database: what a channel account may look like, and how the launch-day template file
is read. The routes and the database rules are in test_auto_admin_db.py.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from kx.automation.admin.service import (
    ChannelAccountIn,
    TemplateFileError,
    default_status,
    parse_templates,
)

WA: dict[str, Any] = {
    "channel": "whatsapp",
    "provider": "meta_cloud",
    "external_account_id": "100000000000001",
    "display_name": "Arifa Pack",
    "address": "+971 4 234 5678",
    "secret_ref": "env:KX_AUTO_WHATSAPP__ACCESS_TOKEN",
}


def test_a_whatsapp_number_is_stored_normalised_with_upper_case_countries() -> None:
    a = ChannelAccountIn.model_validate(WA | {"countries": ["ae", "sa", "AE"]})
    assert a.address == "+97142345678"
    assert a.countries == ["AE", "SA"]  # upper case, once each (the regional routing matches them that way)


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"provider": "stalwart"}, "does not send whatsapp"),
        ({"external_account_id": "abc"}, "phone_number_id"),
        ({"address": "not a phone"}, "address"),
        ({"countries": ["UAE"]}, "countries"),
        ({"secret_ref": ""}, "secret_ref"),
        ({"token": "EAAG..."}, "token"),  # extra keys are refused: a token is never stored here
    ],
)
def test_a_bad_whatsapp_account_is_refused_with_the_field_named(change: dict[str, Any], says: str) -> None:
    with pytest.raises(ValidationError) as err:
        ChannelAccountIn.model_validate(WA | change)
    assert says in str(err.value)


def test_email_and_telegram_accounts() -> None:
    email = ChannelAccountIn.model_validate(
        WA
        | {
            "channel": "email",
            "provider": "stalwart",
            "external_account_id": "sales@arifapack.com",
            "address": " Sales@ArifaPack.com ",
        }
    )
    assert email.address == "sales@arifapack.com"
    with pytest.raises(ValidationError, match="countries are for WhatsApp"):
        ChannelAccountIn.model_validate(
            WA | {"channel": "email", "provider": "stalwart", "countries": ["AE"]}
        )
    bot = ChannelAccountIn.model_validate(
        WA
        | {
            "channel": "telegram",
            "provider": "telegram_bot",
            "external_account_id": "7000001",
            "address": "@ArifaPackbot",
        }
    )
    assert bot.address == "@ArifaPackbot"
    with pytest.raises(ValidationError, match="@username"):
        ChannelAccountIn.model_validate(
            WA
            | {
                "channel": "telegram",
                "provider": "telegram_bot",
                "external_account_id": "7000001",
                "address": "Arifa",
            }
        )


def test_whatsapp_templates_wait_for_meta_email_ones_do_not() -> None:
    assert default_status("whatsapp") == "submitted"
    assert default_status("email") == "approved"


def test_the_template_file_is_read_as_a_list_or_an_object() -> None:
    entry = {"channel": "whatsapp", "name": "quote_ready", "body": "Hello {{1}}", "variables": ["name"]}
    assert [e.key for e in parse_templates([entry])] == [("whatsapp", "quote_ready", "en")]
    approved = parse_templates({"templates": [entry | {"provider_status": "approved"}]})
    assert approved[0].provider_status == "approved"


def test_every_problem_in_the_template_file_is_reported_at_once() -> None:
    good = {"channel": "email", "name": "quote_sent", "subject": "Your quote", "body": "Dear {{1}}"}
    with pytest.raises(TemplateFileError) as err:
        parse_templates(
            [
                good,
                good,  # listed twice
                {"channel": "whatsapp", "name": "Bad Name", "body": "x"},  # name pattern
                {"channel": "whatsapp", "name": "hello", "body": "x", "subject": "no subjects on WhatsApp"},
                {"channel": "email", "name": "typo", "body": "x", "bodyy": "typo"},  # unknown key
            ]
        )
    text = str(err.value)
    assert "template 2 (quote_sent): listed twice" in text
    assert "template 3 (Bad Name): name" in text
    assert "subject is for e-mail templates only" in text
    assert "template 5 (typo): bodyy" in text


@pytest.mark.parametrize("data", [{}, [], "text", {"templates": "x"}])
def test_an_unusable_template_file_is_refused(data: object) -> None:
    with pytest.raises(TemplateFileError):
        parse_templates(data)
