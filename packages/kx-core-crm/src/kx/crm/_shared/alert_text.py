"""What a staff alert says (27 Dec, the user: an alert email said only "12:22").

Every alert has a headline ("Buyer agreed: finalize D-2026-00084") and the facts a person needs to act
without searching: who the buyer is, what they want, at which price, and what to do now. The email, the
Telegram notice and the CRM notification show the same words; the WhatsApp templates and the calls keep their
short title.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.money import display, plain
from kx.core.units import per_words, quantity_words
from kx.crm.models import Company, Contact, Deal, DealRequirement, QuoteLine, QuoteVersion

_LINES: Final = 5  # a longer enquiry says how many more products it has
_NAME: Final = 90


async def deal_facts(session: AsyncSession, deal: Deal, version: QuoteVersion | None = None) -> list[str]:
    """The buyer, and what they want: the quotation's lines with their prices, else the enquiry's."""
    contact = await session.get(Contact, deal.primary_contact_id)
    company = await session.get(Company, deal.company_id) if deal.company_id is not None else None
    who = [contact.full_name if contact else None, company.name if company else None]
    facts = [f"Buyer: {_joined(who) or 'not named yet'}{await _perhaps(session, contact)}"]
    if contact is not None and (reach := _joined([contact.phone_e164, contact.email])):
        facts.append(f"Contact: {reach}")
    lines = await _quoted(session, version) if version is not None else await _asked(session, deal)
    facts += [f"Product: {line}" for line in lines[:_LINES]]
    if len(lines) > _LINES:
        facts.append(f"and {len(lines) - _LINES} more")
    if version is not None:
        facts.append(f"Total: {version.currency} {display(version.total, version.currency):,}")
    return facts


async def _perhaps(session: AsyncSession, contact: Contact | None) -> str:
    """28 Dec: a visitor who typed a saved buyer's phone or email is shown under that buyer, but not
    proven."""
    if contact is None or contact.same_as_id is None or contact.same_as_why != "typed":
        return ""
    saved = await session.get(Contact, contact.same_as_id)
    return f" (gave the phone or email of {(saved.full_name if saved else None) or 'a saved buyer'})"


async def _quoted(session: AsyncSession, version: QuoteVersion) -> list[str]:
    rows = await session.execute(
        select(QuoteLine).where(QuoteLine.quote_version_id == version.id).order_by(QuoteLine.line_no)
    )
    return [
        f"{ln.description[:_NAME]}, {quantity_words(ln.quantity, ln.pieces_per_unit, ln.unit)} at "
        f"{price_words(ln.unit_price, version.currency, ln.pieces_per_unit, ln.unit)}"
        for ln in rows.scalars()
    ]


async def _asked(session: AsyncSession, deal: Deal) -> list[str]:
    rows = await session.execute(
        select(DealRequirement)
        .where(DealRequirement.deal_id == deal.id, DealRequirement.deleted_at.is_(None))
        .order_by(DealRequirement.created_at)
    )
    return [
        _joined(
            [
                (r.product_text or "a product, not named yet")[:_NAME],
                None if r.quantity is None else quantity_words(r.quantity, r.pieces_per_unit, r.unit),
            ]
        )
        for r in rows.scalars()
    ]


def _joined(parts: Sequence[str | None]) -> str:
    return ", ".join(p for p in parts if p)


def price_words(amount: Decimal, currency: str, pieces_per_unit: int = 1, unit: str = "pcs") -> str:
    """ "AED 80.69 per unit" beside a quantity that says the pieces."""
    return f"{currency} {Decimal(plain(amount)):,} {per_words(pieces_per_unit, unit, short=True)}"


def by_time(at: datetime, tz: str | None = None) -> str:
    """ "28 Dec 15:26 (Dubai time)": an alert is read in every country (28 Dec, fix.md 10: "please answer by
    13:56" reached a reader whose clock said 14:26)."""
    zone = tz or "Asia/Dubai"
    return f"{at.astimezone(ZoneInfo(zone)):%d %b %H:%M} ({zone.rpartition('/')[2].replace('_', ' ')} time)"


def detail(facts: Sequence[str], *more: str | None) -> str:
    """The facts one per line, then what happened and what to do."""
    return "\n".join([*facts, *(m for m in more if m)])
