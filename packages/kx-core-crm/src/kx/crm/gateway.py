"""kx.core.contracts implementations: what the AI may ask of the CRM, the send-grant check, and the
approval-status reader automation's alert ladder needs.

Every method runs in its own CRM transaction. DealContext is assembled field by field from
buyer-safe data: no cost, markup, margin range or floor is ever read into it, and `allowed_prices` is
the closed list of amounts the AI may say (issued quote lines + totals + issued counter offers; built by
`kx.crm.quotes.allowed`, which a salesperson's own reply is checked against too).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from contextlib import AbstractAsyncContextManager
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal, TypeGuard, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.causes import FIXES
from kx.core.contracts import (
    AiRole,
    AllowedPrice,
    BuyerAddress,
    BuyerEnquiries,
    CartonPlan,
    ChangeField,
    ChangeType,
    Channel,
    ChannelLink,
    ChatDeal,
    CheckKind,
    ContactCheckView,
    ContactOutcome,
    ContactPatch,
    ContactView,
    CounterVerdict,
    DealContext,
    DealStage,
    DeliveryEstimateView,
    DeliveryTerms,
    EnquiryView,
    FollowUpOutcome,
    KnownAnswer,
    OptOutScope,
    OrderChange,
    OrderChangeResult,
    OrderView,
    QualifyResult,
    QuoteEmailCopy,
    QuoteLineView,
    QuoteView,
    RequirementPatch,
    RequirementView,
    VariantView,
    WebEnquiry,
)
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.identity import phone_kind, recipient_hash
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.crm._shared import english as message_english
from kx.crm._shared import staff
from kx.crm._shared.buyer_channels import WRITTEN_CHANNELS
from kx.crm._shared.journal import Actor
from kx.crm.approvals import service as approvals
from kx.crm.assignment import service as assignment
from kx.crm.catalogue import variants
from kx.crm.change_requests import service as change_requests
from kx.crm.change_requests.cards import OPEN as OPEN_REQUESTS
from kx.crm.contacts import consent
from kx.crm.deals import (
    enquiries,
    followups,
    identity,
    links,
    qualify,
    reach,
    reminders,
    takeover,
    visitors,
    whose_chat,
    winback,
)
from kx.crm.deals import service as deal_svc
from kx.crm.deps import CrmDeps
from kx.crm.models import (
    Approval,
    ChangeRequest,
    Company,
    Contact,
    Deal,
    DealRequirement,
    DeliveryEstimateRow,
    Product,
    QuoteLine,
    QuoteVersion,
    Task,
)
from kx.crm.negotiation import order_changes, reviews, summary
from kx.crm.negotiation import service as negotiation
from kx.crm.pricing.service import (
    best_lane,
    build_delivery_estimate,
    current_costing,
    lead_time_text,
)
from kx.crm.quotes import buyer_changes, grants, issuing
from kx.crm.quotes import delivery as quote_delivery
from kx.crm.quotes import service as quotes
from kx.crm.quotes.allowed import issued_offer, with_order
from kx.crm.quotes.order import order_now
from kx.crm.rules import pause_reason


# ---------------------------------------------------------------- buyer-safe views (pure)
def contact_view(c: Contact, company: Company | None, offered: Collection[str] = ()) -> ContactView:
    """The deal's buyer as the AI reads them; `guest_view` for a website chat that is not on their record.
    `offered`: a phone or email they gave on the website and still have to confirm (`visitors.offered`): not
    asked for again."""
    return ContactView(
        contact_id=c.id,
        name=c.full_name,
        company=company.name if company else None,
        language=c.language,
        timezone=c.timezone,
        preferred_channel=c.preferred_channel,
        has_phone=bool(c.phone_e164 or c.whatsapp_e164) or "phone" in offered,
        has_email=bool(c.email) or "email" in offered,
        phone_verified=c.phone_verified_at is not None,
        phone_status=c.phone_status,
        phone_kind=phone_kind(number) if (number := c.whatsapp_e164 or c.phone_e164) else None,
        quote_channel=_quote_channel(c),
        email_ref=_ref("email", c.email),
        phone_ref=_ref("phone", c.phone_e164 or c.whatsapp_e164),
        whatsapp_ref=_ref("phone", c.whatsapp_e164),
        confirmed=identity.is_confirmed(c),  # #179: the double tick
    )


def guest_view(c: Contact, own: Contact | None, *, our_link: bool) -> ContactView:
    """28 Dec (Hamthan, fix.md 3): a website chat on the enquiry of a buyer we know from elsewhere. It reads
    what was typed in it (`own`) and that we can reach the buyer; never their name, company, phone or email. A
    visitor who came from the link in our own message to them (`our_link`) is greeted by the saved name."""
    typed = contact_view(own, None) if own is not None else None
    saved = contact_view(c, None)
    return saved.model_copy(
        update={
            "name": (typed.name if typed is not None else None) or (c.full_name if our_link else None),
            "preferred_channel": (typed.preferred_channel if typed is not None else None)
            or saved.preferred_channel,
            "has_phone": saved.has_phone or (typed is not None and typed.has_phone),
            "has_email": saved.has_email or (typed is not None and typed.has_email),
            "email_ref": typed.email_ref if typed is not None else None,
            "phone_ref": typed.phone_ref if typed is not None else None,
            "whatsapp_ref": typed.whatsapp_ref if typed is not None else None,
            "confirmed": typed.confirmed if typed is not None else False,
            "records": (own.id,) if own is not None else (),  # what was said here before the join is theirs
            "guest": True,
        }
    )


def _is_check_kind(kind: str) -> TypeGuard[CheckKind]:
    return kind in identity.CHECK_KINDS


def _ref(kind: Literal["email", "phone"], address: str | None) -> str | None:
    """WP-H7: the stored address as a hash (ContactView.email_ref / phone_ref)."""
    if not address:
        return None
    try:
        return recipient_hash(kind, address)
    except ValueError:
        return None


def _quote_channel(c: Contact) -> str | None:
    """Where an approved quotation would go, by the rule that sends it (`grants.recipient`), so the AI tells
    the buyer the truth (live Telegram test, 3 Dec)."""
    try:
        return grants.recipient(c)[0]
    except RuleViolation:
        return None


def _delivery_terms(value: str | None) -> DeliveryTerms | None:
    """#322: the stored answer as the contract's type (the column's check allows only these two)."""
    if value == "collect":
        return "collect"
    if value == "deliver":
        return "deliver"
    return None


