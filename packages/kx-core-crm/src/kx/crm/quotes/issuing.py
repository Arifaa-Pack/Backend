"""Releasing a quote to the buyer after a human approval: freeze the PDF, store it, grant one send,
tell automation. Runs after Approval 1 (first and revised quotes) and Approval 2 (final quote), both by the
deal's salesperson, the manager, or the MD on a takeover (D1); every buyer-facing version gets its own
single-use grant.

Order matters: the PDF is uploaded before the grant row commits. If the transaction then fails, an
orphan PDF is left in S3 (harmless, content-addressed key); the reverse order could leave a grant
pointing at a PDF that does not exist.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Final, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.contracts import QuoteEmailCopy
from kx.core.errors import RuleViolation
from kx.core.event_payloads import QuoteApproved, QuoteNotDelivered, QuoteResendRequested
from kx.core.identity import phone_kind, priced_content_sha256, sha256_hex
from kx.core.money import MONEY_PLACES, q
from kx.core.texts import TEXTS
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, Timeline, record
from kx.crm._shared.settings import BusinessSettings
from kx.crm.catalogue import api as catalogue
from kx.crm.company import api as company_svc
from kx.crm.contacts import api as phone
from kx.crm.deals import api as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Approval,
    Company,
    Contact,
    Deal,
    DealRequirement,
    DeliveryEstimateRow,
    Product,
    Quote,
    QuoteLine,
    QuoteLineTier,
    QuoteSendGrant,
    QuoteVersion,
    User,
)
from kx.crm.quotes.grants import GrantPolicy, SendChannel, issue_grant, recipient
from kx.crm.quotes.pdf import (
    DocLine,
    QuoteDocument,
    SalesContact,
    pdf_key,
    placeholder_fields,
    quote_message,
)
from kx.crm.quotes.terms import clauses_for, terms_language
from kx.crm.rules import OPEN_STAGES

_ISSUED: Final = ("approved", "sent")  # = quotes.ISSUED (quotes imports this module)
# the open requests a new quotation answers (the buyer's own questions stay open until someone answers them)
# 28 Dec (fix.md 12): "Pricing needed" too: the salesperson priced it, else there would be no quotation
_ANSWERED: Final = ("ai_review", "final_quote_needed", "pricing_needed")
_CHAT_NAMES: Final[dict[str, str]] = {"whatsapp": "WhatsApp", "telegram": "Telegram"}


def local_today(now: datetime, s: BusinessSettings) -> date:
    return now.astimezone(ZoneInfo(s.alert_hours.tz or "Asia/Dubai")).date()


async def has_negotiated_price(session: AsyncSession, version: QuoteVersion) -> bool:
    """A price a person set, not the catalogue: a line sold below its frozen list price (a negotiated step or
    an approved special price, #130) or a line priced by hand (a custom item: no tier snapshot, D8). Such a
    quote keeps a 7-day validity and is never re-priced in one click; a list-price quote has no end date
    (rule A, 3 Dec)."""
    rows = await session.execute(
        select(QuoteLine.unit_price, QuoteLineTier.list_price)
        .outerjoin(QuoteLineTier, QuoteLineTier.quote_line_id == QuoteLine.id)
        .where(QuoteLine.quote_version_id == version.id)
    )
    return any(listed is None or price < listed for price, listed in rows.tuples())


async def lines_of(session: AsyncSession, version_id: object) -> list[QuoteLine]:
    stmt = select(QuoteLine).where(QuoteLine.quote_version_id == version_id).order_by(QuoteLine.line_no)
    return list((await session.execute(stmt)).scalars())


async def line_packs(
    session: AsyncSession, lines: Sequence[QuoteLine]
) -> dict[uuid.UUID, tuple[int | None, str | None]]:
    """#114 / #109: each product's pieces per carton and the brand its quote line names, read once for the
    PDF and for the staff approval screen (CRM-03), so both show the same cartons and brand."""
    ids = [ln.product_id for ln in lines if ln.product_id]
    if not ids:
        return {}
    rows = await session.execute(
        select(Product.id, Product.carton_qty, Product.brand).where(Product.id.in_(ids))
    )
    return {pid: (per, catalogue.brand_label(brand)) for pid, per, brand in rows.tuples()}


async def build_document(
    session: AsyncSession,
    deps: CrmDeps,
    *,
    quote: Quote,
    version: QuoteVersion,
    contact: Contact,
    issued_on: date,
) -> QuoteDocument:
    """Buyer-facing document from frozen rows only (no cost table is read here)."""
    lines = await lines_of(session, version.id)
    company = await session.get(Company, contact.company_id) if contact.company_id else None
    estimate = (
        await session.get(DeliveryEstimateRow, version.delivery_estimate_id)
        if version.delivery_estimate_id
        else None
    )
    signer = await session.get(User, version.signed_by_user_id) if version.signed_by_user_id else None
    packs = await line_packs(session, lines)
    cartons = {pid: per for pid, (per, _) in packs.items()}
    brands = {pid: brand for pid, (_, brand) in packs.items()}
    return QuoteDocument(
        number=quote.number,
        order_ref=await session.scalar(select(Deal.number).where(Deal.id == quote.deal_id)),
        version_no=version.version_no,
        issued_on=issued_on,
        valid_until=version.valid_until,
        currency=version.currency,
        language=contact.language,
        buyer_name=contact.full_name or "",
        buyer_company=company.name if company else None,
        lines=tuple(
            DocLine(
                ln.line_no,
                ln.description,
                ln.quantity,
                ln.unit,
                ln.unit_price,
                ln.line_total,
                cartons.get(ln.product_id) if ln.product_id else None,
                brands.get(ln.product_id) if ln.product_id else None,
                ln.pieces_per_unit,  # #362: a line in units prints "6 units (6,000 pcs)"
            )
            for ln in lines
        ),
        subtotal=version.subtotal,
        vat_rate=version.vat_rate,
        vat_amount=version.vat_amount,
        total=version.total,
        incoterm=version.incoterm,
        clauses=tuple(version.clauses),
        estimated_delivery=(estimate.confirmed_date or estimate.estimated_delivery) if estimate else None,
        letterhead=await company_svc.letterhead(session, deps),
        kind=version.kind,
        delivery_time_text=version.delivery_time_text,
        delivery_place=version.delivery_place,
        payment_terms_text=None,  # #7 (1 Dec): no payment terms on a v1 quote, not even an older version's
        fx_rate=version.fx_rate,
        fx_rate_date=version.fx_rate_date,
        aed_reference=q(version.total * version.fx_rate, MONEY_PLACES) if version.fx_rate else None,
        salesperson=None
        if signer is None
        else SalesContact(name=signer.full_name, phone=signer.phone_e164, email=str(signer.email)),
        cover_note=version.cover_note,
        change_summary=version.change_summary,
        buyer_email=contact.email,
        buyer_phone=contact.phone_e164 or contact.whatsapp_e164,
    )


async def _unconfirmed_number_route(
    session: AsyncSession, deal: Deal, contact: Contact
) -> SendChannel | None:
    """§8.2 step 6: "Quotes go only to numbers that are Reachable or better. For Not reached, the
    salesperson decides." A WhatsApp number not yet confirmed: the quote goes by email when we have one;
    otherwise to WhatsApp as the approving salesperson decided (the approval screen shows the status), with a
    task to check the number (OPEN_QUESTIONS #46)."""
    preferred, _ = recipient(contact)
    if preferred != "whatsapp" or phone.reachable(contact):
        return None
    if contact.email:
        await deal_svc.add_note(
            session,
            deal,
            "phone",
            "WhatsApp number not confirmed yet: this quote goes by email (§8.2)",
            Actor.system("phone_status"),
        )
        return "email"
    number = contact.whatsapp_e164 or contact.phone_e164 or ""
    if contact.phone_status == "not_reached" or phone_kind(number) in ("landline", "invalid"):
        # #46 (1 Dec): an unclear number gets no quote until it is clear or the salesperson fixes the contact
        await phone.tell_salesperson(session, deal, "the WhatsApp number is unclear: the quote was NOT sent")
        raise RuleViolation(
            "the buyer's WhatsApp number is not reachable or not a mobile number: confirm it or add an email "
            "before the quote can be sent",
            reason="unclear_contact",
        )
    await phone.tell_salesperson(
        session, deal, "the WhatsApp number is not confirmed; the quote was sent there", severity="warning"
    )
    return None


async def buyer_country(session: AsyncSession, deal: Deal) -> str | None:
    """§8: the delivery country picks the regional WhatsApp number."""
    return await session.scalar(
        select(DealRequirement.delivery_country)
        .where(DealRequirement.deal_id == deal.id, DealRequirement.delivery_country.is_not(None))
        .order_by(DealRequirement.created_at)
        .limit(1)
    )


async def issue_to_buyer(
    session: AsyncSession,
    deps: CrmDeps,
    s: BusinessSettings,
    *,
    deal: Deal,
    quote: Quote,
    version: QuoteVersion,
    approval: Approval,
    kind: Literal["commercial", "final"],
    actor: Actor,
    now: datetime,
    policy: GrantPolicy = "sales",
) -> QuoteSendGrant:
    """Approved: render + upload the PDF, freeze its hash, issue the single-use grant, emit QUOTE_APPROVED."""
    contact = await deal_svc.contact_of(session, deal)
    today = local_today(now, s)
    # #129-#131 (decided 3 Dec, rule A): a quote at list prices has no end date (it expires when a catalogue
    # price of one of its products changes); only a negotiated step or an approved special price lasts
    # `validity_days` (7)
    negotiated = await has_negotiated_price(session, version)
    version.valid_until = today + timedelta(days=version.validity_days) if negotiated else None
    # #219 (16 Dec): the terms as printed: the validity line only with an end date, the manager's texts
    lang = terms_language(contact.language)
    version.clauses = clauses_for(
        lang,
        version.validity_days,
        version.incoterm == "EXW",
        dated=version.valid_until is not None,
        extra=s.extra_terms(lang),
    )
    doc = await build_document(session, deps, quote=quote, version=version, contact=contact, issued_on=today)
    if deps.production and (gaps := placeholder_fields(doc.letterhead)):
        # CRM-18: the startup check only runs at boot; a TRN cleared in Settings > Company later brings
        # company.yaml's "REPLACE" back, and a buyer must never get a quote with a placeholder TRN on it
        raise RuleViolation(
            "the company details printed on quotes are not complete "
            f"({', '.join(gaps)}): set them in Settings > Company before sending a quote",
            reason="letterhead_incomplete",
            fields=gaps,
        )
    pdf = await deps.renderer.pdf(doc)
    pdf_sha = sha256_hex(pdf)
    key = pdf_key(deps.company_code, quote.number, version.version_no, pdf_sha)
    await deps.uploader.upload(key, pdf)
    subject, body = quote_message(doc)
    if deps.continue_link is not None and (url := deps.continue_link(deal.id)):  # #299
        body = f"{body}\n\n{TEXTS.get('buyer.continue_chat', doc.lang, url=url)}"
    sha = priced_content_sha256(body, pdf_sha)
    salesperson = manager = None
    if kind == "final":  # §14.5 / §17: alert the salesperson, notify the manager
        owner = await staff.approver_for(session, deal)
        salesperson, manager = (
            staff.staff_contact(owner),
            staff.staff_contact(await staff.manager_user(session)),
        )
    version.status, version.pdf_s3_key, version.content_sha256 = "approved", key, pdf_sha
    deal.low_ask_count = 0  # §12.2 rule 4 counts low asks per open negotiation: a new version starts one
    await session.flush()
    # 27 Dec (live test): the new quotation is our answer to whatever the AI was holding the buyer for; an old
    # open request kept it saying "our team will confirm the price" after the price was sent
    await deal_svc.close_open_requests(session, deal, actor, now, _ANSWERED, outcome="quotation_sent")
    grant, channel, address = await issue_grant(
        session,
        version=version,
        approval_id=approval.id,
        policy=policy,
        contact=contact,
        sha=sha,
        s=s,
        actor=actor,
        channel_override=await _unconfirmed_number_route(session, deal, contact),
    )
    await record(
        session,
        actor,
        "quote.approved",
        "quote_version",
        version.id,
        after={"status": "approved", "pdf_s3_key": key, "pdf_sha256": pdf_sha, "grant_id": grant.id},
        timeline=Timeline(
            "quote_approved",
            f"{kind.title()} quote {quote.number} v{version.version_no} approved ({policy}); ready to send",
            deal.id,
            contact.id,
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
        emit=Emit(
            ev.QUOTE_APPROVED,
            "quote",
            quote.id,
            QuoteApproved(
                approval_ref=approval.id,
                quote_ref=quote.id,
                quote_version_ref=version.id,
                deal_ref=deal.id,
                contact_ref=contact.id,
                kind=kind,
                grant_ref=grant.id,
                channel=channel,
                to_address=address,
                pdf_s3_key=key,
                body=body,
                subject=subject,
                content_sha256=sha,
                buyer_timezone=contact.timezone,
                buyer_country=await buyer_country(session, deal),
                language=contact.language,
                salesperson=salesperson,
                manager=manager,
            ),
        ),
    )
    if channel != "email" and await _copy_by_email(session, deal, contact):
        await _send_copy(
            session,
            s,
            version=version,
            deal=deal,
            contact=contact,
            first=grant,
            message=(subject, body),
            kind="final_quote" if kind == "final" else "quote",
            actor=actor,
        )
    return grant


async def _copy_by_email(session: AsyncSession, deal: Deal, contact: Contact) -> bool:
    """19 Dec (Hamthan: "every quotation is also copied to email; this rule only for the email channel"): an
    approved quotation sent on Telegram or WhatsApp also goes by email, always to an address that is theirs
    for sure: confirmed in the contact check (✓✓), or they wrote to us from it. 27 Dec (#406, Hamthan: "email
    always gets the double confirmation, after that we send"): also when they asked for the copy (#148), since
    a typing mistake would send it to a stranger; it goes the moment they confirm (`copy_once_confirmed`).
    Never when they stopped email (§8.1: a stop counts where it was said, #147); never the other way round: an
    emailed quote stays an email."""
    if not contact.email or contact.anonymised_at is not None:
        return False
    if "email" in await deal_svc.stopped_channels(session, contact.id):
        return False
    return await deal_svc.email_trusted(session, contact)


CopyChannel = Literal["email", "telegram"]
# channel -> (audit action, timeline kind, timeline line, why automation is asked)
_COPIES: Final[dict[CopyChannel, tuple[str, str, str, Literal["also_email", "telegram_linked"]]]] = {
    "email": (
        "quote.also_by_email",
        "quote_email_copy",
        "The same quotation also goes to the buyer's confirmed email",
        "also_email",
    ),
    "telegram": (
        "quote.sent_on_telegram",
        "quote_telegram_copy",
        "The buyer opened our Telegram link: the same quotation goes there now",
        "telegram_linked",
    ),
}


async def _send_copy(
    session: AsyncSession,
    s: BusinessSettings,
    *,
    version: QuoteVersion,
    deal: Deal,
    contact: Contact,
    first: QuoteSendGrant,
    message: tuple[str | None, str],
    kind: Literal["quote", "final_quote"],
    actor: Actor,
    channel: CopyChannel = "email",
) -> QuoteSendGrant:
    """#148 (16 Dec): the same approved quotation on another channel of the buyer as well, with its own
    single-use grant (as the D32 fallback); the address comes from the contact record."""
    action, event_kind, line, why = _COPIES[channel]
    subject, body = message
    assert version.content_sha256 is not None  # approved: the PDF's hash is frozen
    sha = priced_content_sha256(body, version.content_sha256)
    grant, _, address = await issue_grant(
        session,
        version=version,
        approval_id=first.approval_id,
        policy=cast("GrantPolicy", first.policy),
        contact=contact,
        sha=sha,
        s=s,
        actor=actor,
        channel_override=channel,
    )
    await record(
        session,
        actor,
        action,
        "quote_version",
        version.id,
        after={"grant_id": grant.id},
        timeline=Timeline(
            event_kind,
            line,
            deal.id,
            contact.id,
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
        emit=Emit(
            ev.QUOTE_RESEND_REQUESTED,
            "quote_version",
            version.id,
            QuoteResendRequested(
                grant_ref=grant.id,
                deal_ref=deal.id,
                contact_ref=contact.id,
                kind=kind,
                channel=channel,
                to_address=address,
                body=body,
                subject=subject,
                pdf_s3_key=version.pdf_s3_key,
                content_sha256=sha,
                buyer_timezone=contact.timezone,
                language=contact.language,
                why=why,
            ),
        ),
    )
    return grant


async def quote_by_email_too(
    session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor, *, guest: bool = False
) -> QuoteEmailCopy:
    """#148 (16 Dec): the buyer asked, in any words, for the quotation by email as well. From now on every
    approved version of the deal also goes by email; one already approved goes by email at once (the same
    PDF and message, its own email grant). #406 (27 Dec): only to an address they confirmed; one they did not
    is shown to them once more, and their yes sends it. `guest` (28 Dec): a website chat on the enquiry of a
    buyer we know from elsewhere: only that buyer's own confirmed email counts, else our team checks."""
    deal.quote_also_email = True
    contact = await deal_svc.contact_of(session, deal)
    if not await deal_svc.email_trusted(session, contact):
        if guest:
            return "team_checks"
        return "unconfirmed" if await deal_svc.ask_email_again(session, contact) else "no_email"
    return await _copy_issued(session, deps, deal, contact, actor)


async def copy_once_confirmed(session: AsyncSession, deps: CrmDeps, contact: Contact, actor: Actor) -> int:
    """#406 (27 Dec): the buyer just confirmed their email, after a quotation already went to the chat: that
    quotation goes to the email now, for each of their open orders (one order per product). Not when a newer
    version waits for approval: that one goes to both. Returns how many were sent."""
    deals = await session.scalars(
        select(Deal)
        .where(
            Deal.primary_contact_id == contact.id,
            Deal.stage.in_([stage.value for stage in OPEN_STAGES]),
            Deal.deleted_at.is_(None),
        )
        .order_by(Deal.created_at)
    )
    sent = 0
    for deal in list(deals):
        if await _newest_status(session, deal) in _ISSUED and await _copy_by_email(session, deal, contact):
            sent += await _copy_issued(session, deps, deal, contact, actor) == "now"
    return sent


async def send_once_linked(session: AsyncSession, deps: CrmDeps, deal: Deal, actor: Actor) -> bool:
    """27 Dec (live check): the AI tells a buyer who chose Telegram "on Telegram once you open the link, until
    then by email". The link was opened after the approval, and nothing came: now this order's approved
    quotation goes to the chat, once. Only the order the link was made for, never the buyer's other orders.
    Not for a buyer who chose another channel, nor after a stop on Telegram."""
    contact = await deal_svc.contact_of(session, deal)
    if contact.preferred_channel != "telegram" or not contact.telegram_chat_id:
        return False
    if "telegram" in await deal_svc.stopped_channels(session, contact.id):
        return False
    if await _newest_status(session, deal) not in _ISSUED:
        return False
    return await _copy_issued(session, deps, deal, contact, actor, channel="telegram") == "now"


async def _newest_status(session: AsyncSession, deal: Deal) -> str | None:
    """A newer version that waits for approval goes to every channel itself: the old one is not sent again."""
    return await session.scalar(
        select(QuoteVersion.status)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.deal_id == deal.id)
        .order_by(QuoteVersion.created_at.desc())
        .limit(1)
    )


async def _copy_issued(
    session: AsyncSession,
    deps: CrmDeps,
    deal: Deal,
    contact: Contact,
    actor: Actor,
    *,
    channel: CopyChannel = "email",
) -> Literal["now", "on_approval", "already"]:
    """The deal's approved quotation on one more channel, once: the same PDF and message, its own grant."""
    version = await session.scalar(
        select(QuoteVersion)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .where(Quote.deal_id == deal.id, QuoteVersion.status.in_(_ISSUED))
        .order_by(QuoteVersion.created_at.desc())
        .limit(1)
    )
    if version is None or version.pdf_s3_key is None or version.content_sha256 is None:
        return "on_approval"
    grants = list(
        (
            await session.execute(
                select(QuoteSendGrant)
                .where(QuoteSendGrant.quote_version_id == version.id)
                .order_by(QuoteSendGrant.issued_at)
            )
        ).scalars()
    )
    if not grants:
        return "on_approval"
    if any(g.channel == channel for g in grants):
        return "already"
    quote = await session.get(Quote, version.quote_id)
    assert quote is not None
    s = await deps.settings.get(session)
    # the message the buyer got: the same document, dated the day the quotation was issued
    issued_on = local_today(grants[0].issued_at, s)
    doc = await build_document(
        session, deps, quote=quote, version=version, contact=contact, issued_on=issued_on
    )
    subject, body = quote_message(doc)
    if deps.continue_link is not None and (url := deps.continue_link(deal.id)):  # #299
        body = f"{body}\n\n{TEXTS.get('buyer.continue_chat', doc.lang, url=url)}"
    kind: Literal["quote", "final_quote"] = "final_quote" if version.kind == "final" else "quote"
    await _send_copy(
        session,
        s,
        version=version,
        deal=deal,
        contact=contact,
        first=grants[0],
        message=(subject, body),
        kind=kind,
        actor=actor,
        channel=channel,
    )
    return "now"


async def _emailed(session: AsyncSession, version: QuoteVersion) -> bool:
    """The quotation already has an email of its own: the copy of a chat quotation (19 Dec, #148), or an
    earlier fallback."""
    return (
        await session.scalar(
            select(QuoteSendGrant.id)
            .where(
                QuoteSendGrant.quote_version_id == version.id,
                QuoteSendGrant.channel == "email",
                QuoteSendGrant.revoked_at.is_(None),
            )
            .limit(1)
        )
    ) is not None


async def resend_by_email(session: AsyncSession, deps: CrmDeps, p: QuoteNotDelivered) -> bool:
    """D32 "A WhatsApp quote not delivered in 10 minutes goes by email with the same approved quote (its own
    single-use grant for the email channel) -> the salesperson is told to call". The grant binds the exact
    content hash automation reported; the email address comes from the contact record. True when the buyer has
    it by email.

    #382 (27 Dec): the same for a chat quotation that never left (`p.why`: WhatsApp's 24 hours are over, no
    account for the channel ...): it was approved, and nobody heard that it went nowhere. Never the same
    quotation twice by email."""
    old = await session.get(QuoteSendGrant, p.grant_ref)
    if old is None or old.revoked_at is not None or p.deal_ref is None:
        return False
    version = await session.get(QuoteVersion, old.quote_version_id)
    deal = await session.get(Deal, p.deal_ref)
    if version is None or deal is None or version.status not in _ISSUED:
        return False  # superseded meanwhile: the newer version is what the buyer should get
    contact = await deal_svc.contact_of(session, deal)
    actor = Actor.system("quote_delivery")
    name = _CHAT_NAMES.get(old.channel, old.channel)
    left = p.why is None  # D32: it went out, and was not delivered within the wait
    reason = "" if left else f" ({phone.plain_reason(p.status, p.why, old.channel)})"
    ended = f"{name} quote was not delivered in time" if left else f"{name} quote did not go out{reason}"
    if await _emailed(session, version):
        await deal_svc.add_note(
            session, deal, "delivery", f"The {ended}; the buyer has the same quote by email", actor
        )
        return True
    if not contact.email or "email" in await deal_svc.stopped_channels(session, contact.id):
        no_email = "the buyer stopped our emails" if contact.email else "there is no email"
        what = f"the {name} quote was not delivered" if left else f"the {ended}"
        await phone.tell_salesperson(
            session,
            deal,
            f"{what} and {no_email}",
            severity="held" if left else "not_sent",
            message_ref=None if left else p.message_ref,
        )
        return False
    s = await deps.settings.get(session)
    grant, _, address = await issue_grant(
        session,
        version=version,
        approval_id=old.approval_id,
        policy=cast("GrantPolicy", old.policy),
        contact=contact,
        sha=p.content_sha256,
        s=s,
        actor=actor,
        channel_override="email",
    )
    await record(
        session,
        actor,
        "quote.resent_by_email",
        "quote_version",
        version.id,
        after={"grant_id": grant.id, "undelivered_message": p.message_ref},
        timeline=Timeline(
            "quote_resent",
            f"The {ended}; the same quote was sent by email",
            deal.id,
            contact.id,
            ref_type="quote_version",
            ref_id=str(version.id),
        ),
        emit=Emit(
            ev.QUOTE_RESEND_REQUESTED,
            "quote_version",
            version.id,
            QuoteResendRequested(
                grant_ref=grant.id,
                deal_ref=deal.id,
                contact_ref=contact.id,
                kind=p.kind,
                channel="email",
                to_address=address,
                body=p.body,
                subject=p.subject,
                pdf_s3_key=p.pdf_s3_key,
                content_sha256=p.content_sha256,
                buyer_timezone=contact.timezone,
                language=contact.language,
            ),
        ),
    )
    return True
