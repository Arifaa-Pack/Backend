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

So what was typed on the website keeps the rights of that website chat, also after the join (29 Dec): a phone
or email typed there goes on the buyer's record only when it is proven (they wrote from it) or a colleague
vouches for it. Until then it is `offered`: the buyer is asked about it in their own chat, nothing is sent
there, and whoever writes from it goes on with the website chat's enquiries and sees nothing else
(`guest_visit`).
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
from kx.core.identity import new_id, recipient_hash
from kx.core.timewindow import DEFAULT_ZONE
from kx.crm._shared.buyer_channels import THEIRS, address_on, contact_hashes
from kx.crm._shared.contact_details import detail_hash
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.stops import stop_records
from kx.crm._shared.telegram_chats import buyer_hashes, move_telegram_chats
from kx.crm.deals import contact_via
from kx.crm.models import Consent, Contact, Deal, DealVisit, TimelineEvent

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


def guest_visit(writer: Contact) -> uuid.UUID | None:
    """The website visit of a record that was joined to a saved buyer. Somebody who writes from a phone or
    email that is only on such a record goes on with that visit's enquiries, as its website chat does."""
    return writer.visitor_ref if writer.same_as_why == "joined" else None


async def may_see(session: AsyncSession, visit: uuid.UUID, deal: Deal) -> bool:
    return bool(await session.scalar(select(exists().where(Deal.id == deal.id, reachable(visit)))))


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
async def wrote_by_email(session: AsyncSession, contact: Contact) -> bool:
    """They sent us an email that passed the sender checks: the address is theirs."""
    if contact.source == "email":
        return True
    wrote = exists().where(
        TimelineEvent.contact_id == contact.id,
        TimelineEvent.kind == "message_in",
        TimelineEvent.channel == "email",
    )
    return bool(await session.scalar(select(wrote)))


async def only_typed(session: AsyncSession, contact: Contact) -> bool:
    """Nothing but a website visit and what was typed in it: no channel of theirs is proven."""
    return (
        contact.visitor_ref is not None
        and contact.telegram_chat_id is None
        and contact.phone_status != "verified"
        and not await wrote_by_email(session, contact)
    )


async def mark(session: AsyncSession, contact: Contact, buyer: Contact, why: Why) -> bool:
    """`contact` may be the saved buyer `buyer` (see the module text). True when that is new."""
    if contact.same_as_id == buyer.id and contact.same_as_why in (why, "joined"):
        return False
    contact.same_as_id, contact.same_as_why = buyer.id, why
    await session.flush()
    if why == "typed":
        # who typed this visitor's detail is read under the same buyer. What was joined to this visitor stays
        # theirs, and an open question ("ordered with us before?") is about this visitor, not about the buyer
        await _follow(session, contact, buyer, ("typed",))
    return True


async def typed_detail_of(session: AsyncSession, contact: Contact) -> Contact | None:
    """The saved buyer whose phone or email this visitor typed, while nothing proves they are that buyer."""
    return await live(session, contact.same_as_id) if contact.same_as_why == "typed" else None


async def records_of(session: AsyncSession, buyer: Contact) -> tuple[uuid.UUID, ...]:
    """The visitors and chats that turned out to be this buyer: what was said to them was said to the
    buyer, so the AI may remember it on the buyer's enquiries."""
    stmt = select(Contact.id).where(Contact.same_as_id == buyer.id, Contact.same_as_why == "joined")
    return tuple((await session.execute(stmt)).scalars())


async def goes_with(session: AsyncSession, buyer: Contact) -> list[Contact]:
    """The records that go when the buyer's data goes: those that turned out to be them, and the website
    visits we know nothing of but what was typed. Somebody with a channel of their own who once typed this
    buyer's phone or email is another buyer, and their data stays (29 Dec)."""
    shown = [c for c in await shown_with(session, buyer) if c.same_as_why in SHOWN_UNDER]
    return [c for c in shown if c.same_as_why == "joined" or await only_typed(session, c)]


