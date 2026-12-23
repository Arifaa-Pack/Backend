"""#165 (16 Dec): the reference a website wa.me link puts in the buyer's first WhatsApp message."""

from __future__ import annotations

from kx.automation.inbound.service import website_ref


def test_the_reference_is_read_from_the_prefilled_message_only() -> None:
    assert website_ref("Hello! Please continue my website chat here. Ref: AbC123_-xyz9") == "AbC123_-xyz9"
    assert website_ref("Hello, I need 5,000 containers") is None
    assert website_ref(None) is None
