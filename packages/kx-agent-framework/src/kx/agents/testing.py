"""Test doubles shipped with the package (used by our tests, the offline eval runner and app tests).

`ScriptedChatModel`: langchain-core's fake chat models cannot bind tools or return structured output,
so this one replays scripted AIMessages (with tool_calls) and pydantic objects for
`with_structured_output`. `FakeCrmGateway` implements the CrmGateway Protocol in memory.
"""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Final, Literal

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, PrivateAttr

from kx.core.contracts import (
    AiRole,
    AllowedPrice,
    BuyerEnquiries,
    CartonPlan,
    Changed,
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
    CounterVerdictKind,
    DealContext,
    DealStage,
    DeliveryEstimateView,
    FollowUpOutcome,
    KnownAnswer,
    LinkOutcome,
    OptOutScope,
    OrderChange,
    OrderChangeResult,
    OrderLineView,
    OrderView,
    OtherDeal,
    OutboundRequest,
    QualifyResult,
    QuoteEmailCopy,
    QuoteLineView,
    QuoteView,
    RequirementPatch,
    RequirementView,
    VariantView,
    WebEnquiry,
)
from kx.core.dates import long_date
from kx.core.errors import NotFound, RuleViolation
from kx.core.identity import recipient_hash
from kx.core.money import plain
from kx.core.units import per_words, quantity_words

# #229 (16 Dec): the line the first reply of a conversation gets when it does not say it is the AI assistant
# (AgentService's default company name; the app passes the real one)
INTRO: Final = "I'm Zara, the company's AI assistant!"
INTRO_AR: Final = "أنا زارا، المساعدة الذكية لشركة the company!"


class ScriptedChatModel(BaseChatModel):
    """Replays `script` in order; str -> AIMessage, BaseModel/dict -> structured output item, an exception ->
    raised."""

    script: list[Any]
    _i: int = PrivateAttr(default=0)
    _calls: list[list[BaseMessage]] = PrivateAttr(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[list[BaseMessage]]:
        return self._calls

    def _next(self) -> Any:
        if self._i >= len(self.script):
            raise AssertionError(f"ScriptedChatModel exhausted after {self._i} calls")
        item = self.script[self._i]
        self._i += 1
        if isinstance(item, Exception):  # a model that fails here
            raise item
        return item

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self._calls.append(list(messages))
        item = self._next()
        msg = item if isinstance(item, AIMessage) else AIMessage(content=str(item))
        if msg.usage_metadata is None:
            msg = msg.model_copy(
                update={"usage_metadata": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}
            )
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._generate(messages, stop, None, **kwargs)

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: Any = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, AIMessage]:
        return self

    def with_structured_output(
        self, schema: Any, *, include_raw: bool = False, **kwargs: Any
    ) -> Runnable[LanguageModelInput, Any]:
        def run(messages: Any) -> Any:
            self._calls.append(list(messages) if isinstance(messages, list) else [])
            item = self._next()
            return item if isinstance(item, BaseModel) else schema.model_validate(item)

        return RunnableLambda(run)


def tool_call(name: str, args: dict[str, Any] | None = None, call_id: str | None = None) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args or {}, "id": call_id or f"call_{name}", "type": "tool_call"}],
    )


def order_of(quote: QuoteView, *, needed_by: date | None = None, city: str | None = None) -> OrderView:
    """28 Dec (fix.md 28): the order as quoted, everything known, nothing shown to the buyer yet."""
    lines = tuple(
        OrderLineView(
            description=ln.description,
            quantity=ln.quantity,
            unit=ln.unit,
            pieces_per_unit=ln.pieces_per_unit,
            unit_price=ln.unit_price,
            line_total=ln.line_total,
            line_no=n,
        )
        for n, ln in enumerate(quote.lines, start=1)
    )
    return OrderView(
        kind="final",
        lines=lines,
        currency=quote.currency,
        subtotal=sum((ln.line_total for ln in quote.lines), Decimal(0)) + (quote.freight or 0),
        freight=quote.freight,
        needed_by=needed_by,
        delivery_time=quote.delivery_time_text,
        city=city,
        incoterm=quote.incoterm,
        complete=True,
    )