async def let_go_of(session: AsyncSession, buyer: Contact) -> None:
    """The buyer's data is erased: the other buyers who had typed their phone or email do not keep it."""
    for other in await shown_with(session, buyer):
        _let_go(other, buyer)
        await _stand_alone(session, other)


async def _follow(session: AsyncSession, contact: Contact, buyer: Contact, whys: tuple[str, ...]) -> None:
    """Records shown under `contact` are shown under its buyer (one step, never a chain)."""
    await session.execute(
        update(Contact)
        .where(Contact.same_as_id == contact.id, Contact.id != buyer.id, Contact.same_as_why.in_(whys))
        .values(same_as_id=buyer.id)
    )


async def settle(session: AsyncSession, contact: Contact) -> bool:
    """The visitor corrected the detail that was a saved buyer's: nothing points to that buyer any more, so
    the record stands alone again. True when it does."""
    if contact.same_as_why != "typed":
        return False
    if (buyer := await live(session, contact.same_as_id)) is not None and await _same_address(
        session, contact, buyer
    ):
        return False
    return await _stand_alone(session, contact)


async def _stand_alone(session: AsyncSession, contact: Contact) -> bool:
    """Nothing points to a saved buyer any more. When another buyer holds a phone or email this record
    repeats, it is read under that one: the database keeps an address on one buyer only. True when it stands
    alone."""
    same = [Contact.phone_e164 == contact.phone_e164] if contact.phone_e164 else []
    same += [Contact.email == contact.email] if contact.email else []
    holder = None
    if same:
        held = select(Contact.id).where(or_(*same), Contact.id != contact.id, ~only_repeats()).limit(1)
        holder = await session.scalar(held)
    contact.same_as_id, contact.same_as_why = (holder, "typed") if holder is not None else (None, None)
    await session.flush()
    return holder is None


async def _same_address(session: AsyncSession, contact: Contact, buyer: Contact) -> bool:
    return not set(contact_hashes(contact)).isdisjoint(await buyer_hashes(session, buyer))


async def typed_theirs(session: AsyncSession, contact: Contact, buyer: Contact) -> bool:
    """`contact` typed a phone or email that is really `buyer`'s. Being read under that buyer is not enough: a
    record may be there because it typed the detail of another visitor who is."""
    return (
        contact.same_as_id == buyer.id
        and contact.same_as_why in SHOWN_UNDER
        and await _same_address(session, contact, buyer)
    )


REFUSED: Final = "refused"  # in `contacts.contact_check`: hashes of offered details the buyer said are wrong


async def offered(session: AsyncSession, buyer: Contact) -> dict[str, str]:
    """The phone and email typed in a website chat that was joined to this buyer, where their own record has
    none ("phone", "email" -> the value). The buyer is asked about them in their own chat
    (`identity.contact_check`); a yes puts them on the record, a no ends it."""
    lacks = [
        kind
        for kind, held in (("phone", buyer.phone_e164 or buyer.whatsapp_e164), ("email", buyer.email))
        if not held
    ]
    if not lacks:
        return {}
    refused = (buyer.contact_check or {}).get(REFUSED) or ()
    found: dict[str, str] = {}
    for one in await shown_with(session, buyer):
        if one.same_as_why != "joined" or one.visitor_ref is None or one.deleted_at is not None:
            continue
        for kind, value in (("phone", one.phone_e164 or one.whatsapp_e164), ("email", one.email)):
            if value and kind in lacks and kind not in found and detail_hash(kind, value) not in refused:
                found[kind] = value
    return {kind: value for kind, value in found.items() if await _free(session, kind, value, but=buyer)}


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
    # the deals first, then the records: as a chat takes them
    back = await _of_the_visit(session, contact, buyer) if why == "joined" else await _deals(session, contact)
    if why == "joined":
        await _take_back(session, contact, buyer, actor)
    gone = _let_go(contact, buyer) if why in SHOWN_UNDER else []
    await _stand_alone(session, contact)
    if why == "joined":
        await _give_back(session, contact, buyer, back)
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


def _seen_by(visit: uuid.UUID | None) -> tuple[ColumnElement[bool], ...]:
    return (DealVisit.visitor_ref == visit, DealVisit.own_link.is_(False))


