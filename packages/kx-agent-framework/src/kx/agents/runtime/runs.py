"""agent_runs bookkeeping: an idempotent claim per trigger event, then one write of the outcome
(run row, tool calls, guard events, AGENT_RUN_COMPLETED in the agents outbox) in one transaction."""

from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, Literal, Self

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from sqlalchemy import insert, null, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from kx.agents.orm import SCHEMA, AgentRun, GuardEvent, ToolCall
from kx.agents.runtime.context import RunLog
from kx.core import events as ev
from kx.core.causes import FIXES
from kx.core.event_payloads import AgentRunCompleted, make_event
from kx.core.events import Outbox
from kx.core.identity import new_id
from kx.core.logging import get_logger

RunStatus = Literal["ok", "failed", "blocked", "handoff"]
_EVENT_STATUS: Final[dict[str, Literal["ok", "guard_blocked", "error", "handoff"]]] = {
    "ok": "ok",
    "blocked": "guard_blocked",
    "failed": "error",
    "handoff": "handoff",
}

# One run per (event, graph). A failed run may be re-claimed (the event is redelivered); a live or
# finished run under ANY graph blocks a second one, even if the deal stage changed in between. 29 Dec: a run
# that is "running" for longer than any turn takes belongs to a worker that was stopped in the middle; its
# job comes back after a quarter of an hour (`kx.core.jobs.STUCK_AFTER`), and the buyer still waits
_CLAIM: Final = text("""
INSERT INTO agent_runs (id, conversation_id, deal_ref, graph, role, trigger_event, trigger_event_id,
                        model, prompt_version, status)
SELECT :id, :conv, :deal, :graph, :role, :trig, :eid, :model, :pv, 'running'
WHERE NOT EXISTS (SELECT 1 FROM agent_runs WHERE trigger_event_id = :eid AND graph <> :graph
                  AND status <> 'failed'
                  AND NOT (status = 'running' AND started_at < now() - interval '10 minutes'))
ON CONFLICT (trigger_event_id, graph) DO UPDATE
   SET status = 'running', error = NULL, started_at = now(), finished_at = NULL
 WHERE agent_runs.status = 'failed'
    OR (agent_runs.status = 'running' AND agent_runs.started_at < now() - interval '10 minutes')
RETURNING id, (xmax = 0) AS fresh, unsent
""")


@dataclass(frozen=True, slots=True)
class Unsent:
    """A finished reply whose sending failed. 29 Dec: the job's next try sends the same words. It read the
    message again before: the order said "120 units" already, so the buyer never saw the summary they then
    said yes to, and a price asked once was judged as asked twice."""

    reply: str
    kept: str | None  # what the AI's history keeps of it (None: the reply)
    role: str
    status: RunStatus
    language: str
    moved_to: uuid.UUID | None = None

    @classmethod
    def of(cls, row: dict[str, Any] | None) -> Self | None:
        if not row:
            return None
        moved = row.pop("moved_to", None)
        return cls(**row, moved_to=uuid.UUID(moved) if moved else None)

    def as_json(self) -> dict[str, Any]:
        return {**asdict(self), "moved_to": str(self.moved_to) if self.moved_to else None}


@dataclass(frozen=True, slots=True)
class Claim:
    run_id: uuid.UUID
    fresh: bool  # False when re-claiming a failed run (the buyer turn is already stored)
    unsent: Unsent | None = None


@dataclass(frozen=True, slots=True)
class TokenPrices:
    """USD per 1M tokens: uncached input, 5-minute cache write, cache read, output."""

    input: Decimal
    cache_write: Decimal
    cache_read: Decimal
    output: Decimal


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """A model's prices; `long` applies to prompts above `long_from` tokens (Haiku 100K, Gemini Pro 200K)."""

    base: TokenPrices
    long: TokenPrices | None = None
    long_from: int = 100_000


log = get_logger(__name__)
_M: Final = Decimal(1_000_000)


def _usd(*per_m: str | int) -> TokenPrices:
    """USD per 1M tokens: uncached input, 5-minute cache write, cache read, output."""
    a, b, c, d = (Decimal(x) for x in per_m)
    return TokenPrices(a, b, c, d)