def _int(value: object) -> int | None:
    return int(str(value)) if value not in (None, "") else None


def requirement_view(
    r: DealRequirement, sku: str | None, packing: str | None = None, name: str | None = None
) -> RequirementView:
    """The line as the AI reads it: the units first, the pieces (or kg) beside them (#362, 26 Dec: a line
    in units holds the units; the pieces are worked out here)."""
    spec = r.spec or {}
    pieces, units = deal_svc.quantity_in_pieces(r)
    return RequirementView(
        requirement_id=r.id,
        product_sku=sku,
        product_text=r.product_text,
        item_name=name,
        spec=r.spec,
        quantity=pieces,
        unit=r.unit,
        application=r.application,
        delivery_country=r.delivery_country,
        delivery_city=r.delivery_city,
        needed_by=r.needed_by,
        delivery_terms=_delivery_terms(r.delivery_terms),
        units=units,
        unit_label=packing,
        pieces_per_unit=r.pieces_per_unit or 1,
        carton_pcs=_int(spec.get("carton_pcs")),
        cartons=_int(spec.get("cartons")),
        carton_plan=spec.get("carton_plan"),
        carton_units=Decimal(str(spec["carton_units"])) if spec.get("carton_units") else None,  # #284
    )


def enquiry_view(e: enquiries.Enquiry) -> EnquiryView:
    """#365: one enquiry as the buyer reads it: products, delivery, date and the quotation they were sent."""
    first = e.requirements[0]
    place = ", ".join(x for x in (first.delivery_city, first.delivery_country) if x)
    return EnquiryView(
        number=e.deal.number,
        stage=e.stage,
        opened_on=e.deal.created_at.date(),
        products=tuple(deal_svc.line_text(r) for r in e.requirements),
        delivery=place or None,
        collect=first.delivery_terms == "collect",
        needed_by=next((r.needed_by for r in e.requirements if r.needed_by), None),
        quote=quote_view(e.quote.number, e.quote.version, e.quote.lines) if e.quote is not None else None,
    )


def quote_view(number: str, v: QuoteVersion, lines: list[QuoteLine]) -> QuoteView:
    return QuoteView(
        quote_number=number,
        version_no=v.version_no,
        status=v.status,
        currency=v.currency,
        total=v.total,
        valid_until=v.valid_until,
        delivery_time_text=v.delivery_time_text,
        vat_rate=v.vat_rate,
        incoterm=v.incoterm + (f" {v.delivery_place}" if v.delivery_place else ""),
        lines=tuple(
            QuoteLineView(
                description=ln.description,
                quantity=ln.quantity,
                unit="units" if ln.pieces_per_unit > 1 else ln.unit,  # #362: a line in units
                unit_price=ln.unit_price,
                line_total=ln.line_total,
                pieces_per_unit=ln.pieces_per_unit,
            )
            for ln in lines
            if ln.line_type != "freight"
        ),
        # #322: the freight line apart, so a one-product quote with freight is still one item for the AI
        freight=sum((ln.line_total for ln in lines if ln.line_type == "freight"), Decimal(0)) or None,
    )


log = get_logger(__name__)
# §16: no follow-up after the final quote (READY_TO_CLOSE stops them for good; none on PAYMENT, WON, LOST)
# #246: a version drafted and not yet approved (a new draft would supersede it)
_WAITING_APPROVAL: Final = ("draft", "pending_approval", "overdue")
_ASSIGNMENT: Final = Actor.system("assignment")