async def _of_the_visit(session: AsyncSession, contact: Contact, buyer: Contact) -> list[Deal]:
    """The enquiries of the visit that went to the buyer, locked. The buyer's own first website chat
    (`_website_chat_apart`) could also see what they asked for elsewhere: that stays with the buyer."""
    which = [Deal.id.in_(select(DealVisit.deal_id).where(*_seen_by(contact.visitor_ref)))]
    if (contact.contact_check or {}).get(_FIRST_CHAT):
        which.append(Deal.source.in_(_ON_THE_WEBSITE))
    return await _deals(session, buyer, *which)


async def _give_back(session: AsyncSession, contact: Contact, buyer: Contact, back: list[Deal]) -> None:
    for one in back:
        one.primary_contact_id = contact.id
        if one.company_id == buyer.company_id:
            one.company_id = contact.company_id
    gone = (*_seen_by(contact.visitor_ref), DealVisit.deal_id.in_([d.id for d in back]))
    await session.execute(delete(DealVisit).where(*gone))
    await session.flush()


# what a join may fill on the buyer's record, and which detail of the contact check it is
_FILLED: Final[dict[str, str | None]] = {
    "full_name": "name",
    "company_id": None,
    "phone_e164": "phone",
    "whatsapp_e164": "phone",
    "email": "email",
    "preferred_channel": None,
}
# in `contacts.contact_check` of a joined record: {column: [before, after]} of the buyer's record
_GIVEN: Final = "given"


def _plain(value: Any) -> str | None:
    return None if value is None else str(value)


async def _take_back(session: AsyncSession, contact: Contact, buyer: Contact, actor: Actor) -> None:
    """They are two people after all: what the join copied to the buyer's record goes, unless it was changed
    since or the buyer confirmed it in their own contact check. (Before 29 Dec it stayed, and the other
    person's phone or email was then taken off THEIR record as "the saved buyer's".)"""
    checked = (buyer.contact_check or {}).get("confirmed") or {}
    given: dict[str, list[str | None]] = (contact.contact_check or {}).get(_GIVEN) or {}
    for column, (was, now) in given.items():
        kind = _FILLED[column]
        if _plain(getattr(buyer, column)) != now or (
            kind is not None and now is not None and checked.get(kind) == detail_hash(kind, now)
        ):
            continue
        if column == "preferred_channel":
            why = "The website visitor who chose it is another buyer"
            await contact_via.choose_channel(session, buyer, was, actor, at=datetime.now(UTC), why=why)
            continue
        setattr(buyer, column, None)  # a join only fills what was empty
        if column == "phone_e164":
            buyer.phone_status, buyer.phone_status_at, buyer.phone_verified_at = "unknown", None, None
    left = {k: v for k, v in (contact.contact_check or {}).items() if k not in (THEIRS, _GIVEN)}
    contact.contact_check = left
    await session.flush()  # off the buyer before it is this record's own again (the unique phone / email)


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
    apart: bool = True,
) -> Contact:
    """The visitor IS this saved buyer: their enquiries and Telegram chats go to the buyer, with what the
    buyer's record lacks as far as it is proven (`_proven`); nothing saved is replaced. The visit keeps its
    own record, and its website chat goes on with those enquiries only (before 28 Dec the visit itself moved,
    so the chat could read all of the buyer's). `apart=False`: the visitor brings nothing but a chat."""
    await _deals(session, visitor)  # the deals first, then the records: as a chat takes them
    if apart:
        await _website_chat_apart(session, buyer)
    proven = await _proven(session, visitor, actor)
    before = {column: _plain(getattr(buyer, column)) for column in _FILLED}
    had = {channel: _address(visitor, channel) for channel in _STOPPABLE}
    buyer.full_name = buyer.full_name or visitor.full_name
    buyer.company_id = buyer.company_id or visitor.company_id
    if buyer.same_as_id == visitor.id:
        buyer.same_as_id = buyer.same_as_why = None
    visitor.same_as_id, visitor.same_as_why = buyer.id, "joined"
    await session.flush()  # off the unique phone / email index before the buyer takes one of them
    open_details = await _fill(session, visitor, buyer, proven)
    await move_telegram_chats(session, visitor, buyer)
    moved = await _move_deals(session, visitor, buyer)
    if deal is not None and deal.primary_contact_id != buyer.id:
        deal.primary_contact_id = buyer.id
        deal.company_id = deal.company_id or buyer.company_id
    channel = visitor.preferred_channel
    if may_choose(buyer, channel) and not contact_via.chose_later(buyer, visitor):  # the latest word counts
        said_at = contact_via.chosen_at(visitor) or datetime.now(UTC)
        reason = "Chosen in the chat that was joined"
        await contact_via.choose_channel(session, buyer, channel, actor, at=said_at, why=reason)
    await _keep_stops(session, visitor, buyer, had)
    # an open question about the visitor is not a question about this buyer
    await session.execute(
        update(Contact)
        .where(Contact.same_as_id == visitor.id, Contact.same_as_why == "asked")
        .values(same_as_id=None, same_as_why=None)
    )
    await _follow(session, visitor, buyer, SHOWN_UNDER)
    after = {column: _plain(getattr(buyer, column)) for column in _FILLED}
    given = {column: [before[column], now] for column, now in after.items() if now != before[column]}
    visitor.contact_check = {**(visitor.contact_check or {}), THEIRS: sorted(proven), _GIVEN: given}
    await session.flush()
    shown = deal or (moved[0] if moved else None)
    await record(
        session,
        actor,
        "contact.merged",
        "contact",
        buyer.id,
        before={"contact_id": visitor.id},
        after={"contact_id": buyer.id, "deals": [str(d.id) for d in moved], "filled": sorted(given)},
        timeline=Timeline(
            "contact_merged", why + open_details, shown.id if shown is not None else None, buyer.id
        ),
    )
    return buyer


