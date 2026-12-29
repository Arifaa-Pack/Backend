"""26 Dec (Hamthan, #365): a buyer's Telegram chats, as many phones as open the website's link.

The phone that wrote last (or opened the link last) is on the contact itself (`contacts.telegram_chat_id`):
quotations and follow-ups go there. The buyer's other phones are in `contact_telegram_chats`; each keeps its
own Telegram conversation and gets its own answers. One chat belongs to one buyer at a time."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from sqlalchemy import ColumnElement, delete, or_, select

from kx.core.identity import recipient_hash
from kx.crm._shared.buyer_channels import contact_hashes, proven_hashes
from kx.crm.models import Contact, ContactTelegramChat

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def telegram_of(chat: str) -> ColumnElement[bool]:
    """The buyer this Telegram chat belongs to: their current phone, or another one of theirs."""
    others = select(ContactTelegramChat.contact_id).where(ContactTelegramChat.chat_id == chat)
    return or_(Contact.telegram_chat_id == chat, Contact.id.in_(others))


async def other_telegram_chats(session: AsyncSession, contact: Contact) -> list[ContactTelegramChat]:
    """The buyer's phones besides the current one, the newest first."""
    stmt = (
        select(ContactTelegramChat)
        .where(ContactTelegramChat.contact_id == contact.id)
        .order_by(ContactTelegramChat.linked_at.desc())
    )
    return list((await session.execute(stmt)).scalars())


async def use_telegram_chat(session: AsyncSession, contact: Contact, chat: str) -> bool:
    """The phone that writes (or opens the link) becomes the one quotes and follow-ups go to; the previous one
    stays the buyer's too. True when the chat is new for this buyer. The caller made sure the chat is not
    another buyer's."""
    if contact.telegram_chat_id == chat:
        return False
    known = await session.get(ContactTelegramChat, chat)
    if known is not None:
        await session.delete(known)
    if contact.telegram_chat_id is not None:
        session.add(ContactTelegramChat(chat_id=contact.telegram_chat_id, contact_id=contact.id))
    contact.telegram_chat_id = chat
    await session.flush()
    return known is None


async def telegram_wrote(session: AsyncSession, address_hash: str) -> None:
    """Another phone of the buyer wrote: quotes and follow-ups go to that one from now on."""
    stmt = select(ContactTelegramChat).where(ContactTelegramChat.chat_hash == address_hash)
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is not None and (contact := await session.get(Contact, row.contact_id)) is not None:
        await use_telegram_chat(session, contact, row.chat_id)


LEFT: Final = "chats_left"  # in `contacts.contact_check`: hashes of Telegram accounts that were this buyer's


async def once_theirs(session: AsyncSession, chat: str) -> list[Contact]:
    """The buyers this Telegram account belonged to before (two people may use one account in turn)."""
    left = Contact.contact_check.contains({LEFT: [recipient_hash("telegram", chat)]})
    return list((await session.execute(select(Contact).where(left))).scalars())


async def give_up_chat(session: AsyncSession, contact: Contact, chat: str) -> None:
    """The chat leaves this buyer; their next phone, if they have one, becomes the current one."""
    check = contact.contact_check or {}
    left = {*check.get(LEFT, ()), recipient_hash("telegram", chat)}
    contact.contact_check = {**check, LEFT: sorted(left)}
    if contact.telegram_chat_id != chat:
        await session.execute(delete(ContactTelegramChat).where(ContactTelegramChat.chat_id == chat))
        return
    contact.telegram_chat_id = None
    await session.flush()  # the chat id is unique: free it before it moves
    if rest := await other_telegram_chats(session, contact):
        await use_telegram_chat(session, contact, rest[0].chat_id)


async def move_telegram_chats(session: AsyncSession, stub: Contact, existing: Contact) -> None:
    """#116: a Telegram buyer who proves to be a known buyer brings every phone along: their next message and
    their quote reach the saved contact. That buyer's earlier phones stay theirs too."""
    chat = stub.telegram_chat_id
    for row in await other_telegram_chats(session, stub):
        row.contact_id = existing.id
    if chat is None:
        await session.flush()
        return
    stub.telegram_chat_id = None
    await session.flush()
    await use_telegram_chat(session, existing, chat)


async def buyer_hashes(session: AsyncSession, contact: Contact) -> tuple[str, ...]:
    """Every address hash of the buyer, all their Telegram phones included, and those of the records joined to
    them as far as they are proven, so a stop for everything and an erasure reach each of them; never an
    address they only repeat (`of_the_saved_buyer`)."""
    others = [row.chat_hash for row in await other_telegram_chats(session, contact)]
    joined = select(Contact).where(Contact.same_as_id == contact.id, Contact.same_as_why == "joined")
    for record_of_them in (await session.execute(joined)).scalars():
        others += proven_hashes(record_of_them)
    not_theirs = await of_the_saved_buyer(session, contact)
    return tuple(h for h in dict.fromkeys((*contact_hashes(contact), *others)) if h not in not_theirs)


async def of_the_saved_buyer(session: AsyncSession, contact: Contact) -> frozenset[str]:
    """28 Dec (fix.md 3): the addresses of the saved buyer this record points to. A visitor who typed them
    proves nothing, so a stop or an erasure they ask for must never reach that buyer."""
    if contact.same_as_id is None:
        return frozenset()
    saved = await session.get(Contact, contact.same_as_id)
    if saved is None:
        return frozenset()
    chats = [row.chat_hash for row in await other_telegram_chats(session, saved)]
    return frozenset((*contact_hashes(saved), *chats))