class CrmGatewayImpl:
    """kx.core.contracts.CrmGateway for agents. Construct once with the process's Databases + CrmDeps."""

    def __init__(self, databases: Databases, deps: CrmDeps, visit: uuid.UUID | None = None) -> None:
        self._dbs = databases
        self._deps = deps
        self._visit = (
            visit  # the website chat this gateway speaks for (28 Dec); None = a channel of their own
        )

    def _tx(self) -> AbstractAsyncContextManager[AsyncSession]:
        return self._dbs.transaction(LogicalDb.CRM)

    def for_visit(self, visit: uuid.UUID) -> CrmGatewayImpl:
        return CrmGatewayImpl(self._dbs, self._deps, visit)

    async def continue_visit(self, visit: uuid.UUID, deal_id: uuid.UUID) -> None:
        async with self._tx() as s:
            await visitors.note_visit(s, visit, deal_id, own_link=True)

    async def _typed_on(self, s: AsyncSession, deal: Deal) -> Contact | None:
        """The record this chat may read and confirm: the deal's buyer, or, on a website chat that is not
        theirs, what was typed in it (None: nothing yet)."""
        contact = await deal_svc.contact_of(s, deal)
        if self._visit is None or not visitors.is_guest(contact, self._visit):
            return contact
        return await visitors.record_of(s, self._visit)

    async def resolve_deal(
        self,
        channel: Channel,
        address: str | None,
        visitor_ref: uuid.UUID | None,
        current: uuid.UUID | None = None,
    ) -> uuid.UUID:
        async with self._tx() as s:
            deal = await deal_svc.resolve_deal(
                s, channel, address, visitor_ref, Actor.system(f"inbound:{channel}"), current=current
            )
            await self._with_salesperson(s, deal)
            return deal.id

    async def _with_salesperson(self, s: AsyncSession, deal: Deal) -> None:
        """27 Dec: every chat has its salesperson from the first message."""
        if deal.owner_user_id is None:
            deal = await deal_svc.get_deal(s, deal.id, lock=True)
            await assignment.assign_quietly(s, self._deps, deal, _ASSIGNMENT)
        await assignment.alert_when_known(s, self._deps, deal, _ASSIGNMENT)

    async def deal_of_chat(
        self, channel: Channel, address: str, *, on_thread: uuid.UUID | None, current: uuid.UUID | None = None
    ) -> ChatDeal:
        actor = Actor.system(f"inbound:{channel}")
        async with self._tx() as s:
            chat = await whose_chat.deal_of_chat(
                s, channel, address, on_thread=on_thread, current=current, actor=actor
            )
            if chat.deal.id != on_thread:
                await self._with_salesperson(s, chat.deal)
            return ChatDeal(deal_id=chat.deal.id, contact_id=chat.writer_id, visit=chat.visit)

    async def deal_context(self, deal_id: uuid.UUID) -> DealContext:
        async with self._tx() as s:
            return await build_context(s, self._deps, deal_id, visit=self._visit)

    async def buyer_reach(self, deal_id: uuid.UUID) -> reach.BuyerReach:
        """#382 (27 Dec): the buyer's own addresses, for the app's address book. Not part of the agents'
        `CrmGateway`: an AI agent never sees an address."""
        async with self._tx() as s:
            return await reach.buyer_reach(s, await deal_svc.get_deal(s, deal_id))

    async def buyer_address(self, deal_id: uuid.UUID) -> BuyerAddress | None:
        """28 Dec (fix.md 46): `BuyerAddresses`, for a follow-up that is due now (never for the agents)."""
        async with self._tx() as s:
            deal = await s.get(Deal, deal_id)
            return None if deal is None else await reach.address_now(s, await deal_svc.contact_of(s, deal))

    async def update_requirement(self, deal_id: uuid.UUID, patch: RequirementPatch, actor: AiRole) -> None:
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            before = await buyer_changes.order_facts(s, deal.id)
            await deal_svc.patch_requirement(s, deal, patch, Actor.ai(actor), visit=self._visit)
            await assignment.alert_when_known(s, self._deps, deal, _ASSIGNMENT)
            await qualify.order_saved(s, self._deps, deal, before, Actor.ai(actor))

    async def open_deal(
        self, deal_id: uuid.UUID, first_line: RequirementPatch, actor: AiRole, *, separate_order: bool = False
    ) -> uuid.UUID:
        """#115 (D6b): a new deal for the same buyer, for a new product or a separate order (#223)."""
        async with self._tx() as s:
            from_deal = await deal_svc.get_deal(s, deal_id, lock=True)
            opened = await deal_svc.open_deal_for_product(
                s,
                from_deal,
                first_line,
                Actor.ai(actor),
                separate_order=separate_order,
                visit=self._visit,
            )
            await assignment.alert_when_known(s, self._deps, opened, _ASSIGNMENT)
            await qualify.after_save(s, self._deps, opened)
            return opened.id

    async def other_deal(self, deal_id: uuid.UUID, number: str) -> uuid.UUID:
        """#115 (D6b): another open deal of the same buyer, by its number."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id)
            return (await deal_svc.other_open_deal(s, deal, number, self._visit)).id

    async def link_telegram(self, deal_id: uuid.UUID, chat_id: str, actor: AiRole) -> ChannelLink:
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            linked = await links.link_telegram(s, deal, chat_id, Actor.ai(actor))
            sent = linked.outcome == "linked" and await issuing.send_once_linked(
                s, self._deps, deal, Actor.ai(actor)
            )
            await qualify.after_save(s, self._deps, deal)
        if sent:
            log.info("gateway.quote_on_telegram", deal_ref=str(deal_id), outcome="on_link")
        await self._look_at_their_others(deal_id)
        return linked

    async def answer_known(self, deal_id: uuid.UUID, answer: KnownAnswer, actor: AiRole) -> bool:
        """28 Dec (fix.md 1): their answer to "have you ordered with us before?" on Telegram."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            joined = await links.known_before(s, deal, answer == "yes", Actor.ai(actor))
            await assignment.alert_when_known(s, self._deps, deal, _ASSIGNMENT)
            await qualify.after_save(s, self._deps, deal)
        log.info("gateway.known_before", deal_ref=str(deal_id), answer=answer, joined=joined)
        await self._look_at_their_others(deal_id)
        return joined

    async def buyer_enquiries(self, deal_id: uuid.UUID) -> BuyerEnquiries:
        """#365 (26 Dec): the list a phone gets when it opens the website's Telegram link."""
        async with self._tx() as s:
            latest, earlier, more = await enquiries.buyer_enquiries(s, await deal_svc.get_deal(s, deal_id))
        return BuyerEnquiries(
            latest=enquiry_view(latest) if latest is not None else None,
            earlier=tuple(enquiry_view(e) for e in earlier),
            more=more,
        )

    async def link_whatsapp(self, deal_id: uuid.UUID, phone: str, actor: AiRole) -> ChannelLink:
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            linked = await links.link_whatsapp(s, deal, phone, Actor.ai(actor))
            await qualify.after_save(s, self._deps, deal)
        await self._look_at_their_others(deal_id)
        return linked

    async def plan_cartons(
        self,
        deal_id: uuid.UUID,
        requirement_id: uuid.UUID,
        units_per_carton: Decimal | None,
        *,
        confirmed: bool,
        source: Literal["ai_suggestion", "buyer"],
        actor: AiRole,
    ) -> CartonPlan | None:
        """4 Dec: the shipping cartons of one line (the backend counts them; the AI only suggests a size).
        #284 (16 Dec): the size in units per carton."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            plan = await deal_svc.plan_cartons(
                s,
                deal,
                requirement_id,
                units_per_carton,
                confirmed=confirmed,
                source=source,
                actor=Actor.ai(actor),
            )
        return CartonPlan.model_validate(plan) if plan is not None else None

    async def set_contact(self, deal_id: uuid.UUID, patch: ContactPatch, actor: AiRole) -> ContactOutcome:
        """Save what the buyer gave and say what became of the phone and email they typed (#175, #188,
        #297): never whose they are."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            before = deal.primary_contact_id
            contact = await deal_svc.patch_contact(s, deal, patch, Actor.ai(actor), visit=self._visit)
            await assignment.alert_when_known(s, self._deps, deal, _ASSIGNMENT)
            outcome = await deal_svc.contact_outcome(
                s, deal, contact, patch, moved=deal.primary_contact_id != before
            )
            await qualify.after_save(s, self._deps, deal)
        await self._look_at_their_others(deal_id)
        return outcome

    async def _look_at_their_others(self, deal_id: uuid.UUID) -> None:
        """fix.md 45 (28 Dec): a name, phone, email or channel belongs to the buyer, so their other deals may
        have waited for just that. Each in a transaction of its own: one that fails changes nothing for the
        rest, nor for what the buyer said."""
        async with self._tx() as s:
            waiting = await qualify.others_waiting(s, deal_id)
        for other in waiting:
            try:
                async with self._tx() as s:
                    await qualify.after_save(s, self._deps, await deal_svc.get_deal(s, other, lock=True))
            except Exception as exc:
                log.warning(
                    "gateway.other_deal_not_checked",
                    deal_ref=str(other),
                    error=type(exc).__name__,
                    cause="other_deal_not_checked",
                    fix=FIXES["other_deal_not_checked"],
                    exc_info=True,
                )

    async def contact_check(self, deal_id: uuid.UUID, actor: AiRole) -> ContactCheckView:
        """#179 (16 Dec): the details the buyer is shown to confirm, from the CRM (the AI never sees them)."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            if (contact := await self._typed_on(s, deal)) is None:
                return ContactCheckView()
            show = await identity.contact_check(s, deal, contact, Actor.ai(actor))
            return ContactCheckView(details=tuple((k, v) for k, v in show.items() if _is_check_kind(k)))

    async def note_probable_buyer(
        self, deal_id: uuid.UUID, earlier_deals: tuple[uuid.UUID, ...], actor: AiRole
    ) -> None:
        """#182: "probably <buyer>" for the salesperson, from the same browser's earlier visits."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id)
            contact = await deal_svc.contact_of(s, deal)
            await identity.note_probable_buyer(s, deal, contact, earlier_deals, Actor.ai(actor))

    async def confirm_contact(self, deal_id: uuid.UUID, wrong: tuple[CheckKind, ...], actor: AiRole) -> bool:
        """#179: the buyer's answer to the check (read by the AI from their message, #301). A quotation that
        went to the chat before the email was confirmed goes to the email now (#406)."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            if (contact := await self._typed_on(s, deal)) is None:
                return False
            ticked = await identity.confirm_contact(
                s, deal, contact, wrong, actor=Actor.ai(actor), now=self._deps.now()
            )
            copies = await issuing.copy_once_confirmed(s, self._deps, contact, Actor.ai(actor))
        if copies:
            log.info("gateway.quote_email_copy", deal_ref=str(deal_id), outcome="on_confirm", copies=copies)
        return ticked

    async def price_by_hand(self, deal_id: uuid.UUID, why: str, actor: AiRole) -> QualifyResult:
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            result = await qualify.report(s, self._deps, deal, why, Actor.ai(actor))
        log.info("gateway.price_by_hand", deal_ref=str(deal_id), qualified=result.qualified)
        return result

    async def request_quote(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        """Draft the quote. A product the AI may not price (custom, printed, unpriced: D8) becomes a
        "Pricing needed" task; a quantity below the MOQ or outside the tiers becomes a change request (D12).
        Either way the buyer is told the sales team prepares the quotation; the AI never guesses a price.
        The first quotation needs no request: the CRM drafts it when the deal qualifies (#246, fix.md 45), so
        a version still waiting for approval is never drafted again (a second draft would supersede it); both
        take the deal row first. An expired quotation is asked for again here."""
        async with self._tx() as s:
            await deal_svc.get_deal(s, deal_id, lock=True)
            latest = await quotes.latest_version(s, deal_id)
            if latest is not None and latest.status in _WAITING_APPROVAL:
                log.info("gateway.quote_already_waiting", deal_ref=str(deal_id), status=latest.status)
                return
            await quotes.draft_first_quote(s, self._deps, deal_id, Actor.ai(actor))

    async def quote_by_email_too(self, deal_id: uuid.UUID, actor: AiRole) -> QuoteEmailCopy:
        """#148 (16 Dec): the buyer asked for the quotation by email as well (the AI read it in any words)."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            guest = visitors.is_guest(await deal_svc.contact_of(s, deal), self._visit)
            outcome = await issuing.quote_by_email_too(s, self._deps, deal, Actor.ai(actor), guest=guest)
        log.info("gateway.quote_email_copy", deal_ref=str(deal_id), outcome=outcome)
        return outcome

    async def evaluate_counter(
        self,
        deal_id: uuid.UUID,
        ask_unit_price: Decimal | None,
        ask_quantity: Decimal | None,
        channel: Channel,
        basis: str | None = None,
        *,
        words: str = "",
        said_at: datetime | None = None,
    ) -> CounterVerdict:
        async with self._tx() as s:
            return await negotiation.evaluate_counter(
                s,
                self._deps,
                deal_id,
                ask_unit_price=ask_unit_price,
                ask_quantity=ask_quantity,
                channel=channel,
                actor=Actor.ai(AiRole.DEAL_CLOSER),
                basis=basis,
                words=words,
                said_at=said_at,
            )

    async def change_order(
        self, deal_id: uuid.UUID, change: OrderChange, buyer_words: str, actor: AiRole
    ) -> OrderChangeResult:
        async with self._tx() as s:
            result = await order_changes.change_order(
                s, self._deps, deal_id, change, words=buyer_words, actor=Actor.ai(actor)
            )
        log.info(
            "gateway.order_change", deal_ref=str(deal_id), outcome=result.kind, confirmed=change.confirmed
        )
        return result

    async def take_our_price(self, deal_id: uuid.UUID, actor: AiRole) -> bool:
        async with self._tx() as s:
            return await order_changes.take_our_price(s, self._deps, deal_id, Actor.ai(actor))

    async def drop_change(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView | None:
        async with self._tx() as s:
            return await order_changes.drop_change(s, self._deps, deal_id, Actor.ai(actor))

    async def pause_ai(self, deal_id: uuid.UUID, reason: str, actor: AiRole) -> None:
        """D65 (#113): a review for the salesperson (the AI is never turned off here; it keeps the buyer
        engaged). A price below the minimum is a price request of the CRM's own (`evaluate_counter`)."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            if deal.opted_out_at is not None:  # WP-G4c: the buyer stopped everything; nothing to pause
                log.info("gateway.pause_skipped", reason=reason, why="opted_out")
            else:
                db_reason = pause_reason(reason)
                await reviews.pause_ai(
                    s,
                    self._deps,
                    deal,
                    reason=db_reason,
                    event_reason="exception" if db_reason == "exception" else "manual",
                    actor=Actor.ai(actor),
                )

    async def read_back_terms(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView:
        async with self._tx() as s:
            return await summary.show(s, self._deps, deal_id, Actor.ai(actor))

    async def mark_agreed(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        """19 Dec: the AI drafts the final quote only on the buyer's yes to the summary it showed last."""
        async with self._tx() as s:
            await summary.confirm(s, self._deps, deal_id, Actor.ai(actor))

    async def schedule_follow_up(
        self, deal_id: uuid.UUID, due_at: datetime, reason: str, *, call: bool = False
    ) -> FollowUpOutcome:
        """A reminder the buyer asked for. §16 (4 Dec SRS review): never after the final quote
        (READY_TO_CLOSE stops them for good, none on PAYMENT or WON), on a closed deal, an opted-out buyer or
        while the team paused follow-ups. #378 (26 Dec): then, and more than a month ahead, the team is told
        instead of nothing."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            wish = reminders.Wish(due_at, reason, call=call)
            return await reminders.buyer_asked(
                s, deal, wish, Actor.ai(AiRole.FOLLOW_UP), now=self._deps.now()
            )

    async def delivery_estimate(self, deal_id: uuid.UUID) -> DeliveryEstimateView | None:
        async with self._tx() as s:
            return await delivery_view(s, self._deps, deal_id)

    async def product_variants(
        self, website_product_id: str, *, deal_id: uuid.UUID | None = None
    ) -> tuple[VariantView, ...]:
        """D61: what the AI may say about a website product's variants: packing, availability as a word,
        the quantities where a better price starts. Never an amount. #91: availability for the quantity the
        buyer gave on the deal (else the item's MOQ)."""
        async with self._tx() as s:
            demand = await variants.demand_for(s, deal_id, website_product_id) if deal_id else ()
            return await variants.variants_of(s, website_product_id, demand=demand, now=self._deps.now())

    async def website_enquiry(self, visitor_ref: uuid.UUID, enquiry: WebEnquiry) -> uuid.UUID:
        """CT-01 (WP-C3): the enquiry desk in one transaction. A person who fills in the form asked to be
        contacted, so the deal gets its salesperson (and the DEAL_ASSIGNED alert) even when some §5 fields are
        still missing; the salesperson completes them."""
        actor = Actor.system("website_enquiry")
        async with self._tx() as s:
            deal = await deal_svc.open_web_enquiry(s, visitor_ref, actor)
            await deal_svc.patch_contact(s, deal, enquiry.contact, actor, visit=visitor_ref)
            if enquiry.requirement is not None:
                await deal_svc.patch_requirement(s, deal, enquiry.requirement, actor, visit=visitor_ref)
            await deal_svc.add_note(s, deal, "enquiry", enquiry.summary, actor)
            await qualify.after_save(s, self._deps, deal)
            await assignment.assign(s, self._deps, deal, _ASSIGNMENT)
        await self._look_at_their_others(deal.id)
        return deal.id

    async def realert(
        self, deal_id: uuid.UUID, why: str, channel: Channel, actor: AiRole, *, words: str = ""
    ) -> None:
        """D65 (#113): the buyer asked again about an open request, or wrote on a taken-over channel nobody
        answered within the fallback hours: the AI gave a holding line and whoever has to answer is reminded,
        with the buyer's words (at most once an hour)."""
        now, by = self._deps.now(), Actor.ai(actor)
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            asked = why == "open_request"
            if asked and await change_requests.asked_again(s, deal, words=words, actor=by, now=now):
                return
            await takeover.realert(s, deal, why, channel, by, now=now, words=words)

    async def add_timeline(self, deal_id: uuid.UUID, kind: str, summary: str, actor: AiRole) -> None:
        async with self._tx() as s:
            await deal_svc.add_note(s, await deal_svc.get_deal(s, deal_id), kind, summary, Actor.ai(actor))

    async def record_message(
        self,
        deal_id: uuid.UUID,
        direction: Literal["in", "out"],
        channel: Channel,
        text: str,
        actor: AiRole,
        *,
        at: datetime | None = None,
    ) -> None:
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=direction == "in")
            await deal_svc.add_message(
                s, deal, direction=direction, channel=channel, text=text, actor=Actor.ai(actor), at=at
            )
            if direction == "in":
                # §16 "the buyer replies -> the pending follow-ups are cancelled" (D63), on the website chat
                # and calls too (the written chats do it in `jobs`); before, a buyer who answered in the
                # site chat still got the day-N follow-up (4 Dec SRS review)
                await followups.on_buyer_message(s, await self._deps.settings.get(s), deal, self._deps.now())

    async def save_english(self, line_id: int, original: str, english: str) -> bool:
        async with self._tx() as s:
            return await message_english.save(s, line_id, original, english)

    async def save_winback(self, deal_id: uuid.UUID, task_ref: uuid.UUID, text: str | None) -> bool:
        async with self._tx() as s:
            return await winback.save_draft(s, deal_id, task_ref, text)

    async def raise_change_request(
        self,
        deal_id: uuid.UUID,
        type: ChangeType,
        buyer_text: str,
        fields: tuple[ChangeField, ...],
        actor: AiRole,
        *,
        ai_answer: str | None = None,
        chat_before: str | None = None,
    ) -> uuid.UUID:
        """§13 / D12: the salesperson gets a card; the AI only acknowledges ("within 4 working hours"). A
        quantity the price list does not cover and (28 Dec) a question: the manager is told as well."""
        async with self._tx() as s:
            cr = await change_requests.raise_change_request(
                s,
                self._deps,
                deal_id,
                type=type,
                buyer_text=buyer_text,
                fields=fields,
                actor=Actor.ai(actor),
                ai_answer=ai_answer,
                chat_before=chat_before,
            )
            return cr.id

    async def set_cover_note(self, deal_id: uuid.UUID, note: str, actor: AiRole) -> None:
        """D9: the AI's "open to discuss" line for the message of the quote waiting for approval."""
        async with self._tx() as s:
            await quotes.set_cover_note(s, deal_id, note, Actor.ai(actor))

    async def record_opt_out(
        self,
        deal_id: uuid.UUID,
        *,
        scope: OptOutScope,
        exact_words: str,
        reason: str | None,
        decided_by: str,
        actor: AiRole,
        deletion_request: bool = False,
        channel: str = "crm",
    ) -> bool:
        """§8.1 step 6: the AI read a stop in a sentence. It may only ADD a stop. #124: a deletion request
        stops every channel and alerts the manager. `channel`: where the buyer said it (the website chat
        shows its own confirmation, step 3). False: see `consent.check_with_buyer`."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            said_by = None
            if await self._need_not_be_the_buyer(s, deal):
                own = await visitors.record_of(s, self._visit) if self._visit is not None else None
                if deletion_request or own is None or channel not in WRITTEN_CHANNELS:
                    await consent.check_with_buyer(
                        s, deal, words=exact_words, deletion_request=deletion_request, actor=Actor.ai(actor)
                    )
                    return False
                # they wrote from an address typed in that website chat: no more messages there (29 Dec)
                said_by, scope = own, cast("OptOutScope", channel)
            await consent.record_opt_out(
                s,
                self._deps,
                deal,
                scope=scope,
                words=exact_words,
                reason=reason,
                decided_by=decided_by,
                source="ai",
                actor=Actor.ai(actor),
                deletion_request=deletion_request,
                channel=channel,
                said_by=said_by,
            )
            return True

    async def _need_not_be_the_buyer(self, s: AsyncSession, deal: Deal) -> bool:
        """This website chat is on a saved buyer's enquiry, and did not come from the link in our own message
        to that buyer: whoever writes in it may be somebody else."""
        contact = await deal_svc.contact_of(s, deal)
        if self._visit is None or not visitors.is_guest(contact, self._visit):
            return False
        return not await visitors.came_by_our_link(s, self._visit, deal.id)

    async def flag_unclear_stop(
        self, deal_id: uuid.UUID, *, exact_words: str, live: bool, actor: AiRole
    ) -> None:
        """§8.1 step 6, unclear: pause follow-ups; ask once (live) or hand it to the salesperson."""
        async with self._tx() as s:
            deal = await deal_svc.get_deal(s, deal_id, lock=True)
            await consent.flag_unclear_stop(
                s, self._deps, deal, words=exact_words, live=live, actor=Actor.ai(actor)
            )


async def _seen_contact(s: AsyncSession, deal: Deal, visit: uuid.UUID | None) -> ContactView:
    contact = await deal_svc.contact_of(s, deal)
    if visit is not None and visitors.is_guest(contact, visit):
        own = await visitors.record_of(s, visit)
        return guest_view(contact, own, our_link=await visitors.came_by_our_link(s, visit, deal.id))
    company = await s.get(Company, contact.company_id) if contact.company_id else None
    joined = await visitors.records_of(s, contact)
    typed = await visitors.offered(s, contact)
    return contact_view(contact, company, typed).model_copy(update={"records": joined})


async def build_context(
    s: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID, *, visit: uuid.UUID | None = None
) -> DealContext:
    """`visit`: the website chat that asks; it reads what the visit may see (`visitors`)."""
    deal = await deal_svc.get_deal(s, deal_id)
    settings = await deps.settings.get(s)
    req_rows = (
        (
            await s.execute(
                select(DealRequirement, Product.sku, Product.erp_packing, Product.name)
                .outerjoin(Product, Product.id == DealRequirement.product_id)
                .where(DealRequirement.deal_id == deal.id, DealRequirement.deleted_at.is_(None))
                .order_by(DealRequirement.created_at)
            )
        )
        .tuples()
        .all()
    )
    offer = await issued_offer(s, deal.id)
    order = await order_now(s, deps, deal)  # 28 Dec: one reading of the order as it is discussed now
    view = await summary.view_of(s, deal, order)
    latest_quote: QuoteView | None = None
    prices: tuple[AllowedPrice, ...] = ()
    if offer is not None:
        latest_quote = quote_view(offer.number, offer.version, offer.lines)
        prices = with_order(offer.prices, order)
    left = await negotiation.steps_left(s, deal, settings, order)
    quiet, fallback = await takeover.channel_state(s, settings, deal, deps.now())
    estimate = await _latest_estimate(s, deal.id)
    owner = await staff.owner_of(s, deal)
    ours = order.main if order.version is not None else None
    in_the_making = await order_changes.revision_waiting(s, deal)
    return DealContext(
        deal_id=deal.id,
        number=deal.number,
        stage=DealStage(deal.stage),
        ai_enabled=deal.ai_enabled and settings.flag("ai_enabled", True),
        currency=deal.currency,
        contact=await _seen_contact(s, deal, visit),
        requirements=tuple(requirement_view(*row) for row in req_rows),
        missing_fields=await deal_svc.missing_for(s, deal),
        latest_quote=latest_quote,
        allowed_prices=prices,
        concessions_left=left,
        estimated_delivery=(estimate.confirmed_date or estimate.estimated_delivery) if estimate else None,
        next_action_at=deal.next_action_at,
        salesperson_name=owner.full_name if owner else None,
        change_request_hours=settings.change_request_sla_working_hours,
        ai_paused_reason=deal.ai_paused_reason,
        team_available=settings.alert_window().contains(deps.now()),
        open_request=await takeover.open_request(s, deal),
        quiet_channels=quiet,
        fallback_channels=fallback,
        other_open_deals=await deal_svc.other_open_deals(s, deal, visit),  # #115 (D6b)
        agreement=await summary.agreement_state(s, deal, view),  # 19 Dec: confirm twice, then locked
        latest_offer=None if ours is None else ours.unit_price,
        latest_offer_quantity=None if ours is None else ours.quantity,
        salesperson_phone=owner.phone_e164 if owner else None,  # 19 Dec (Q1): the work phone
        revision_waiting=in_the_making,
        quote_expired=order.expired and in_the_making is None,
        order=view,
        team_questions=await change_requests.team_questions(s, deal.id, deps.now()),  # #376
    )


async def _latest_estimate(s: AsyncSession, deal_id: uuid.UUID) -> DeliveryEstimateRow | None:
    stmt = (
        select(DeliveryEstimateRow)
        .where(DeliveryEstimateRow.deal_id == deal_id)
        .order_by(DeliveryEstimateRow.created_at.desc(), DeliveryEstimateRow.id.desc())
        .limit(1)
    )
    return (await s.execute(stmt)).scalar_one_or_none()


async def delivery_view(s: AsyncSession, deps: CrmDeps, deal_id: uuid.UUID) -> DeliveryEstimateView | None:
    """v1 (`features.delivery_calc` off, D14): the delivery time on the quote (never the buyer's own date
    before a salesperson approved it), else the product's default (D10). v2: the latest estimate, or a fresh
    one (stored as training data) once product + quantity are known."""
    settings = await deps.settings.get(s)
    if not settings.feature_delivery_calc:
        text = await quote_delivery.our_time(s, await quotes.latest_version(s, deal_id))
        if text is None:
            reqs = await deal_svc.requirements_of(s, deal_id)
            product = await s.get(Product, reqs[0].product_id) if reqs and reqs[0].product_id else None
            text = lead_time_text(product) if product is not None else None
        return None if text is None else DeliveryEstimateView(lead_time_text=text)
    est = await _latest_estimate(s, deal_id)
    if est is None:
        deal = await deal_svc.get_deal(s, deal_id)
        reqs = await deal_svc.requirements_of(s, deal_id)
        if not reqs or reqs[0].product_id is None or reqs[0].quantity is None:
            return None
        now, req = deps.now(), reqs[0]
        costing = await current_costing(s, req.product_id, now)
        est = await build_delivery_estimate(
            s,
            deal,
            req,
            costing=costing,
            lane=await best_lane(s, req.delivery_country, req.delivery_port),
            now=now,
        )
    return DeliveryEstimateView(
        estimated_ready=est.estimated_ready,
        estimated_delivery=est.confirmed_date or est.estimated_delivery,
        confirmed=est.confirmed_date is not None,
    )


class GrantConsumerImpl:
    """kx.core.contracts.GrantConsumer: automation calls this right before a priced message leaves."""

    def __init__(self, databases: Databases, deps: CrmDeps) -> None:
        self._dbs = databases
        self._deps = deps

    async def consume_grant(
        self, grant_id: uuid.UUID, content_sha256: str, message_id: uuid.UUID, recipient_hash: str
    ) -> bool:
        async with self._dbs.transaction(LogicalDb.CRM) as s:
            settings = await self._deps.settings.get(s)
            return await grants.consume_grant(
                s,
                settings,
                grant_id=grant_id,
                sha=content_sha256,
                message_id=message_id,
                rcpt_hash=recipient_hash,
                now=self._deps.now(),
            )


class ApprovalStatusReaderImpl:
    """Satisfies kx.automation's ApprovalStatusReader (structural Protocol, not imported): the reminder
    ladder asks before every step whether an approval or a change request still waits for a human, so a
    decided one never rings anyone's phone (§16)."""

    def __init__(self, databases: Databases) -> None:
        self._dbs = databases

    async def is_pending(self, approval_ref: uuid.UUID) -> bool:
        async with self._dbs.transaction(LogicalDb.CRM) as s:
            status = await s.scalar(select(Approval.status).where(Approval.id == approval_ref))
            if status is not None:
                return status in approvals.OPEN
            alerted = ChangeRequest.alert_ref == approval_ref
            card = (
                await s.execute(select(ChangeRequest.status, ChangeRequest.waits_for).where(alerted))
            ).first()
            if card is not None:  # 28 Dec: one that waits for the buyer or an approval rings nobody
                return card.status in OPEN_REQUESTS and card.waits_for == "team"
            # D66: a review (its task) waits until a person answers
            task = await s.scalar(select(Task.status).where(Task.id == approval_ref))
        return task == "open"
