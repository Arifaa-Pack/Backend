"""Deal (negotiation) graph: extract the buyer's ask -> CRM verdict -> reply by verdict -> guard.

The LLM never decides a price. It only (a) reads what the buyer asked for, which we cross-check
against the amounts actually present in the buyer's text, and (b) phrases a reply around the ONE price
the CRM's deterministic negotiation policy returned (the SRS §12.2).

The AI negotiates price only (§12, D12). Anything else the buyer asks for (product, specification,
printing, a quantity outside the tiers, delivery, samples, payment, other) becomes a change request for
the salesperson, and the reply is the fixed §13.1 sentence ("updated quotation within 4 working hours"),
never a promise. Payment is never discussed by the AI (§13 "Payment", D13).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from pydantic import BaseModel, Field

from kx.agents.graphs.compose import compose
from kx.agents.llm.service import ModelSet
from kx.agents.roles.registry import Phrase, team_member
from kx.agents.router.service import PAYMENT_TOPIC
from kx.agents.runtime.context import AgentContext
from kx.core.contracts import (
    AllowedPrice,
    ChangeField,
    ChangeType,
    CounterVerdict,
    CounterVerdictKind,
    DealStage,
)
from kx.core.logging import content, get_logger
from kx.core.money import MONEY_PLACES, display, plain, q
from kx.core.price_guard import extract_prices

log = get_logger(__name__)
_RULES = (
    "Never offer a longer delivery time as a concession. Never mention payment, an advance, credit or "
    "bank details. Do not mention any other price."
)
# D67 (#9): how the offer names what the buyer gave for it (goodwill: nothing to name)
_TRADE: dict[str, str] = {
    "quantity_increase": " for the larger quantity",
    "repeat_order": " for regular orders",
    "firm_order": " for a firm order today",
    "other_pitch": ", in return for the commitment the buyer offered",
}
# §13 "Payment: any payment topic ... always go to the salesperson". Deterministic, before the LLM.


class BuyerAsk(BaseModel):
    intent: Literal["counter", "accept", "question", "reject", "change"]
    ask_unit_price: Decimal | None = Field(default=None, description="Per-piece price the buyer proposed")
    ask_quantity: Decimal | None = Field(default=None, description="Quantity in pieces, if stated")
    currency: str | None = None
    change_type: ChangeType | None = Field(
        default=None,
        description="intent=change only: product/spec/printing/quantity/delivery/samples/payment/other",
    )
    change_field: str | None = Field(
        default=None, description="intent=change only: e.g. delivery_time, product, printing, incoterm"
    )
    requested: str | None = Field(default=None, description="intent=change only: what the buyer asked for")
    # D67 (#9): what the buyer gives in return besides more quantity; the CRM allows a further step for it
    basis: Literal["none", "repeat_order", "firm_order", "other_pitch"] = Field(
        default="none",
        description=(
            "intent=counter only: what the buyer offers in return, besides a bigger quantity: regular or "
            "repeat orders (repeat_order), a firm order now or today (firm_order), another concrete "
            "commitment "
            "such as a long-term supply or a reference (other_pitch); none when they only ask for less"
        ),
    )


class DealState(TypedDict, total=False):
    text: str
    ask: dict[str, Any]
    verdict: dict[str, Any] | None
    reply: str
    status: Literal["ok", "handoff"]


def _grounded(ask: BuyerAsk, text: str, currency: str) -> BuyerAsk:
    """Drop an extracted price the buyer never wrote (LLM hallucination would otherwise reach the CRM)."""
    if ask.ask_unit_price is None:
        return ask
    written = {m.amount for m in extract_prices(text, default_currency=currency) if not m.is_percentage}
    if ask.ask_unit_price in written:
        return ask
    return ask.model_copy(
        update={"ask_unit_price": None, "intent": "question" if ask.intent == "counter" else ask.intent}
    )


def _payment(ask: BuyerAsk, text: str) -> BuyerAsk:
    if PAYMENT_TOPIC.search(text) is None:
        return ask
    return ask.model_copy(
        update={
            "intent": "change",
            "change_type": "payment",
            "change_field": "payment_terms",
            "requested": text,
        }
    )


async def _change_request(
    ctx: AgentContext, text: str, type: ChangeType, field: str, requested: str
) -> DealState:
    """§13.1: raise the card, then the fixed acknowledgement. No price, no promise."""
    await ctx.gateway.raise_change_request(
        ctx.deal_id, type, text, (ChangeField(field=field, requested=requested[:500]),), ctx.spec.role
    )
    name = team_member(ctx.deal.salesperson_name, ctx.language)
    if type == "payment":  # #7: the salesperson is alerted (the card); no "updated quotation" promise
        reply = ctx.prompts.phrase(Phrase.PAYMENT_TO_SALESPERSON, ctx.language).format(name=name)
        return {"reply": reply, "status": "ok"}
    reply = ctx.prompts.phrase(Phrase.CHANGE_REQUEST, ctx.language).format(
        name=name, hours=ctx.deal.change_request_hours
    )
    return {"reply": reply, "status": "ok"}


_AFTER_FINAL: Final = frozenset({DealStage.READY_TO_CLOSE, DealStage.PAYMENT})


def _confirm_terms(
    ctx: AgentContext, v: CounterVerdict, ask: BuyerAsk
) -> tuple[str, tuple[AllowedPrice, ...]]:
    """§14.2: confirm back product, quantity, unit price, total, delivery time and Incoterm. The agreed total
    is the CRM's price x the agreed quantity (exact Decimal), the only new amount allowed."""
    assert v.offer_unit_price is not None
    quote = ctx.deal.latest_quote
    line = quote.lines[0] if quote and quote.lines else None
    # the CRM's quantity (the final quote's), never the buyer's words alone (4 Dec audit, §12.3)
    qty = v.quantity or ask.ask_quantity or (line.quantity if line else None)
    parts = [f"unit price {v.currency} {plain(v.offer_unit_price)}"]
    agreed: tuple[AllowedPrice, ...] = ()
    if qty is not None:
        total = q(v.offer_unit_price * qty, MONEY_PLACES)
        agreed = (AllowedPrice(amount=total, currency=v.currency, label="agreed total before VAT"),)
        parts.insert(
            0, f"{qty:,.0f} {line.unit if line else 'pcs'}" + (f" of {line.description}" if line else "")
        )
        # live Telegram test, 3 Dec: "Total: AED 1,500.00" next to a quotation of AED 1,575.00 (VAT included)
        # read as two different prices; the price times the quantity is the amount before VAT
        parts.append(f"total before VAT {v.currency} {display(total, v.currency):,} (say 'before VAT')")
    if quote and quote.delivery_time_text:
        parts.append(f"delivery {quote.delivery_time_text}")
    if quote and quote.incoterm:
        parts.append(f"Incoterm {quote.incoterm}")
    how = (
        "Confirm back exactly these agreed terms: " + "; ".join(parts) + ". Say the final quotation will be "
        "confirmed by our sales team and sent shortly. Do not mention payment."
    )
    return how, agreed


