"""Deals: find-or-create from an inbound identity, requirements, contact capture, qualification and
the stage machine (allowed moves in kx.crm.rules.TRANSITIONS, optimistic locking via deals.version).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Final, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Text, and_, cast, exists, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from kx.core import events as ev
from kx.core.causes import FIXES
from kx.core.contact_text import distance, name_from_email_address
from kx.core.contracts import (
    Channel,
    ChannelLink,
    ContactOutcome,
    ContactPatch,
    DealStage,
    OtherDeal,
    QualifyResult,
    RequirementPatch,
)
from kx.core.errors import Conflict, NotFound, RuleViolation
from kx.core.event_payloads import DealNextActionSet, DealQualified, DealStageChanged
from kx.core.followups import as_reason
from kx.core.identity import new_id, normalise_email, normalise_phone, normalise_telegram, phone_region
from kx.core.logging import get_logger
from kx.core.timewindow import DEFAULT_ZONE, zone_for_country
from kx.crm._shared.buyer_channels import WrittenChannel, address_on, addresses
from kx.crm._shared.contact_details import normalised
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.telegram_chats import (
    give_up_chat,
    move_telegram_chats,
    other_telegram_chats,
    telegram_of,
    use_telegram_chat,
)
from kx.crm.catalogue import api as catalogue
from kx.crm.deals import identity
from kx.crm.deals.reminder_task import NO_FOLLOW_UPS, reminder_by_hand
from kx.crm.models import (
    Approval,
    ChangeRequest,
    Company,
    Consent,
    Contact,
    ContactTelegramChat,
    Deal,
    DealRequirement,
    Product,
    Quote,
    QuoteSendGrant,
    QuoteVersion,
    StageHistory,
    Task,
    TimelineEvent,
    User,
    WebsiteProduct,
)
from kx.crm.pricing import api as pricing
from kx.crm.rules import (
    OPEN_STAGES,
    STAGE_GATES,
    TRANSITIONS,
    QualificationFacts,
    StageFacts,
    check_transition,
    missing_fields,
    qualification_level,
)
from kx.crm.rules import missing_for_basic as _missing_for_basic
from kx.crm.rules import next_stages as allowed_next_stages

log = get_logger(__name__)

# "telegram" = the buyer's private chat id with the bot (#116): its own identity, never a phone number
IdentityKind = Literal["phone", "email", "telegram"]
_CONTACT_SOURCE: dict[str, str] = {
    "web_voice": "web_voice",
    "web_chat": "web_chat",
    "whatsapp": "whatsapp",
    "email": "email",
    "phone": "manual",
    "telegram": "telegram",
}  # DDL has no 'phone' source


# ---------------------------------------------------------------- loading
async def get_deal(session: AsyncSession, deal_id: uuid.UUID, *, lock: bool = False) -> Deal:
    """Load a deal; `lock=True` takes FOR UPDATE so concurrent AI turns on one deal serialise."""
    stmt = select(Deal).where(Deal.id == deal_id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update()
    if (deal := (await session.execute(stmt)).scalar_one_or_none()) is None:
        raise NotFound(f"deal {deal_id} not found")
    return deal


async def contact_of(session: AsyncSession, deal: Deal) -> Contact:
    contact = await session.get(Contact, deal.primary_contact_id)
    assert contact is not None  # FK guarantees it
    return contact


def settle_zone(contact: Contact, delivery_country: str | None = None) -> None:
    """SRS §23 scenario 9 (17 Dec live test): a buyer's follow-ups go in their own hours, a Saudi buyer's
    within 09:00-18:00 Riyadh time. A contact still on the default zone takes the zone of the country they
    are known by: their phone's, else where the goods go (a Jeddah buyer who gave only an email kept Dubai
    hours, an hour early for Riyadh). A zone set otherwise (the buyer's own, staff's) is never changed."""
    if contact.timezone not in (None, DEFAULT_ZONE):
        return
    zone = zone_for_country(phone_region(contact.phone_e164 or contact.whatsapp_e164) or delivery_country)
    if zone is not None and zone != contact.timezone:
        contact.timezone = zone


async def requirements_of(session: AsyncSession, deal_id: uuid.UUID) -> list[DealRequirement]:
    stmt = (
        select(DealRequirement)
        .where(DealRequirement.deal_id == deal_id, DealRequirement.deleted_at.is_(None))  # 4 Dec: soft delete
        .order_by(DealRequirement.created_at, DealRequirement.id)
    )
    return list((await session.execute(stmt)).scalars())


# ---------------------------------------------------------------- identity -> contact -> deal
def parse_identity(channel: Channel, address: str) -> tuple[IdentityKind, str]:
    """Normalise a buyer address the same way kx.core.identity.recipient_hash does. On Telegram the address is
    the buyer's private chat id (#116): digits that are not a phone number, so they never match one."""
    kind: IdentityKind = (
        "telegram" if channel == "telegram" else "email" if channel == "email" or "@" in address else "phone"
    )
    return kind, normalised(kind, address)


def _hash_of(namespace: str, column: Any) -> ColumnElement[str]:
    """SQL twin of kx.core.identity.recipient_hash (sha256 of 'namespace:address', hex)."""
    return func.encode(func.sha256(func.convert_to(literal(f"{namespace}:") + column, "UTF8")), "hex")


async def contact_by_recipient_hash(session: AsyncSession, recipient_hash: str) -> Contact | None:
    """Automation only shares hashes; match them against phone, WhatsApp, email and Telegram chat of live
    contacts."""
    stmt = (
        select(Contact)
        .where(
            Contact.anonymised_at.is_(None),
            or_(
                _hash_of("phone", Contact.phone_e164) == recipient_hash,
                _hash_of("phone", Contact.whatsapp_e164) == recipient_hash,
                _hash_of("email", cast(Contact.email, Text)) == recipient_hash,
                _hash_of("telegram", Contact.telegram_chat_id) == recipient_hash,
            ),
        )
        .limit(1)
    )
    if (contact := (await session.execute(stmt)).scalar_one_or_none()) is not None:
        return contact
    other_phone = (  # #365: another phone of the same buyer
        select(Contact)
        .join(ContactTelegramChat, ContactTelegramChat.contact_id == Contact.id)
        .where(ContactTelegramChat.chat_hash == recipient_hash, Contact.anonymised_at.is_(None))
    )
    return (await session.execute(other_phone)).scalar_one_or_none()