# Platform docs, Official sources.md "Claude API prices" (verified 11 Nov), USD per 1M tokens
PRICES: Final[dict[str, ModelPrice]] = {
    # 2 Dec (before the budgeted Claude live test): the JUDGE tier had no price, so an Opus call would have
    # cost money the daily AI cap (D34) never saw. Anthropic's price list: $4 in / $20 out, cache read $0.20.
    "claude-opus-5-5": ModelPrice(_usd(4, 5, "0.20", 20)),
    "claude-sonnet-5-5": ModelPrice(_usd(2, "2.50", "0.10", 10)),
    "claude-haiku-5-5": ModelPrice(
        _usd("0.10", "0.125", "0.01", "0.50"),
        _usd("0.50", "0.625", "0.05", "2.50"),  # prompts > 100K
    ),
}
# #328 (16 Dec, Hamthan): Gemini answers first on the test stack and stands by in production, so the daily AI
# cap (D34) counts it too. Gemini reports the model's version ("gemini-3.1-pro-preview" for the alias
# gemini-pro-latest), so a Gemini model is priced by its family. Official sources.md and
# ai.google.dev/gemini-api/docs/pricing (16 Dec): Flash $1.50 in / $0.15 cached / $7.50 out from 1 Jan 2027
# (the higher price, used now too: the cap never counts less than the bill); Flash-Lite $0.30 / $2.50; Pro
# (3.1 Pro preview) $2 / $12, above 200K prompt tokens $4 / $18. A cached-input price the sources do not
# give counts as uncached input, and Gemini has no cache-write charge (it counts as input; never less).
GEMINI_FAMILIES: Final[tuple[tuple[re.Pattern[str], ModelPrice], ...]] = (
    (re.compile(r"^gemini-(?:[\d.]+-)?flash-lite"), ModelPrice(_usd("0.30", "0.30", "0.30", "2.50"))),
    (re.compile(r"^gemini-(?:[\d.]+-)?flash"), ModelPrice(_usd("1.50", "1.50", "0.15", "7.50"))),
    (re.compile(r"^gemini-(?:[\d.]+-)?pro"), ModelPrice(_usd(2, 2, 2, 12), _usd(4, 4, 4, 18), 200_000)),
)
_UNPRICED_SEEN: set[str] = set()


def price_of(model: str) -> ModelPrice | None:
    """The model's prices: by its exact name (Claude), else by its Gemini family; None when unknown."""
    name = model.strip().lower().removeprefix("models/")
    if (exact := PRICES.get(name)) is not None:
        return exact
    return next((price for family, price in GEMINI_FAMILIES if family.match(name)), None)


def call_cost(model: str, *, uncached: int, cache_write: int, cache_read: int, output: int) -> Decimal | None:
    """One model call's cost in USD, or None for a model without a price in the official sources."""
    price = price_of(model)
    if price is None:
        return None
    long = price.long is not None and uncached + cache_write + cache_read > price.long_from
    p = price.long if long and price.long is not None else price.base
    return (
        uncached * p.input + cache_write * p.cache_write + cache_read * p.cache_read + output * p.output
    ) / _M


def _unpriced(model: str) -> None:
    """#328: a model with no price is not counted by the daily AI cap; say so once per model and process."""
    if model in _UNPRICED_SEEN:
        return
    _UNPRICED_SEEN.add(model)
    log.warning("agent.model_unpriced", model=model, cause="model_unpriced", fix=FIXES["model_unpriced"])


class UsageMeter(AsyncCallbackHandler):
    """Sums token usage and cost of every model call in a run (incl. fallbacks and structured calls)."""

    def __init__(self, log: RunLog) -> None:
        self._log = log

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        for gens in response.generations:
            for gen in gens:
                msg = gen.message if isinstance(gen, ChatGeneration) else None
                usage = msg.usage_metadata if isinstance(msg, AIMessage) else None
                if not usage or msg is None:
                    continue
                details = usage.get("input_token_details") or {}
                read, write = details.get("cache_read", 0), details.get("cache_creation", 0)
                self._log.input_tokens += usage.get("input_tokens", 0)
                self._log.output_tokens += usage.get("output_tokens", 0)
                self._log.cached_tokens += read
                model = str(
                    msg.response_metadata.get("model_name") or msg.response_metadata.get("model") or ""
                )
                if model:
                    self._log.models.add(model)
                cost = call_cost(
                    model,
                    uncached=max(usage.get("input_tokens", 0) - read - write, 0),
                    cache_write=write,
                    cache_read=read,
                    output=usage.get("output_tokens", 0),
                )
                if cost is not None:
                    self._log.cost_usd += cost
                elif model:
                    _unpriced(model)


