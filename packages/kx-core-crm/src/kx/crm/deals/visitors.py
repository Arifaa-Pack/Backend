"""Who a website visitor is, and which enquiries their website chat may see (28 Dec, Hamthan: fix.md 1-3, 26,
47).

Every website visit keeps a record of its own (`contacts.visitor_ref`). What we learn about it is written on
that record (`same_as_id`, `same_as_why`), never guessed:

* **typed**: they typed the phone or email of a saved buyer. Anyone who knows an address can type it, so it
  proves nothing: staff see the enquiry under that buyer, the chat never mentions earlier enquiries, prices or
  details.
* **asked**: the link was opened from a saved buyer's Telegram account; the bot asks "have you ordered with us
  before?" and the two stay apart until the answer.
* **joined**: it is that buyer (they said yes from their own account, wrote from the address they had typed,
  or a colleague joined them). The enquiries are the buyer's now. The website chat goes on with those
  enquiries only (`deal_visits`): whoever started it need not be the person who opened the link.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Final, Literal

from sqlalchemy import (
    ColumnElement,
    Text,
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.errors import Conflict, RuleViolation
from kx.core.identity import new_id
from kx.core.timewindow import DEFAULT_ZONE
from kx.crm._shared.buyer_channels import address_on
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.telegram_chats import move_telegram_chats
from kx.crm.deals import contact_via
from kx.crm.models import Contact, Deal, DealVisit

Why = Literal["typed", "asked"]
SHOWN_UNDER: Final = ("typed", "joined")  # staff read such a record under the saved buyer


# ---------------------------------------------------------------- which buyer a record is shown under
def only_repeats() -> ColumnElement[bool]:
    """The record only repeats a saved buyer's address (`typed`, `joined`): the address is the buyer's."""
    return func.coalesce(Contact.same_as_why, "").in_(SHOWN_UNDER)


def buyer_id_of(contact: Contact) -> uuid.UUID:
    """The buyer staff see this record under: the saved buyer once they typed their detail or joined them."""
    if contact.same_as_id is not None and contact.same_as_why in SHOWN_UNDER:
        return contact.same_as_id
    return contact.id


def buyer_of_deal() -> ColumnElement[uuid.UUID]:
    """The same for a deal in a query: the board by buyer, a buyer's deals, their last salesperson."""
    shown = case(
        (and_(Contact.same_as_id.is_not(None), only_repeats()), Contact.same_as_id), else_=Contact.id
    )
    return select(shown).where(Contact.id == Deal.primary_contact_id).correlate(Deal).scalar_subquery()


def deals_of(buyer: Any) -> ColumnElement[bool]:
    """A buyer's deals as staff see them: their own, and those of the visitors shown under them. `buyer`: the
    id or, in a query over buyers, the `Contact.id` column."""
    return or_(Deal.primary_contact_id == buyer, buyer_of_deal() == buyer)


async def shown_with(session: AsyncSession, buyer: Contact) -> list[Contact]:
    """The visitors staff see under this buyer, or who may be them (asked, no answer yet), the newest
    first."""
    stmt = (
        select(Contact)
        .where(Contact.same_as_id == buyer.id, Contact.anonymised_at.is_(None))
        .order_by(Contact.created_at.desc())
    )
    return list((await session.execute(stmt)).scalars())


async def live(session: AsyncSession, contact_id: uuid.UUID | None) -> Contact | None:
    """The buyer, unless they are deleted or erased."""
    found = await session.get(Contact, contact_id) if contact_id is not None else None
    return found if found is not None and found.anonymised_at is None and found.deleted_at is None else None


async def saved_buyer(session: AsyncSession, contact: Contact) -> Contact:
    """The saved buyer behind a `typed` or `joined` record; any other record is its own buyer."""
    shown = buyer_id_of(contact)
    return contact if shown == contact.id else (await live(session, shown) or contact)