def make_deal(
    stage: DealStage = DealStage.NEW,
    *,
    ai_enabled: bool = True,
    currency: str = "AED",
    allowed: Sequence[tuple[str, str]] = (),
    missing: Sequence[str] = (),
    language: str = "en",
    unit_price: str | None = None,
    pieces_per_unit: int = 1,
) -> DealContext:
    """A deal for the tests; with `unit_price` a sent one-line quote of 50,000 pieces (#362: with
    `pieces_per_unit` above 1, in units of that many pieces, priced per unit)."""
    quote = None
    if unit_price is not None:
        qty = Decimal(50_000) / pieces_per_unit
        quote = QuoteView(
            quote_number="Q-1001",
            version_no=1,
            status="sent",
            currency=currency,
            total=Decimal(unit_price) * qty,
            valid_until=None,
            lines=(
                QuoteLineView(
                    description="PET bottle 500 ml",
                    quantity=qty,
                    unit="units" if pieces_per_unit > 1 else "pcs",
                    unit_price=Decimal(unit_price),
                    line_total=Decimal(unit_price) * qty,
                    pieces_per_unit=pieces_per_unit,
                ),
            ),
        )
    return DealContext(
        deal_id=uuid.uuid7(),
        number="D-1001",
        stage=stage,
        ai_enabled=ai_enabled,
        currency=currency,
        contact=ContactView(
            contact_id=uuid.uuid7(),
            name="Omar",
            company="Gulf Foods",
            language=language,
            timezone="Asia/Dubai",
            preferred_channel="whatsapp",
            has_phone=True,
            has_email=False,
            phone_verified=True,
        ),
        requirements=(),
        missing_fields=tuple(missing),
        latest_quote=quote,
        allowed_prices=tuple(
            AllowedPrice(amount=Decimal(a), currency=currency, label=lbl) for a, lbl in allowed
        ),
        concessions_left=3,
        estimated_delivery=None,
        next_action_at=None,
        order=None if quote is None else order_of(quote),
        latest_offer=None if quote is None else quote.lines[0].unit_price,
        latest_offer_quantity=None if quote is None else quote.lines[0].quantity,
    )


def _ref(kind: Literal["email", "phone"], address: str | None) -> str | None:
    """As the CRM's ContactView.email_ref / phone_ref (WP-H7): the stored address as a hash."""
    if not address:
        return None
    try:
        return recipient_hash(kind, address)
    except ValueError:
        return None


def _refused(reason: str, patch: RequirementPatch) -> bool:
    """As the CRM: a date that has passed, or cartons nobody can count, refuse only a patch that has them."""
    if reason == "past_date":
        return patch.needed_by is not None
    if reason == "carton_unknown":
        return (patch.unit or "").casefold().startswith("carton")
    return True


_LINE_FIELDS: Final = (
    "product_sku",
    "product_text",
    "application",
    "delivery_country",
    "delivery_city",
    "needed_by",
    "delivery_terms",
    "unit",
)


def _with_patch(lines: Sequence[RequirementView], patch: RequirementPatch) -> tuple[RequirementView, ...]:
    """The deal's lines after a save: on the line it names (or the deal's only one), else a new line."""
    given = {f: v for f in _LINE_FIELDS if (v := getattr(patch, f)) is not None}
    old = next((r for r in lines if r.requirement_id == patch.requirement_id), None)
    if old is None and patch.requirement_id is None and len(lines) == 1 and not patch.same_deal:
        old = lines[0]
    if patch.units is not None:
        given |= {"units": patch.units, "quantity": patch.units * (old.pieces_per_unit if old else 1)}
    elif patch.quantity is not None:
        given |= {"units": None, "quantity": patch.quantity}
    if old is not None:
        return tuple(r.model_copy(update=given) if r is old else r for r in lines)
    blank = {"product_sku": None, "product_text": None, "quantity": None, "unit": "pcs", "application": None}
    where = {"delivery_country": None, "delivery_city": None, "needed_by": None}
    return (*lines, RequirementView(requirement_id=uuid.uuid4(), spec={}, **(blank | where | given)))


# 28 Dec (fix.md 45): the details a save may be the last to bring, named as the CRM's `rules.missing_fields`
_DETAILS_OF: Final[dict[str, tuple[str, ...]]] = {
    "product_sku": ("product", "product_details"),
    "product_text": ("product",),
    "units": ("quantity",),
    "quantity": ("quantity",),
    "delivery_city": ("delivery_place",),
    "delivery_terms": ("delivery_place",),
    "needed_by": ("needed_by",),
    "name": ("contact_name",),
    "phone": ("contact_phone_or_email",),
    "email": ("contact_phone_or_email", "email_address"),
    "whatsapp": ("contact_phone_or_email", "whatsapp_number"),
    "preferred_channel": ("preferred_channel",),
}


