"""What opening a website "continue on Telegram / WhatsApp" link does (4 Dec, #165, #365; 28 Dec, fix.md 1-3).

The link carries a signed reference to one enquiry; only the account that opened it could send it, so the
account is proven. Who that person is, is not: a buyer may open a visitor's link, and one Telegram account may
be used by two buyers. So an account that already belongs to a saved buyer never joins the two records by
itself:

* the visitor typed that buyer's phone or email on the website: account and detail agree, one buyer;
* the visitor gave another name and another phone or email: a separate buyer at once, a note on both deals;
* otherwise the bot asks "have you ordered with us before?" (`known_before` takes the answer).

An account nobody has yet joins the enquiry's buyer, as many phones as open the link (26 Dec, Hamthan, #365).
Once a visitor's enquiry has joined a saved buyer, its link works for that buyer's accounts only: whoever
started the website chat still has the link."""

from __future__ import annotations

from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.causes import FIXES
from kx.core.contracts import ChannelLink, DealStage
from kx.core.identity import normalise_phone, normalise_telegram
from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.telegram_chats import give_up_chat, other_telegram_chats, telegram_of, use_telegram_chat
from kx.crm.deals import service as deal_svc
from kx.crm.deals import visitors
from kx.crm.models import Contact, Deal
from kx.crm.rules import OPEN_STAGES

log = get_logger(__name__)

_LINK_USED_NOTE: Final = (
    "Another {channel} opened this buyer's website link: it was started as a separate buyer. If it is the "
    "same buyer on a new phone, change the contact's details by hand."
)
_CHAT_MOVED_NOTE: Final = (
    "The Telegram account of another buyer (deal {number}) opened this link, and its chat now continues "
    "here. The two stay separate buyers. If they are the same person, join them on the buyer's page."
)
_CHAT_ASKED_NOTE: Final = (
    "The Telegram account of another buyer (deal {number}) opened this link, and its chat now continues "
    "here. The bot asks whether they have ordered with us before; until they say yes the two stay separate "
    "buyers."
)
_CHAT_LEFT_NOTE: Final = (
    "This buyer's Telegram account opened the website link of deal {number}, and its chat now continues "
    "there. If they are the same person, join them on the buyer's page."
)
_SAID_NO_NOTE: Final = "Asked on Telegram, they say they have not ordered with us before: a separate buyer."

Opened = Literal["same", "nobody", "ask", "separate"]


async def link_telegram(session: AsyncSession, deal: Deal, chat_id: str, actor: Actor) -> ChannelLink:
    """The buyer opened the website's t.me link: the chat continues on this deal (or, once it is closed, on
    the buyer's newest open one). See the module text for whose chat it may be."""
    chat = normalise_telegram(chat_id)
    contact = await deal_svc.contact_of(session, deal)
    other = await _holder(session, chat, but=contact)
    how: Opened = "nobody" if other is None else await _who_opened(session, contact, other)
    theirs = how == "same" or await _is_theirs(session, contact, chat)
    if not theirs and await visitors.shared_with_a_visit(session, deal):
        return await _refuse(session, deal, "telegram_link_used", "Telegram account", actor)
    if other is not None and how == "same":  # one of the two typed the other's detail, and this proves it
        if other.same_as_id == contact.id:
            await visitors.join(session, other, contact, actor, deal=deal)
        else:
            contact = await visitors.join(session, contact, other, actor, deal=deal)
    elif other is not None:
        await _chat_follows_link(session, deal, contact, other, chat=chat, how=how, actor=actor)
    if await use_telegram_chat(session, contact, chat):
        await record(
            session,
            actor,
            "contact.channel_linked",
            "contact",
            contact.id,
            after={"channel": "telegram", "moved_from": str(other.id) if other else None, "how": how},
            timeline=Timeline(
                "channel_linked", "Buyer joined on Telegram from the website", deal.id, contact.id
            ),
        )
    if how == "ask" and other is not None:
        await visitors.mark(session, contact, other, "asked")
    on = deal
    if DealStage(deal.stage) not in OPEN_STAGES:
        on = await deal_svc.resolve_deal(session, "telegram", chat, None, actor)
    return ChannelLink(deal_id=on.id, ask_known=contact.same_as_why == "asked")


async def _holder(session: AsyncSession, chat: str, *, but: Contact) -> Contact | None:
    stmt = select(Contact).where(telegram_of(chat), Contact.id != but.id).with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _is_theirs(session: AsyncSession, contact: Contact, chat: str) -> bool:
    return contact.telegram_chat_id == chat or any(
        row.chat_id == chat for row in await other_telegram_chats(session, contact)
    )


async def _who_opened(session: AsyncSession, contact: Contact, other: Contact) -> Opened:
    """`other` holds the Telegram account that opened `contact`'s link: are they one buyer?"""
    if other.deleted_at is not None or other.anonymised_at is not None or await _empty(session, other):
        return "nobody"
    typed = visitors.SHOWN_UNDER
    if (contact.same_as_id == other.id and contact.same_as_why in typed) or (
        other.same_as_id == contact.id and other.same_as_why in typed
    ):
        return "same"
    if not visitors.is_web_only(contact) or contact.same_as_why in typed:
        return "separate"  # a buyer with a channel of their own, or one who typed somebody else's detail
    gave_a_detail = bool(contact.phone_e164 or contact.whatsapp_e164 or contact.email)
    return "separate" if gave_a_detail and _another_name(contact, other) else "ask"