# ---------------------------------------------------------------- what a website visit may see
async def record_of(session: AsyncSession, visit: uuid.UUID) -> Contact | None:
    """The visit's own record: what was typed on the website."""
    stmt = (
        select(Contact)
        .where(Contact.visitor_ref == visit, Contact.anonymised_at.is_(None), Contact.deleted_at.is_(None))
        .order_by(Contact.created_at)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def reachable(visit: uuid.UUID) -> ColumnElement[bool]:
    """The deals a website visit may see: those of its own record, and those written down for it."""
    own = select(Contact.id).where(Contact.visitor_ref == visit)
    shown = select(DealVisit.deal_id).where(DealVisit.visitor_ref == visit)
    return or_(Deal.primary_contact_id.in_(own), Deal.id.in_(shown))


def is_guest(contact: Contact, visit: uuid.UUID | None) -> bool:
    """A website chat on an enquiry of a buyer whose record is not the visit's own: it sees that enquiry and
    what was typed in it, nothing else of the buyer's."""
    return visit is not None and contact.visitor_ref != visit


async def came_by_our_link(session: AsyncSession, visit: uuid.UUID, deal_id: uuid.UUID) -> bool:
    """The visit came from the "continue the chat" link in our own message to the buyer."""
    seen = await session.get(DealVisit, (visit, deal_id))
    return seen is not None and seen.own_link


async def note_visit(
    session: AsyncSession, visit: uuid.UUID, deal_id: uuid.UUID, *, own_link: bool = False
) -> None:
    """The visit may see this enquiry from now on. An `own_link` is never taken back."""
    row = pg_insert(DealVisit).values(visitor_ref=visit, deal_id=deal_id, own_link=own_link)
    if own_link:
        row = row.on_conflict_do_update(index_elements=["visitor_ref", "deal_id"], set_={"own_link": True})
    else:
        row = row.on_conflict_do_nothing()
    await session.execute(row)


async def shared_with_a_visit(session: AsyncSession, deal: Deal) -> bool:
    """A website chat that need not be the buyer's own sees this enquiry (it was joined to them). The chat
    links of such a visit bring no new account to the buyer (`links`)."""
    seen = exists().where(DealVisit.deal_id == deal.id, DealVisit.own_link.is_(False))
    return bool(await session.scalar(select(seen)))


async def has_website_chat(session: AsyncSession, deal: Deal) -> bool:
    """A website chat goes on with this enquiry of a buyer we know from elsewhere (`is_guest`)."""
    return bool(await session.scalar(select(exists().where(DealVisit.deal_id == deal.id))))


async def buyer_of_visit(session: AsyncSession, visit: uuid.UUID) -> Contact | None:
    """Whose record a new enquiry of this visit goes on: the buyer of its last enquiry (it may have joined a
    saved buyer), else the visit's own."""
    last = await session.scalar(
        select(Deal.primary_contact_id)
        .where(reachable(visit), Deal.deleted_at.is_(None))
        .order_by(Deal.created_at.desc())
        .limit(1)
    )
    if (buyer := await live(session, last)) is not None:
        return buyer
    own = await record_of(session, visit)
    return await live(session, own.same_as_id) if own is not None and own.same_as_why == "joined" else own


async def own_record(session: AsyncSession, visit: uuid.UUID, buyer: Contact) -> Contact:
    """The visit's own record on a buyer's enquiry, made when they first type a detail there."""
    if (own := await record_of(session, visit)) is not None:
        return own
    own = Contact(
        id=new_id(),
        source="web_chat",
        visitor_ref=visit,
        same_as_id=buyer.id,
        same_as_why="joined",
        language=buyer.language,
        timezone=buyer.timezone or DEFAULT_ZONE,
    )
    session.add(own)
    await session.flush()
    return own


# ---------------------------------------------------------------- what we learn about a visitor
def is_web_only(contact: Contact) -> bool:
    """Nothing but a website visit and what was typed in it: no channel of theirs is proven."""
    return (
        contact.visitor_ref is not None
        and contact.telegram_chat_id is None
        and contact.phone_status != "verified"
        and contact.source != "email"
    )


async def mark(session: AsyncSession, contact: Contact, buyer: Contact, why: Why) -> bool:
    """`contact` may be the saved buyer `buyer` (see the module text). True when that is new."""
    if contact.same_as_id == buyer.id and contact.same_as_why in (why, "joined"):
        return False
    contact.same_as_id, contact.same_as_why = buyer.id, why
    await session.flush()
    if why == "typed":
        await _follow(session, contact, buyer)
    return True


async def typed_detail_of(session: AsyncSession, contact: Contact) -> Contact | None:
    """The saved buyer whose phone or email this visitor typed, while nothing proves they are that buyer."""
    return await live(session, contact.same_as_id) if contact.same_as_why == "typed" else None


async def records_of(session: AsyncSession, buyer: Contact) -> tuple[uuid.UUID, ...]:
    """The visitors and chats that turned out to be this buyer: what was said to them was said to the
    buyer, so the AI may remember it on the buyer's enquiries."""
    stmt = select(Contact.id).where(Contact.same_as_id == buyer.id, Contact.same_as_why == "joined")
    return tuple((await session.execute(stmt)).scalars())


async def _follow(session: AsyncSession, contact: Contact, buyer: Contact) -> None:
    """Records shown under `contact` are shown under its buyer (one step, never a chain)."""
    await session.execute(
        update(Contact)
        .where(Contact.same_as_id == contact.id, Contact.id != buyer.id)
        .values(same_as_id=buyer.id)
    )


async def settle(session: AsyncSession, contact: Contact) -> bool:
    """The visitor corrected the detail that was a saved buyer's: nothing points to that buyer any more, so
    the record stands alone again. True when it does."""
    if contact.same_as_why != "typed":
        return False
    if (buyer := await live(session, contact.same_as_id)) is not None and _same_address(contact, buyer):
        return False
    contact.same_as_id = contact.same_as_why = None
    await session.flush()
    return True


def _same_address(contact: Contact, buyer: Contact) -> bool:
    phones = {contact.phone_e164, contact.whatsapp_e164} & {buyer.phone_e164, buyer.whatsapp_e164}
    email = bool(contact.email) and (contact.email or "").lower() == (buyer.email or "").lower()
    return email or bool(phones - {None})


async def same_buyer(
    session: AsyncSession, contact: Contact, buyer_id: uuid.UUID | None, actor: Actor
) -> Contact:
    """A colleague says this record is the saved buyer `buyer_id` (default: the one it points to)."""
    other = await live(session, buyer_id or contact.same_as_id)
    if other is None:
        raise RuleViolation("choose the buyer it is the same as", reason="no_buyer_chosen")
    other = await saved_buyer(session, other)
    if other.id == contact.id:
        raise RuleViolation("that record is already shown under this buyer", reason="same_record")
    if contact.same_as_why == "joined" and contact.same_as_id is not None:
        if contact.same_as_id == other.id:
            return other
        raise Conflict("this record is joined to another buyer: choose 'Not the same buyer' first")
    return await join(session, contact, other, actor, why="A colleague confirmed: the same buyer")


async def not_the_same(session: AsyncSession, contact: Contact, actor: Actor) -> list[str]:
    """A colleague says it is not that saved buyer: the record stands alone again, with the enquiries of its
    website visit, and lets go of an address that is the saved buyer's (each belongs to one buyer). A Telegram
    chat stays with the buyer it is on. Returns what it let go."""
    buyer = await session.get(Contact, contact.same_as_id) if contact.same_as_id is not None else None
    if buyer is None:
        return []
    why = contact.same_as_why
    if why == "joined" and contact.visitor_ref is None:
        raise RuleViolation(
            "this record is only a chat that was joined: nothing says which enquiries were theirs",
            reason="nothing_to_separate",
        )
    gone = _let_go(contact, buyer) if why in SHOWN_UNDER else []
    contact.same_as_id = contact.same_as_why = None
    await session.flush()
    back = await _give_back(session, contact, buyer) if why == "joined" else await _deals(session, contact)
    said = f"Not the same buyer as {buyer.full_name or 'the saved buyer'}: a buyer of their own"
    if gone:
        said += f". The {' and '.join(gone)} they gave is the saved buyer's and was taken off here"
    await record(
        session,
        actor,
        "contact.separated",
        "contact",
        contact.id,
        before={"same_as_id": buyer.id, "why": why},
        after={"taken_off": gone, "deals": [str(d.id) for d in back]},
        timeline=Timeline("contact", said, back[0].id if back else None, contact.id),
    )
    return gone


def _let_go(contact: Contact, buyer: Contact) -> list[str]:
    gone: list[str] = []
    phones = {buyer.phone_e164, buyer.whatsapp_e164} - {None}
    if contact.phone_e164 in phones:
        contact.phone_e164, contact.phone_status = None, "unknown"
        gone.append("phone")
    if contact.whatsapp_e164 in phones:
        contact.whatsapp_e164 = None
    if contact.email and contact.email.lower() == (buyer.email or "").lower():
        contact.email = None
        gone.append("email")
    return gone


async def _give_back(session: AsyncSession, contact: Contact, buyer: Contact) -> list[Deal]:
    """The enquiries of the visit that had gone to the buyer are its own again."""
    assert contact.visitor_ref is not None  # checked by the caller
    its = (DealVisit.visitor_ref == contact.visitor_ref, DealVisit.own_link.is_(False))
    back = await _deals(session, buyer, Deal.id.in_(select(DealVisit.deal_id).where(*its)))
    for one in back:
        one.primary_contact_id = contact.id
        if one.company_id == buyer.company_id:
            one.company_id = contact.company_id
    await session.execute(delete(DealVisit).where(*its, DealVisit.deal_id.in_([d.id for d in back])))
    await session.flush()
    return back


async def _deals(session: AsyncSession, contact: Contact, *which: ColumnElement[bool]) -> list[Deal]:
    """The record's enquiries, locked, the newest first."""
    stmt = select(Deal).where(Deal.primary_contact_id == contact.id, Deal.deleted_at.is_(None), *which)
    found = (await session.execute(stmt.order_by(Deal.id).with_for_update())).scalars()
    return sorted(found, key=lambda d: d.created_at, reverse=True)


async def join(
    session: AsyncSession,
    visitor: Contact,
    buyer: Contact,
    actor: Actor,
    *,
    deal: Deal | None = None,
    why: str = "Buyer matched an existing contact",
) -> Contact:
    """The visitor IS this saved buyer: their enquiries, Telegram chats and what the buyer's record lacks go
    to the buyer; nothing saved is replaced. The visit keeps its own record, and its website chat goes on with
    those enquiries only (before 28 Dec the visit itself moved, so the chat could read all of the buyer's)."""
    their_own = may_choose(buyer, visitor.preferred_channel)  # before the blanks are filled
    buyer.full_name = buyer.full_name or visitor.full_name
    buyer.company_id = buyer.company_id or visitor.company_id
    if buyer.same_as_id == visitor.id:
        buyer.same_as_id = buyer.same_as_why = None
    visitor.same_as_id, visitor.same_as_why = buyer.id, "joined"
    await session.flush()  # off the unique phone / email index before the buyer takes one of them
    if buyer.phone_e164 is None and await _free(session, Contact.phone_e164, visitor.phone_e164):
        buyer.phone_e164 = visitor.phone_e164
        buyer.phone_status, buyer.phone_status_at = visitor.phone_status, visitor.phone_status_at
    if buyer.email is None and await _free(session, Contact.email, visitor.email):
        buyer.email = visitor.email
    buyer.whatsapp_e164 = buyer.whatsapp_e164 or visitor.whatsapp_e164
    await move_telegram_chats(session, visitor, buyer)
    vouched = actor.type == "user" and may_choose(buyer, visitor.preferred_channel)  # a colleague knows them
    moved = await _move_deals(session, visitor, buyer)
    if deal is not None and deal.primary_contact_id != buyer.id:
        deal.primary_contact_id = buyer.id
        deal.company_id = deal.company_id or buyer.company_id
    if (their_own or vouched) and not contact_via.chose_later(buyer, visitor):  # the latest word counts
        said_at = contact_via.chosen_at(visitor) or datetime.now(UTC)
        why = "Chosen in the chat that was joined"
        channel = visitor.preferred_channel
        await contact_via.choose_channel(session, buyer, channel, actor, at=said_at, why=why)
    await _follow(session, visitor, buyer)
    shown = deal or (moved[0] if moved else None)
    await record(
        session,
        actor,
        "contact.merged",
        "contact",
        buyer.id,
        before={"contact_id": visitor.id},
        after={"contact_id": buyer.id, "deals": [str(d.id) for d in moved]},
        timeline=Timeline("contact_merged", why, shown.id if shown is not None else None, buyer.id),
    )
    return buyer


def may_choose(buyer: Contact, channel: str | None) -> bool:
    """The channel a website chat asks for counts for a saved buyer when they have an address of their own on
    it. One that was only typed in that chat never becomes where their quotations go: whoever started the chat
    may have typed it (the buyer confirms it on their own channel first)."""
    return channel is not None and bool(address_on(buyer, "whatsapp" if channel == "phone" else channel))


async def _free(session: AsyncSession, column: Any, value: str | None) -> bool:
    """No buyer holds this phone or email (a record that only repeats one does not count)."""
    if not value:
        return False
    return not await session.scalar(select(exists().where(column == value, ~only_repeats())))


async def _move_deals(session: AsyncSession, visitor: Contact, buyer: Contact) -> list[Deal]:
    """Every enquiry of the visit goes with the buyer, not only the one of this message: a buyer who named
    three products has three deals (#371), and those left behind could reach nobody."""
    moved = await _deals(session, visitor)
    for one in moved:
        one.primary_contact_id = buyer.id
        one.company_id = one.company_id or buyer.company_id
        if visitor.visitor_ref is not None:
            await note_visit(session, visitor.visitor_ref, one.id)
    await session.flush()
    return moved


def hash_of(namespace: str, column: Any) -> ColumnElement[str]:
    """SQL twin of kx.core.identity.recipient_hash (sha256 of 'namespace:address', hex)."""
    return func.encode(func.sha256(func.convert_to(literal(f"{namespace}:") + column, "UTF8")), "hex")


async def join_who_wrote(session: AsyncSession, buyer: Contact, address_hash: str, actor: Actor) -> None:
    """The buyer writes from an address a website visitor had typed: it is theirs after all (the quotation
    went to it, and this may be the answer), so the visitor's enquiries are the buyer's. Only a record nothing
    else is proven about; the website chat still sees no more than its own enquiries."""
    stmt = select(Contact).where(
        Contact.same_as_id == buyer.id,
        Contact.same_as_why == "typed",
        Contact.anonymised_at.is_(None),
        Contact.deleted_at.is_(None),
        or_(
            hash_of("phone", Contact.phone_e164) == address_hash,
            hash_of("phone", Contact.whatsapp_e164) == address_hash,
            hash_of("email", cast(Contact.email, Text)) == address_hash,
        ),
    )
    for visitor in list((await session.execute(stmt)).scalars()):
        if is_web_only(visitor):
            await join(session, visitor, buyer, actor)
