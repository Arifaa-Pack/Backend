"""#382 (27 Dec): a message to the buyer that did not arrive is told to the salesperson, in plain words.

A refused, failed or returned message was a line in our log or a status nobody read: the buyer waited, and the
salesperson believed it went out (an approved quotation, the answer they had just typed). Automation reports
how it ended (`MessageStatus`): our own gate refused it ("blocked:"), the kill switch stopped it in the queue
("cancelled:"), the provider refused it ("not_sent:"), or it failed after it left (a returned email, a
WhatsApp failure). Here that becomes one line on the timeline, the deal's "buyer not reached" task and one
notice, once per message.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.event_payloads import MessageStatus
from kx.crm.contacts.phone import tell_salesperson
from kx.crm.models import Deal

BUYER_REMINDER: Final = "buyer_reminder"  # #378: `MessageStatus.kind` of a reminder the buyer asked for
_OURS: Final = frozenset({"blocked", "cancelled"})
_NEVER_LEFT: Final = ("blocked:", "cancelled:", "not_sent:")
_PRICED: Final = frozenset({"quote", "final_quote", "counter_offer"})
# The messages somebody counts on. Not one of our own follow-ups or a reorder message (nobody waits for them),
# nor the confirmation of a stop
_WHAT: Final[dict[str, str]] = {
    "quote": "the quotation",
    "final_quote": "the final quotation",
    "counter_offer": "our offer",
    "reply": "our reply",
    "staff_reply": "our reply",
    "summary_pdf": "the Requirement Summary",
    "order_update": "the order update",
    "notification": "our message",
    BUYER_REMINDER: "the reminder the buyer asked for",
}
_WHERE: Final[dict[str, str]] = {"whatsapp": "on WhatsApp", "telegram": "on Telegram", "email": "by email"}
# our own gate's reasons (`kx.core.causes` has the technical words and the fix, for the log)
_GATE: Final[dict[str, str]] = {
    "window_closed": "WhatsApp takes a free message only within 24 hours of the buyer's last one",
    "no_channel_account": "our account for this channel is not set up",
    "email_domain": "the part of the email address after the @ takes no mail, it may be mistyped",
    "invalid_recipient": "the number or email is not valid",
    "kill_switch": "sending was switched off",
    "template": "WhatsApp has not approved the message template",
    "template_params": "the message template is incomplete",
    "grant_refused": "its approval could not be confirmed",
    "content_mismatch": "its approval could not be confirmed",
    "no_grant": "its approval could not be confirmed",
    "opt_out": "the buyer stopped messages on this channel",
}
_PROVIDER: Final[dict[str, str]] = {
    "email": "the mail server refused it, the address may be wrong",
    "whatsapp": "WhatsApp refused it, the number may not be on WhatsApp",
    "telegram": "Telegram refused it, the buyer may have blocked our bot",
}


def never_left(p: MessageStatus) -> bool:
    """Our gate, the kill switch or the provider stopped it before it left: no sign about the number."""
    return (p.error or "").startswith(_NEVER_LEFT)


def plain_reason(ending: str, reason: str | None, channel: str) -> str:
    """Why it did not arrive, in words the salesperson can act on; the technical ones are in the log."""
    if ending in _OURS:
        return _GATE.get(reason or "", "our system refused it")
    return _PROVIDER.get(channel, "it was refused")


async def tell_not_delivered(session: AsyncSession, deal: Deal, p: MessageStatus) -> None:
    """The buyer did not get this message: the salesperson hears which one, on which channel, and why. A
    message the buyer's own stop held back is not told (§8.1: the stop is on the deal), except a quotation
    (whoever approved it believes it went out) and a reminder the buyer asked for (somebody has to do it)."""
    what = _WHAT.get(p.kind or "")
    if what is None:
        return
    channel = p.channel or ""
    ending, _, reason = (p.error or "").partition(":") if never_left(p) else (p.status, "", None)
    if p.kind in _PRICED:
        if channel == "whatsapp" and ending == p.status:
            return  # it left: the D32 check sends the same quotation by email, or tells the salesperson
    elif reason == "opt_out" and p.kind != BUYER_REMINDER:
        return
    where = _WHERE.get(channel, "")
    await tell_salesperson(
        session,
        deal,
        f"{what} {where} did not arrive: {plain_reason(ending, reason, channel)}".replace("  ", " "),
        severity="not_sent",
        message_ref=p.message_ref,
    )