async def _proven(session: AsyncSession, visitor: Contact, actor: Actor) -> frozenset[str]:
    """Which of the visitor's phones and email are the buyer's from now on: all of them when a colleague joins
    the two, or when the record is a chat of their own. Of a website visit only what they wrote from: whoever
    typed the rest need not be the person who opened the link."""
    if actor.type == "user" or visitor.visitor_ref is None:
        return frozenset(contact_hashes(visitor))
    proven: set[str] = set()
    number = visitor.whatsapp_e164 or visitor.phone_e164
    if number and visitor.phone_status == "verified":
        proven.add(recipient_hash("phone", number))
    if visitor.email and await wrote_by_email(session, visitor):
        proven.add(recipient_hash("email", visitor.email))
    return frozenset(proven)


async def _fill(session: AsyncSession, visitor: Contact, buyer: Contact, proven: frozenset[str]) -> str:
    """The proven phone and email fill what the buyer's record lacks. Returns what the history says about the
    others."""

    def sure(channel: Literal["phone", "email"], value: str | None) -> bool:
        return value is not None and recipient_hash(channel, value) in proven

    phone, whatsapp, email = visitor.phone_e164, visitor.whatsapp_e164, visitor.email
    if buyer.phone_e164 is None and sure("phone", phone) and await _free(session, "phone", phone, but=buyer):
        buyer.phone_e164 = phone
        buyer.phone_status, buyer.phone_status_at = visitor.phone_status, visitor.phone_status_at
        buyer.phone_verified_at = visitor.phone_verified_at
    if buyer.whatsapp_e164 is None and sure("phone", whatsapp):
        buyer.whatsapp_e164 = whatsapp
    if buyer.email is None and sure("email", email) and await _free(session, "email", email, but=buyer):
        buyer.email = email
    await session.flush()
    others = [
        f"the {kind} {value}"
        for kind, value in (("phone", phone or whatsapp), ("email", email))
        if value and value not in (buyer.phone_e164, buyer.whatsapp_e164, buyer.email)
    ]
    if not others:
        return ""
    asks = "; the buyer is asked about it in their own chat" if await offered(session, buyer) else ""
    return (
        f". They had also given {' and '.join(others)}: not on the buyer's record, so nothing is sent "
        f"there{asks}. If it is theirs, you can enter it on their page"
    )


