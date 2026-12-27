"""27 Dec (the user: the alert email said only "12:22"): what an alert email and Telegram notice say."""

from __future__ import annotations

import uuid

from kx.automation._shared.settings import AutomationSettings
from kx.automation.alerts.service import AlertNote, notify_staff
from kx.core.contracts import OutboundRequest
from kx.core.event_payloads import StaffContact

DEAL = uuid.UUID("01a2b6a1-63af-720d-9fef-07e4eb8e8e99")
SETTINGS = AutomationSettings(crm_url="https://crm.example.com/")


class _Sender:
    def __init__(self) -> None:
        self.sent: list[OutboundRequest] = []

    async def send(self, request: OutboundRequest) -> str:
        self.sent.append(request)
        return "id"


def test_the_note_has_the_headline_the_facts_and_the_link() -> None:
    note = AlertNote.of(SETTINGS, DEAL, "Buyer agreed: finalize D-2026-00084", "Buyer: Rizwan")
    assert note.body == (
        "Buyer agreed: finalize D-2026-00084\n\nBuyer: Rizwan\n\n"
        f"Open the deal: https://crm.example.com/deals/{DEAL}"
    )
    assert (
        AlertNote.of(AutomationSettings(crm_url=None), DEAL, "x").body == "x\n\nOpen the CRM for the details."
    )


async def test_email_and_telegram_carry_the_note_and_whatsapp_its_template() -> None:
    sender = _Sender()
    sara = StaffContact(
        user_ref=uuid.uuid4(),
        name="Sara",
        phone=None,
        email="sara@arifa.example",
        whatsapp="+971500000001",
        email_alerts=True,
        telegram="42",
    )
    note = AlertNote.of(SETTINGS, DEAL, "Buyer agreed: finalize D-2026-00084", "Buyer: Rizwan")
    await notify_staff(sender, (sara,), "staff_notice", ("Quote Q-1",), key="k", deal_ref=DEAL, note=note)  # type: ignore[arg-type]
    by = {r.channel: r for r in sender.sent}
    assert by["email"].subject == note.headline and by["email"].body == by["telegram"].body == note.body
    assert by["whatsapp"].template_params == ("Quote Q-1",)