def _given(patch: RequirementPatch | ContactPatch) -> frozenset[str]:
    fields = (f for f in _DETAILS_OF if getattr(patch, f, None) is not None)
    return frozenset(d for f in fields for d in _DETAILS_OF[f])


def _line_words(line: OrderLineView) -> str:
    return quantity_words(line.quantity or Decimal(0), line.pieces_per_unit, line.unit)


def _new_quantities(order: OrderView, change: OrderChange) -> dict[int, Decimal]:
    named = {c.line_no: c.quantity for c in change.lines}
    if change.quantity is not None and not named:
        named = {order.lines[0].line_no or 1: change.quantity}
    return named


def _changed_order(order: OrderView, change: OrderChange) -> tuple[OrderView, tuple[Changed, ...]]:
    """The order with what the buyer changed, at the price of the line, as the CRM words it."""
    said: list[Changed] = []
    lines: list[OrderLineView] = []
    named = _new_quantities(order, change)
    for old in order.lines:
        new, no = named.get(old.line_no or 1), old.line_no if len(order.lines) > 1 else None
        line = old
        if new is not None and new != old.quantity:
            total = None if old.unit_price is None else old.unit_price * new
            line = old.model_copy(update={"quantity": new, "line_total": total})
            said.append(Changed(field="quantity", now=_line_words(line), was=_line_words(old), line_no=no))
        lines.append(line)
    update: dict[str, Any] = {"lines": tuple(lines)}
    if change.needed_by is not None and change.needed_by != order.needed_by:
        was = None if order.needed_by is None else long_date(order.needed_by)
        day = long_date(change.needed_by)
        said.append(Changed(field="delivery_date", now=day, was=was, day=change.needed_by))
        update |= {"needed_by": change.needed_by, "delivery_time": f"by {day}", "from_buyer": True}
    if change.city is not None and change.city != order.city:
        said.append(Changed(field="delivery_place", now=change.city, was=order.city))
        update |= {"city": change.city, "country": change.country or order.country}
    if change.collect is not None and change.collect != order.collect:
        now = "collection from our factory" if change.collect else "delivery"
        said.append(Changed(field="collection", now=now))
        update["collect"] = change.collect
    totals = [ln.line_total for ln in lines]
    known = [t for t in totals if t is not None]
    update["subtotal"] = sum(known, order.freight or Decimal(0)) if len(known) == len(totals) else None
    if said:
        update |= {"state": "open", "asks": 0, "changes": tuple(said)}
    return order.model_copy(update=update), tuple(said)


_SAYS: Final[dict[str, str]] = {
    "quantity": "",
    "delivery_date": "delivery by ",
    "delivery_place": "delivery to ",
}


def _in_words(changed: Sequence[Changed]) -> str:
    return "; ".join(
        f"{_SAYS.get(c.field, '')}{c.now}{f' instead of {c.was}' if c.was else ''}" for c in changed
    )


def _discussed(order: OrderView) -> str:
    """What is discussed now, several lines with their numbers (as the CRM's `_in_lines`)."""
    return "; ".join(
        (f"{ln.line_no}. " if len(order.lines) > 1 else "") + f"{_line_words(ln)} of {ln.description}"
        for ln in order.lines
    )


