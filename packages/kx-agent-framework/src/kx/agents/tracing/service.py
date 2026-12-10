"""AI audit trail (D46): Phoenix on our server (Langfuse the alternative), over OpenTelemetry (OTLP/HTTP).

WP-G15 (Hamthan, 9 Dec: "in Phoenix I have to see all the details of the AI calls"): every buyer turn is
one trace, with the OpenInference attribute names Phoenix understands, so "why did the AI say that?" and
"where did it break?" are answered from one screen:

    turn (AGENT)               the buyer's text in, the reply out; the session (= conversation: Phoenix's
    |                          Sessions tab shows the whole chat), the buyer (user.id), the channel, what
    |                          started it (event, request / job, endpoint), the deal as the AI sees it,
    |                          outcome, tokens, cost, tools, guards, hand-over reason, error + where
    +- memory (CHAIN)          what the AI remembered: the rolling summary, the recent turns replayed,
    |                          the buyer's latest words on the deal's other channels
    +- router (CHAIN)          the router's decision (answer / hold / silent / acknowledge, role, why)
    +- <graph> (CHAIN) nodes   the LangGraph run, node by node
    |  +- LLM                  every model call: the full prompt as chat messages (system prompt, deal
    |  |                       facts, history, buyer), the tools offered, the answer, tool calls, model,
    |  |                       tokens, stop reason, parameters; a failed call carries the vendor's error
    |  +- TOOL                 every tool the AI used: arguments, result, ok / error / denied
    |  +- RETRIEVER            every knowledge search: the query and each passage found, with its score
    +- guard.* (GUARDRAIL)     what the price / claims / language guards rewrote or blocked
    +- memory.summary, memory.deal_summary   the summary calls after the turn (their LLM spans inside)

Texts are scrubbed of secrets before a span leaves the process, always (WP-G9, `kx.core.logging.redact`);
phones and e-mails are masked only when KX_LOG_MASK is on (the server shows them, 9 Dec). Cost, markup, the
minimum price and ladder steps never reach the AI, so they never reach Phoenix either. No-op when not
configured.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

import structlog
from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp

from kx.core.causes import explain
from kx.core.logging import current_trace_id, get_logger, raised_at, redact

log = get_logger(__name__)
MAX_CHARS: Final = 32_000  # one message, one tool result, one passage
BRIEF_CHARS: Final = 4_000  # a graph node's input / output (the full texts are on the LLM spans)
MAX_MESSAGES: Final = 200
_ROLE: Final = {"human": "user", "ai": "assistant", "system": "system", "tool": "tool", "function": "tool"}
_HIDDEN_TAG: Final = "langsmith:hidden"  # LangGraph's internal bookkeeping runs


def mask_payload(*, data: Any, **_: Any) -> Any:
    """Recursively redact strings in span inputs and outputs (Langfuse's mask hook)."""
    if isinstance(data, str):
        return redact(data)
    if isinstance(data, dict):
        return {k: mask_payload(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask_payload(data=v) for v in data]
    return data


def _clip(text: str, limit: int = MAX_CHARS) -> str:
    text = redact(text)
    return text if len(text) <= limit else text[:limit] + "…"


def _json(value: Any, limit: int = MAX_CHARS) -> str:
    try:
        text = json.dumps(value, default=str, ensure_ascii=False)
    except TypeError, ValueError:
        text = str(value)
    return _clip(text, limit)


def _message_text(m: BaseMessage) -> str:
    return m.text if isinstance(m.text, str) else str(m.content)


def _message_attrs(prefix: str, m: BaseMessage) -> dict[str, Any]:
    """One chat message in OpenInference form (Phoenix shows it as a chat bubble, tool calls included)."""
    attrs: dict[str, Any] = {
        f"{prefix}.message.role": _ROLE.get(m.type, m.type),
        f"{prefix}.message.content": _clip(_message_text(m)),
    }
    if m.name:
        attrs[f"{prefix}.message.name"] = m.name
    if isinstance(m, AIMessage):
        for j, call in enumerate(m.tool_calls):
            base = f"{prefix}.message.tool_calls.{j}.tool_call"
            attrs[f"{base}.id"] = call.get("id") or ""
            attrs[f"{base}.function.name"] = call["name"]
            attrs[f"{base}.function.arguments"] = _json(call.get("args", {}))
    if isinstance(m, ToolMessage):
        attrs[f"{prefix}.message.tool_call_id"] = m.tool_call_id
    return attrs


def _brief(value: Any) -> str:
    """A graph node's state in a few lines: the last message of a message list, else the value as JSON."""
    if isinstance(value, Mapping) and isinstance(msgs := value.get("messages"), list) and msgs:
        last = msgs[-1]
        if isinstance(last, BaseMessage):
            rest = {k: v for k, v in value.items() if k != "messages"}
            head = f"{len(msgs)} messages; last {last.type}: {_message_text(last)}"
            return _clip(head + (f"\n{_json(rest, BRIEF_CHARS)}" if rest else ""), BRIEF_CHARS)
    if isinstance(value, BaseMessage):
        return _clip(f"{value.type}: {_message_text(value)}", BRIEF_CHARS)
    return _json(value, BRIEF_CHARS)


def _error_attrs(span: Any, error: BaseException) -> None:
    """A failure on a span: Phoenix's red status, the exception with its stack trace, where it was raised
    (module:function:line, our last line when it broke inside a library), its cause and the fix."""
    import traceback  # noqa: PLC0415

    from opentelemetry.trace import Status, StatusCode  # noqa: PLC0415

    # the exception event by hand: record_exception would copy the raw message and stack trace, unscrubbed
    span.add_event(
        "exception",
        {
            "exception.type": type(error).__qualname__,
            "exception.message": _clip(str(error), 4000),
            "exception.stacktrace": _clip("".join(traceback.format_exception(error)), MAX_CHARS),
        },
    )
    span.set_status(Status(StatusCode.ERROR, f"{type(error).__name__}: {redact(str(error))[:500]}"))
    span.set_attribute("kx.error.type", type(error).__name__)
    span.set_attribute("kx.error.message", _clip(str(error), 4000))
    if (at := raised_at(error)) is not None:
        span.set_attribute("kx.error.where", at)
    why = explain(error)  # 10 Dec: why it failed and what to do, on the red span itself
    span.set_attribute("kx.error.cause", _clip(why.cause, 1000))
    span.set_attribute("kx.error.fix", _clip(why.fix, 1000))


def _ok(span: Any) -> None:
    from opentelemetry.trace import Status, StatusCode  # noqa: PLC0415

    span.set_status(Status(StatusCode.OK))


class TurnTrail:
    """The open trace of one turn (or one AI-initiated message). Everything the turn learns on the way is put
    on it as it happens; with tracing off every method does nothing."""

    def __init__(self, tracer: Any = None, root: Any = None) -> None:
        self._tracer = tracer
        self.root = root
        self.common: dict[str, Any] = {}  # session.id / user.id / kx.deal_ref: on every span of the turn
        self.metadata: dict[str, Any] = {}

    @property
    def on(self) -> bool:
        return self.root is not None

    def context(self) -> Any:
        from opentelemetry import trace  # noqa: PLC0415

        return trace.set_span_in_context(self.root) if self.root is not None else None

    def child(self, name: str, kind: str, parent: Any = None) -> Any:
        """A span under `parent` (a span) or the turn's root, carrying the turn's session, buyer and deal."""
        from opentelemetry import trace  # noqa: PLC0415

        if self._tracer is None:
            return None
        ctx = trace.set_span_in_context(parent) if parent is not None else self.context()
        span = self._tracer.start_span(name, context=ctx)
        span.set_attribute("openinference.span.kind", kind)
        for key, value in self.common.items():
            span.set_attribute(key, value)
        return span

    def set(self, **attrs: Any) -> None:
        """`kx.<name>` attributes on the root (None skipped)."""
        if self.root is None:
            return
        for key, value in attrs.items():
            if value is None:
                continue
            name = key if "." in key else f"kx.{key}"
            self.root.set_attribute(
                name, value if isinstance(value, str | int | float | bool) else str(value)
            )

    def meta(self, **values: Any) -> None:
        """Into the root's `metadata` (Phoenix shows it as one JSON block, and filters on its keys)."""
        if self.root is None:
            return
        self.metadata.update({k: v for k, v in values.items() if v is not None})
        self.root.set_attribute("metadata", _json(self.metadata))

    def session(self, conversation_id: uuid.UUID | str | None, contact_ref: uuid.UUID | str | None) -> None:
        """Phoenix groups a conversation's turns by `session.id` (its Sessions tab), and a buyer by
        `user.id`."""
        if conversation_id is not None:
            self.common["session.id"] = str(conversation_id)
        if contact_ref is not None:
            self.common["user.id"] = str(contact_ref)
        if self.root is not None:
            for key, value in self.common.items():
                self.root.set_attribute(key, value)

    def memory(
        self,
        *,
        summary: str | None,
        history: Sequence[BaseMessage],
        turn_count: int,
        other_channels: str | None,
    ) -> None:
        """What the AI remembers at the start of the turn (memory.service.TurnStore.history)."""
        if self.root is None:
            return
        window = "\n".join(f"{_ROLE.get(m.type, m.type)}: {_message_text(m)}" for m in history)
        self.set(
            **{
                "kx.memory.turn_count": turn_count,
                "kx.memory.window_messages": len(history),
                "kx.memory.summary": _clip(summary) if summary else None,
                "kx.memory.other_channels": _clip(other_channels) if other_channels else None,
            }
        )
        span = self.child("memory", "CHAIN")
        span.set_attribute(
            "input.value", f"conversation {self.common.get('session.id', '-')}, {turn_count} turns"
        )
        parts = [
            f"Summary of older turns:\n{summary or '-'}",
            f"Recent turns replayed ({len(history)}):\n{window or '-'}",
            f"Other channels of this deal:\n{other_channels or '-'}",
        ]
        span.set_attribute("output.value", _clip("\n\n".join(parts)))
        for i, m in enumerate(history[-MAX_MESSAGES:]):
            for key, value in _message_attrs(f"kx.memory.history.{i}", m).items():
                span.set_attribute(key, value)
        _ok(span)
        span.end()

    def route(
        self, *, text: str, action: str, graph: str | None, role: str, reason: str, first_turn: bool
    ) -> None:
        if self.root is None:
            return
        decision = {
            "action": action,
            "graph": graph,
            "role": role,
            "reason": reason,
            "first_turn": first_turn,
        }
        self.set(**{"kx.route.action": action, "kx.route.graph": graph, "kx.route.role": role})
        self.set(**{"kx.route.reason": reason})
        self.meta(route=decision)
        span = self.child("router", "CHAIN")
        span.set_attribute("input.value", _clip(text))
        span.set_attribute("output.value", _json(decision))
        _ok(span)
        span.end()

    def deal(self, deal: Any) -> None:
        """The deal exactly as the AI sees it (DealContext: never cost, markup, the minimum, ladder steps)."""
        if self.root is None:
            return
        dump = deal.model_dump(mode="json") if hasattr(deal, "model_dump") else deal
        self.set(
            **{
                "kx.deal.number": getattr(deal, "number", None),
                "kx.deal.stage": str(getattr(deal, "stage", "")) or None,
                "kx.deal.ai_enabled": getattr(deal, "ai_enabled", None),
                "kx.deal.open_request": getattr(deal, "open_request", None),
                "kx.deal_context": _json(dump),
            }
        )

    def guards(self, events: Sequence[Any]) -> None:
        """One GUARDRAIL span per guard that rewrote, blocked or flagged the reply (RunLog.guard_events)."""
        for g in events:
            span = self.child(f"guard.{g.guard}", "GUARDRAIL")
            if span is None:
                return
            span.set_attribute("kx.guard.action", g.action)
            span.set_attribute("output.value", _json(g.detail))
            span.end()

    def retrieval(self, query: str, hits: Sequence[Any], *, weak: bool) -> None:
        """A knowledge search as a RETRIEVER span: the query and each passage with its title and scores."""
        span = self.child("knowledge.search", "RETRIEVER", _TOOL_SPAN.get())
        if span is None:
            return
        span.set_attribute("input.value", _clip(query))
        span.set_attribute("kx.knowledge.weak", weak)
        for i, h in enumerate(hits):
            base = f"retrieval.documents.{i}.document"
            span.set_attribute(f"{base}.id", str(getattr(h, "chunk_id", i)))
            span.set_attribute(f"{base}.content", _clip(str(getattr(h, "text", ""))))
            span.set_attribute(f"{base}.score", float(getattr(h, "score", 0.0)))
            span.set_attribute(
                f"{base}.metadata",
                _json(
                    {
                        "title": getattr(h, "title", None),
                        "url_path": getattr(h, "url_path", None),
                        "similarity": getattr(h, "similarity", None),
                    }
                ),
            )
        _ok(span)
        span.end()


_CURRENT: ContextVar[TurnTrail | None] = ContextVar("kx_turn_trail", default=None)
# the TOOL span running in this task: a knowledge search inside a tool hangs under it (set by the handler,
# which runs inline in the tool's own task)
_TOOL_SPAN: ContextVar[Any] = ContextVar("kx_tool_span", default=None)
_OFF: Final = TurnTrail()


def current_trail() -> TurnTrail:
    """The trace of the turn running in this task (a no-op trail outside a turn or with tracing off)."""
    return _CURRENT.get() or _OFF


def _bound_ids() -> dict[str, Any]:
    """The ids the log lines of this task carry (request, job, endpoint, user ...), so a Phoenix trace and
    the SigNoz log lines of the same turn can be found from each other."""
    ids = {k: v for k, v in structlog.contextvars.get_contextvars().items() if isinstance(v, str)}
    if (tid := current_trace_id()) is not None:
        ids["signoz_trace_id"] = tid
    return ids


class _SpanHandler(AsyncCallbackHandler):
    """LangChain callbacks as OpenInference spans: chat models (LLM), graph nodes and runnables (CHAIN),
    tools (TOOL), parented on the LangChain run tree and, at the top, on the turn's root span."""

    # inline: in the caller's own task, so the TOOL span set in on_tool_start is visible to the tool's code
    run_inline = True

    def __init__(self, tracer: Any) -> None:
        self._tracer = tracer
        self._spans: dict[uuid.UUID, Any] = {}
        self._parent_of_hidden: dict[
            uuid.UUID, Any
        ] = {}  # a skipped run passes its parent on to its children
        self._started: dict[uuid.UUID, float] = {}

    # -- plumbing
    def _parent(self, parent_run_id: uuid.UUID | None) -> Any:
        if parent_run_id is None:
            return None
        return self._spans.get(parent_run_id) or self._parent_of_hidden.get(parent_run_id)

    def _start(
        self,
        name: str,
        kind: str,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None,
        meta: Mapping[str, Any],
    ) -> Any:
        trail = current_trail()
        parent = self._parent(parent_run_id)
        if trail.on:
            span = trail.child(name, kind, parent)
        else:
            from opentelemetry import trace  # noqa: PLC0415
            from opentelemetry.context import Context  # noqa: PLC0415

            # a fresh context, never the SigNoz request / job span: Phoenix would show an orphan root
            ctx = trace.set_span_in_context(parent) if parent is not None else Context()
            span = self._tracer.start_span(name, context=ctx)
            span.set_attribute("openinference.span.kind", kind)
        for key in ("deal_ref", "role", "graph", "run_id", "channel", "conversation_id"):
            if meta.get(key):
                span.set_attribute(f"kx.{key}", str(meta[key]))
        if meta.get("conversation_id") and not trail.on:
            span.set_attribute("session.id", str(meta["conversation_id"]))
        self._spans[run_id] = span
        self._started[run_id] = time.perf_counter()
        return span

    def _end(self, run_id: uuid.UUID, error: BaseException | None = None) -> Any:
        self._parent_of_hidden.pop(run_id, None)
        span = self._spans.pop(run_id, None)
        started = self._started.pop(run_id, None)
        if span is None:
            return None
        if started is not None:
            span.set_attribute("kx.ms", round((time.perf_counter() - started) * 1000))
        if error is None:
            _ok(span)
        elif isinstance(error, GraphBubbleUp):  # an approval wait (interrupt) or a hand-off: not a failure
            span.set_attribute("kx.interrupted", type(error).__name__)
        else:
            _error_attrs(span, error)
        span.end()
        return span

    # -- chat models
    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        meta = metadata or {}
        params = dict(kwargs.get("invocation_params") or {})
        tools = params.pop("tools", None) or []
        model = params.get("model") or params.get("model_name") or meta.get("ls_model_name")
        span = self._start(str(kwargs.get("name") or "llm"), "LLM", run_id, parent_run_id, meta)
        flat = [m for batch in messages for m in batch][-MAX_MESSAGES:]
        for i, m in enumerate(flat):
            for key, value in _message_attrs(f"llm.input_messages.{i}", m).items():
                span.set_attribute(key, value)
        span.set_attribute(
            "input.value", _clip("\n\n".join(f"{m.type}: {_message_text(m)}" for m in flat), MAX_CHARS * 2)
        )
        span.set_attribute("llm.invocation_parameters", _json(params))
        if model:
            span.set_attribute("llm.model_name", str(model))
        provider = str(meta.get("ls_provider") or params.get("_type") or "")
        if provider:
            span.set_attribute("llm.provider", provider)
        for j, t in enumerate(tools):
            span.set_attribute(f"llm.tools.{j}.tool.json_schema", _json(t))
        if tags:
            span.set_attribute("kx.tags", ",".join(tags))

    async def on_llm_end(
        self, response: LLMResult, *, run_id: uuid.UUID, parent_run_id: uuid.UUID | None = None, **kwargs: Any
    ) -> None:
        span = self._spans.get(run_id)
        if span is not None:
            for gens in response.generations:
                for gen in gens:
                    msg = gen.message if isinstance(gen, ChatGeneration) else None
                    if not isinstance(msg, AIMessage):
                        continue
                    for key, value in _message_attrs("llm.output_messages.0", msg).items():
                        span.set_attribute(key, value)
                    text = _message_text(msg)
                    calls = [{"name": c["name"], "args": c.get("args")} for c in msg.tool_calls]
                    span.set_attribute("output.value", _clip(text) if text else _json(calls))
                    meta = msg.response_metadata or {}
                    model = meta.get("model_name") or meta.get("model")
                    if model:
                        span.set_attribute("llm.model_name", str(model))
                    if stop := meta.get("stop_reason") or meta.get("finish_reason"):
                        span.set_attribute("kx.stop_reason", str(stop))
                    if usage := msg.usage_metadata:
                        span.set_attribute("llm.token_count.prompt", usage.get("input_tokens", 0))
                        span.set_attribute("llm.token_count.completion", usage.get("output_tokens", 0))
                        span.set_attribute("llm.token_count.total", usage.get("total_tokens", 0))
                        details = usage.get("input_token_details") or {}
                        if cached := details.get("cache_read"):
                            span.set_attribute("llm.token_count.prompt_details.cache_read", cached)
        self._end(run_id)

    async def on_llm_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        self._end(run_id, error)

    # -- graph nodes and runnables
    async def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if tags and _HIDDEN_TAG in tags:
            self._parent_of_hidden[run_id] = self._parent(parent_run_id)
            return
        name = str(kwargs.get("name") or (serialized or {}).get("name") or "chain")
        span = self._start(name, "CHAIN", run_id, parent_run_id, metadata or {})
        span.set_attribute("input.value", _brief(inputs))
        if (step := (metadata or {}).get("langgraph_step")) is not None:
            span.set_attribute("kx.graph_step", int(step))

    async def on_chain_end(
        self, outputs: Any, *, run_id: uuid.UUID, parent_run_id: uuid.UUID | None = None, **kwargs: Any
    ) -> None:
        if (span := self._spans.get(run_id)) is not None:
            span.set_attribute("output.value", _brief(outputs))
        self._end(run_id)

    async def on_chain_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        self._end(run_id, error)

    # -- tools
    async def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        name = str(kwargs.get("name") or serialized.get("name") or "tool")
        span = self._start(name, "TOOL", run_id, parent_run_id, metadata or {})
        span.set_attribute("tool.name", name)
        _TOOL_SPAN.set(span)
        span.set_attribute("tool.parameters", _json(inputs if inputs is not None else input_str))
        span.set_attribute("input.value", _clip(input_str))

    async def on_tool_end(
        self, output: Any, *, run_id: uuid.UUID, parent_run_id: uuid.UUID | None = None, **kwargs: Any
    ) -> None:
        _TOOL_SPAN.set(None)
        span = self._spans.get(run_id)
        if span is None:
            return
        text = _message_text(output) if isinstance(output, BaseMessage) else str(output)
        span.set_attribute("output.value", _clip(text))
        if isinstance(output, ToolMessage) and output.status == "error":
            from opentelemetry.trace import Status, StatusCode  # noqa: PLC0415

            span.set_attribute("kx.tool.status", "error")
            span.set_status(Status(StatusCode.ERROR, _clip(text, 500)))
            self._spans.pop(run_id, None)
            self._started.pop(run_id, None)
            span.end()
            return
        self._end(run_id)

    async def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        **kwargs: Any,
    ) -> None:
        _TOOL_SPAN.set(None)
        self._end(run_id, error)


class Tracer:
    def __init__(
        self,
        endpoint: str | None = None,
        project: str = "kairox",
        environment: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """`endpoint`: the AI audit trail's OTLP/HTTP traces URL (D46). Phoenix (main):
        http://phoenix:6006/v1/traces, no headers. Langfuse (alternative): http://langfuse:3000/api/public/otel/v1/traces
        with `headers={"Authorization": "Basic <base64 public:secret key>"}`."""
        self.enabled = bool(endpoint)
        self._handler: BaseCallbackHandler | None = None
        self._tracer: Any = None
        if not self.enabled:
            return
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # noqa: PLC0415 - only when on
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource  # noqa: PLC0415
        from opentelemetry.sdk.trace import SpanLimits, TracerProvider  # noqa: PLC0415
        from opentelemetry.sdk.trace.export import BatchSpanProcessor  # noqa: PLC0415

        assert endpoint is not None
        resource = Resource.create(
            {
                "service.name": "kx-agents",
                "openinference.project.name": project,
                "deployment.environment": environment or "",
            }
        )
        # the SDK keeps 128 attributes per span by default: a prompt with its history and tools has more
        limits = SpanLimits(max_span_attributes=4096, max_events=256, max_span_attribute_length=MAX_CHARS * 2)
        provider = TracerProvider(resource=resource, span_limits=limits)
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, headers=headers)))
        self._provider = provider
        self._tracer = provider.get_tracer("kx.agents")
        self._handler = _SpanHandler(self._tracer)
        log.info("tracing.ai_trail", endpoint=endpoint, project=project)

    def callbacks(self) -> list[BaseCallbackHandler]:
        return [self._handler] if self._handler is not None else []

    @contextmanager
    def turn(self, name: str, *, text: str | None, **meta: Any) -> Iterator[TurnTrail]:
        """The root span of one turn (or one message the AI starts itself): every span made while it is open
        in this task (model calls, tools, knowledge searches, summaries) hangs under it. An exception marks it
        failed, with where it was raised, and is raised on."""
        if self._tracer is None:
            yield _OFF
            return
        from opentelemetry.context import Context  # noqa: PLC0415

        # a root in its own trace: inside a request or a Celery job the global context holds the SigNoz span,
        # which Phoenix never receives (the turn would be an orphan there); the link is signoz_trace_id
        root = self._tracer.start_span(name, context=Context())
        root.set_attribute("openinference.span.kind", "AGENT")
        trail = TurnTrail(self._tracer, root)
        if text is not None:
            root.set_attribute("input.value", _clip(text))
        trail.meta(**{**_bound_ids(), **{k: str(v) for k, v in meta.items() if v is not None}})
        for key in ("deal_ref", "channel", "trigger"):
            if meta.get(key) is not None:
                trail.common[f"kx.{key}"] = str(meta[key])
                root.set_attribute(f"kx.{key}", str(meta[key]))
        token = _CURRENT.set(trail)
        try:
            yield trail
        except BaseException as exc:
            _error_attrs(root, exc)
            raise
        else:
            from opentelemetry.trace import StatusCode  # noqa: PLC0415

            if root.status.status_code is not StatusCode.ERROR:
                _ok(root)
        finally:
            _CURRENT.reset(token)
            root.end()

    @staticmethod
    def finish(trail: TurnTrail, *, reply: str | None, outcome: str, run_log: Any = None) -> None:
        """The turn's result on its root span: the reply, outcome, tokens, cost, tools, guards, hand-over."""
        if not trail.on:
            return
        if reply is not None:
            trail.root.set_attribute("output.value", _clip(reply))
        trail.set(outcome=outcome)
        tags = [
            t
            for t in (trail.common.get("kx.channel"), trail.metadata.get("route", {}).get("role"), outcome)
            if t
        ]
        trail.root.set_attribute("tag.tags", tags)
        if run_log is not None:
            trail.set(
                tokens_in=run_log.input_tokens,
                tokens_out=run_log.output_tokens,
                tokens_cached=run_log.cached_tokens or None,
                cost_usd=str(run_log.cost_usd) if run_log.cost_usd else None,
                regenerations=run_log.regenerations or None,
                handoff=run_log.handoff,
                stopped=run_log.stopped or None,
                moved_to=str(run_log.moved_to) if run_log.moved_to else None,
                tools=",".join(f"{t.tool}:{t.status}" for t in run_log.tool_calls) or None,
                guards=",".join(f"{g.guard}:{g.action}" for g in run_log.guard_events) or None,
                site_actions=len(run_log.site_actions) or None,
            )
            trail.guards(run_log.guard_events)

    @staticmethod
    def metadata(
        *,
        deal_ref: uuid.UUID | None,
        role: str,
        graph: str,
        run_id: uuid.UUID | None,
        channel: str | None = None,
        conversation_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        return {
            "deal_ref": str(deal_ref) if deal_ref else None,
            "role": role,
            "graph": graph,
            "run_id": str(run_id) if run_id else None,
            "channel": channel,
            "conversation_id": str(conversation_id) if conversation_id else None,
        }

    def config(self, name: str, **meta: Any) -> RunnableConfig:
        """A RunnableConfig for a model call outside a graph (summaries, the stop reading), so it is traced
        under the turn too."""
        return {
            "callbacks": self.callbacks(),
            "run_name": name,
            "metadata": {k: str(v) for k, v in meta.items() if v is not None},
        }

    def flush(self) -> None:
        if self._handler is not None:
            self._provider.force_flush()