def _another_name(contact: Contact, other: Contact) -> bool:
    return deal_svc.other_name(other.full_name, contact.full_name)


async def _empty(session: AsyncSession, contact: Contact) -> bool:
    """Known by nothing but the chat, and nothing was asked for in it: a "hi" to the bot before the link."""
    if contact.full_name or contact.phone_e164 or contact.whatsapp_e164 or contact.email:
        return False
    asked = select(Deal.id).where(
        Deal.primary_contact_id == contact.id, Deal.deleted_at.is_(None), deal_svc.has_product()
    )
    return await session.scalar(asked.limit(1)) is None


async def _chat_follows_link(
    session: AsyncSession,
    deal: Deal,
    contact: Contact,
    other: Contact,
    *,
    chat: str,
    how: Opened,
    actor: Actor,
) -> None:
    """The chat goes on with the enquiry whose link was opened last; each buyer keeps their own enquiries."""
    gone = other.deleted_at is not None or other.anonymised_at is not None
    if how == "nobody" and not gone:
        why = "This buyer already wrote to the Telegram bot: one record now"
        await visitors.join(session, other, contact, actor, deal=deal, why=why)
        return
    await give_up_chat(session, other, chat)
    if gone:
        return
    stmt = select(Deal).where(Deal.primary_contact_id == other.id, Deal.deleted_at.is_(None))
    newest = await session.scalar(stmt.order_by(Deal.created_at.desc()).limit(1))
    note = _CHAT_ASKED_NOTE if how == "ask" else _CHAT_MOVED_NOTE
    number = newest.number if newest is not None else "-"
    await deal_svc.add_note(session, deal, "channel", note.format(number=number), actor)
    if newest is not None:
        left = _CHAT_LEFT_NOTE.format(number=deal.number)
        await deal_svc.add_note(session, newest, "channel", left, actor)


async def _refuse(session: AsyncSession, deal: Deal, cause: str, channel: str, actor: Actor) -> ChannelLink:
    log.info("deal.link_refused", deal_ref=str(deal.id), cause=cause, fix=FIXES[cause])
    await deal_svc.add_note(session, deal, "channel", _LINK_USED_NOTE.format(channel=channel), actor)
    return ChannelLink(outcome="link_used")


async def known_before(session: AsyncSession, deal: Deal, said_yes: bool, actor: Actor) -> bool:
    """The answer to "have you ordered with us before?" on Telegram. Yes: the enquiry joins the buyer whose
    Telegram account it is. No: a separate buyer. True when they are one buyer now."""
    contact = await deal_svc.contact_of(session, deal)
    if contact.same_as_why != "asked":
        return False
    buyer = await visitors.live(session, contact.same_as_id)
    if said_yes and buyer is not None:
        await visitors.join(session, contact, buyer, actor, deal=deal)
        return True
    contact.same_as_id = contact.same_as_why = None
    await session.flush()
    if not said_yes:
        await deal_svc.add_note(session, deal, "channel", _SAID_NO_NOTE, actor)
    return False


async def link_whatsapp(session: AsyncSession, deal: Deal, phone: str, actor: Actor) -> ChannelLink:
    """#165 (16 Dec): the website buyer tapped the wa.me link and sent its message (a signed reference only
    the website chat gave) from this number, which proves it is theirs. The number joins the deal's buyer as a
    verified WhatsApp; when it is already a saved buyer's, the enquiry is that buyer's (the website chat still
    sees nothing else of theirs), unless the visitor gave another name and another phone or email.

    19 Dec (Hamthan: "one phone, one chat"): a website buyer who already has another WhatsApp number keeps it.
    The link was opened from a second number (forwarded, or another person on the same website chat), so that
    number goes on as its own buyer, and the deal gets a note for staff (`link_used`)."""
    number = normalise_phone(phone)
    contact = await deal_svc.contact_of(session, deal)
    found = await deal_svc.find_contact(session, "phone", number)
    other = await visitors.saved_buyer(session, found) if found is not None else None
    other = None if other is not None and other.id == contact.id else other
    if contact.whatsapp_e164 is not None and contact.whatsapp_e164 != number:
        return await _refuse(session, deal, "whatsapp_link_used", "WhatsApp number", actor)
    if other is None and number not in (contact.whatsapp_e164, contact.phone_e164):
        if await visitors.shared_with_a_visit(session, deal):
            return await _refuse(session, deal, "whatsapp_link_used", "WhatsApp number", actor)
    elif other is not None:
        typed_it = contact.same_as_id == other.id and contact.same_as_why in visitors.SHOWN_UNDER
        gave_a_detail = bool(contact.phone_e164 or contact.email)
        if not typed_it and gave_a_detail and _another_name(contact, other):
            return await _refuse(session, deal, "whatsapp_link_used", "WhatsApp number", actor)
        contact = await visitors.join(session, contact, other, actor, deal=deal)
    contact.whatsapp_e164 = number
    contact.phone_e164 = contact.phone_e164 or number
    contact.phone_status = "verified"  # §8.2: the buyer wrote from it
    await session.flush()
    await record(
        session,
        actor,
        "contact.channel_linked",
        "contact",
        contact.id,
        after={"channel": "whatsapp", "merged": other is not None},
        timeline=Timeline(
            "channel", "WhatsApp joined from the website chat (wa.me link)", deal.id, contact.id
        ),
    )
    return ChannelLink(deal_id=deal.id)
