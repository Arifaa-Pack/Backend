"""#149 (16 Dec, Hamthan): a staff notice also goes to the staff member's own Telegram chat."""

from __future__ import annotations

import uuid
from typing import Any

from kx.automation.alerts.service import notify_staff
from kx.core.contracts import OutboundRequest
from kx.core.event_payloads import StaffContact


class Sender:
    def __init__(self) -> None:
        self.sent: list[OutboundRequest] = []

    async def send(self, request: OutboundRequest) -> Any:
        self.sent.append(request)
        return uuid.uuid4()


async def test_a_linked_telegram_gets_the_notice_beside_whatsapp() -> None:
    sender = Sender()
    sara = StaffContact(
        user_ref=uuid.uuid4(),
        name="Sara",
        phone="+971500000010",
        email=None,
        whatsapp="+971500000010",
        telegram="777",
    )
    await notify_staff(sender, (sara,), "md_notice", ("Approval waiting for D-7",), key="k1", deal_ref=None)
    by_channel = {r.channel: r for r in sender.sent}
    assert set(by_channel) == {"whatsapp", "telegram"}
    tg = by_channel["telegram"]
    assert (tg.to_address, tg.kind.value) == ("777", "md_notice") and "Approval waiting for D-7" in (
        tg.body or ""
    )


async def test_no_telegram_without_a_linked_chat() -> None:
    sender = Sender()
    ravi = StaffContact(user_ref=uuid.uuid4(), name="Ravi", phone=None, email=None, whatsapp="+971500000011")
    await notify_staff(sender, (ravi,), "md_notice", ("x",), key="k2", deal_ref=None)
    assert [r.channel for r in sender.sent] == ["whatsapp"]
