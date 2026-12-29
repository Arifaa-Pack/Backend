"""Who the buyer is, as the buyer and the team see it (15-16 Dec, Hamthan: #179, #187, #180, #216, #297).

* **The contact check (#179 / #187).** Once we hold the buyer's name, a phone or an email, and the country the
  order goes to, the backend shows those details back in one message and asks the buyer to confirm. The values
  come from here, never from the AI (the AI only reads the buyer's answer). A yes is the double tick (✓✓) in
  the CRM. A detail that changes loses its tick and only it is shown again; the same details are never shown
  twice; the quotation never waits for the answer.
* **The board by buyer (#180).** Every deal row carries its buyer, the ✓✓ and whether the website visitor has
  been identified (a way to reach them), so the board can show one card per buyer holding their deals.
* **Staff corrections (#216 / #217) and "these details now belong to a new buyer" (#297).** Staff edit a
  buyer's phone, email or Telegram id. An address that belongs to another buyer is refused with the reason,
  never merged silently (D-4); moving it takes the explicit action with a note. The old value stays in the
  buyer's history as an expired detail.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from sqlalchemy import ColumnElement, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core.causes import FIXES
from kx.core.errors import Conflict
from kx.core.logging import get_logger
from kx.crm._shared.contact_details import detail_hash, normalised
from kx.crm._shared.journal import Actor, Timeline, record
from kx.crm._shared.schemas import SavedBuyerRef
from kx.crm._shared.telegram_chats import give_up_chat, telegram_of
from kx.crm.deals import visitors
from kx.crm.models import (
    Company,
    Contact,
    ContactExpiredDetail,
    Deal,
    DealRequirement,
    TimelineEvent,
)

log = get_logger(__name__)

CheckKind = Literal["name", "email", "phone", "country"]
CHECK_KINDS: Final[tuple[CheckKind, ...]] = ("name", "email", "phone", "country")
_COLUMN: Final[dict[str, str]] = {
    "phone": "phone_e164",
    "email": "email",
    "telegram": "telegram_chat_id",
}


# ---------------------------------------------------------------- the contact check (#179)
def _details(contact: Contact, country: str | None, typed: Mapping[str, str] | None = None) -> dict[str, str]:
    """`typed`: a phone or email they gave on the website that is not on their record yet
    (`visitors.offered`)."""
    offered = typed or {}
    values = {
        "name": contact.full_name,
        "email": contact.email or offered.get("email"),
        "phone": contact.phone_e164 or contact.whatsapp_e164 or offered.get("phone"),
        "country": country,
    }
    return {kind: value.strip() for kind, value in values.items() if value and value.strip()}


def _state(contact: Contact) -> tuple[dict[str, str], dict[str, str]]:
    raw: Mapping[str, Any] = contact.contact_check or {}
    return dict(raw.get("shown") or {}), dict(raw.get("confirmed") or {})


def _keep(contact: Contact, shown: dict[str, str], done: dict[str, str]) -> None:
    contact.contact_check = {**(contact.contact_check or {}), "shown": shown, "confirmed": done}


# ---------------------------------------------------------------- a detail typed in a chat (28 Dec, fix.md
# 26)
CORRECT_WITHIN: Final = timedelta(hours=24)


def _stamps(contact: Contact, name: Literal["typed", "asked"]) -> dict[str, str]:
    return dict((contact.contact_check or {}).get(name) or {})


def _stamp(contact: Contact, name: Literal["typed", "asked"], kinds: Collection[str], now: datetime) -> None:
    at = {**_stamps(contact, name), **dict.fromkeys(kinds, now.isoformat())}
    contact.contact_check = {**(contact.contact_check or {}), name: at}


def typed_now(contact: Contact, kind: str, now: datetime) -> None:
    """A chat stored this detail: the buyer may still correct it there ("sorry, it ends in .ae")."""
    _stamp(contact, "typed", (kind,), now)


def may_replace(contact: Contact, kind: str, held: str, now: datetime) -> bool:
    """A phone or email on record is replaced from a chat only when a chat stored it within the last day, or
    when the contact check just asked whether it is right and the buyer gives another one. Everything else is
    for the team: before 28 Dec whoever wrote in a chat could redirect a saved buyer's quotations to another
    address."""

    def lately(name: Literal["typed", "asked"]) -> bool:
        at = _stamps(contact, name).get(kind)
        return at is not None and now - datetime.fromisoformat(at) <= CORRECT_WITHIN

    _, done = _state(contact)
    return lately("typed") or (lately("asked") and done.get(kind) != detail_hash(kind, held))


def is_confirmed(contact: Contact) -> bool:
    """The double tick: the buyer confirmed every detail of theirs we hold now (name, phone, email)."""
    if contact.confirmed_at is None:
        return False
    _, done = _state(contact)
    own = _details(contact, None)
    return bool(own) and all(done.get(kind) == detail_hash(kind, value) for kind, value in own.items())


async def email_trusted(session: AsyncSession, contact: Contact) -> bool:
    """19 Dec (Hamthan: "every quotation is also copied to email"): the buyer's email is theirs for sure: they
    confirmed it in the contact check (✓✓ on the email) or sent us an email from it (their first message, or
    an email that passed the sender checks and was linked to them)."""
    if not contact.email:
        return False
    _, done = _state(contact)
    if contact.confirmed_at is not None and done.get("email") == detail_hash("email", contact.email):
        return True
    return await visitors.wrote_by_email(session, contact)


async def ask_email_again(session: AsyncSession, contact: Contact) -> bool:
    """#406 (27 Dec): the buyer wants the quotation by email and never confirmed the address: the check may
    show it once more. False when there is none."""
    if not contact.email and "email" not in await visitors.offered(session, contact):
        return False
    shown, done = _state(contact)
    shown.pop("email", None)
    _keep(contact, shown, done)
    return True


def identified(contact: Contact) -> bool:
    """A website visitor is identified once we can reach them (a phone, WhatsApp, email or Telegram chat of
    their own); until then the board shows "Website visitor (not identified)"."""
    return bool(contact.phone_e164 or contact.whatsapp_e164 or contact.email or contact.telegram_chat_id)


def to_check(
    contact: Contact,
    country: str | None,
    *,
    email_wanted: bool = False,
    typed: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The details to show now: nothing until we know the name, a phone or an email, and the country (#179);
    then each detail not confirmed yet and not already shown with this value (never twice; after a
    correction only the changed detail). `email_wanted` (#148): the buyer asked for the quotation by email,
    which goes only to a confirmed address, so the check does not wait for the name and the country.
    `typed`: see `_details`."""
    details = _details(contact, country, typed)
    complete = {"name", "country"} <= details.keys() and {"email", "phone"} & details.keys()
    if not complete and not (email_wanted and "email" in details):
        return {}
    shown, done = _state(contact)
    open_ = {
        kind: value
        for kind, value in details.items()
        if done.get(kind) != (h := detail_hash(kind, value)) and shown.get(kind) != h
    }
    # 30 Dec (live check: "send to qatar", "doha", then "Country: Qatar. Is everything correct?"): the summary
    # of the order names the place and asks for a yes to it, so a country alone is never asked about
    return {} if set(open_) == {"country"} else open_


