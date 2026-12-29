"""§6.5 / §8.2 / §17 row 1: the Requirement Summary PDF sent when the deal is qualified (D19).

"At the end of qualification the AI sends a one-page PDF to WhatsApp (or email) listing the products,
quantities and specifications; delivery country and city; needed-by date; next steps. It never includes
prices. Sending it confirms the phone number." The CRM renders and stores it; automation sends it (on WhatsApp
an approved template with a document header, since the buyer usually has not written there yet).

28 Dec (fix.md 46): it goes on the channel the buyer chose, like everything else we send them; a buyer who
said "email me" gets no WhatsApp message. Without a choice WhatsApp comes first: it confirms the number.

If it cannot be delivered: "If the buyer has left, the summary goes by email (if we have it). Otherwise the
salesperson is told." (§8.2 step 4).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Final

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import RequirementSummary
from kx.core.identity import phone_kind, sha256_hex
from kx.crm._shared.buyer_channels import WrittenChannel, address_on
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.stops import stopped_channels
from kx.crm.company import api as company_svc
from kx.crm.contacts import api as phone
from kx.crm.deals import service as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import Company, Contact, Deal, DealRequirement, Product
from kx.crm.quotes.api import (
    SummaryDocument,
    SummaryLine,
    local_today,
    plain_spec,
    summary_caption,
    summary_key,
    summary_phrase,
)

# by the channel the buyer chose: the ones to try, the first with an address they did not stop
_ROUTES: Final[Mapping[str | None, tuple[WrittenChannel, ...]]] = {
    "email": ("email",),
    "telegram": ("telegram", "email"),
}
_NO_CHOICE: Final[tuple[WrittenChannel, ...]] = ("whatsapp", "email")
_NAMES: Final[Mapping[str, str]] = {"whatsapp": "WhatsApp", "email": "email", "telegram": "Telegram"}


async def build_summary(
    session: AsyncSession, deps: CrmDeps, deal: Deal, contact: Contact
) -> SummaryDocument:
    rows = (
        await session.execute(
            select(DealRequirement, Product.name, Product.sku)
            .outerjoin(Product, Product.id == DealRequirement.product_id)
            .where(DealRequirement.deal_id == deal.id)
            .order_by(DealRequirement.created_at)
        )
    ).all()
    company = await session.get(Company, contact.company_id) if contact.company_id else None
    first = rows[0][0] if rows else None
    settings = await deps.settings.get(session)
    return SummaryDocument(
        reference=deal.number,
        issued_on=local_today(deps.now(), settings),
        language=contact.language,
        buyer_name=contact.full_name or "",
        buyer_company=company.name if company else None,
        lines=tuple(_line(req, name, sku) for req, name, sku in rows),
        delivery_country=first.delivery_country if first else None,
        delivery_city=first.delivery_city if first else None,
        needed_by=first.needed_by if first else None,
        letterhead=await company_svc.letterhead(session, deps),
    )


def _number(value: object) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _line(req: DealRequirement, name: str | None, sku: str | None) -> SummaryLine:
    """#286 (16 Dec): the line in plain words: the units with the pieces beside them, the buyer's own
    specifications, and the shipping cartons once planned; the CRM's own keys never reach the buyer."""
    spec = req.spec or {}
    cartons, per = _number(spec.get("cartons")), _number(spec.get("carton_pcs"))
    per_units = _number(spec.get("carton_units"))  # #284: cartons counted in units
    pieces, units = deal_svc.quantity_in_pieces(req)  # #362: a line in units holds the units
    return SummaryLine(
        description=name or req.product_text or "",
        code=sku,
        quantity=pieces,
        unit=req.unit,
        spec=plain_spec(spec),
        units=units,
        cartons=int(cartons) if cartons else None,
        carton_pcs=int(per) if per else None,
        carton_units=per_units,
    )


def _address(contact: Contact, channel: WrittenChannel) -> str | None:
    address = address_on(contact, channel)
    if channel == "whatsapp" and address and phone_kind(address) == "landline":
        return None
    return address


async def send_requirement_summary(
    session: AsyncSession, deps: CrmDeps, deal: Deal, *, not_on: str | None = None
) -> bool:
    """Render, store and announce the summary. `not_on`: the channel it could not be delivered on. False when
    no address is left: the salesperson is told, unless the buyer reads the order in our Telegram chat or
    still has to open its link."""
    contact = await deal_svc.contact_of(session, deal)
    stopped = await stopped_channels(session, contact.id)
    routes = _ROUTES.get(contact.preferred_channel, _NO_CHOICE)
    open_ = ((c, _address(contact, c)) for c in routes if c not in stopped and c != not_on)
    channel, address = next(((c, a) for c, a in open_ if a), (None, None))
    if channel is None:
        if not_on is not None:
            why = f"the Requirement Summary did not reach the buyer on {_NAMES[not_on]}"
        elif contact.preferred_channel == "telegram":
            return False
        else:
            why = "no WhatsApp number or email to send the Requirement Summary to"
        await phone.tell_salesperson(session, deal, why)
        return False
    doc = await build_summary(session, deps, deal, contact)
    pdf = await deps.renderer.summary_pdf(doc)
    key = summary_key(deps.company_code, deal.number, sha256_hex(pdf))
    await deps.uploader.upload(key, pdf)
    where = _NAMES[channel]
    await record(
        session,
        Actor.system("requirement_summary"),
        "deal.requirement_summary",
        "deal",
        deal.id,
        after={"pdf_s3_key": key, "route": where},
        timeline=Timeline(
            "summary", f"Requirement Summary sent to the buyer's {where} (no prices)", deal.id, contact.id
        ),
        emit=Emit(
            ev.DEAL_REQUIREMENT_SUMMARY,
            "deal",
            deal.id,
            RequirementSummary(
                deal_ref=deal.id,
                contact_ref=contact.id,
                deal_number=deal.number,
                pdf_s3_key=key,
                caption=summary_caption(doc),
                summary_text=summary_phrase(doc),
                buyer_name=contact.full_name,
                whatsapp=address if channel == "whatsapp" else None,
                email=address if channel == "email" else None,
                telegram=address if channel == "telegram" else None,
                language=contact.language,
                buyer_country=doc.delivery_country,
                continue_url=deps.continue_link(deal.id) if deps.continue_link else None,  # #299
            ),
        ),
    )
    return True


async def summary_not_delivered(session: AsyncSession, deps: CrmDeps, deal: Deal, channel: str) -> None:
    """It failed on WhatsApp or Telegram: by email if we have it (and the buyer did not stop our emails), else
    the salesperson is told."""
    await send_requirement_summary(session, deps, deal, not_on=channel)