class FakeCrmGateway:
    """In-memory CrmGateway. `secret_unit_cost` exists only to prove nothing exposes it."""

    def __init__(self, deal: DealContext, verdicts: Sequence[CounterVerdict] = ()) -> None:
        self.deal = deal
        self.verdicts = list(verdicts)
        self.secret_unit_cost = Decimal("0.1234")  # never part of any DTO
        self.calls: list[tuple[str, Any]] = []
        self.asks: list[tuple[Decimal | None, Decimal | None]] = []  # (price, quantity) as the CRM got them
        self.heard: list[str] = []  # 28 Dec: the buyer's own words, for the person who has to decide
        self.answers: list[tuple[str | None, str | None]] = []  # a card's AI answer and the message before
        self.english: dict[int, str] = {}  # #323: the English saved per timeline line
        self.bases: list[str | None] = []  # D67: what each counter was tied to
        self.said_at: list[datetime | None] = []  # when the buyer wrote each counter
        self.notes: list[str] = []  # what our salesperson reads on the deal
        self.left_at: list[datetime | None] = []  # when each message goes out, if it is kept back
        self.variants: dict[str, tuple[VariantView, ...]] = {}  # website product id -> its ERP items (D61)
        # #115 (D6b): the buyer's other deals, opened during a test (`deal` stays the live primary deal: tests
        # replace it to change what the AI sees)
        self.others: dict[uuid.UUID, DealContext] = {}
        self.refuse_update: str | None = None  # a RuleViolation reason update_requirement answers with
        self.resolved_current: uuid.UUID | None = None  # the `current` deal the last resolve_deal was given
        self.outcome: ContactOutcome | None = None  # #175 / #297: what set_contact answers (None = saved)
        # #179: what the contact check shows next (once: as the CRM, the same details are never shown twice)
        self.check: ContactCheckView = ContactCheckView()
        self.link_outcome: LinkOutcome = "linked"  # 19 Dec: what link_whatsapp and link_telegram answer
        self.ask_known = False  # 28 Dec: the Telegram account belongs to a saved buyer: the bot asks
        self.visits: list[uuid.UUID] = []  # 28 Dec: the website chats the AI asked the CRM for
        self.chats: list[tuple[str, str, uuid.UUID | None]] = []  # 29 Dec: whose message it is was asked
        self.chat_visit: uuid.UUID | None = None  # the writer is known only from this website visit
        self.unproven = False  # 28 Dec: this website chat need not be the buyer's: no stop, no deletion
        self.email_copy: QuoteEmailCopy = "on_approval"  # #148: what quote_by_email_too answers
        self.enquiries = BuyerEnquiries()  # #365: the list a Telegram link shows
        self.changes: list[OrderChange] = []  # #368: what the buyer wants changed on the quotation
        # what the CRM answers, in order; by default it saves the change and the whole order is shown again
        self.change_results: list[OrderChangeResult] = []
        self.refuse: dict[str, str] = {}  # a method's name -> the RuleViolation reason it answers with
        self.follow_up: FollowUpOutcome = "scheduled"  # #378: what became of the buyer's reminder

    def for_visit(self, visit: uuid.UUID) -> FakeCrmGateway:
        """The same CRM, as that website chat may see it (what it may see is the CRM's own business)."""
        self.visits.append(visit)
        return self

    async def continue_visit(self, visit: uuid.UUID, deal_id: uuid.UUID) -> None:
        self.calls.append(("continue_visit", (visit, deal_id)))

    async def answer_known(self, deal_id: uuid.UUID, answer: KnownAnswer, actor: AiRole) -> bool:
        self.calls.append(("answer_known", answer))
        return answer == "yes"

    async def resolve_deal(
        self,
        channel: Channel,
        address: str | None,
        visitor_ref: uuid.UUID | None,
        current: uuid.UUID | None = None,
    ) -> uuid.UUID:
        self.resolved_current = current
        if current is not None and current in self.others:  # the conversation stays on the deal it moved to
            return current
        return self.deal.deal_id

    async def deal_of_chat(
        self, channel: Channel, address: str, *, on_thread: uuid.UUID | None, current: uuid.UUID | None = None
    ) -> ChatDeal:
        """The enquiry the thread names, else the buyer's; `chat_visit`: only typed in a website chat."""
        self.chats.append((channel, address, on_thread))
        deal_id = on_thread or await self.resolve_deal(channel, address, None, current)
        contact = (await self.deal_context(deal_id)).contact.contact_id
        return ChatDeal(deal_id=deal_id, contact_id=contact, visit=self.chat_visit)

    async def deal_context(self, deal_id: uuid.UUID) -> DealContext:
        return self.others.get(deal_id, self.deal)

    async def update_requirement(self, deal_id: uuid.UUID, patch: RequirementPatch, actor: AiRole) -> None:
        self.calls.append(("update_requirement", patch))
        if self.refuse_update is not None and _refused(self.refuse_update, patch):
            raise RuleViolation("refused by the CRM", reason=self.refuse_update)
        deal = await self.deal_context(deal_id)
        await self._put(deal_id, requirements=_with_patch(deal.requirements, patch))
        await self._on_file(deal_id, _given(patch))

    async def _on_file(self, deal_id: uuid.UUID, details: Iterable[str]) -> None:
        """28 Dec (fix.md 45): as the CRM, the save that brings the last missing detail moves the deal."""
        deal, given = await self.deal_context(deal_id), frozenset(details)
        missing = tuple(d for d in deal.missing_fields if d not in given)
        if missing == deal.missing_fields:
            return
        complete = not missing and deal.stage is DealStage.NEW
        await self._put(
            deal_id, missing_fields=missing, stage=DealStage.QUALIFIED if complete else deal.stage
        )

    async def _put(self, deal_id: uuid.UUID, **update: Any) -> DealContext:
        saved = (await self.deal_context(deal_id)).model_copy(update=update)
        if deal_id in self.others:
            self.others[deal_id] = saved
        else:
            self.deal = saved
        return saved

    def _may(self, method: str) -> None:
        if (reason := self.refuse.get(method)) is not None:
            raise RuleViolation("refused by the CRM", reason=reason)

    async def open_deal(
        self, deal_id: uuid.UUID, first_line: RequirementPatch, actor: AiRole, *, separate_order: bool = False
    ) -> uuid.UUID:
        """#115 (D6b): a NEW deal for the same buyer, its first line the new product (#223: or a separate
        order)."""
        self.calls.append(
            ("open_deal", first_line) if not separate_order else ("open_deal_separate", first_line)
        )
        line = RequirementView(
            requirement_id=uuid.uuid4(),
            product_sku=first_line.product_sku,
            product_text=first_line.product_text,
            spec={},
            quantity=first_line.quantity,
            unit=first_line.unit or "pcs",
            application=None,
            delivery_country=None,
            delivery_city=None,
            needed_by=None,
        )
        new = (await self.deal_context(deal_id)).model_copy(
            update={
                "deal_id": uuid.uuid4(),
                "number": f"D-NEW-{len(self.others) + 1}",
                "stage": DealStage.NEW,
                "requirements": (line,),
                "latest_quote": None,
                "allowed_prices": (),
            }
        )
        self.others[new.deal_id] = new
        return new.deal_id

    async def other_deal(self, deal_id: uuid.UUID, number: str) -> uuid.UUID:
        self.calls.append(("other_deal", number))
        for d in (self.deal, *self.others.values()):
            if d.number == number and d.deal_id != deal_id:
                return d.deal_id
        raise NotFound(f"no other open deal {number!r}")

    async def link_telegram(self, deal_id: uuid.UUID, chat_id: str, actor: AiRole) -> ChannelLink:
        """4 Dec: the chat joins the deal's buyer; the conversation continues on that deal. #365: every
        phone that opens the link."""
        self.calls.append(("link_telegram", (deal_id, chat_id)))
        if self.link_outcome != "linked":
            return ChannelLink(outcome=self.link_outcome)
        return ChannelLink(deal_id=deal_id, ask_known=self.ask_known)

    async def buyer_enquiries(self, deal_id: uuid.UUID) -> BuyerEnquiries:
        """#365: what the CRM would list (tests set `enquiries`)."""
        self.calls.append(("buyer_enquiries", deal_id))
        return self.enquiries

    async def link_whatsapp(self, deal_id: uuid.UUID, phone: str, actor: AiRole) -> ChannelLink:
        """#165: the number joins the deal's buyer; the conversation continues on that deal."""
        self.calls.append(("link_whatsapp", (deal_id, phone)))
        if self.link_outcome != "linked":
            return ChannelLink(outcome=self.link_outcome)
        return ChannelLink(deal_id=deal_id)

    async def plan_cartons(
        self,
        deal_id: uuid.UUID,
        requirement_id: uuid.UUID,
        units_per_carton: Decimal | None,
        *,
        confirmed: bool,
        source: str,
        actor: AiRole,
    ) -> CartonPlan | None:
        """4 Dec / #284: 20 units of 1,000 pieces on every line; cartons in units, rounded up (the CRM's
        way)."""
        self.calls.append(("plan_cartons", (units_per_carton, confirmed, source)))
        if units_per_carton is None:
            return None
        cartons = int((Decimal(20) / units_per_carton).to_integral_value(rounding=ROUND_CEILING))
        return CartonPlan(
            pieces=Decimal(20_000),
            pieces_per_carton=int(units_per_carton * 1000),
            cartons=cartons,
            source="buyer" if source == "buyer" else "ai_suggestion",
            status="confirmed" if confirmed else "suggested",
            units=Decimal(20),
            units_per_carton=units_per_carton,
        )

    async def set_contact(self, deal_id: uuid.UUID, patch: ContactPatch, actor: AiRole) -> ContactOutcome:
        """As the CRM: the details land on the deal's contact (a tool reads them back). A test sets `outcome`
        to play a detail that belongs to another saved buyer (#175, #297)."""
        self.calls.append(("set_contact", patch))
        if self.outcome is not None:
            return self.outcome
        c = self.deal.contact
        update = {
            "name": patch.name or c.name,
            "company": patch.company or c.company,
            "has_phone": c.has_phone or patch.phone is not None,
            "has_email": c.has_email or patch.email is not None,
            "preferred_channel": patch.preferred_channel or c.preferred_channel,
            "email_ref": _ref("email", patch.email) or c.email_ref,
            "phone_ref": _ref("phone", patch.phone) or c.phone_ref,
            "whatsapp_ref": _ref("phone", patch.whatsapp) or c.whatsapp_ref,
        }
        self.deal = self.deal.model_copy(update={"contact": c.model_copy(update=update)})
        await self._on_file(self.deal.deal_id, _given(patch))
        self._others_on_file(_given(patch))
        return ContactOutcome(
            phone="saved" if patch.phone else "none", email="saved" if patch.email else "none"
        )

    def _others_on_file(self, given: frozenset[str]) -> None:
        """A detail of the buyer counts for all their enquiries (28 Dec): the others may move with it."""

        def after(other: OtherDeal) -> OtherDeal:
            missing = tuple(d for d in other.missing if d not in given)
            moved = bool(other.missing) and not missing and other.stage is DealStage.NEW
            stage = DealStage.QUALIFIED if moved else other.stage
            return other.model_copy(update={"missing": missing, "stage": stage})

        others = tuple(after(o) for o in self.deal.other_open_deals)
        self.deal = self.deal.model_copy(update={"other_open_deals": others})

    async def contact_check(self, deal_id: uuid.UUID, actor: AiRole) -> ContactCheckView:
        """#179: the details a test set in `check`, shown once."""
        shown, self.check = self.check, ContactCheckView()
        if shown.details:
            self.calls.append(("contact_check", tuple(kind for kind, _ in shown.details)))
        return shown

    async def note_probable_buyer(
        self, deal_id: uuid.UUID, earlier_deals: tuple[uuid.UUID, ...], actor: AiRole
    ) -> None:
        self.calls.append(("note_probable_buyer", earlier_deals))

    async def confirm_contact(self, deal_id: uuid.UUID, wrong: tuple[CheckKind, ...], actor: AiRole) -> bool:
        self.calls.append(("confirm_contact", wrong))
        ticked = not wrong
        if ticked:
            c = self.deal.contact
            self.deal = self.deal.model_copy(update={"contact": c.model_copy(update={"confirmed": True})})
        return ticked

    async def price_by_hand(self, deal_id: uuid.UUID, why: str, actor: AiRole) -> QualifyResult:
        """28 Dec (fix.md 45): as the CRM, an order that cannot be completed moves as it is, once there is a
        product and a phone or an email."""
        self.calls.append(("price_by_hand", why))
        deal = await self.deal_context(deal_id)
        known = {
            "product": bool(deal.requirements),
            "contact_phone_or_email": deal.contact.has_phone or deal.contact.has_email,
        }
        if needs := tuple(d for d, there in known.items() if not there):
            return QualifyResult(qualified=False, missing_fields=needs)
        if deal.stage is DealStage.NEW:
            await self._put(deal_id, stage=DealStage.QUALIFIED)
        level: Literal["basic", "full"] = "basic" if deal.missing_fields else "full"
        return QualifyResult(qualified=True, missing_fields=deal.missing_fields, level=level)

    async def request_quote(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        self.calls.append(("request_quote", None))

    async def quote_by_email_too(self, deal_id: uuid.UUID, actor: AiRole) -> QuoteEmailCopy:
        self.calls.append(("quote_by_email_too", None))
        return self.email_copy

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
        self.calls.append(("evaluate_counter", ask_unit_price))
        self.said_at.append(said_at)
        self.asks.append((ask_unit_price, ask_quantity))
        self.bases.append(basis)
        self.heard.append(words)
        self._may("evaluate_counter")
        deal = await self.deal_context(deal_id)
        for reason, refused in (
            ("order_locked", deal.agreement == "locked"),
            ("revision_waiting", bool(deal.revision_waiting)),
        ):
            if refused:  # as the CRM, before anything is saved
                raise RuleViolation("no price talk on this order now", reason=reason)
        verdict = (
            self.verdicts.pop(0)
            if self.verdicts
            else CounterVerdict(
                kind=CounterVerdictKind.NEEDS_MANAGER,
                offer_unit_price=None,
                currency=self.deal.currency,
                concessions_left=0,
                # as kx.crm does: the manager is still deciding the last price
                reason="open_request" if self.deal.open_request == "special_price" else "below_range",
            )
        )
        await self._after_verdict(deal_id, verdict, ask_unit_price, ask_quantity)
        return verdict

    async def _after_verdict(
        self, deal_id: uuid.UUID, v: CounterVerdict, ask: Decimal | None, quantity: Decimal | None
    ) -> None:
        """As kx.crm does: an open request for the manager (D65), or our price on the order."""
        deal = await self.deal_context(deal_id)
        order = deal.order
        if v.kind is CounterVerdictKind.NEEDS_MANAGER:
            waits: tuple[str, ...] = ()
            if order is not None and order.lines and ask is not None:
                line = order.lines[0].model_copy(update={"quantity": quantity or order.lines[0].quantity})
                price = f"{v.currency} {plain(ask)} {per_words(line.pieces_per_unit, line.unit)}"
                waits = (f"the price they asked for: {price} for {_line_words(line)}",)
            if order is not None:
                order = order.model_copy(update={"waiting": waits, "complete": False})
            await self._put(deal_id, open_request="special_price", order=order)
        elif v.offer_unit_price is not None and order is not None and order.lines:
            main = order.lines[0]
            count = v.quantity or quantity or main.quantity or Decimal(0)
            line = main.model_copy(
                update={
                    "quantity": count,
                    "unit_price": v.offer_unit_price,
                    "line_total": v.offer_unit_price * count,
                }
            )
            rest = order.lines[1:]
            total = sum((ln.line_total or Decimal(0) for ln in (line, *rest)), order.freight or Decimal(0))
            order = order.model_copy(
                update={"lines": (line, *rest), "subtotal": total, "state": "open", "asks": 0}
            )
            await self._put(
                deal_id, order=order, latest_offer=v.offer_unit_price, latest_offer_quantity=count
            )

    async def change_order(
        self, deal_id: uuid.UUID, change: OrderChange, buyer_words: str, actor: AiRole
    ) -> OrderChangeResult:
        """28 Dec: as the CRM, a change is saved at once and the whole order is shown again for a clear yes;
        an order they agreed to opens only for a clear request to change it."""
        self.calls.append(("change_order", change))
        self.changes.append(change)
        self.heard.append(buyer_words)
        self._may("change_order")
        deal = await self.deal_context(deal_id)
        order = deal.order or OrderView(kind="final")
        result = self.change_results.pop(0) if self.change_results else _judged(deal, order, change)
        if result.kind in ("summary", "noted", "revision", "person"):
            after = result.order or order
            await self._put(
                deal_id,
                order=after,
                agreement=None,
                latest_offer=after.lines[0].unit_price if after.lines else None,
                latest_offer_quantity=after.lines[0].quantity if after.lines else None,
                revision_waiting=result.text if result.kind == "revision" else deal.revision_waiting,
            )
        return result

    async def take_our_price(self, deal_id: uuid.UUID, actor: AiRole) -> bool:
        """Nothing waits for our team any more, when a price of theirs was open (`waiting`)."""
        self.calls.append(("take_our_price", None))
        order = self.deal.order
        if order is None or not order.waiting:
            return False
        done = order.model_copy(update={"waiting": (), "complete": True})
        self.deal = self.deal.model_copy(update={"order": done, "open_request": None})
        return True

    async def drop_change(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView | None:
        """The order as quoted again; None when nothing was changed."""
        self.calls.append(("drop_change", None))
        deal = await self.deal_context(deal_id)
        if deal.order is None or not deal.order.changes or deal.latest_quote is None:
            return None
        order = order_of(deal.latest_quote)
        await self._put(deal_id, order=order, agreement=None)
        return order

    async def pause_ai(self, deal_id: uuid.UUID, reason: str, actor: AiRole) -> None:
        """D65: an open request on the deal; the AI is never turned off here (only an opt-out does that)."""
        self.calls.append(("pause_ai", reason))
        kind = "special_price" if reason == "below_range" else "review"
        self.deal = self.deal.model_copy(update={"open_request": self.deal.open_request or kind})

    async def realert(
        self, deal_id: uuid.UUID, why: str, channel: Channel, actor: AiRole, *, words: str = ""
    ) -> None:
        self.calls.append(("realert", why))
        self.heard.append(words)

    async def read_back_terms(self, deal_id: uuid.UUID, actor: AiRole) -> OrderView:
        """28 Dec: what the summary says; only a yes to this one counts."""
        self.calls.append(("read_back_terms", None))
        self._may("read_back_terms")
        deal = await self.deal_context(deal_id)
        order = deal.order
        if order is None or not order.complete:
            raise RuleViolation("our team decides something first", reason="order_not_ready")
        if deal.agreement == "locked":
            raise RuleViolation("the buyer agreed to this order already", reason="order_locked")
        shown = order.model_copy(update={"state": "shown", "asks": order.asks + 1})
        agreement = "to_confirm" if shown.kind == "final" else deal.agreement
        await self._put(deal_id, order=shown, agreement=agreement)
        return shown

    async def mark_agreed(self, deal_id: uuid.UUID, actor: AiRole) -> None:
        self.calls.append(("mark_agreed", None))
        self._may("mark_agreed")
        deal = await self.deal_context(deal_id)
        if deal.order is None or deal.order.state == "open":
            raise RuleViolation("the buyer has not seen this order", reason="terms_not_read_back")
        agreement = "locked" if deal.order.kind == "final" else deal.agreement
        order = deal.order.model_copy(update={"state": "confirmed"})
        await self._put(deal_id, order=order, agreement=agreement)

    async def schedule_follow_up(
        self, deal_id: uuid.UUID, due_at: datetime, reason: str, *, call: bool = False
    ) -> FollowUpOutcome:
        self.calls.append(("schedule_follow_up", due_at))
        return "team_told" if call else self.follow_up

    async def website_enquiry(self, visitor_ref: uuid.UUID, enquiry: WebEnquiry) -> uuid.UUID:
        self.calls.append(("website_enquiry", enquiry))
        return self.deal.deal_id

    async def product_variants(
        self, website_product_id: str, *, deal_id: uuid.UUID | None = None
    ) -> tuple[VariantView, ...]:
        return self.variants.get(website_product_id, ())

    async def delivery_estimate(self, deal_id: uuid.UUID) -> DeliveryEstimateView | None:
        return None

    async def add_timeline(self, deal_id: uuid.UUID, kind: str, summary: str, actor: AiRole) -> None:
        self.calls.append(("add_timeline", kind))
        self.notes.append(summary)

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
        self.calls.append(("record_message", direction))
        self.left_at.append(at)

    async def save_english(self, line_id: int, original: str, english: str) -> bool:
        self.calls.append(("save_english", line_id))
        self.english[line_id] = english
        return True

    async def save_winback(self, deal_id: uuid.UUID, task_ref: uuid.UUID, text: str | None) -> bool:
        self.calls.append(("save_winback", text))
        return True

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
        self.calls.append(("raise_change_request", (type, buyer_text, fields)))
        self.answers.append((ai_answer, chat_before))
        return uuid.uuid7()

    async def set_cover_note(self, deal_id: uuid.UUID, note: str, actor: AiRole) -> None:
        self.calls.append(("set_cover_note", note))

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
        self.calls.append(
            ("record_opt_out", {"scope": scope, "words": exact_words, "reason": reason, "channel": channel})
        )
        return not self.unproven

    async def flag_unclear_stop(
        self, deal_id: uuid.UUID, *, exact_words: str, live: bool, actor: AiRole
    ) -> None:
        self.calls.append(("flag_unclear_stop", {"words": exact_words, "live": live}))


def _judged(deal: DealContext, order: OrderView, change: OrderChange) -> OrderChangeResult:
    """What the CRM says to a change of the order the buyer has."""
    if change.quantity is not None and not change.lines and len(order.lines) > 1:
        return OrderChangeResult(kind="which_line", text=_discussed(order), reason="which_line")
    after, changed = _changed_order(order, change)
    if not changed:
        return OrderChangeResult(kind="same", text=_discussed(order), order=order)
    if deal.agreement == "locked" and not change.confirmed:
        return OrderChangeResult(kind="locked", text=_discussed(order), reason="order_locked")
    kind: Literal["summary", "noted"] = "summary" if after.complete else "noted"
    return OrderChangeResult(kind=kind, text=_in_words(changed), changed=changed, order=after)


class RecordingSender:
    def __init__(self) -> None:
        self.sent: list[OutboundRequest] = []

    async def send(self, request: OutboundRequest) -> uuid.UUID:
        self.sent.append(request)
        return uuid.uuid7()


_WORD = re.compile(r"\w+")


class HashEmbedder:
    """Deterministic bag-of-words embedder (1024-dim, L2-normalised): shared words => high cosine."""

    model = "hash-bow-1024"

    def __init__(self, dim: int = 1024, tokenize: Callable[[str], list[str]] | None = None) -> None:
        self._dim = dim
        self._tok = tokenize or (lambda t: _WORD.findall(t.lower()))

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self._dim
        for w in self._tok(text):
            v[int.from_bytes(hashlib.blake2b(w.encode(), digest_size=4).digest()) % self._dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._vec(text)