class RunStore:
    @staticmethod
    async def claim(
        s: AsyncSession,
        *,
        trigger_event: str,
        trigger_event_id: uuid.UUID,
        graph: str,
        role: str,
        deal_ref: uuid.UUID | None,
        conversation_id: uuid.UUID | None,
        model: str,
        prompt_version: str,
    ) -> Claim | None:
        row = (
            await s.execute(
                _CLAIM,
                {
                    "id": new_id(),
                    "conv": conversation_id,
                    "deal": deal_ref,
                    "graph": graph,
                    "role": role,
                    "trig": trigger_event,
                    "eid": trigger_event_id,
                    "model": model,
                    "pv": prompt_version,
                },
            )
        ).first()
        return None if row is None else Claim(row.id, bool(row.fresh), Unsent.of(row.unsent))

    @staticmethod
    async def has_unsent(s: AsyncSession, event_id: uuid.UUID) -> bool:
        stmt = select(AgentRun.id).where(AgentRun.trigger_event_id == event_id, AgentRun.unsent.is_not(None))
        return (await s.execute(stmt.limit(1))).first() is not None

    @staticmethod
    async def finish(
        s: AsyncSession,
        run_id: uuid.UUID,
        *,
        status: RunStatus,
        log: RunLog,
        latency_ms: int,
        graph: str,
        deal_ref: uuid.UUID | None,
        cost_usd: Decimal = Decimal(0),
        error: str | None = None,
        trace_id: str | None = None,
    ) -> None:
        # 17 Dec live test: when the standby answered (the primary out of credit), the run names the models
        # that did answer, not only the primary it started under
        answered = {"model": " + ".join(sorted(log.models))} if log.models else {}
        await s.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(
                **answered,
                status=status,
                input_tokens=log.input_tokens,
                output_tokens=log.output_tokens,
                cached_tokens=log.cached_tokens,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                error=error,
                langfuse_trace_id=trace_id,
                finished_at=datetime.now(UTC),
                unsent=None,
            )
        )
        # WP-H5 (15 Dec): one bulk insert each. As ORM objects, every row of a run had the same key until the
        # flush (the id comes from the database, `at` is the transaction's time), and SQLAlchemy logged a
        # "<sys>:0: SAWarning: Identity map already had an identity" line per tool call in SigNoz.
        if log.tool_calls:
            await s.execute(
                insert(ToolCall),
                [
                    {
                        "run_id": run_id,
                        "tool": t.tool,
                        "args": t.args,
                        "result_summary": t.result_summary,
                        "status": t.status,
                        "duration_ms": t.duration_ms,
                    }
                    for t in log.tool_calls
                ],
            )
        if log.guard_events:
            await s.execute(
                insert(GuardEvent),
                [
                    {"run_id": run_id, "guard": g.guard, "action": g.action, "detail": g.detail}
                    for g in log.guard_events
                ],
            )
        await Outbox.add(
            s,
            SCHEMA,
            make_event(
                ev.AGENT_RUN_COMPLETED,
                "agent_run",
                run_id,
                AgentRunCompleted(
                    run_ref=run_id, graph=graph, deal_ref=deal_ref, status=_EVENT_STATUS[status]
                ),
            ),
        )

    @staticmethod
    async def fail(s: AsyncSession, run_id: uuid.UUID, error: str, *, unsent: Unsent | None = None) -> None:
        """`unsent`: the reply was finished and only its sending failed."""
        await s.execute(
            update(AgentRun)
            .where(AgentRun.id == run_id)
            .values(
                status="failed",
                error=error[:2000],
                finished_at=datetime.now(UTC),
                unsent=null() if unsent is None else unsent.as_json(),
            )
        )