async def deal_country(session: AsyncSession, deal_id: uuid.UUID) -> str | None:
    """The country the order goes to: the first line that names one (ISO code)."""
    stmt = (
        select(DealRequirement.delivery_country)
        .where(
            DealRequirement.deal_id == deal_id,
            DealRequirement.deleted_at.is_(None),
            DealRequirement.delivery_country.is_not(None),
        )
        .order_by(DealRequirement.created_at, DealRequirement.id)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def contact_check(session: AsyncSession, deal: Deal, contact: Contact, actor: Actor) -> dict[str, str]:
    """#179: the details to show the buyer in this reply, in the order name, email, phone, country (empty:
    nothing to check now). They count as shown from here, so the same details are never shown twice. `contact`
    is the record the chat may read: on a website chat what was typed there, never a saved buyer's own."""
    typed = await visitors.offered(session, contact)
    by_email = deal.quote_also_email or ("email" in typed and contact.preferred_channel == "email")
    show = to_check(contact, await deal_country(session, deal.id), email_wanted=by_email, typed=typed)
    if not show:
        return {}
    shown, done = _state(contact)
    shown.update({kind: detail_hash(kind, value) for kind, value in show.items()})
    _keep(contact, shown, done)
    _stamp(contact, "asked", show, datetime.now(UTC))
    await session.flush()
    await record(session, actor, "contact.check_shown", "contact", contact.id, after={"kinds": sorted(show)})
    log.info("contact.check_shown", deal_ref=str(deal.id), kinds=",".join(sorted(show)))
    return {kind: show[kind] for kind in CHECK_KINDS if kind in show}


async def confirm_contact(
    session: AsyncSession,
    deal: Deal,
    contact: Contact,
    wrong: Collection[str],
    *,
    actor: Actor,
    now: datetime,
) -> bool:
    """The buyer answered the check: every detail shown is confirmed except those they said are wrong (a
    correction is saved like any detail and shown again on its own). A phone or email they had given on the
    website goes on their record with their yes, and is not offered again after a no (29 Dec). True once the
    buyer has the ✓✓."""
    typed = await visitors.offered(session, contact)
    shown, done = _state(contact)
    agreed = {kind: h for kind, h in shown.items() if kind not in wrong and done.get(kind) != h}
    if not agreed and not wrong:
        return is_confirmed(contact)
    done.update(agreed)
    _keep(contact, shown, done)
    now_theirs = [kind for kind, value in typed.items() if agreed.get(kind) == detail_hash(kind, value)]
    for kind in now_theirs:
        _put_on(contact, kind, typed[kind])
    if refused := [detail_hash(kind, value) for kind, value in typed.items() if kind in wrong]:
        check = contact.contact_check or {}
        said_no = sorted({*(check.get(visitors.REFUSED) or ()), *refused})
        contact.contact_check = {**check, visitors.REFUSED: said_no}
    if wrong:
        _stamp(contact, "asked", wrong, datetime.now(UTC))  # the right one may still be on its way
    own = _details(contact, None)
    ticked = bool(own) and all(done.get(kind) == detail_hash(kind, value) for kind, value in own.items())
    contact.confirmed_at = now if ticked else None
    await session.flush()
    said_wrong = f"; they said the {' and '.join(sorted(wrong))} is not right" if wrong else ""
    summary = (
        "The buyer confirmed their contact details (✓✓)"
        if ticked and not wrong
        else f"The buyer confirmed their {', '.join(sorted(agreed)) or 'details'}{said_wrong}"
    )
    if now_theirs:
        summary += f". The {' and '.join(sorted(now_theirs))} they gave on the website is on their record now"
    await record(
        session,
        actor,
        "contact.confirmed",
        "contact",
        contact.id,
        after={"confirmed": sorted(agreed), "wrong": sorted(wrong), "ticked": ticked},
        timeline=Timeline("contact", summary, deal.id, contact.id),
    )
    return ticked


async def note_probable_buyer(
    session: AsyncSession, deal: Deal, contact: Contact, earlier: Collection[uuid.UUID], actor: Actor
) -> bool:
    """#182 (15 Dec): the same browser as an earlier website visit whose deal belongs to a saved buyer: the
    salesperson reads "probably <buyer>" on this visit's deal, once. Nothing moves and the AI uses nothing of
    that buyer's: a phone or email the visitor types still has to match (D-4)."""
    if identified(contact) or not earlier:
        return False
    stmt = (
        select(Deal, Contact)
        .join(Contact, Contact.id == Deal.primary_contact_id)
        .where(
            Deal.id.in_(set(earlier)),
            Deal.id != deal.id,
            Contact.id != contact.id,
            Contact.anonymised_at.is_(None),
            Contact.deleted_at.is_(None),
        )
        .order_by(Deal.updated_at.desc())
    )
    found = next(((d, c) for d, c in (await session.execute(stmt)).tuples() if identified(c)), None)
    if found is None:
        return False
    old_deal, buyer = found
    noted = await session.scalar(
        select(exists().where(TimelineEvent.deal_id == deal.id, TimelineEvent.kind == "probable_buyer"))
    )
    if noted:
        return False
    await record(
        session,
        actor,
        "contact.probable_buyer",
        "deal",
        deal.id,
        after={"probable_contact_id": str(buyer.id), "earlier_deal_id": str(old_deal.id)},
        timeline=Timeline(
            "probable_buyer",
            f"Probably {buyer.full_name or 'a saved buyer'}: the same browser as their earlier website "
            f"visit (deal {old_deal.number}). Not confirmed: the AI uses nothing of theirs until a phone or "
            "email the visitor types matches.",
            deal.id,
            contact.id,
            ref_type="contact",
            ref_id=str(buyer.id),
        ),
    )
    log.info("contact.probable_buyer", deal_ref=str(deal.id), earlier_deal_ref=str(old_deal.id))
    return True


# ---------------------------------------------------------------- the board by buyer (#180)
def buyer_fields(contact: Contact) -> dict[str, Any]:
    return {
        "buyer_name": contact.full_name,
        "buyer_confirmed": is_confirmed(contact),
        "buyer_identified": identified(contact),
    }


async def buyers_of(session: AsyncSession, contact_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Contact]:
    """The buyers of a page of deals, read in one query (no N+1)."""
    if not contact_ids:
        return {}
    rows = await session.execute(select(Contact).where(Contact.id.in_(set(contact_ids))))
    return {c.id: c for c in rows.scalars()}


async def buyers_by_deal(
    session: AsyncSession, deal_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """BE-23 (the frontend team, 19 Dec): the buyer's name, whether they are identified and confirmed, and
    their company, for a page of requests or inbox items (one query), so a screen never has to find the deal
    in its own list to name the buyer."""
    if not deal_ids:
        return {}
    saved = aliased(Contact)
    rows = await session.execute(
        select(Deal.id, Contact, Company.name, saved)
        .join(Contact, Contact.id == Deal.primary_contact_id)
        .outerjoin(Company, Company.id == func.coalesce(Deal.company_id, Contact.company_id))
        .outerjoin(saved, saved.id == Contact.same_as_id)
        .where(Deal.id.in_(set(deal_ids)))
    )
    return {
        deal_id: {**buyer_fields(c), "company_name": name, "same_as": saved_buyer_ref(c, buyer)}
        for deal_id, c, name, buyer in rows
    }


def saved_buyer_ref(contact: Contact, buyer: Contact | None) -> SavedBuyerRef | None:
    """28 Dec: the saved buyer this visitor may be, for the screens (None: a buyer of their own)."""
    if buyer is None or contact.same_as_why is None:
        return None
    return SavedBuyerRef(id=buyer.id, name=buyer.full_name, why=contact.same_as_why)


# ---------------------------------------------------------------- staff corrections (#216 / #297)
def _has(kind: str, value: str) -> ColumnElement[bool]:
    if kind == "phone":
        return or_(Contact.phone_e164 == value, Contact.whatsapp_e164 == value)
    return Contact.email == value if kind == "email" else telegram_of(value)  # any of their phones (#365)


async def owner_of(session: AsyncSession, kind: str, value: str, *, editing: Contact) -> Contact | None:
    """The other buyer that holds this phone (or WhatsApp number), email or Telegram chat. A deleted buyer
    does not count (30 Dec: nobody can open their page): see `free_from_deleted`. A visitor staff see under
    the buyer they are editing is no other buyer (28 Dec)."""
    joined = func.coalesce(Contact.same_as_why, "") == "joined"
    stmt = (
        select(Contact)
        .where(_has(kind, value), Contact.id != editing.id, Contact.deleted_at.is_(None), ~joined)
        .order_by(visitors.only_repeats(), Contact.created_at)
    )
    rows = (await session.execute(stmt)).scalars()
    return next((c for c in rows if visitors.buyer_id_of(c) != editing.id), None)


_LET_GO: Final = "This buyer was deleted, and the {kind} is on another record now"


async def free_from_deleted(
    session: AsyncSession, kind: str, value: str, *, to: Contact | None = None
) -> list[ContactExpiredDetail]:
    """30 Dec: a buyer deleted in the CRM wrote again and got no answer: the deleted record still held the
    address, and the database allows it on one record only. Whoever writes from it, or gives it, has it now;
    the deleted record keeps it in its history, where a restore shows it. Returns those rows, for a record
    that is made right after."""
    stmt = select(Contact).where(_has(kind, value), Contact.deleted_at.is_not(None)).with_for_update()
    rows = []
    for gone in list((await session.execute(stmt)).scalars()):
        await _take_off(session, gone, kind, value)
        note = _LET_GO.format(kind=kind)
        rows.append(ContactExpiredDetail(contact_id=gone.id, kind=kind, value=value, note=note))
        log.info("contact.let_go", kind=kind, contact_ref=str(gone.id), why="deleted")
    for row in rows:
        row.new_contact_id = to.id if to is not None else None
    session.add_all(rows)
    await session.flush()
    return rows


async def _holds(session: AsyncSession, contact: Contact, kind: str, value: str) -> bool:
    if kind == "telegram":  # any of the buyer's phones (#365)
        return bool(
            await session.scalar(select(exists().where(Contact.id == contact.id, telegram_of(value))))
        )
    return value in ((contact.phone_e164, contact.whatsapp_e164) if kind == "phone" else (contact.email,))


async def _take_off(session: AsyncSession, contact: Contact, kind: str, value: str) -> None:
    """Remove one address from a buyer (the WhatsApp number too when it is the same phone; of several
    Telegram phones only this one, #365)."""
    if kind == "telegram":
        await give_up_chat(session, contact, value)
    elif kind == "phone":
        if contact.phone_e164 == value:
            contact.phone_e164 = None
            contact.phone_status, contact.phone_verified_at = "unknown", None
        if contact.whatsapp_e164 == value:
            contact.whatsapp_e164 = None
    else:
        setattr(contact, _COLUMN[kind], None)


def _put_on(contact: Contact, kind: str, value: str | None) -> None:
    """Set one address on a buyer. A new phone is not verified yet (§8.2); the WhatsApp number follows the
    phone only when it was the same number."""
    if kind == "phone":
        if contact.whatsapp_e164 is not None and contact.whatsapp_e164 == contact.phone_e164:
            contact.whatsapp_e164 = value
        if contact.phone_e164 != value:
            contact.phone_status, contact.phone_verified_at = "unknown", None
        contact.phone_e164 = value
    else:
        setattr(contact, _COLUMN[kind], value)


def _expire(
    session: AsyncSession,
    contact: Contact,
    kind: str,
    value: str,
    *,
    note: str,
    by: Actor,
    new_contact: Contact | None = None,
) -> None:
    session.add(
        ContactExpiredDetail(
            contact_id=contact.id,
            kind=kind,
            value=value,
            note=note,
            new_contact_id=new_contact.id if new_contact is not None else None,
            by_user_id=by.id if by.type == "user" else None,
        )
    )


async def edit_identity(
    session: AsyncSession,
    contact: Contact,
    changes: Mapping[str, str | None],
    note: str | None,
    actor: Actor,
) -> dict[str, Any]:
    """#216 / #217: staff correct a buyer's phone, email or Telegram id (None clears it). An address that
    belongs to another buyer is refused with the reason (D-4: never merged silently; "these details now
    belong to a new buyer" moves it, `claim_details`). The old value is kept as an expired detail. Returns
    the changes for the audit (kinds only: the values stay in the contact's columns and history)."""
    done: dict[str, Any] = {}
    for kind, raw in changes.items():
        value = normalised(kind, raw) if raw else None
        old: str | None = getattr(contact, _COLUMN[kind])
        if value == old:
            continue
        other = await owner_of(session, kind, value, editing=contact) if value is not None else None
        if other is not None:
            log.info(
                "contact.edit_refused",
                kind=kind,
                cause="detail_of_other_buyer",
                fix=FIXES["detail_of_other_buyer"],
            )
            raise Conflict(
                f"This {kind} already belongs to another buyer in the CRM. If it really is this buyer's now, "
                "use 'these details now belong to a new buyer' with a short note."
            )
        if value is not None:
            await free_from_deleted(session, kind, value, to=contact)
        if old:
            _expire(session, contact, kind, old, note=note or "Corrected by staff", by=actor)
        _put_on(contact, kind, value)
        done[kind] = "cleared" if value is None else ("changed" if old else "added")
    await session.flush()
    return done


async def claim_details(
    session: AsyncSession,
    contact: Contact,
    details: Mapping[str, str],
    note: str,
    actor: Actor,
) -> dict[str, Any]:
    """#297 step 3 (16 Dec): "these details now belong to a new buyer". The salesperson talked to the buyer:
    each phone, email or Telegram id moves from the buyer that held it (where it is kept as an expired
    detail, with the note) to this buyer. A detail nobody holds is simply added."""
    moved: dict[str, Any] = {}
    for kind, raw in details.items():
        value = normalised(kind, raw)
        if await _holds(session, contact, kind, value):
            continue
        other = await owner_of(session, kind, value, editing=contact)
        if other is not None:
            await _take_off(session, other, kind, value)
            _expire(session, other, kind, value, note=note, by=actor, new_contact=contact)
            await session.flush()  # the unique phone / email index: off the old buyer before onto the new
            await record(
                session,
                actor,
                "contact.detail_expired",
                "contact",
                other.id,
                after={"kind": kind, "new_contact_id": str(contact.id), "note": note},
                timeline=Timeline(
                    "contact",
                    f"The {kind} was marked expired: it now belongs to another buyer. Note: {note}",
                    None,
                    other.id,
                ),
            )
        await free_from_deleted(session, kind, value, to=contact)
        old: str | None = getattr(contact, _COLUMN[kind])
        if old and old != value:
            _expire(session, contact, kind, old, note=note, by=actor)
        _put_on(contact, kind, value)
        moved[kind] = "moved" if other is not None else "added"
    await session.flush()
    return moved


async def expired_details(session: AsyncSession, contact_id: uuid.UUID) -> list[ContactExpiredDetail]:
    stmt = (
        select(ContactExpiredDetail)
        .where(ContactExpiredDetail.contact_id == contact_id)
        .order_by(ContactExpiredDetail.at.desc(), ContactExpiredDetail.id.desc())
    )
    return list((await session.execute(stmt)).scalars())
