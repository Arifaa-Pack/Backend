"""Quotation graph: ready? -> request quote -> wait (durable interrupt) for the human approval -> reply.

The wait can last hours (2 h approval window, paused overnight), so the graph is checkpointed
(AsyncPostgresSaver, thread_id = deal ref) and resumed by the QUOTE_APPROVED / QUOTE_REJECTED /
QUOTE_CORRECTION_REQUESTED handlers with `Command(resume=...)`. The approved quote itself is sent by
automation with the CRM's single-use send grant; this graph never sends priced content.
"""

from __future__ import annotations

from typing import Any, Final, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Checkpointer, interrupt

from kx.agents.graphs.compose import compose
from kx.agents.guard.text import few_emojis
from kx.agents.llm.service import ModelSet
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.next_step import channel_chosen, missing_words
from kx.core.contracts import DealStage
from kx.core.errors import Conflict
from kx.core.logging import get_logger

Outcome = Literal["approved", "rejected", "correction"]
COVER_NOTE = (
    "Write ONE short, warm sentence for the message that will carry the buyer's quotation, in the buyer's "
    "language, that invites them to tell us more about their plans (regular orders, a bigger volume) so the "
    "offer fits them. It only hints (#27): never say 'open to discuss', 'negotiable' or that the price can "
    "come down. Sound natural and personal, never like a template. No numbers, prices or percentages. "
    # live check, 27 Dec: "Thank you for your patience while we prepare your quotation!" came WITH the PDF
    "The buyer reads it together with the finished quotation, so write only that invitation and nothing "
    "about the quotation itself: not that it is ready, on its way, being prepared or reviewed, and no thanks "
    "for waiting. No emoji. Like this: 'If you order for more than one shop, tell us your plans and we shape "
    "the offer around them.' "
    "Never mention a discount, delivery date, payment or advance."
)

log = get_logger(__name__)


def cover_line(text: str) -> str:
    """The AI's line for the quotation message, without an emoji (27 Dec: none in a quotation or an email)."""
    return few_emojis(text, "email").strip()


class QuotationState(TypedDict, total=False):
    text: str
    reply: str | None
    status: Literal["not_qualified", "waiting", "ok", "handoff"]
    outcome: dict[str, Any] | None


_CHANNEL_NAMES: Final = {"whatsapp": "WhatsApp", "email": "email", "telegram": "Telegram"}


def _waiting(ctx: AgentContext) -> str:
    """The line while the quotation waits for approval, in complete sentences (19 Dec, Hamthan's log: "Our
    team will review the quotation and send it once." was cut short). Where it goes is named only once the
    buyer chose the channel (WP-H1: nothing is promised before)."""
    how = (
        "Tell the buyer in one or two complete sentences that our team is preparing and reviewing their "
        "quotation"
    )
    where = ctx.deal.contact.preferred_channel
    if channel_chosen(ctx.deal) and where in _CHANNEL_NAMES:
        how += f", and that it is sent to them on {_CHANNEL_NAMES[where]} as soon as it is approved"
    return how + ". Finish every sentence; leave no sentence open."


def build_quotation_graph(
    models: ModelSet, checkpointer: Checkpointer = None
) -> CompiledStateGraph[QuotationState, AgentContext, QuotationState, QuotationState]:
    async def qualify(state: QuotationState, runtime: Runtime[AgentContext]) -> QuotationState:
        """28 Dec (fix.md 45): the CRM moves the deal by itself; here only what it says."""
        ctx = runtime.context
        deal = await ctx.gateway.deal_context(ctx.deal_id)
        if deal.stage is not DealStage.NEW:
            return {"status": "waiting"}
        how = f"Before we can quote, politely ask for: {missing_words(deal.missing_fields)}."
        return {
            "status": "not_qualified",
            "reply": await compose(models, ctx, state.get("text", ""), how, ()),
        }

    async def request(state: QuotationState, runtime: Runtime[AgentContext]) -> QuotationState:
        ctx = runtime.context
        try:
            await ctx.gateway.request_quote(ctx.deal_id, ctx.spec.role)
            log.info("quote.requested_by_ai")
        except Conflict as exc:  # already requested (redelivered message): wait for the same approval
            log.info("quote.request_already_open", reason=exc.extra.get("reason"))
        # D9 / §11.4: the natural "open to discuss" line for the quote message (never the PDF). Written per
        # buyer so it varies; the guard allows no amount at all; the salesperson sees it before approving.
        cover = cover_line(await compose(models, ctx, "", COVER_NOTE, ()))
        if not ctx.log.blocked:
            await ctx.gateway.set_cover_note(ctx.deal_id, cover, ctx.spec.role)
        return {"reply": await compose(models, ctx, state.get("text", ""), _waiting(ctx), ())}

    async def wait(state: QuotationState) -> QuotationState:
        outcome = interrupt({"waiting_for": "quote_approval"})  # resumed by the QUOTE_* handlers
        return {"outcome": dict(outcome), "reply": None}

    async def respond(state: QuotationState, runtime: Runtime[AgentContext]) -> QuotationState:
        ctx = runtime.context
        outcome = state.get("outcome") or {}
        kind = outcome.get("kind")
        await ctx.gateway.add_timeline(
            ctx.deal_id, f"quote_{kind}", str(outcome.get("note", ""))[:500], ctx.spec.role
        )
        if kind == "rejected":
            how = "Tell the buyer our team is reviewing the request and will contact them shortly. No prices."
            return {"status": "handoff", "reply": await compose(models, ctx, "", how, ())}
        return {"status": "ok", "reply": None}  # approved: automation sends the quote body itself

    def after_qualify(state: QuotationState) -> str:
        return END if state.get("status") == "not_qualified" else "request"

    def after_wait(state: QuotationState) -> str:
        return "wait" if (state.get("outcome") or {}).get("kind") == "correction" else "respond"

    g = StateGraph(QuotationState, context_schema=AgentContext)
    g.add_node("qualify", qualify)
    g.add_node("request", request)
    g.add_node("wait", wait)
    g.add_node("respond", respond)
    g.add_edge(START, "qualify")
    g.add_conditional_edges("qualify", after_qualify, ["request", END])
    g.add_edge("request", "wait")
    g.add_conditional_edges("wait", after_wait, ["wait", "respond"])
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer, name="quotation")