async def find_contact(
    session: AsyncSession, kind: IdentityKind | None, value: str | None, visitor_ref: uuid.UUID | None = None
) -> Contact | None:
    if kind == "phone" and value:
        cond = or_(Contact.phone_e164 == value, Contact.whatsapp_e164 == value)
    elif kind == "email" and value:
        cond = Contact.email == value
    elif kind == "telegram" and value:
        cond = telegram_of(value)
    elif visitor_ref is not None:
        cond = Contact.visitor_ref == visitor_ref
    else:
        return None
    stmt = (
        select(Contact)
        .where(cond, Contact.anonymised_at.is_(None), Contact.deleted_at.is_(None))  # 4 Dec: soft delete
        .order_by(Contact.created_at)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _insert_contact(
    session: AsyncSession,
    channel: Channel,
    kind: IdentityKind | None,
    value: str | None,
    visitor_ref: uuid.UUID | None,
) -> Contact:
    """Insert-or-get: the partial unique indexes on phone / email / Telegram chat make concurrent first
    messages safe."""
    phone = value if kind == "phone" else None
    values = {
        "id": new_id(),
        "source": _CONTACT_SOURCE[channel],
        "visitor_ref": visitor_ref,
        "phone_e164": phone,
        "email": value if kind == "email" else None,
        # #185 (15 Dec): the name an email address spells (never a role address); the buyer confirms it (#179)
        "full_name": name_from_email_address(value) if kind == "email" and value else None,
        "telegram_chat_id": value if kind == "telegram" else None,
        "whatsapp_e164": phone if channel == "whatsapp" else None,
        # 19 Dec (Hamthan): the preferred channel is only what the buyer SAYS (the AI asks when they have
        # not); writing first on a channel, or tapping a link, chooses nothing. Quotes still go to the
        # channel we can reach (grants.recipient)
        "preferred_channel": None,
        "language": "en",
        "timezone": zone_for_country(phone_region(phone)) or DEFAULT_ZONE,  # §23 scenario 9: a +966 buyer
        # §8.2: "The buyer replies from that number -> Verified": a WhatsApp first message is such a reply
        "phone_status": "verified" if channel == "whatsapp" and phone else "unknown",
        "phone_status_at": func.now() if channel == "whatsapp" and phone else None,
    }
    stmt = pg_insert(Contact).values(**values).on_conflict_do_nothing().returning(Contact.id)
    inserted = (await session.execute(stmt)).scalar_one_or_none()
    contact = await session.get(Contact, inserted) if inserted else await find_contact(session, kind, value)
    if contact is None:  # pragma: no cover - conflict row vanished (anonymised concurrently)
        raise Conflict("contact changed concurrently; retry")
    return contact


async def resolve_deal(
    session: AsyncSession,
    channel: Channel,
    address: str | None,
    visitor_ref: uuid.UUID | None,
    actor: Actor,
    *,
    current: uuid.UUID | None = None,
) -> Deal:
    """The open deal for this buyer, creating contact and deal on first contact (one person = one record).

    `current` (4 Dec, #115): the deal the conversation is on. One deal per product means a buyer can have
    several open deals; the AI moves the conversation between them (`open_new_deal`, `switch_deal`). The
    written channels keep that move in their thread; the website chat did not, so every website message went
    back to the NEWEST deal, and a buyer who talked about their first product again had its quantity saved
    on the second product's deal. The current deal is kept while it is still an open deal of this buyer."""
    kind, value = parse_identity(channel, address) if address else (None, None)
    contact = await find_contact(session, kind, value, visitor_ref)
    if contact is None and visitor_ref is not None and kind is not None:
        contact = await find_contact(session, None, None, visitor_ref)
    if contact is None:
        contact = await _insert_contact(session, channel, kind, value, visitor_ref)
    elif visitor_ref is not None and contact.visitor_ref is None:
        contact.visitor_ref = visitor_ref
    if kind == "telegram" and value:
        await use_telegram_chat(session, contact, value)
    if current is not None:
        kept = await session.get(Deal, current)
        if (
            kept is not None
            and kept.primary_contact_id == contact.id
            and DealStage(kept.stage) in OPEN_STAGES
            and kept.deleted_at is None
        ):
            log.info("deal.resolved", how="current", deal_ref=str(kept.id))
            return kept
    stmt = (
        select(Deal)
        .where(
            Deal.primary_contact_id == contact.id,
            Deal.stage.in_([s.value for s in OPEN_STAGES]),
            Deal.deleted_at.is_(None),
        )
        # 26 Dec (#367): one with a product before an empty one (a visit that never asked for anything)
        .order_by(has_product().desc(), Deal.created_at.desc())
        .limit(1)
    )
    if (deal := (await session.execute(stmt)).scalar_one_or_none()) is not None:
        # WP-G4c: which deal a buyer joins (kept, the newest open one, or a new one)
        log.info("deal.resolved", how="newest_open", deal_ref=str(deal.id))
        return deal
    created = await create_deal(session, contact, source=channel, actor=actor)
    log.info("deal.resolved", how="created", deal_ref=str(created.id))
    return created


def has_product() -> ColumnElement[bool]:
    """#367 (26 Dec, Hamthan): the deal has a product line."""
    named = or_(DealRequirement.product_id.is_not(None), DealRequirement.product_text.is_not(None))
    line = exists().where(DealRequirement.deal_id == Deal.id, DealRequirement.deleted_at.is_(None), named)
    return line.correlate(Deal)  # also inside a query that reads the lines itself (the reports)


WEB_FORM: Final = "web_form"  # the deal source of the website's enquiry desk (CT-01)
_MANUAL: Final = "manual"  # a deal staff entered by hand (#103)


def asked_for_nothing() -> ColumnElement[bool]:
    """#367 (26 Dec, Hamthan): a chat opened it and nobody named a product. The enquiry form, a deal entered
    by hand, an open task (the buyer asked for a person) and a card nobody has closed (the buyer's question,
    #376) are work. Quiet for 30 days, it is closed (`empty_deals`)."""
    card = exists().where(ChangeRequest.deal_id == Deal.id, ChangeRequest.status.in_(("open", "in_progress")))
    return and_(
        Deal.source.not_in((WEB_FORM, _MANUAL)),
        ~has_product(),
        ~exists().where(Task.deal_id == Deal.id, Task.status == "open").correlate(Deal),
        ~card.correlate(Deal),
    )


def only_a_visit() -> ColumnElement[bool]:
    """27 Dec (Hamthan): every chat is in the CRM from its first message ("even hi"), in the Visitors list. It
    moves to the board, the pipeline and the counts once there is a name, a product or a contact detail, or
    work on it; the salesperson, chosen at the first message, is told then (`assignment.alert_when_known`)."""
    details = (Contact.full_name, Contact.phone_e164, Contact.whatsapp_e164, Contact.email)
    known = exists().where(
        Contact.id == Deal.primary_contact_id, or_(*(detail.is_not(None) for detail in details))
    )
    return and_(Deal.owner_alerted_at.is_(None), asked_for_nothing(), ~known.correlate(Deal))


async def open_web_enquiry(session: AsyncSession, visitor_ref: uuid.UUID, actor: Actor) -> Deal:
    """The deal a website enquiry belongs to: the visit's open deal when the visitor chatted first, else a new
    form contact with a `web_form` deal (§5 step 1: one person = one record; the D-4 rules in `patch_contact`
    then decide whether the typed phone / email is a known buyer)."""
    contact = await find_contact(session, None, None, visitor_ref)
    if contact is not None:
        stmt = (
            select(Deal)
            .where(
                Deal.primary_contact_id == contact.id,
                Deal.stage.in_([s.value for s in OPEN_STAGES]),
                Deal.deleted_at.is_(None),
            )
            .order_by(Deal.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        if (deal := (await session.execute(stmt)).scalar_one_or_none()) is not None:
            return deal
    else:
        contact = await _insert_contact(session, "web_chat", None, None, visitor_ref)
        contact.source = "form"
    return await create_deal(session, contact, source=WEB_FORM, actor=actor)


async def create_deal(session: AsyncSession, contact: Contact, *, source: str, actor: Actor) -> Deal:
    deal = Deal(
        id=new_id(),
        primary_contact_id=contact.id,
        company_id=contact.company_id,
        source=source,
        stage=DealStage.NEW.value,
    )
    session.add(deal)
    await session.flush()
    session.add(
        StageHistory(
            deal_id=deal.id,
            from_stage=None,
            to_stage=deal.stage,
            actor_type=actor.type,
            actor_id=actor.id,
            reason="created",
        )
    )
    await record(
        session,
        actor,
        "deal.created",
        "deal",
        deal.id,
        after={"stage": deal.stage, "source": source},
        timeline=Timeline(
            "deal_created", f"Deal {deal.number} opened via {source}", deal.id, contact.id, channel=source
        ),
        emit=Emit(
            ev.DEAL_STAGE_CHANGED,
            "deal",
            deal.id,
            DealStageChanged(deal_ref=deal.id, from_stage=None, to_stage=DealStage.NEW, reason="created"),
        ),
    )
    return deal


async def open_deal_for_product(
    session: AsyncSession,
    from_deal: Deal,
    first_line: RequirementPatch,
    actor: Actor,
    *,
    separate_order: bool = False,
) -> Deal:
    """#115 (D6b, decided 1 Dec): one deal per product, so each keeps its own quote, ladder and approvals. A
    new deal for the same buyer, with the same salesperson and the channel it came from, the new product as
    its first line; the first deal's timeline says where the product went.

    4 Dec: never a second deal for a product the buyer already has: a product already on this deal stays on
    it, and a product on another of the buyer's open deals returns that deal (the AI moves there). #223 (16
    Dec): unless the buyer said it is a separate order (another branch or project): then a new deal."""
    data = first_line.model_dump(exclude_unset=True, exclude_none=True)
    if not separate_order and (data.get("product_sku") is not None or data.get("product_text") is not None):
        key = await _patch_key(session, data)
        for r in await requirements_of(session, from_deal.id):
            if key.same(await _line_key(session, r)):
                return from_deal
        if (existing := await _deal_with_product(session, from_deal, key)) is not None:
            return existing
    contact = await contact_of(session, from_deal)
    deal = await create_deal(session, contact, source=from_deal.source, actor=actor)
    deal.owner_user_id, deal.currency = from_deal.owner_user_id, from_deal.currency
    deal.owner_alerted_at = from_deal.owner_alerted_at
    line = await patch_requirement(
        session, deal, first_line.model_copy(update={"same_deal": True}), actor, separate_order=separate_order
    )
    what = line.product_text or "another product"
    why = "a separate order" if separate_order else "one deal per product"
    await record(
        session,
        actor,
        "deal.opened_for_product",
        "deal",
        from_deal.id,
        after={"new_deal": str(deal.id), "product": what, "separate_order": separate_order},
        timeline=Timeline(
            "deal_created",
            f"New deal {deal.number} opened for {what} ({why})",
            from_deal.id,
            contact.id,
        ),
    )
    return deal


async def other_open_deal(session: AsyncSession, from_deal: Deal, number: str) -> Deal:
    """#115 (D6b): another open deal of the same buyer, by its number. Only the buyer's own deals: the AI can
    never reach another buyer's deal by naming its number."""
    found = (
        await session.execute(
            select(Deal).where(
                Deal.primary_contact_id == from_deal.primary_contact_id,
                Deal.number == number.strip(),
                Deal.id != from_deal.id,
                Deal.stage.in_([s.value for s in OPEN_STAGES]),
                Deal.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if found is None:
        raise NotFound(f"no other open deal {number!r} for this buyer")
    return found


async def other_open_deals(session: AsyncSession, deal: Deal) -> tuple[OtherDeal, ...]:
    """The buyer's other open deals as the AI may see them (#115, D6b): number, stage and products, no
    prices."""
    rows = (
        await session.execute(
            select(Deal)
            .where(
                Deal.primary_contact_id == deal.primary_contact_id,
                Deal.id != deal.id,
                Deal.stage.in_([s.value for s in OPEN_STAGES]),
                Deal.deleted_at.is_(None),
                has_product(),  # #367: a visit without a product is no order to name to the buyer
            )
            .order_by(Deal.created_at)
        )
    ).scalars()
    out: list[OtherDeal] = []
    for other in rows:
        lines = "; ".join(line_text(r) for r in await requirements_of(session, other.id))
        out.append(OtherDeal(number=other.number, stage=DealStage(other.stage), products=lines))
    return tuple(out)


def line_text(r: DealRequirement) -> str:
    """ "Container 750 ml x 6 units (6,000 pcs)" (#362: a line in units shows the pieces only beside)."""
    what = r.product_text or "a product"
    if r.quantity is None:
        return what
    if (r.pieces_per_unit or 1) > 1:
        return f"{what} x {pricing.units_label(r.quantity, r.pieces_per_unit, r.unit or 'pcs')}"
    qty = r.quantity.to_integral_value() if r.quantity == r.quantity.to_integral_value() else r.quantity
    return f"{what} x {qty:,} {r.unit or ''}".rstrip()


def quantity_in_pieces(r: DealRequirement) -> tuple[Decimal | None, Decimal | None]:
    """(pieces or kg, units) of a requirement line, for what the AI and the buyer's summary read. #362
    (26 Dec): a line in units holds the units; the pieces are worked out. A line sold loose holds pieces or kg
    (and, for a kg pack, the packs the buyer asked for in `spec.erp_units`)."""
    if r.quantity is not None and (r.pieces_per_unit or 1) > 1:
        return pricing.in_pieces(r.quantity, r.pieces_per_unit), r.quantity
    held = (r.spec or {}).get("erp_units")
    try:
        units = Decimal(str(held)) if held not in (None, "") else None
    except ArithmeticError:
        units = None
    return r.quantity, units


# ---------------------------------------------------------------- requirements & contact capture
async def patch_requirement(
    session: AsyncSession,
    deal: Deal,
    patch: RequirementPatch,
    actor: Actor,
    *,
    separate_order: bool = False,
) -> DealRequirement:
    """Merge what the buyer said into the line it is about (#115, decided 1 Dec): the line named by
    `requirement_id`, else the line of the same product, else a new line: a different product never
    overwrites another one. Without a product, a single line takes the patch; with several lines the
    delivery details (country, city, port, date, Incoterm) go to every line, and anything else (a quantity,
    a spec) must name its line, so the AI asks the buyer which product it is for instead of guessing. D6b:
    the AI adds a second product only with `same_deal` (19 Dec: only the matching lid, never because the buyer
    asked); otherwise a different product is its own deal (`open_deal_for_product`)."""
    reqs = await requirements_of(session, deal.id)
    data = patch.model_dump(exclude_unset=True, exclude_none=True)
    line_id = data.pop("requirement_id", None)
    same_deal = bool(data.pop("same_deal", False))
    if (currency := data.pop("currency", None)) is not None:
        await _quote_in(session, deal, currency, actor)
    req: DealRequirement | None
    corrected = None
    if data.pop("corrects", False) and ("product_sku" in data or "product_text" in data):
        req, corrected = await _correct_product(session, deal, reqs, data, line_id)
    else:
        req = await _line_for(
            session,
            deal,
            reqs,
            data,
            line_id=line_id,
            actor=actor,
            same_deal=same_deal,
            separate_order=separate_order,
        )
    if patch.delivery_country:
        settle_zone(await contact_of(session, deal), patch.delivery_country)
    if req is None:  # delivery details for every line of a multi-product deal
        for line in reqs:
            await _apply(session, deal, line, dict(data), patch=patch, actor=actor)
        return reqs[0]
    return await _apply(session, deal, req, data, patch=patch, actor=actor, corrected=corrected)


async def _quote_in(session: AsyncSession, deal: Deal, currency: str, actor: Actor) -> None:
    """27 Dec: the buyer asked for another currency than AED and takes US dollars (or dirhams again): the
    quotation we prepare is written in it. One already with them is changed by the salesperson."""
    if deal.currency == currency:
        return
    if DealStage(deal.stage) not in (DealStage.NEW, DealStage.QUALIFIED):
        raise RuleViolation(
            "the buyer already has our quotation: another currency is a change request for the salesperson",
            reason="quote_sent",
        )
    before, deal.currency = deal.currency, currency
    await record(
        session,
        actor,
        "deal.currency",
        "deal",
        deal.id,
        before={"currency": before},
        after={"currency": currency},
        timeline=Timeline(
            "deal", f"The buyer wants the quotation in {currency}", deal.id, deal.primary_contact_id
        ),
    )


async def add_line(
    session: AsyncSession, deal: Deal, patch: RequirementPatch, actor: Actor
) -> DealRequirement:
    """4 Dec (CRUD): a staff member adds a product line; it never merges into a line of another product."""
    line = DealRequirement(id=new_id(), deal_id=deal.id, captured_by=actor.id, spec={})
    session.add(line)
    await session.flush()
    data = patch.model_dump(exclude_unset=True, exclude_none=True)
    for key in ("requirement_id", "same_deal", "corrects", "currency"):
        data.pop(key, None)
    return await _apply(session, deal, line, data, patch=patch, actor=actor)


# #370: what a line knows only because of its product (its packing, cartons and website page)
_OF_THE_PRODUCT: Final = frozenset(
    {
        "website_product",
        "erp_units",
        "units_pending",
        "carton_units",
        "carton_pcs",
        "cartons",
        "carton_plan",
        "carton_source",
    }
)


async def _correct_product(
    session: AsyncSession,
    deal: Deal,
    reqs: list[DealRequirement],
    data: dict[str, Any],
    line_id: uuid.UUID | None,
) -> tuple[DealRequirement, str | None]:
    """#370 (26 Dec, Hamthan; replaces #161): "Aluminium foil 30 cm" ... "actually 45 cm" is one enquiry.
    While no quotation was sent, the line's product is replaced on the same deal, with the same reference; the
    quantity stays (counted again in the new item's units). Returns the line and the product it had. Whether
    the buyer corrects or wants a second product is the AI's reading of the chat, never a word list (#301)."""
    named = [r for r in reqs if r.product_id is not None or r.product_text]
    line = next((r for r in reqs if r.id == line_id), None) if line_id is not None else None
    if line_id is not None and line is None:
        raise NotFound(f"requirement {line_id} is not on this deal")
    if line is None and len(named) > 1:
        raise RuleViolation(
            "this deal has several products: say which one the buyer corrects (requirement_id)",
            reason="which_line",
        )
    line = line or next(iter(named or reqs), None)
    key = await _patch_key(session, data)
    if line is None or key.same(await _line_key(session, line)):  # nothing to correct yet
        found = await _line_for(session, deal, reqs, data, line_id=line_id, actor=Actor.system("correction"))
        assert found is not None  # a product is named
        return found, None
    if DealStage(deal.stage) not in (DealStage.NEW, DealStage.QUALIFIED):  # the next stage: a quote was sent
        raise RuleViolation(
            "the buyer already has our quotation: another product is a change request for the salesperson",
            reason="quote_sent",
        )
    if (other := await _deal_with_product(session, deal, key)) is not None:
        raise RuleViolation(
            f"this product is already on the buyer's deal {other.number}: switch to it first",
            reason="other_deal",
            deal_number=other.number,
        )
    product = await session.get(Product, line.product_id) if line.product_id else None
    was = line.product_text or (product.name if product is not None else None)
    packs = (line.spec or {}).get("erp_units")  # a kg item: the packs asked for, not the old pack's kg
    if line.quantity is not None and (line.pieces_per_unit or 1) > 1:
        line.quantity = pricing.in_pieces(line.quantity, line.pieces_per_unit)
        line.pieces_per_unit, line.unit = 1, "pcs"
    line.product_id = line.product_text = None
    line.spec = {k: v for k, v in (line.spec or {}).items() if k not in _OF_THE_PRODUCT}
    if packs not in (None, "") and "quantity" not in data and "units" not in data:
        line.spec = {**line.spec, "units_pending": str(packs)}
    return line, was


_DELIVERY: Final = frozenset(
    {"delivery_country", "delivery_city", "delivery_port", "needed_by", "incoterm", "delivery_terms"}
)


_MODEL_NO: Final = re.compile(r"\d{3,}")  # a model / reference number: 8325, 83120, 750 (ml)


@dataclass(frozen=True, slots=True)
class ProductKey:
    """What identifies a product on a requirement line or in a patch, strongest first: the CRM item, the
    website product, the model numbers in its words (4 Dec: "8325 container" and "8345 container" are two
    products even when the AI calls both "aluminium container")."""

    product_id: uuid.UUID | None = None
    website: str | None = None
    numbers: frozenset[str] = frozenset()
    text: str | None = None
    words: frozenset[str] = frozenset()  # the product words without numbers: {"aluminium", "container"}

    @property
    def empty(self) -> bool:
        return self.product_id is None and self.website is None and not self.text

    def conflicts(self, other: ProductKey) -> bool:
        """True when the two keys name different products for sure."""
        if self.product_id is not None and other.product_id is not None:
            return self.product_id != other.product_id
        if self.website is not None and other.website is not None:
            return self.website != other.website
        return bool(self.numbers and other.numbers and not self.numbers & other.numbers)

    def same(self, other: ProductKey) -> bool:
        """True when the two keys name the same product: never on a conflict, never on model numbers alone
        (the 8325 lid shares 8325 with the 8325 container and is a separate line)."""
        if self.empty or other.empty or self.conflicts(other):
            return False
        if self.product_id is not None and self.product_id == other.product_id:
            return True
        if self.website is not None and self.website == other.website:
            return True
        if self.text is not None and self.text == other.text:
            return True
        # live test 5 Dec: "Aluminium Container 83120" and "83120 aluminium container" are one product (the
        # same model number, the same kind of item); "8325 lid" and "8325 container" are two
        both = self.words and other.words and (self.words <= other.words or other.words <= self.words)
        return bool(self.numbers and self.numbers == other.numbers and both)


_NOT_PRODUCT_WORDS: Final = frozenset({"the", "and", "with", "for", "pcs", "pieces", "unit", "units", "only"})


def _words(*texts: str | None) -> frozenset[str]:
    return frozenset(
        w for t in texts if t for w in re.findall(r"[a-z]{3,}", t.casefold()) if w not in _NOT_PRODUCT_WORDS
    )


def _numbers(*texts: str | None) -> frozenset[str]:
    return frozenset(n for t in texts if t for n in _MODEL_NO.findall(t))


def _fold(text: str | None) -> str | None:
    return text.strip().casefold() if text and text.strip() else None


async def _line_key(session: AsyncSession, r: DealRequirement) -> ProductKey:
    product = await session.get(Product, r.product_id) if r.product_id else None
    website = (r.spec or {}).get("website_product") or (product.cms_product_id if product else None)
    return ProductKey(
        product_id=r.product_id,
        website=str(website).lower() if website else None,
        numbers=_numbers(r.product_text, product.name if product else None),
        text=_fold(r.product_text),
        words=_words(r.product_text),
    )


async def _patch_key(session: AsyncSession, data: dict[str, Any]) -> ProductKey:
    sku, text = data.get("product_sku"), data.get("product_text")
    product, web = await _product_for(session, sku) if sku is not None else (None, None)
    website = web.cms_id if web is not None else (product.cms_product_id if product else None)
    return ProductKey(
        product_id=product.id if product else None,
        website=website.lower() if website else None,
        numbers=_numbers(text, product.name if product else None, web.ref if web else None, sku),
        text=_fold(text),
        words=_words(text),
    )


async def _deal_with_product(session: AsyncSession, deal: Deal, key: ProductKey) -> Deal | None:
    """Another open deal of the same buyer that already has this product on one of its lines."""
    others = (
        await session.execute(
            select(Deal)
            .where(
                Deal.primary_contact_id == deal.primary_contact_id,
                Deal.id != deal.id,
                Deal.stage.in_([s.value for s in OPEN_STAGES]),
                Deal.deleted_at.is_(None),
            )
            .order_by(Deal.created_at)
        )
    ).scalars()
    for other in others:
        for r in await requirements_of(session, other.id):
            if key.same(await _line_key(session, r)):
                return other
    return None


async def _has_other_open_deals(session: AsyncSession, deal: Deal) -> bool:
    found = await session.scalar(
        select(Deal.id)
        .where(
            Deal.primary_contact_id == deal.primary_contact_id,
            Deal.id != deal.id,
            Deal.stage.in_([s.value for s in OPEN_STAGES]),
            Deal.deleted_at.is_(None),
            has_product(),
        )
        .limit(1)
    )
    return found is not None


_NEW_PRODUCT: Final = (
    "a different product is its own deal: open a new deal for it (also when the buyer asks to keep it here); "
    "only the matching lid of a product on this deal stays on it"
)


async def _line_for(
    session: AsyncSession,
    deal: Deal,
    reqs: list[DealRequirement],
    data: dict[str, Any],
    *,
    line_id: uuid.UUID | None,
    actor: Actor,
    same_deal: bool = False,
    separate_order: bool = False,
) -> DealRequirement | None:
    """The line a patch is about (#115). For the AI, a product never replaces another one (4 Dec, the owner:
    "the second product must not replace the first deal's product"): a line keeps its product, a different
    product goes to its own deal, and a product already on another of the buyer's deals goes there."""
    ai = actor.type == "ai"
    names_product = data.get("product_sku") is not None or data.get("product_text") is not None
    key = await _patch_key(session, data) if names_product else ProductKey()
    if line_id is not None:
        for r in reqs:
            if r.id == line_id:
                if ai and names_product and key.conflicts(await _line_key(session, r)):
                    raise RuleViolation(_NEW_PRODUCT, reason="new_product")
                return r
        raise NotFound(f"requirement {line_id} is not on this deal")
    if names_product:
        for r in reqs:
            if key.same(await _line_key(session, r)):
                return r
        empty = [r for r in reqs if r.product_id is None and not r.product_text]
        if empty:
            return empty[0]
        # #223: a separate order of a product the buyer has on another deal is this new deal's own line
        if ai and not separate_order and (other := await _deal_with_product(session, deal, key)) is not None:
            raise RuleViolation(
                f"this product is already on the buyer's deal {other.number}: switch to it first",
                reason="other_deal",
                deal_number=other.number,
            )
        if ai and not same_deal and any(r.product_id or r.product_text for r in reqs):
            raise RuleViolation(_NEW_PRODUCT, reason="new_product")  # #115 (D6b): one deal per product
    elif len(reqs) > 1:
        if set(data) <= _DELIVERY:
            return None
        raise RuleViolation(
            "this deal has several products: say which product this is for (requirement_id)",
            reason="which_line",
        )
    elif reqs:
        if ai and not set(data) <= _DELIVERY and await _has_other_open_deals(session, deal):
            # 4 Dec: a buyer with several open deals said "make it 3,000" about their FIRST product while
            # the chat was on the second one; the quantity replaced the second product's. With several
            # deals the AI names the line, so a quantity can only land on the product it is about.
            raise RuleViolation(
                "this buyer has several open deals: save it with this line's requirement_id if it is about "
                f"{line_text(reqs[0])}, or switch_deal first if it is about another deal's product",
                reason="which_line",
                requirement_id=str(reqs[0].id),
            )
        return reqs[0]
    line = DealRequirement(id=new_id(), deal_id=deal.id, captured_by=actor.id, spec={})
    session.add(line)
    return line


async def _apply(
    session: AsyncSession,
    deal: Deal,
    req: DealRequirement,
    data: dict[str, Any],
    *,
    patch: RequirementPatch,
    actor: Actor,
    corrected: str | None = None,
) -> DealRequirement:
    before = _req_snapshot(req)
    counted = (req.quantity, req.pieces_per_unit or 1)
    if (day := data.get("needed_by")) is not None and day != req.needed_by:
        await _refuse_past_date(session, deal, day)
    held_pieces: Decimal | None = None
    if (sku := data.pop("product_sku", None)) is not None:
        product, website = await _product_for(session, sku)
        if product is not None:
            if product.id != req.product_id and req.quantity is not None and _in_pcs(req):
                # #362: the quantity the line held, in pieces, counted again in the new item's units
                held_pieces = pricing.in_pieces(req.quantity, req.pieces_per_unit or 1)
            req.product_id = product.id
            req.unit = product.unit
            if not req.product_text:  # live check, 27 Dec: "a product x 12 units" in the buyer's own list
                data.setdefault("product_text", product.name)
        # D61 (live test 20 Nov): the AI knows the website product (ac-8325) or the buyer's reference
        # (8325), not the generated ERP code; with several packings the salesperson (or product_variants)
        # picks one. Refusing it made the AI tell the buyer "8325 is not in our system" while it was on
        # their screen. An unknown code only fills an empty description, never replaces one.
        elif website is not None:
            data.setdefault(
                "product_text", f"{website.name} ({website.ref})" if website.ref else website.name
            )
            req.spec = {**req.spec, "website_product": website.cms_id}
        else:
            await _refuse_not_for_sale(session, sku, actor)
            if not req.product_text:
                data.setdefault("product_text", sku)
    if (spec := data.pop("spec", None)) is not None:
        req.spec = {**req.spec, **spec}
    if (country := data.pop("delivery_country", None)) is not None:
        req.delivery_country = country.upper()
    waiting = _still_waiting(req.spec or {}, data)  # a figure that waits for the item to be known
    req.spec = {k: v for k, v in (req.spec or {}).items() if k not in _WAITING}
    if req.product_id is None:
        req.spec = {**req.spec, **waiting}
    elif (units := waiting.get("units_pending")) is not None:  # the item is matched now
        data["units"] = Decimal(str(units))
    elif (cartons := waiting.get("cartons_pending")) is not None:
        data["quantity"], data["unit"] = Decimal(str(cartons)), "carton"  # #372
    elif held_pieces is not None and "quantity" not in data and "units" not in data:
        data["quantity"], data["unit"] = held_pieces, "pcs"
    if "quantity" in data or "unit" in data or "units" in data:
        await _in_units(session, req, data)
    for key, value in data.items():
        setattr(req, key, value)
    if (req.quantity, req.pieces_per_unit or 1) != counted:
        await _recount_cartons(session, req)
    req.captured_by = actor.id
    await session.flush()
    await record(
        session,
        actor,
        "deal.requirement_updated",
        "deal_requirement",
        req.id,
        before=before,
        after=_req_snapshot(req),
        timeline=Timeline(
            "requirement",
            "Requirement updated: " + ", ".join(sorted(patch.model_fields_set))
            if corrected is None
            else f"The buyer corrected the product: {line_text(req)} instead of {corrected}",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return req


_WAITING: Final = ("units_pending", "cartons_pending")


def _still_waiting(spec: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """#372: "3 units" or "3 cartons" waits on the line until the item is known, then it is counted. The
    buyer's newer figure replaces it ("no, 10,000 pieces": before, the 3 units came back as soon as the item
    was matched). Another word for the same figure keeps it waiting in that word ("I mean cartons"), except
    pieces and kg: those need no item, so the figure is counted now (`data`)."""
    figure = next((spec[k] for k in _WAITING if spec.get(k) is not None), None)
    if figure is None or "quantity" in data or "units" in data:
        return {}
    said = data.get("unit")
    if not said:
        return {k: spec[k] for k in _WAITING if spec.get(k) is not None}
    base = catalogue.unit_of(said)
    if base in ("pcs", "kg") and catalogue.pack_size(said) <= 1:
        data["quantity"] = Decimal(str(figure))
        return {}
    return {"cartons_pending" if base == "carton" else "units_pending": figure}


async def take_quoted_quantity(
    session: AsyncSession,
    deal: Deal,
    req: DealRequirement,
    *,
    quantity: Decimal,
    pieces_per_unit: int,
    unit: str,
    actor: Actor,
) -> None:
    """#368 (27 Dec): the enquiry's line says what the quotation says for it, after the salesperson edited the
    quantity, the buyer confirmed another one or traded it in the negotiation. `quantity` counts units of
    `pieces_per_unit` pieces as quoted; the line keeps the same pieces in the item's units of today (120 units
    of 500 are 60 units of 1,000 after the pack was corrected, never 120)."""
    product = await session.get(Product, req.product_id) if req.product_id else None
    per = (
        pricing.pieces_per_unit_of(product.carton_qty) if product is not None else (req.pieces_per_unit or 1)
    )
    held = pricing.quantity_in_unit(quantity, pieces_per_unit, per)
    spec = {k: v for k, v in (req.spec or {}).items() if k not in (*_WAITING, "erp_units")}
    size = catalogue.pack_size(product.erp_packing) if product is not None and per == 1 else Decimal(1)
    if "erp_units" in (req.spec or {}) and size > 1 and held % size == 0:  # a kg pack: "4 rolls (100 kg)"
        spec["erp_units"] = format((held / size).normalize(), "f")
    if (held, per) == (req.quantity, req.pieces_per_unit or 1) and spec == (req.spec or {}):
        return
    before = _req_snapshot(req)
    req.quantity, req.pieces_per_unit, req.spec = held, per, spec
    req.unit = product.unit if product is not None else unit
    await _recount_cartons(session, req)
    req.captured_by = actor.id
    await session.flush()
    await record(
        session,
        actor,
        "deal.requirement_updated",
        "deal_requirement",
        req.id,
        before=before,
        after=_req_snapshot(req),
        timeline=Timeline(
            "requirement",
            f"Quantity as on the quotation: {line_text(req)}",
            deal.id,
            deal.primary_contact_id,
        ),
    )


async def _refuse_past_date(session: AsyncSession, deal: Deal, day: date) -> None:
    """#373 (26 Dec): a delivery date that has passed is never saved, whoever types it (a buyer asked for
    "1 January 2025" in December 2026). Today is the buyer's day or Dubai's, whichever is earlier."""
    contact = await contact_of(session, deal)
    now = datetime.now(UTC)
    today = min(now.astimezone(ZoneInfo(z)).date() for z in {contact.timezone or DEFAULT_ZONE, DEFAULT_ZONE})
    if day < today:
        raise RuleViolation(
            f"{day.day} {day:%B %Y} has already passed: give a delivery date from {today.day} {today:%B %Y}",
            reason="past_date",
            field="needed_by",
        )


def _units_of_cartons(product: Product, cartons: Decimal, per: int) -> Decimal:
    """#372 (26 Dec): "2.5 cartons" of an item sold in units or pieces, by the item's own shipping carton; a
    carton was read as one unit before. 422 `carton_unknown` when the item has none on file."""
    if catalogue.unit_of(product.unit) == "carton":  # sold by the carton: cartons are its units
        return cartons
    size = Decimal(per) if per > 1 else catalogue.pack_size(product.erp_packing)
    held = _product_carton(product, size)
    if held is None:
        raise RuleViolation(
            "we have no carton size for this item: give the quantity in its units or in pieces",
            reason="carton_unknown",
            field="quantity",
            unit=catalogue.unit_of(product.unit),  # what the buyer is asked instead: units, or rolls / kg
            pieces_per_unit=per,
        )
    return cartons * held


async def _in_units(session: AsyncSession, req: DealRequirement, data: dict[str, Any]) -> None:
    """#362 (26 Dec, Hamthan: "a standard: all places use units instead of pieces"; before it 4 Dec): an
    item sold in packs (its "Pieces per unit", ERP `1*1000 PCS` = one unit of 1,000 pieces) is counted in
    units. The line keeps the units the buyer asked for (`quantity`) and the pieces in one unit
    (`pieces_per_unit`), so pricing, the quote and the negotiation all count the same units; the pieces are
    only worked out beside them. An item sold loose keeps pieces or kg (`pieces_per_unit` 1); a kg pack
    (`1*25 KG`) is still multiplied out to kg, with the packs asked for in `spec.erp_units`.

    * `units` (the AI's field): that many of the item's units (kept pending until the item is matched);
    * `quantity` with a pack as the unit ("3", "1 x 1000 pcs"): 3 units of that pack;
    * `quantity` in pcs on an item sold in units: the whole units that hold them, rounded up (6,000 pcs = 6
      units of 1,000; 6,500 pcs = 7 units), except the units number written again with "pcs" (live test
      5 Dec: the AI re-saved "6" after 6 units), which changes nothing;
    * `quantity` in cartons: the units those cartons hold (`_units_of_cartons`), never one unit a carton;
    * `quantity` in pcs / kg on an item sold loose: as written;
    * `quantity` with "units" or no unit word, on an item sold in units: units."""
    product = await session.get(Product, req.product_id) if req.product_id else None
    per = pricing.pieces_per_unit_of(product.carton_qty) if product is not None else 1
    # a kg pack (or an ERP pack with no pieces per unit set) is still multiplied out to kg / pieces
    size = catalogue.pack_size(product.erp_packing) if product is not None and per == 1 else Decimal(1)
    units = data.pop("units", None)
    written = data.pop("unit", None)
    base = catalogue.unit_of(written) if written else None
    if units is None and written and (pack := catalogue.pack_size(written)) > 1 and "quantity" in data:
        packs = Decimal(data["quantity"])  # "3" of "1 x 1000 pcs"
        whole = int(pack) if base != "kg" and pack == pack.to_integral_value() else 0
        if product is not None and per > 1 and whole:
            _set_units(req, data, pricing.quantity_in_unit(packs, whole, per), per, product.unit)
        elif product is None and whole:  # in units of that pack until the item is matched
            _set_units(req, data, packs, whole, base or "pcs")
        else:
            data["quantity"], data["unit"], data["pieces_per_unit"] = packs * pack, base or "pcs", 1
            req.spec = {**req.spec, "erp_units": format(packs.normalize(), "f")}
        return
    if units is None and data.get("quantity") is not None and base in ("pcs", "kg"):
        asked = Decimal(data["quantity"])
        if product is not None and per > 1 and base == "pcs":
            if (req.pieces_per_unit or 1) == per and req.quantity == asked:
                data.pop("quantity")  # the units number written again as pieces: nothing changes
                return
            _set_units(req, data, pricing.quantity_in_unit(asked, 1, per), per, product.unit)
            return
        held = req.spec.get("erp_units")
        same = held is not None and Decimal(str(held)) == asked
        if same and req.quantity is not None and req.quantity == Decimal(str(held)) * size and size > 1:
            data.pop("quantity")  # the packs number written again as kg: nothing changes
            return
    if units is None and data.get("quantity") is not None and base == "carton":
        if product is None:  # as the buyer said it; counted once the item is matched
            req.spec = {**req.spec, "cartons_pending": str(data["quantity"])}
            data["unit"], data["pieces_per_unit"] = written, 1
            return
        units = _units_of_cartons(product, Decimal(data["quantity"]), per)
    if units is None and data.get("quantity") is not None and base not in ("pcs", "kg"):
        units = Decimal(data["quantity"])  # "units" or no unit word: the item's units
    if units is not None:
        units = Decimal(units)
        if product is None:  # converted once the item is matched
            req.spec = {**req.spec, "units_pending": format(units.normalize(), "f")}
            data["quantity"], data["unit"], data["pieces_per_unit"] = units, written or "units", 1
            return
        if per > 1:
            _set_units(req, data, pricing.whole_units(units, per), per, product.unit)
            return
        data["quantity"], data["unit"], data["pieces_per_unit"] = units * size, product.unit, 1
        req.spec = {**req.spec, "erp_units": format(units.normalize(), "f")} if size > 1 else req.spec
        return
    if written is not None:  # pieces or kg as written (the buyer's own word on an unmatched line)
        data["unit"] = (base or written) if product is not None else written
    if data.get("quantity") is not None:
        data["pieces_per_unit"] = 1
        if product is not None:
            req.spec = {k: v for k, v in req.spec.items() if k != "erp_units"}


def _set_units(req: DealRequirement, data: dict[str, Any], units: Decimal, per: int, unit: str) -> None:
    """#362: the line in whole units of `per` pieces; the CRM's older units keys go (the line says it)."""
    data["quantity"], data["unit"], data["pieces_per_unit"] = units, unit, per
    req.spec = {k: v for k, v in req.spec.items() if k not in ("erp_units", "units_pending")}


def _in_pcs(req: DealRequirement) -> bool:
    """The line's quantity is a count of pieces (loose, or units of a pack), not kg or the buyer's own
    word: only such a quantity is counted again when the item changes."""
    return (req.pieces_per_unit or 1) > 1 or catalogue.unit_of(req.unit) == "pcs"


def _units_to_pack(
    req: DealRequirement, quantity: Decimal, product: Product | None
) -> tuple[Decimal, Decimal]:
    """What goes into the shipping cartons: (pieces or kg in one unit, units). #362: a line in units says
    them; a line in kg says the packs the buyer asked for, or they are worked out."""
    if (req.pieces_per_unit or 1) > 1:
        return Decimal(req.pieces_per_unit), quantity
    size = catalogue.pack_size(product.erp_packing) if product is not None else Decimal(1)
    held = (req.spec or {}).get("erp_units")
    return size, Decimal(str(held)) if held not in (None, "") else quantity / size


def _whole_cartons(units: Decimal, per: Decimal) -> int:
    return int((units / per).to_integral_value(rounding=ROUND_CEILING))


_CARTON_PLAN: Final = frozenset({"carton_units", "carton_pcs", "cartons", "carton_plan", "carton_source"})


async def _recount_cartons(session: AsyncSession, req: DealRequirement) -> None:
    """#284 (27 Dec): the quantity changed, so the cartons are counted again with the same carton (500 units
    in 25 cartons became 600 units, still "in 25 cartons"). The carton stays the one that was agreed: its
    pieces do not change when the item's units do. A carton that holds no whole unit now is asked again."""
    spec = req.spec or {}
    if spec.get("cartons") is None or req.quantity is None:
        return
    product = await session.get(Product, req.product_id) if req.product_id else None
    size, units = _units_to_pack(req, req.quantity, product)
    per = Decimal(str(spec["carton_units"]))
    if (req.pieces_per_unit or 1) > 1 and (pcs := spec.get("carton_pcs")):
        in_todays_units = Decimal(str(pcs)) / size
        if in_todays_units != per and in_todays_units % 1 != 0:
            req.spec = {k: v for k, v in spec.items() if k not in _CARTON_PLAN}
            return
        per = in_todays_units
    req.spec = {
        **spec,
        "carton_units": format(per.normalize(), "f"),
        "cartons": _whole_cartons(units, per),
    }


async def plan_cartons(
    session: AsyncSession,
    deal: Deal,
    requirement_id: uuid.UUID,
    units_per_carton: Decimal | None,
    *,
    confirmed: bool,
    source: Literal["ai_suggestion", "buyer", "staff"],
    actor: Actor,
) -> dict[str, Any] | None:
    """4 Dec (the owner) and #284 (16 Dec, Hamthan): once the units are agreed, the goods are packed in
    shipping cartons. The carton size is how many of the item's units fit in one carton (20 units a carton:
    500 units = 25 cartons; for an item sold by the piece a unit is one piece): the buyer's or the
    salesperson's choice, else the product's own (`units_per_carton`, from the product workbook or the
    product screen), else the AI's suggestion. The backend counts whole cartons (rounded up) and keeps the
    plan on the line for the salesperson. None when no carton size is known yet (the AI then suggests one)."""
    reqs = await requirements_of(session, deal.id)
    req = next((r for r in reqs if r.id == requirement_id), None)
    if req is None:
        raise NotFound(f"requirement {requirement_id} is not on this deal")
    if req.quantity is None:
        raise RuleViolation("the quantity is not known yet: agree the units first", reason="no_quantity")
    product = await session.get(Product, req.product_id) if req.product_id else None
    size, units = _units_to_pack(req, req.quantity, product)
    per: Decimal | None = Decimal(units_per_carton) if units_per_carton else _product_carton(product, size)
    src: str = source if units_per_carton else "product"
    if not per:
        return None
    if per <= 0:
        raise RuleViolation("units per carton must be more than 0", reason="carton_size")
    cartons = _whole_cartons(units, per)
    pieces_per_carton = int(per * size)
    status = "confirmed" if confirmed else "suggested"
    before = _req_snapshot(req)
    req.spec = {
        **req.spec,
        "carton_units": format(per.normalize(), "f"),  # "30", never "3E+1"
        "carton_pcs": pieces_per_carton,
        "cartons": cartons,
        "carton_plan": status,
        "carton_source": src,
    }
    await session.flush()
    await record(
        session,
        actor,
        "deal.cartons_planned",
        "deal_requirement",
        req.id,
        before=before,
        after={"carton_units": per, "cartons": cartons, "status": status, "source": src},
        timeline=Timeline(
            "requirement",
            f"Shipping cartons {status}: {cartons:,} cartons of {per.normalize():,f} units for "
            f"{line_text(req)}",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return {
        "pieces": quantity_in_pieces(req)[0],
        "pieces_per_carton": pieces_per_carton,
        "cartons": cartons,
        "source": src,
        "status": status,
        "units": units,
        "units_per_carton": per,
    }


def _product_carton(product: Product | None, size: Decimal) -> Decimal | None:
    """#284: the product's own carton size in units: `units_per_carton`, else the older pieces-per-carton
    figure of its specification when it is a whole number of units."""
    if product is None:
        return None
    if product.units_per_carton:
        return Decimal(product.units_per_carton)
    pcs = (product.spec or {}).get("shipping_carton_pcs")
    if not pcs:
        return None
    per = Decimal(str(pcs)) / size
    return per if per == per.to_integral_value() and per > 0 else None


async def _refuse_not_for_sale(session: AsyncSession, code: str, actor: Actor) -> None:
    """27 Dec: `30CMINNER-01-ALFAS-PIECES`, a packing part of the ERP list, was offered to a buyer, and a code
    staff typed that nothing answers to became a line nobody could quote ("not matched"). An item we do not
    sell is refused for everyone, an unknown code for staff (a buyer's own word for a product is kept)."""
    known = await session.scalar(select(Product.name).where(func.upper(Product.sku) == code.strip().upper()))
    if known is not None:
        raise RuleViolation(
            f"{code} ({known}) is not for sale: choose an item that is on sale, or switch it on under "
            "Catalogue > Products",
            reason="not_for_sale",
            fields=["product_sku"],
        )
    if actor.type == "user":
        raise RuleViolation(
            f"there is no item {code} in the catalogue: pick the item from the list, or describe the product "
            "in words",
            reason="unknown_item",
            fields=["product_sku"],
        )


async def _product_for(session: AsyncSession, code: str) -> tuple[Product | None, WebsiteProduct | None]:
    """The CRM product for what the AI or the buyer called it: the CRM code itself, else the one sellable ERP
    item of the website product named by its id or its reference (D61). (None, website product) when that
    product has several packings or none yet."""
    exact = select(Product).where(
        Product.sku == code, Product.is_active, Product.sellable, Product.deleted_at.is_(None)
    )
    if (product := (await session.execute(exact)).scalar_one_or_none()) is not None:
        return product, None
    key = code.strip().lower()
    web = (
        (
            await session.execute(
                select(WebsiteProduct)
                .where(or_(func.lower(WebsiteProduct.cms_id) == key, func.lower(WebsiteProduct.ref) == key))
                .order_by(WebsiteProduct.range.desc(), WebsiteProduct.cms_id)  # trade before the retail pack
            )
        )
        .scalars()
        .first()
    )
    if web is None:
        return None, None
    variants = (
        (
            await session.execute(
                select(Product).where(
                    func.lower(Product.cms_product_id) == web.cms_id.lower(),
                    Product.sellable,
                    Product.is_active,
                )
            )
        )
        .scalars()
        .all()
    )
    if len(variants) == 1:
        return variants[0], web
    # #109: one item in several brands (ARF and NJM of the same PartNo and Unit) is still one item: Arifa's
    # own stands for it and the quote picks the brand by stock
    return await catalogue.one_item(session, variants), web


def _req_snapshot(r: DealRequirement) -> dict[str, object]:
    return {
        "product_id": r.product_id,
        "product_text": r.product_text,
        "quantity": r.quantity,
        "pieces_per_unit": r.pieces_per_unit,
        "delivery_country": r.delivery_country,
        "needed_by": r.needed_by,
        "delivery_terms": r.delivery_terms,
    }


async def patch_contact(session: AsyncSession, deal: Deal, patch: ContactPatch, actor: Actor) -> Contact:
    """Capture buyer details. When a typed phone or email already belongs to another contact, the deal moves
    to that contact: one match is enough (26 Dec, Hamthan, #366: "one match is enough", so a returning buyer
    finds their earlier enquiries again). `BOTH_DETAILS_MUST_MATCH` brings back the 18 Nov rule (phone AND
    email) in v2, with the guard he deferred to v2.

    Never linked (the salesperson gets a note and merges by hand): the phone and the email belong to two
    different buyers, or this buyer proved another phone or email of their own (they write from it). The
    existing contact is never overwritten: only its empty fields are filled. #380: a WhatsApp number beside
    the phone is one more detail of theirs; the first name they gave stays on record."""
    contact = await contact_of(session, deal)
    phone, email = _typed(patch.phone, "phone"), _typed(patch.email, "email")
    whatsapp = _typed(patch.whatsapp, "phone")
    taken: dict[str, Contact] = {}
    typed: tuple[tuple[str, IdentityKind, str | None], ...] = (
        ("phone", "phone", phone),
        (_WHATSAPP, "phone", whatsapp),
        ("email", "email", email),
    )
    for label, kind, value in typed:
        other = await find_contact(session, kind, value) if value else None
        if other is not None and other.id != contact.id:
            taken[label] = other
    known_only = False  # merged into an existing buyer: fill blanks, never overwrite
    if taken:
        target = taken.get("phone") or taken.get(_WHATSAPP) or taken["email"]
        if _same_buyer(contact, target, taken, phone, email):
            contact, known_only = await _merge_into(session, deal, contact, target, actor), True
            identity.recognised(contact, _typed_kinds(contact, phone, email, patch.name))
        else:
            await _note_possible_match(session, deal, stub=contact, existing=target, taken=taken, actor=actor)
            phone = None if "phone" in taken else phone  # never copied onto a second contact
            whatsapp = None if _WHATSAPP in taken else whatsapp
            email = None if "email" in taken else email
    identity.typed_again(contact, _typed_kinds(contact, phone, email, patch.name))
    before = _contact_facts(contact)
    if phone and not (known_only and contact.phone_e164):
        contact.phone_e164 = phone
        if contact.source == "whatsapp" and contact.whatsapp_e164 is None:
            contact.whatsapp_e164 = phone
    if whatsapp and not (contact.whatsapp_e164 and (known_only or contact.phone_status == "verified")):
        contact.whatsapp_e164 = whatsapp  # never instead of the number they write to us from
    if email and not (known_only and contact.email):
        contact.email = email
    if phone and patch.timezone is None:
        settle_zone(contact)  # SRS §23 scenario 9: a +966 number means Riyadh hours
    if patch.name is not None and not (known_only and contact.full_name):
        if _takes_name(contact, patch.name, corrected=bool(patch.name_corrected)):
            contact.full_name = patch.name
        else:
            await _note_typed_name(session, deal, contact, patch.name, actor)
    for attr, key in (
        ("preferred_channel", "preferred_channel"),
        ("language", "language"),
        ("timezone", "timezone"),
    ):
        if (value := getattr(patch, key)) is not None:
            setattr(contact, attr, value)
    if patch.company and not (known_only and contact.company_id):
        await _set_company(session, deal, contact, patch.company)
    elif known_only:
        deal.company_id = deal.company_id or contact.company_id
    await session.flush()
    _record_opt_ins(session, contact, patch)
    after = _contact_facts(contact)
    if after == before and not (patch.whatsapp_opt_in or patch.email_opt_in or patch.company):
        # WP-H2 (15 Dec): the AI saves every detail together each time; nothing new is no state change, and
        # one chat left nine "Contact details captured" lines on the deal
        log.debug("contact.unchanged", deal_ref=str(deal.id))
        return contact
    renamed = before["name"] and before["name"] != after["name"]
    await record(
        session,
        actor,
        "contact.updated",
        "contact",
        contact.id,
        before=before,
        after=after,
        timeline=Timeline(
            "contact",
            "Contact details captured"
            + (f": the name is now {after['name']} (before: {before['name']})" if renamed else ""),
            deal.id,
            contact.id,
        ),
    )
    return contact


def _typed_kinds(contact: Contact, phone: str | None, email: str | None, name: str | None) -> set[str]:
    """Which of the saved buyer's own details the visitor typed, value for value."""
    kinds: set[str] = set()
    if phone and phone in (contact.phone_e164, contact.whatsapp_e164):
        kinds.add("phone")
    if email and email.lower() == (contact.email or "").lower():
        kinds.add("email")
    if name and name.strip().casefold() == (contact.full_name or "").strip().casefold():
        kinds.add("name")
    return kinds


def _name_words(name: str) -> set[str]:
    return set(name.casefold().replace(".", " ").split())


def _other_name(on_record: str | None, typed: str | None) -> bool:
    """Another name than the one on record; the same one written shorter ("Robert", Robert Smith) is not."""
    return bool(on_record and typed and typed.strip()) and not _name_words(typed or "") <= _name_words(
        on_record or ""
    )


def _takes_name(contact: Contact, typed: str, *, corrected: bool) -> bool:
    """#380 (26 Dec, Hamthan): the first name the buyer gave stays on record. "Robert", then "I'm Ali from ABC
    Trading" in the same chat, renamed the buyer without a word. It changes when the buyer says the one we
    have is wrong, for the same name written more fully or one letter better, and when we only read the first
    one from the email address (#185)."""
    now = contact.full_name
    if not now or corrected:
        return True
    if contact.email and name_from_email_address(contact.email) == now:
        return True
    if not _other_name(now, typed):
        return False
    close = len(now) >= _SPELLING_FROM and distance(now.casefold(), typed.strip().casefold()) <= 1
    return close or _name_words(now) <= _name_words(typed)


def _typed(value: str | None, kind: Literal["phone", "email"]) -> str | None:
    """#231 (16 Dec): a typed phone or email as stored; a bad one is refused with reason `invalid` and a
    plain message saying how to write it (it used to be the normaliser's own words, with no reason)."""
    return normalised(kind, value) if value else None


def _contact_facts(contact: Contact) -> dict[str, str | None]:
    return {
        "name": contact.full_name,
        "phone": contact.phone_e164,
        "whatsapp": contact.whatsapp_e164,
        "email": contact.email,
        "preferred_channel": contact.preferred_channel,
        "language": contact.language,
        "timezone": contact.timezone,
    }


DEFAULT_CONSENT_WORDING: Final = {
    "whatsapp": "I agree that Arifa Pack may send my quotation and follow-ups on WhatsApp.",
    "email": "I agree that Arifa Pack may send my quotation and follow-ups by email.",
}


def _record_opt_ins(session: AsyncSession, contact: Contact, patch: ContactPatch) -> None:
    """D59 (SRS §8, §22): the buyer said yes to WhatsApp and / or email; keep the words they saw and when.
    Only a yes is recorded here: a stop is an opt-out (`contacts.consent`), and a yes never lifts a stop that
    the suppression list holds (the AI may add a stop, never remove one)."""
    for channel, agreed in (("whatsapp", patch.whatsapp_opt_in), ("email", patch.email_opt_in)):
        if not agreed:
            continue
        session.add(
            Consent(
                contact_id=contact.id,
                channel=channel,
                status="granted",
                wording=(patch.consent_wording or DEFAULT_CONSENT_WORDING[channel])[:2000],
                evidence={"source": "buyer", "via": patch.consent_via or "unknown"},
                captured_via=patch.consent_via or "manual",
            )
        )


BOTH_DETAILS_MUST_MATCH: Final = False  # v2 (#366): True needs the phone AND the email to match
_WHATSAPP: Final = "WhatsApp number"  # #380: how a note names it
_SPELLING_FROM: Final = 5  # letters: "Mohamed" and "Mohammed" are one name, "Ali" and "Ala" two


def _same_buyer(
    contact: Contact, target: Contact, taken: dict[str, Contact], phone: str | None, email: str | None
) -> bool:
    """Is the buyer who typed these details the saved buyer `target`? See `patch_contact`."""
    if len({c.id for c in taken.values()}) > 1:
        return False
    if BOTH_DETAILS_MUST_MATCH:
        claim_phone = phone or contact.phone_e164 or contact.whatsapp_e164
        claim_email = email or contact.email
        same_email = bool(claim_email) and (target.email or "").lower() == (claim_email or "").lower()
        return same_email and claim_phone in (target.phone_e164, target.whatsapp_e164)
    own_phone = (contact.whatsapp_e164 or contact.phone_e164) if contact.phone_status == "verified" else None
    if own_phone and target.phone_e164 and own_phone not in (target.phone_e164, target.whatsapp_e164):
        return False  # they write from another number than the saved buyer's
    own_email = contact.email if contact.source == "email" else None
    return not (own_email and target.email and own_email.lower() != target.email.lower())


async def contact_outcome(
    session: AsyncSession, deal: Deal, contact: Contact, patch: ContactPatch, *, moved: bool, actor: Actor
) -> ContactOutcome:
    """#175 / #181 / #188 / #297 (15-16 Dec): what became of the phone and email the buyer typed, so the AI
    says the right thing, never whose they are. A detail that stays another buyer's leaves the other one as
    this buyer's main channel (#181); both other buyers': the deal's salesperson's work phone and email for
    the AI to give (#300). #241: a recognised saved buyer (`moved`) keeps their record; a different name,
    phone or email typed in the chat goes to the salesperson as a note, and the quotation goes to the detail
    that is theirs and that they typed here (#366)."""
    try:
        phone = normalise_phone(patch.phone) if patch.phone else None
        email = normalise_email(patch.email) if patch.email else None
    except ValueError:
        return ContactOutcome()
    held = {contact.phone_e164, contact.whatsapp_e164}
    p_state: Literal["saved", "registered", "none"] = (
        "none" if phone is None else ("saved" if phone in held else "registered")
    )
    e_state: Literal["saved", "registered", "none"] = (
        "none" if email is None else ("saved" if email == contact.email else "registered")
    )
    if moved:
        await _note_typed_name(session, deal, contact, patch.name, actor)
        if "registered" in (p_state, e_state):  # #366: the saved buyer has another one: staff check it
            kind = "phone" if p_state == "registered" else "email"
            await add_note(session, deal, "contact", _OTHER_DETAIL_NOTE.format(kind=kind), actor)
    if (
        p_state == "registered"
        and e_state == "saved"
        and (moved or contact.preferred_channel in (None, "whatsapp", "phone"))
    ):
        contact.preferred_channel = "email"  # #181: the detail that is not registered is the main channel
    elif (
        e_state == "registered"
        and p_state == "saved"
        and (moved or contact.preferred_channel in (None, "email"))
    ):
        contact.preferred_channel = "whatsapp"
    if p_state == e_state == "registered":  # #297 / #300
        owner = await session.get(User, deal.owner_user_id) if deal.owner_user_id else None
        return ContactOutcome(
            phone=p_state,
            email=e_state,
            salesperson_phone=owner.phone_e164 if owner else None,
            salesperson_email=owner.email if owner else None,
        )
    await session.flush()
    kept = _other_name(contact.full_name, patch.name)
    return ContactOutcome(phone=p_state, email=e_state, known_buyer=moved, name_kept=kept)


_OTHER_DETAIL_NOTE: Final = (
    "This buyer was recognised from their earlier enquiries, but they typed another {kind} in this chat than "
    "the saved one (it is in the chat). The saved one was kept: check with the buyer which is right."
)


async def _note_typed_name(
    session: AsyncSession, deal: Deal, contact: Contact, typed: str | None, actor: Actor
) -> None:
    """#241 (16 Dec): the saved buyer stays; the name typed in this chat, when it differs, is a note for the
    salesperson. #380 (26 Dec): the same for a second name in one chat. Written once per name: the AI saves
    every detail together each time."""
    if typed is None or not _other_name(contact.full_name, typed):
        return
    summary = (
        f"The buyer gave another name in this chat: {typed.strip()[:200]}. {contact.full_name} stays on "
        "record: check with them which is right."
    )
    known = exists().where(TimelineEvent.deal_id == deal.id, TimelineEvent.summary == summary)
    if await session.scalar(select(known)):
        return
    await record(
        session,
        actor,
        "contact.typed_name",
        "contact",
        contact.id,
        after={"typed_name": typed.strip()[:200]},
        timeline=Timeline("note", summary, deal.id, contact.id),
    )


async def _note_possible_match(
    session: AsyncSession,
    deal: Deal,
    *,
    stub: Contact,
    existing: Contact,
    taken: dict[str, Contact],
    actor: Actor,
) -> None:
    """A partial match is never linked automatically; the salesperson decides (the buyer is not told).
    WP-H2 (live website test, 15 Dec): the note said "gave the email and phone of an existing contact
    (Zaab), but not both" when the phone was Zaab's and the email another contact's, and it was written
    again on every save of the same details (ten times in one chat). It now says which detail belongs to
    whom, that those details are not on this deal, and it is written once per deal."""
    owners = " and ".join(
        f"the {kind} belongs to {other.full_name or 'a contact with no name'}"
        for kind, other in sorted(taken.items())
    )
    which = " and ".join(sorted(taken))
    summary = (
        f"NOT linked: {owners}. The details point to different buyers, so the {which} is not saved on this "
        "deal and the quotation cannot go there yet. Check with the buyer and merge by hand if it is the "
        "same person."
    )
    already = await session.scalar(
        select(
            exists().where(
                TimelineEvent.deal_id == deal.id,
                TimelineEvent.kind == "contact_match",
                TimelineEvent.summary == summary,
            )
        )
    )
    if already:
        log.info("contact.possible_match_known", deal_ref=str(deal.id), matched=which)
        return
    await record(
        session,
        actor,
        "contact.possible_match",
        "contact",
        stub.id,
        after={
            "existing_contact_id": existing.id,
            "matched": sorted(taken),
            "owners": {kind: str(other.id) for kind, other in taken.items()},
        },
        timeline=Timeline("contact_match", summary, deal.id, stub.id),
    )


async def _merge_into(
    session: AsyncSession, deal: Deal, stub: Contact, existing: Contact, actor: Actor
) -> Contact:
    existing.full_name = existing.full_name or stub.full_name
    # 4 Dec: the visit goes with the buyer. Before, a returning buyer whose contact already had an (old)
    # visit kept the stub on THIS visit, so their next website message found the empty stub and opened a new
    # empty deal. The latest visit wins (an older visit's session has ended).
    if stub.visitor_ref is not None:
        existing.visitor_ref, stub.visitor_ref = stub.visitor_ref, None
    existing.company_id = existing.company_id or stub.company_id
    await _move_details(session, stub, existing)
    await move_telegram_chats(session, stub, existing)
    await _move_deals(session, stub, existing)
    deal.primary_contact_id = existing.id
    deal.company_id = deal.company_id or existing.company_id
    await record(
        session,
        actor,
        "contact.merged",
        "contact",
        existing.id,
        before={"contact_id": stub.id},
        after={"contact_id": existing.id},
        timeline=Timeline("contact_merged", "Buyer matched an existing contact", deal.id, existing.id),
    )
    return existing


async def _move_deals(session: AsyncSession, stub: Contact, existing: Contact) -> None:
    """Every enquiry of the visit goes with the buyer, not only the one of this message: a buyer who named
    three products has three deals (#371), and those left on the empty stub could reach nobody."""
    stmt = (
        select(Deal)
        .where(Deal.primary_contact_id == stub.id, Deal.deleted_at.is_(None))
        .order_by(Deal.id)
        .with_for_update()
    )
    for moved in (await session.execute(stmt)).scalars():
        moved.primary_contact_id = existing.id
        moved.company_id = moved.company_id or existing.company_id


async def link_whatsapp(session: AsyncSession, deal: Deal, phone: str, actor: Actor) -> ChannelLink:
    """#165 (16 Dec): the website buyer tapped the wa.me link and sent its message (a signed reference only
    the website chat gave) from this number, which proves it is theirs. The number joins the deal's buyer as a
    verified WhatsApp; when it is already a saved buyer's, the website buyer IS that buyer, so the deal moves
    to them (the same move as a phone AND an email matching, D-4).

    19 Dec (Hamthan: "one phone, one chat"): a website buyer who already has another WhatsApp number keeps
    it. The link was opened from a second number (forwarded, or another person on the same website chat), so
    that number goes on as its own buyer, and the deal gets a note for staff (`link_used`)."""
    number = normalise_phone(phone)
    contact = await contact_of(session, deal)
    if contact.whatsapp_e164 is not None and contact.whatsapp_e164 != number:
        log.info("deal.whatsapp_link_refused", cause="whatsapp_link_used", fix=FIXES["whatsapp_link_used"])
        await add_note(session, deal, "channel", _LINK_USED_NOTE.format(channel="WhatsApp number"), actor)
        return ChannelLink(outcome="link_used")
    other = await find_contact(session, "phone", number)
    if other is not None and other.id != contact.id:
        contact = await _merge_into(session, deal, contact, other, actor)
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
        after={"channel": "whatsapp", "merged": other is not None and other.id == contact.id},
        timeline=Timeline(
            "channel", "WhatsApp joined from the website chat (wa.me link)", deal.id, contact.id
        ),
    )
    return ChannelLink(deal_id=deal.id)


_LINK_USED_NOTE: Final = (  # 19 Dec: the wa.me link only; a t.me link is open to every phone (#365)
    "Another {channel} opened this buyer's website link: it was started as a separate buyer (each link works "
    "for one account only). If it is the same buyer on a new phone, change the contact's details by hand."
)
_CHAT_MOVED_NOTE: Final = (
    "The Telegram chat of another buyer ({number}) opened this buyer's website link and now continues here. "
    "If they are the same person, merge them by hand."
)
_CHAT_LEFT_NOTE: Final = (
    "This buyer's Telegram chat opened the website link of deal {number} and now continues there. If they "
    "are the same person, merge them by hand."
)


async def link_telegram(session: AsyncSession, deal: Deal, chat_id: str, actor: Actor) -> ChannelLink:
    """4 Dec (the owner: "connect Telegram from the website; the context is one across channels"): the buyer
    tapped the website's t.me link, a signed token only that chat could send, so the chat now belongs to the
    deal's contact. The Telegram conversation continues on this deal (or, once it is closed, the contact's
    newest open deal).

    26 Dec (Hamthan, #365: "whoever opens that link gets the chat and order details, as many phones as open
    it"; replaces the 19 Dec rule of one account per link, #337): every phone that opens the link joins this
    buyer. Each phone keeps its own Telegram conversation and gets its own answers; a quotation goes to the
    phone that wrote last. No identity check in v1 (his decision; a guard comes in v2).

    A chat that was another buyer's follows the link: a record known by nothing but this chat IS this buyer,
    so its deals come along. A saved buyer who comes back as an unknown website visitor and opens the link
    IS that saved buyer: the visit joins their record, so their earlier deals are there. Both known: the
    chat moves, each keeps their own deals, and staff read a note on both."""
    chat = normalise_telegram(chat_id)
    contact = await contact_of(session, deal)
    other = (
        await session.execute(
            select(Contact).where(telegram_of(chat), Contact.id != contact.id).with_for_update()
        )
    ).scalar_one_or_none()
    if other is not None and await _is_anonymous(session, contact) and other.deleted_at is None:
        contact = await _merge_into(session, deal, contact, other, actor)  # a saved buyer came back
        other = None
    if other is not None:
        await _chat_follows_link(session, deal, contact, other, chat=chat, actor=actor)
    if await use_telegram_chat(session, contact, chat):
        await record(
            session,
            actor,
            "contact.channel_linked",
            "contact",
            contact.id,
            after={"channel": "telegram", "moved_from": str(other.id) if other else None},
            timeline=Timeline(
                "channel_linked", "Buyer joined on Telegram from the website", deal.id, contact.id
            ),
        )
    if DealStage(deal.stage) in OPEN_STAGES:
        return ChannelLink(deal_id=deal.id)
    return ChannelLink(deal_id=(await resolve_deal(session, "telegram", chat, None, actor)).id)


async def _is_anonymous(session: AsyncSession, contact: Contact) -> bool:
    """No phone, WhatsApp, email or Telegram chat: nothing but a website visit (or a chat just given up)."""
    if contact.phone_e164 or contact.whatsapp_e164 or contact.email or contact.telegram_chat_id:
        return False
    return not await other_telegram_chats(session, contact)


async def _chat_follows_link(
    session: AsyncSession, deal: Deal, contact: Contact, other: Contact, *, chat: str, actor: Actor
) -> None:
    """#365: the chat opened another buyer's link (see `link_telegram`)."""
    await give_up_chat(session, other, chat)
    if other.deleted_at is not None or other.anonymised_at is not None:
        return
    stmt = select(Deal).where(Deal.primary_contact_id == other.id, Deal.deleted_at.is_(None))
    theirs = list((await session.execute(stmt.order_by(Deal.created_at.desc()))).scalars())
    if await _is_anonymous(session, other):
        for moved in theirs:
            moved.primary_contact_id = contact.id
        await add_note(
            session, deal, "channel", "This buyer already wrote to the Telegram bot: one record now", actor
        )
        return
    number = theirs[0].number if theirs else "-"
    await add_note(session, deal, "channel", _CHAT_MOVED_NOTE.format(number=number), actor)
    if theirs:
        await add_note(session, theirs[0], "channel", _CHAT_LEFT_NOTE.format(number=deal.number), actor)


async def _move_details(session: AsyncSession, stub: Contact, existing: Contact) -> None:
    """#366: the phone or email the visitor gave before they were recognised fills the saved buyer's empty
    field. The stub lets go first (each address belongs to one buyer); a saved value is never replaced."""
    phone = stub.phone_e164 if existing.phone_e164 is None else None
    email = stub.email if existing.email is None else None
    whatsapp = stub.whatsapp_e164 if existing.whatsapp_e164 is None else None
    status, at = stub.phone_status, stub.phone_status_at
    if phone:
        stub.phone_e164, stub.phone_status = None, "unknown"
    if email:
        stub.email = None
    if whatsapp:
        stub.whatsapp_e164 = None
    await session.flush()
    if phone:
        existing.phone_e164, existing.phone_status, existing.phone_status_at = phone, status, at
    if email:
        existing.email = email
    if whatsapp:
        existing.whatsapp_e164 = whatsapp


async def _set_company(session: AsyncSession, deal: Deal, contact: Contact, name: str) -> None:
    if contact.company_id is None:
        company = Company(id=new_id(), name=name)
        session.add(company)
        await session.flush()
        contact.company_id = company.id
    elif (company_row := await session.get(Company, contact.company_id)) is not None:
        company_row.name = name
    deal.company_id = contact.company_id


# ---------------------------------------------------------------- qualification
async def qualification_facts(session: AsyncSession, deal: Deal) -> QualificationFacts:
    contact = await contact_of(session, deal)
    reqs = await requirements_of(session, deal.id)
    verified = (
        contact.phone_status == "verified"
        or contact.phone_verified_at is not None
        or (
            contact.source == "email"
            and bool(contact.email)  # they wrote to us from it (M8: only verified senders)
        )
        # #103 / #116: the Telegram chat is a verified channel (the id comes only from the buyer's own message
        # to the bot); a quote still needs a phone or an email (#116, 2 Dec)
        or contact.telegram_chat_id is not None
    )
    return QualificationFacts(
        has_product=any(r.product_id is not None or bool(r.product_text) for r in reqs),
        lines_matched=bool(reqs) and all(r.product_id is not None for r in reqs),
        has_quantity=bool(reqs) and all(r.quantity is not None for r in reqs),
        has_contact_name=bool(contact.full_name and contact.full_name.strip()),
        has_phone_or_email=bool(contact.phone_e164 or contact.whatsapp_e164 or contact.email),
        channel_verified=verified,
        has_needed_by=any(r.needed_by is not None for r in reqs),  # #319: required for the FULL level
    )


async def missing_for(session: AsyncSession, deal: Deal) -> tuple[str, ...]:
    """What is still missing for the automatic quotation (shown to the AI and on the deal page)."""
    return missing_fields(await qualification_facts(session, deal))


async def missing_for_basic(session: AsyncSession, deal: Deal) -> list[str]:
    """WP-E28: what a person must still add before the deal may be QUALIFIED (the BASIC level)."""
    return list(_missing_for_basic(await qualification_facts(session, deal)))


async def try_qualify(
    session: AsyncSession, deal: Deal, actor: Actor, now: datetime, *, accept_basic: bool = False
) -> QualifyResult:
    """D68 (#103): NEW -> QUALIFIED. FULL (every line a catalogue item with a quantity, and a channel) gives
    the automatic quotation. BASIC (a product description and a channel) qualifies only when accepted: a
    deal a salesperson enters by hand, or the AI judging the buyer will not give more; its quote request
    becomes a "Pricing needed" task (the manual quotation). The level is kept on the deal."""
    facts = await qualification_facts(session, deal)
    level = qualification_level(facts)
    if level is None or (level == "basic" and not accept_basic and deal.qualification != "basic"):
        return QualifyResult(qualified=False, missing_fields=missing_fields(facts))
    if deal.qualification != level and not (deal.qualification == "full" and level == "basic"):
        deal.qualification = level
        await session.flush()
    if DealStage(deal.stage) is DealStage.NEW:
        await move_stage(
            session, deal, DealStage.QUALIFIED, actor, now=now, reason=f"requirements complete ({level})"
        )
        await record(
            session,
            actor,
            "deal.qualified",
            "deal",
            deal.id,
            after={"level": level},
            emit=Emit(
                ev.DEAL_QUALIFIED,
                "deal",
                deal.id,
                DealQualified(deal_ref=deal.id, contact_ref=deal.primary_contact_id),
            ),
        )
    return QualifyResult(qualified=True, missing_fields=missing_fields(facts), level=level)


async def create_manual_deal(
    session: AsyncSession,
    *,
    product_text: str,
    phone: str | None,
    email: str | None,
    name: str | None,
    company: str | None,
    product_sku: str | None,
    quantity: Decimal | None,
    unit: str | None = None,
    delivery_country: str | None,
    delivery_city: str | None,
    actor: Actor,
    now: datetime,
) -> tuple[Deal, QualifyResult]:
    """#103: a deal a salesperson enters by hand (a walk-in, a phone call, an exhibition) needs only a product
    description and one way to reach the buyer: it qualifies at once, BASIC (the salesperson prices it) or
    FULL when the product is a catalogue item with its quantity. A known phone or email finds the existing
    contact; the deal is always a new one (a buyer may have several deals, #115). `unit` says what the
    quantity counts: 5,000 pieces typed before the item is picked are not 5,000 units of 500 (#362)."""
    if not (phone or email):
        raise RuleViolation("give the buyer's phone or email", reason="channel")
    channel: Channel = "phone"  # contacts.source 'manual' (the person typed it, so it is not verified)
    kind, value = parse_identity("email" if phone is None else "phone", phone or email or "")
    contact = await find_contact(session, kind, value)
    if contact is None:
        contact = await _insert_contact(session, channel, kind, value, None)
    deal = await create_deal(session, contact, source=_MANUAL, actor=actor)
    await patch_contact(
        session, deal, ContactPatch(name=name, phone=phone, email=email, company=company), actor
    )
    await patch_requirement(
        session,
        deal,
        RequirementPatch(
            product_sku=product_sku,
            product_text=product_text,
            quantity=quantity,
            unit=unit if quantity is not None else None,
            delivery_country=delivery_country,
            delivery_city=delivery_city,
        ),
        actor,
    )
    return deal, await try_qualify(session, deal, actor, now, accept_basic=True)


# ---------------------------------------------------------------- stage machine
_WAITING_APPROVAL_1: Final = ("draft", "pending_approval", "overdue")  # drafted, Approval 1 not given yet
_ISSUED: Final = ("approved", "sent")  # = quotes.ISSUED (the quotes slice imports this one)


# #321 (16 Dec): the PAYMENT stage is gone; an old history row that names it means READY_TO_CLOSE
_LEGACY_STAGES: Final = {"PAYMENT": DealStage.READY_TO_CLOSE.value}


async def quotation_in_progress(session: AsyncSession, deal_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """#320 / #327 (16 Dec): the deals whose quote (or revised quote) is drafted and waits for Approval 1 and
    has not reached the buyer yet: the "Quotation in progress" badge on QUALIFIED and NEGOTIATION deals."""
    if not deal_ids:
        return set()
    rows = await session.scalars(
        select(Quote.deal_id)
        .join(QuoteVersion, QuoteVersion.quote_id == Quote.id)
        .join(Deal, Deal.id == Quote.deal_id)
        .where(
            Quote.deal_id.in_(deal_ids),
            QuoteVersion.kind != "final",
            QuoteVersion.status.in_(_WAITING_APPROVAL_1),
            Deal.stage.in_((DealStage.QUALIFIED.value, DealStage.NEGOTIATION.value)),
        )
        .distinct()
    )
    return set(rows)


async def products_of(session: AsyncSession, deal_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """#180 (17 Dec): what each deal is for, so a card on the board by buyer reads at a glance: each live
    line's product name, else the buyer's own words, in line order (one deal per product, #115). One query a
    page."""
    if not deal_ids:
        return {}
    rows = await session.execute(
        select(DealRequirement.deal_id, Product.name, DealRequirement.product_text)
        .outerjoin(Product, Product.id == DealRequirement.product_id)
        .where(DealRequirement.deal_id.in_(deal_ids), DealRequirement.deleted_at.is_(None))
        .order_by(DealRequirement.deal_id, DealRequirement.created_at, DealRequirement.id)
    )
    out: dict[uuid.UUID, list[str]] = {}
    for deal_id, name, text in rows.tuples():
        if label := (name or text or "").strip():
            out.setdefault(deal_id, []).append(label)
    return out


async def last_words(session: AsyncSession, deal_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict[str, Any]]:
    """27 Dec: the Visitors list shows what each visitor wrote last, when, and how many messages they sent (a
    chat that said only "hi" has nothing else to show). One query a page."""
    if not deal_ids:
        return {}
    of_deal = TimelineEvent.deal_id
    rows = await session.execute(
        select(
            of_deal,
            TimelineEvent.summary,
            TimelineEvent.at,
            func.count().over(partition_by=of_deal),
        )
        .where(of_deal.in_(deal_ids), TimelineEvent.kind == "message_in")
        .distinct(of_deal)
        .order_by(of_deal, TimelineEvent.at.desc(), TimelineEvent.id.desc())
    )
    return {
        deal_id: {"last_message": text[:300], "last_message_at": at, "messages": count}
        for deal_id, text, at, count in rows.tuples()
        if deal_id is not None
    }


async def stage_facts(session: AsyncSession, deal: Deal, targets: tuple[DealStage, ...]) -> StageFacts:
    """WP-E28: what the deal can prove for the given target stages (`rules.STAGE_GATES`), read from the
    database. Only the facts those stages need are looked up (one small query each)."""
    needed = {STAGE_GATES[t][0] for t in targets if t in STAGE_GATES}
    of_deal = (QuoteVersion.quote_id == Quote.id, Quote.deal_id == deal.id)
    found: dict[str, bool] = {}
    if "qualified" in needed:
        found["qualified"] = qualification_level(await qualification_facts(session, deal)) is not None
    if "quote_sent" in needed:  # #319 / #198: only a quote that really reached the buyer counts
        found["quote_sent"] = bool(
            await session.scalar(select(exists().where(*of_deal, QuoteVersion.status == "sent")))
        )
    if "final_quote" in needed:  # #104: the LATEST version is the final, approved (a newer one replaces it)
        latest = await session.scalar(
            select(QuoteVersion)
            .join(Quote, Quote.id == QuoteVersion.quote_id)
            .where(Quote.deal_id == deal.id)
            .order_by(QuoteVersion.version_no.desc())
            .limit(1)
        )
        # #319: approved (Approval 2) AND sent
        found["final_quote"] = latest is not None and latest.kind == "final" and latest.status == "sent"
    return StageFacts(**found)


async def next_stages_of(session: AsyncSession, deal: Deal) -> list[DealStage]:
    """WP-E28: the stage moves the deal page may offer right now (the same check `move_stage` makes)."""
    current = DealStage(deal.stage)
    targets = tuple(TRANSITIONS[current])
    return allowed_next_stages(current, await stage_facts(session, deal, targets))


async def move_stage(
    session: AsyncSession,
    deal: Deal,
    target: DealStage,
    actor: Actor,
    *,
    now: datetime,
    reason: str | None = None,
    lost_reason: str | None = None,
    lost_note: str | None = None,
    expected_version: int | None = None,
) -> Deal:
    """The only way a deal changes stage: rule check (the stage map and what the target stage needs, from the
    database, never from the caller), optimistic lock, history, timeline, event."""
    if expected_version is not None and deal.version != expected_version:
        raise Conflict("deal was changed by someone else; reload", current_version=deal.version)
    current = DealStage(deal.stage)
    facts = await stage_facts(session, deal, (target,))
    try:
        check_transition(current, target, facts, lost_reason=lost_reason)
    except RuleViolation as exc:
        if exc.extra.get("reason") == "needs_qualified":  # the screen shows what is still missing
            exc.extra["fields"] = await missing_for_basic(session, deal)
        raise
    deal.stage = target.value
    closed: dict[str, int] | None = None
    match target:
        case DealStage.QUALIFIED:
            deal.qualified_at = deal.qualified_at or now
        case DealStage.WON:
            deal.won_at = now
        case DealStage.LOST:
            deal.lost_reason, deal.lost_note, deal.lost_at = lost_reason, lost_note, now
            closed = await _close_open_work(session, deal, now)
        case _:
            pass
    if target in NO_FOLLOW_UPS:  # automation cancels the queued messages on this event, the buyer's own too
        await reminder_by_hand(session, deal)
    try:
        await session.flush()
    except StaleDataError as exc:
        raise Conflict("deal was changed concurrently; reload") from exc
    session.add(
        StageHistory(
            deal_id=deal.id,
            from_stage=current.value,
            to_stage=target.value,
            actor_type=actor.type,
            actor_id=actor.id,
            reason=reason or lost_reason,
            at=now,  # the same clock as the rest of the move (16 Dec: #198 compares a reply with it)
        )
    )
    await record(
        session,
        actor,
        "deal.stage_changed",
        "deal",
        deal.id,
        before={"stage": current.value},
        after={"stage": target.value, "lost_reason": lost_reason, **({"closed": closed} if closed else {})},
        timeline=Timeline(
            "stage",
            f"{current.value} → {target.value}"
            + (f" ({reason or lost_reason})" if reason or lost_reason else ""),
            deal.id,
            deal.primary_contact_id,
        ),
        emit=Emit(
            ev.DEAL_STAGE_CHANGED,
            "deal",
            deal.id,
            DealStageChanged(
                deal_ref=deal.id, from_stage=current, to_stage=target, reason=reason or lost_reason or ""
            ),
        ),
    )
    return deal


async def _close_open_work(session: AsyncSession, deal: Deal, now: datetime) -> dict[str, int]:
    """D10 (architecture guide): closing a deal as LOST, in the same transaction, cancels its open approvals
    (no priced quote can be approved for a closed deal; the reminder ladder stops because nothing is pending),
    declines its open change requests and revokes every send grant not yet used (a quote can no longer leave).
    The AI is left as it is: on a LOST deal the router only lets the concierge re-engage, which states no
    price.
    Queued follow-ups are cancelled by automation on `deal.stage_changed` (LOST). A reopened deal starts the
    approval again."""
    versions = (
        select(QuoteVersion.id).join(Quote, Quote.id == QuoteVersion.quote_id).where(Quote.deal_id == deal.id)
    )
    no_sync = {"synchronize_session": False}
    approvals = (
        await session.execute(
            update(Approval)
            .where(Approval.quote_version_id.in_(versions), Approval.status.in_(("pending", "overdue")))
            .values(status="cancelled")
            .returning(Approval.id)
            .execution_options(**no_sync)
        )
    ).all()
    changes = (
        await session.execute(
            update(ChangeRequest)
            .where(ChangeRequest.deal_id == deal.id, ChangeRequest.status.in_(("open", "in_progress")))
            .values(status="declined", decline_reason="deal closed as LOST", closed_at=now)
            .returning(ChangeRequest.id)
            .execution_options(**no_sync)
        )
    ).all()
    grants = (
        await session.execute(
            update(QuoteSendGrant)
            .where(
                QuoteSendGrant.quote_version_id.in_(versions),
                QuoteSendGrant.consumed_at.is_(None),
                QuoteSendGrant.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason="deal_lost")
            .returning(QuoteSendGrant.id)
            .execution_options(**no_sync)
        )
    ).all()
    return {"approvals": len(approvals), "change_requests": len(changes), "grants": len(grants)}


async def reopen(session: AsyncSession, deal: Deal, actor: Actor, *, now: datetime, reason: str) -> Deal:
    """§7A.1 "LOST: ... reopen (manager)" (D24): back to the stage the deal was lost from.

    A reopened deal needs a person first (OPEN_QUESTIONS #47, #113, never silent): the follow-ups are
    paused (the same pause as "Pause follow-ups"), so no automatic chaser goes out until a salesperson
    resumes them, while the AI keeps answering the buyer on every channel. No channel is taken over.
    "Resume follow-ups" works only from QUOTATION / NEGOTIATION with a sent quote (it starts a new
    sequence); a deal reopened to an earlier stage keeps the pause until a quote is sent and a person
    presses Resume."""
    if DealStage(deal.stage) is not DealStage.LOST:
        raise RuleViolation("only a LOST deal can be reopened", stage=deal.stage)
    if not reason.strip():
        raise RuleViolation("give the reason for reopening the deal")
    back = await session.scalar(
        select(StageHistory.from_stage)
        .where(StageHistory.deal_id == deal.id, StageHistory.to_stage == DealStage.LOST.value)
        .order_by(StageHistory.id.desc())
        .limit(1)
    )
    target = DealStage(_LEGACY_STAGES.get(back, back)) if back else DealStage.QUALIFIED
    lost = {"lost_reason": deal.lost_reason, "lost_note": deal.lost_note}
    deal.stage = target.value
    deal.lost_reason = deal.lost_note = deal.lost_at = None
    try:
        await session.flush()
    except StaleDataError as exc:
        raise Conflict("deal was changed concurrently; reload") from exc
    session.add(
        StageHistory(
            deal_id=deal.id,
            from_stage=DealStage.LOST.value,
            to_stage=target.value,
            actor_type=actor.type,
            actor_id=actor.id,
            reason=f"reopened: {reason}"[:500],
        )
    )
    from kx.crm.deals import followups, winback  # noqa: PLC0415 - import cycle; a reopened deal needs a person (#47)

    await followups.pause(session, deal, actor, now)
    await winback.close_on_reopen(session, deal, now)  # #232: no win-back to a buyer the team talks to again
    await record(
        session,
        actor,
        "deal.reopened",
        "deal",
        deal.id,
        before={"stage": DealStage.LOST.value, **lost},
        after={"stage": target.value},
        timeline=Timeline(
            "stage", f"LOST → {target.value} (reopened: {reason})"[:2000], deal.id, deal.primary_contact_id
        ),
        emit=Emit(
            ev.DEAL_STAGE_CHANGED,
            "deal",
            deal.id,
            DealStageChanged(
                deal_ref=deal.id, from_stage=DealStage.LOST, to_stage=target, reason=f"reopened: {reason}"
            ),
        ),
    )
    return deal


async def personal_contact_shared(session: AsyncSession, deal: Deal, actor: Actor, now: datetime) -> Deal:
    """§14 practical notes: a salesperson may share a personal number when the buyer insists; the CRM
    records that it happened (and the deal must still be updated in the CRM)."""
    deal.personal_contact_shared_at, deal.personal_contact_shared_by = now, actor.user_id
    await session.flush()
    await record(
        session,
        actor,
        "deal.personal_contact_shared",
        "deal",
        deal.id,
        after={"personal_contact_shared_at": now},
        timeline=Timeline(
            "note",
            "The salesperson shared a personal contact with the buyer (keep the deal updated in the CRM)",
            deal.id,
            deal.primary_contact_id,
        ),
    )
    return deal


# ---------------------------------------------------------------- handover (D13, §14.6)
async def hand_over(session: AsyncSession, deal: Deal, actor: Actor, now: datetime) -> None:
    """The final quote is approved (READY_TO_CLOSE, §14.6, #7): the salesperson takes the deal from here
    (payment, PO, banking: people only, §14.7).

    19 Dec (Hamthan, after his live Telegram test: "the chat must not freeze; take over should not be
    automatic"): no channel is taken over any more. Before, the AI went quiet on the final quote's channel for
    12 working hours, so a buyer asking "how do I track my order?" or about another product got no answer.
    Now the deal is locked instead: the AI keeps answering, tells the buyer that this order is with the
    salesperson (with their work phone) and never changes or negotiates it; a new product opens a new deal.
    Only a person's own "take over" makes the AI quiet on a channel. Idempotent: one line per deal."""
    seen = await session.scalar(
        select(exists().where(TimelineEvent.deal_id == deal.id, TimelineEvent.kind == "handover"))
    )
    if seen:
        return
    await record(
        session,
        actor,
        "deal.handed_over",
        "deal",
        deal.id,
        after={"locked": True},
        timeline=Timeline(
            "handover",
            "Final quote approved: the salesperson takes the deal from here; the AI keeps answering the "
            "buyer and treats this order as locked",
            deal.id,
            deal.primary_contact_id,
        ),
    )


# ---------------------------------------------------------------- next action (follow-ups)
def followup_channel(contact: Contact) -> Literal["whatsapp", "email", "telegram"]:
    """§16 (1 Dec): follow-ups go on the buyer's channel (WhatsApp, email or Telegram), chosen like the
    quote's (`_shared.buyer_channels.addresses`). Before (4 Dec SRS review) only WhatsApp or email: a
    Telegram buyer got no follow-up at all."""
    found = addresses(contact)
    return found[0][0] if found else "whatsapp"


async def set_next_action(
    session: AsyncSession,
    deal: Deal,
    due_at: datetime,
    reason: str,
    actor: Actor,
    *,
    primary: bool = True,
    theme: Literal["quote_expiry"] | None = None,
    first_contact: bool = False,
    channel: WrittenChannel | None = None,
) -> None:
    """Tell automation about a follow-up (it enforces the 2-in-7-days cap and buyer contact hours; one job
    per reason, D62). `primary` also records it as the deal's next action shown to the team.
    `first_contact` (#378): the buyer asked for it, so it may be our first message on that channel.
    `channel`: the one the caller found open; else the buyer's first one."""
    contact = await contact_of(session, deal)
    kind = as_reason(reason)
    if primary:
        deal.next_action_at, deal.next_action_kind, deal.next_action_reason = due_at, "followup", reason
    channel = channel or followup_channel(contact)
    await session.flush()
    await record(
        session,
        actor,
        "deal.next_action_set",
        "deal",
        deal.id,
        after={"due_at": due_at, "reason": reason},
        emit=Emit(
            ev.DEAL_NEXT_ACTION_SET,
            "deal",
            deal.id,
            DealNextActionSet(
                deal_ref=deal.id,
                contact_ref=contact.id,
                due_at=due_at,
                reason=kind,
                buyer_timezone=contact.timezone,
                preferred_channel=channel,
                theme=theme,
                address=address_on(contact, channel) if first_contact else None,
            ),
        ),
    )


async def add_note(session: AsyncSession, deal: Deal, kind: str, summary: str, actor: Actor) -> None:
    await record(
        session,
        actor,
        f"timeline.{kind}",
        "deal",
        deal.id,
        timeline=Timeline(kind, summary[:2000], deal.id, deal.primary_contact_id),
    )


async def add_message(
    session: AsyncSession,
    deal: Deal,
    *,
    direction: Literal["in", "out"],
    channel: str,
    text: str,
    actor: Actor,
) -> None:
    """D-3 (live test 18 Nov): AI replies on every channel and website chat turns were missing from the
    timeline. `message_in` lines also feed the salesperson's inbox while the AI is paused."""
    kind = "message_in" if direction == "in" else "message_out"
    await record(
        session,
        actor,
        f"message.{'received' if direction == 'in' else 'sent'}",
        "deal",
        deal.id,
        timeline=Timeline(
            kind,
            text[:2000] or "(empty)",
            deal.id,
            deal.primary_contact_id,
            channel=channel,
            direction=direction,
            actor_type="buyer" if direction == "in" else "ai",
        ),
    )