def _logged(verdict: CounterVerdict) -> CounterVerdict:
    """WP-G4b: the CRM's answer to the counter (accept / counter / requote / manager / change request);
    the offer it allows only locally. The minimum price and the ladder never reach the AI, nor this line."""
    log.info(
        "deal.verdict",
        kind=str(verdict.kind),
        reason=verdict.reason,
        traded_for=verdict.traded_for,
        **content(offer_unit_price=verdict.offer_unit_price),
    )
    return verdict


def build_deal_graph(
    models: ModelSet, extractor: ModelSet | None = None
) -> CompiledStateGraph[DealState, AgentContext, DealState, DealState]:
    extract_model = (extractor or models).structured(BuyerAsk)

    async def extract(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        raw = await extract_model.ainvoke(
            [
                SystemMessage(
                    "Classify the buyer's negotiation message. Extract the unit price ONLY if the buyer "
                    f"wrote one. Deal currency: {ctx.deal.currency}. Use intent=change when the buyer asks "
                    "for anything other than a price: another product or size, a specification, printing, "
                    "a delivery time, date, place or Incoterm, samples, payment, documents or a complaint. "
                    "Set basis only when the buyer clearly commits to something in return (repeat orders, a "
                    "firm order today, a long-term supply); otherwise basis=none."
                ),
                HumanMessage(state["text"]),
            ]
        )
        ask = _payment(_grounded(raw, state["text"], ctx.deal.currency), state["text"])
        if ctx.deal.stage in _AFTER_FINAL and ask.intent in ("counter", "accept"):
            # §5 / §7A.1 (4 Dec audit): after the final quote, reopening the price is the salesperson's move
            # (back to NEGOTIATION); the AI no longer offers a ladder step or drafts a new final quote here
            ask = ask.model_copy(
                update={
                    "intent": "change",
                    "change_type": "other",
                    "change_field": "price",
                    "requested": state["text"],
                }
            )
        if (
            ask.intent == "accept"
            and ask.ask_unit_price is None
            and ctx.deal.latest_quote
            and len(ctx.deal.latest_quote.lines) == 1
        ):
            ask = ask.model_copy(update={"ask_unit_price": ctx.deal.latest_quote.lines[0].unit_price})
        # WP-G4b (8 Dec): what the AI read from the buyer (the price asked only locally, KX_LOG_CONTENT)
        log.info(
            "deal.ask",
            intent=ask.intent,
            quantity=str(ask.ask_quantity) if ask.ask_quantity is not None else None,
            basis=ask.basis,
            change_type=ask.change_type,
            **content(ask_unit_price=ask.ask_unit_price),
        )
        return {"ask": ask.model_dump(mode="json")}

    async def evaluate(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        ask = BuyerAsk.model_validate(state["ask"])
        if ask.intent not in ("counter", "accept") or ask.ask_unit_price is None:
            return {"verdict": None}
        basis = None if ask.basis == "none" else ask.basis  # D67: the AI's judgement, the CRM's rules
        verdict = await ctx.gateway.evaluate_counter(
            ctx.deal_id, ask.ask_unit_price, ask.ask_quantity, ctx.channel, basis
        )
        return {"verdict": _logged(verdict).model_dump(mode="json")}

    async def respond(state: DealState, runtime: Runtime[AgentContext]) -> DealState:
        ctx = runtime.context
        text = state["text"]
        ask = BuyerAsk.model_validate(state["ask"])
        if state.get("verdict") is None:
            if ask.intent == "change":
                return await _change_request(
                    ctx, text, ask.change_type or "other", ask.change_field or "other", ask.requested or text
                )
            how = (
                "The buyer declined; thank them, ask what would work for them."
                if ask.intent == "reject"
                else "Answer the buyer's question about the quotation."
            )
            return {
                "reply": await compose(models, ctx, text, f"{how} {_RULES}", ctx.deal.allowed_prices),
                "status": "ok",
            }
        v = CounterVerdict.model_validate(state["verdict"])
        if v.kind is CounterVerdictKind.CHANGE_REQUEST:  # quantity outside the tiers, or a custom item (D8)
            qty = f"{ask.ask_quantity:,.0f} pcs" if ask.ask_quantity is not None else text
            kind: ChangeType = "quantity" if v.reason == "quantity_outside_tiers" else "other"
            return await _change_request(ctx, text, kind, "quantity" if kind == "quantity" else "price", qty)
        if v.kind is CounterVerdictKind.REQUOTE:  # §12.2 rule 5: no new price until the salesperson approves
            name = team_member(ctx.deal.salesperson_name, ctx.language)
            return {
                "reply": ctx.prompts.phrase(Phrase.REVISED_QUOTE, ctx.language).format(name=name),
                "status": "ok",
            }
        if v.kind is CounterVerdictKind.NEEDS_MANAGER or v.offer_unit_price is None:
            ctx.log.handoff = True  # the CRM paused the AI and alerted the salesperson when it returned this
            return {"reply": ctx.prompts.phrase(Phrase.MANAGER_60, ctx.language), "status": "handoff"}
        offer = AllowedPrice(amount=v.offer_unit_price, currency=v.currency, label="offer per piece")
        if v.kind is CounterVerdictKind.ACCEPT:
            await ctx.gateway.mark_agreed(ctx.deal_id, ctx.spec.role)
            how, agreed = _confirm_terms(ctx, v, ask)
            allowed: tuple[AllowedPrice, ...] = (offer, *agreed, *ctx.deal.allowed_prices)
        else:
            trade = _TRADE.get(v.traded_for or "", "")
            ask_more = (
                " Ask whether they can increase the quantity for a better price."
                if v.reason == "ask_for_quantity"
                else ""
            )
            offer_text = f"Offer exactly {v.currency} {plain(v.offer_unit_price)} per piece{trade}."
            how = f"{offer_text} Be warm and brief.{ask_more}"
            allowed = (offer,)
        return {"reply": await compose(models, ctx, text, f"{how} {_RULES}", allowed), "status": "ok"}

    g = StateGraph(DealState, context_schema=AgentContext)
    g.add_node("extract", extract)
    g.add_node("evaluate", evaluate)
    g.add_node("respond", respond)
    g.add_edge(START, "extract")
    g.add_edge("extract", "evaluate")
    g.add_edge("evaluate", "respond")
    g.add_edge("respond", END)
    return g.compile(name="deal")