_STOPPABLE: Final = ("whatsapp", "email", "telegram", "call")


def _address(contact: Contact, channel: str) -> str | None:
    return contact.phone_e164 if channel == "call" else address_on(contact, channel)


async def _keep_stops(
    session: AsyncSession, visitor: Contact, buyer: Contact, had: dict[str, str | None]
) -> None:
    """A stop said before the join (§8.1) stays a stop: on every channel where the buyer is now reached at the
    address it was said for. The time stays too, so a consent the buyer gave later still counts."""
    for channel, stop in (await stop_records(session, visitor.id)).items():
        address = had.get(channel)
        if address is None or address != _address(buyer, channel):
            continue
        session.add(
            Consent(
                contact_id=buyer.id,
                channel=channel,
                status="revoked",
                wording=stop.wording,
                evidence={**(stop.evidence or {}), "said_as": str(visitor.id)},
                captured_via=stop.captured_via,
                at=stop.at,
            )
        )
    await session.flush()


# what a website chat's own record keeps of the contact check when it leaves the buyer's record
_CHECK_KEPT: Final = ("shown", "confirmed", "typed", "asked")
_FIRST_CHAT: Final = "first_chat"  # in `contacts.contact_check`: this record left the buyer's own that way
_ON_THE_WEBSITE: Final = ("web_chat", "web_form", "web_voice")  # sources of a deal


async def _website_chat_apart(session: AsyncSession, buyer: Contact) -> None:
    """The buyer's record began as a website visit, and another record joins it now. That first website chat
    goes on with the enquiries it could see until today, on a record of its own; what comes with the join, and
    what the buyer asks for later, is not for it (29 Dec)."""
    visit = buyer.visitor_ref
    if visit is None:
        return
    for one in await _deals(session, buyer):
        await note_visit(session, visit, one.id)
    buyer.visitor_ref = None
    await session.flush()
    check = buyer.contact_check or {}
    session.add(
        Contact(
            id=new_id(),
            source="web_chat",
            visitor_ref=visit,
            same_as_id=buyer.id,
            same_as_why="joined",
            full_name=buyer.full_name,
            company_id=buyer.company_id,
            phone_e164=buyer.phone_e164,
            whatsapp_e164=buyer.whatsapp_e164,
            email=buyer.email,
            preferred_channel=buyer.preferred_channel,
            language=buyer.language,
            timezone=buyer.timezone,
            confirmed_at=buyer.confirmed_at,
            contact_check={key: check[key] for key in _CHECK_KEPT if key in check} | {_FIRST_CHAT: True},
        )
    )
    await session.flush()


def may_choose(buyer: Contact, channel: str | None) -> bool:
    """The channel a website chat asks for counts for a saved buyer when they have an address of their own on
    it. One that was only typed in that chat never becomes where their quotations go: whoever started the chat
    may have typed it (the buyer confirms it on their own channel first)."""
    return channel is not None and bool(address_on(buyer, "whatsapp" if channel == "phone" else channel))


async def _free(session: AsyncSession, kind: str, value: str | None, *, but: Contact) -> bool:
    """No other buyer holds this phone or email (a record that only repeats one does not count)."""
    if not value:
        return False
    same = (
        or_(Contact.phone_e164 == value, Contact.whatsapp_e164 == value)
        if kind == "phone"
        else Contact.email == value
    )
    return not await session.scalar(select(exists().where(same, Contact.id != but.id, ~only_repeats())))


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
    else is proven about; the website chat still sees no more than its own enquiries. The CRM and the AI read
    the same message at the same time, so the record is looked at again once its deals are locked."""
    typed_it = (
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
    for visitor in list((await session.execute(select(Contact).where(*typed_it))).scalars()):
        if not await only_typed(session, visitor):
            continue
        await _deals(session, visitor)
        again = select(Contact).where(Contact.id == visitor.id, *typed_it).with_for_update()
        still = await session.execute(again.execution_options(populate_existing=True))
        if still.scalar_one_or_none() is not None:
            await join(session, visitor, buyer, actor)
