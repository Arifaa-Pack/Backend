"""D29 / WP-G15 Phoenix tracing: one trace per buyer turn with everything the AI saw and did (memory, router,
every model call as chat messages, tools, knowledge passages, guards), errors with where they were raised, and
secrets always scrubbed."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from kx.agents.runtime.context import GuardEventRecord, RunLog, ToolCallRecord
from kx.agents.tracing.service import Tracer, _SpanHandler, current_trail
from kx.core.logging import configure_logging, forget_secrets, register_secrets

BOT_TOKEN = "7712345678:AAHx9fakeTokenValueForTests_abcdefghij"


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    forget_secrets()
    configure_logging("INFO", json=True)


@pytest.fixture
def phoenix(monkeypatch: pytest.MonkeyPatch) -> tuple[Tracer, InMemorySpanExporter]:
    """A Tracer as the app builds it, exporting to memory instead of Phoenix."""
    from opentelemetry.exporter.otlp.proto.http import trace_exporter
    from opentelemetry.sdk.trace import export

    exporter = InMemorySpanExporter()
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", lambda **_: exporter)
    monkeypatch.setattr(export, "BatchSpanProcessor", SimpleSpanProcessor)
    return Tracer("http://phoenix:6006/v1/traces", project="pack"), exporter


def _by_name(spans: tuple[ReadableSpan, ...]) -> dict[str, ReadableSpan]:
    return {s.name: s for s in spans}


def _attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


async def test_span_carries_model_tokens_and_masked_text() -> None:
    configure_logging("INFO", json=True)  # KX_LOG_MASK on (the default)
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    handler = _SpanHandler(provider.get_tracer("test"))
    run = uuid.uuid4()
    await handler.on_chat_model_start(
        {},
        [[HumanMessage("call me on +971501234567 or omar@buyer.example")]],
        run_id=run,
        metadata={"graph": "conversation", "deal_ref": "d-1", "role": "communication"},
    )
    reply = AIMessage(
        "Thanks!",
        response_metadata={"model_name": "claude-haiku-5-5"},
        usage_metadata={"input_tokens": 120, "output_tokens": 8, "total_tokens": 128},
    )
    await handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=reply)]]), run_id=run)
    (span,) = exporter.get_finished_spans()
    attrs = _attrs(span)
    assert attrs["openinference.span.kind"] == "LLM" and attrs["kx.graph"] == "conversation"
    assert attrs["llm.model_name"] == "claude-haiku-5-5" and attrs["llm.token_count.prompt"] == 120
    assert "+971501234567" not in str(attrs["input.value"]) and "omar@buyer.example" not in str(
        attrs["input.value"]
    )
    assert attrs["llm.input_messages.0.message.role"] == "user"
    assert attrs["llm.output_messages.0.message.content"] == "Thanks!"
    assert attrs["kx.deal_ref"] == "d-1"


def test_tracing_is_off_without_a_collector() -> None:
    tracer = Tracer()
    assert tracer.callbacks() == [] and not tracer.enabled
    with tracer.turn("turn", text="hi", deal_ref="d") as trail:
        assert not trail.on and current_trail() is trail
        trail.memory(summary=None, history=[], turn_count=0, other_channels=None)  # all no-ops
        Tracer.finish(trail, reply="x", outcome="ok", run_log=RunLog())


async def test_one_turn_is_one_trace_with_memory_router_model_calls_tools_passages_and_guards(
    phoenix: tuple[Tracer, InMemorySpanExporter],
) -> None:
    configure_logging("INFO", json=True, mask=False)  # the server: phones as written (9 Dec)
    tracer, exporter = phoenix
    (handler,) = tracer.callbacks()
    assert isinstance(handler, _SpanHandler)
    conv, contact, deal = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    graph_run, llm_run, tool_run = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with tracer.turn(
        "turn",
        text="Can you do 0.19 for 50,000? +971501234567",
        deal_ref=deal,
        channel="email",
        trigger="message.received.v1",
    ) as trail:
        trail.session(conv, contact)
        trail.memory(
            summary="Buyer wants 50,000 aluminium containers for Oman.",
            history=[HumanMessage("Hi, price for 50k?"), AIMessage("Our list price is 0.21 AED/pc.")],
            turn_count=4,
            other_channels="[whatsapp] Buyer: delivery to Muscat",
        )
        trail.route(
            text="Can you do 0.19?",
            action="answer",
            graph="deal",
            role="negotiation",
            reason="stage",
            first_turn=False,
        )
        await handler.on_chain_start(
            {"name": "deal"},
            {"text": "Can you do 0.19?"},
            run_id=graph_run,
            metadata={"graph": "deal"},
            name="deal",
        )
        await handler.on_chat_model_start(
            {},
            [
                [
                    SystemMessage("You are the sales assistant. DEAL FACTS: allowed 0.205"),
                    HumanMessage("0.19?"),
                ]
            ],
            run_id=llm_run,
            parent_run_id=graph_run,
            metadata={"graph": "deal"},
            invocation_params={
                "model": "claude-sonnet-5-5",
                "temperature": 0.2,
                "tools": [{"name": "search_knowledge"}],
            },
            name="ChatAnthropic",
        )
        answer = AIMessage(
            "",
            tool_calls=[{"name": "search_knowledge", "args": {"query": "min order"}, "id": "c1"}],
            usage_metadata={"input_tokens": 5120, "output_tokens": 30, "total_tokens": 5150},
        )
        await handler.on_llm_end(LLMResult(generations=[[ChatGeneration(message=answer)]]), run_id=llm_run)
        await handler.on_tool_start(
            {"name": "search_knowledge"},
            "{'query': 'min order'}",
            run_id=tool_run,
            parent_run_id=graph_run,
            inputs={"query": "min order"},
            name="search_knowledge",
        )

        class Hit:
            chunk_id, text, title, url_path, score, similarity = (
                uuid.uuid4(),
                "MOQ is 10,000 pcs",
                "FAQ",
                "/faq",
                0.03,
                0.81,
            )

        trail.retrieval("min order", [Hit()], weak=False)
        await handler.on_tool_end(ToolMessage("[FAQ] MOQ is 10,000 pcs", tool_call_id="c1"), run_id=tool_run)
        await handler.on_chain_end({"reply": "For 50,000 pcs our best is 0.205 AED/pc."}, run_id=graph_run)
        log = RunLog(input_tokens=5120, output_tokens=30, cost_usd=Decimal("0.0161"))
        log.tool_calls.append(ToolCallRecord("search_knowledge", {"query": "min order"}, "ok", "MOQ", 12))
        log.guard_events.append(GuardEventRecord("price_number", "rewritten", {"refused": ["0.19"]}))
        Tracer.finish(trail, reply="For 50,000 pcs our best is 0.205 AED/pc.", outcome="ok", run_log=log)

    spans = exporter.get_finished_spans()
    named = _by_name(spans)
    root = named["turn"]
    assert len({s.context.trace_id for s in spans}) == 1  # one trace
    r = _attrs(root)
    assert (
        r["openinference.span.kind"] == "AGENT"
        and r["session.id"] == str(conv)
        and r["user.id"] == str(contact)
    )
    assert (
        r["kx.channel"] == "email"
        and r["kx.trigger"] == "message.received.v1"
        and r["kx.deal_ref"] == str(deal)
    )
    assert "+971501234567" in r["input.value"]  # KX_LOG_MASK=false: as written
    assert r["output.value"].startswith("For 50,000 pcs") and r["kx.outcome"] == "ok"
    assert r["kx.memory.summary"].startswith("Buyer wants") and r["kx.memory.turn_count"] == 4
    assert (
        r["kx.route.action"] == "answer"
        and r["kx.tools"] == "search_knowledge:ok"
        and r["kx.cost_usd"] == "0.0161"
    )
    assert "message.received.v1" in r["metadata"] and list(r["tag.tags"]) == ["email", "negotiation", "ok"]
    memory = _attrs(named["memory"])
    assert (
        "delivery to Muscat" in memory["output.value"]
        and memory["kx.memory.history.1.message.role"] == "assistant"
    )
    assert '"reason": "stage"' in _attrs(named["router"])["output.value"]
    llm = named["ChatAnthropic"]
    assert llm.parent is not None and llm.parent.span_id == named["deal"].context.span_id  # the run tree
    assert named["deal"].parent is not None and named["deal"].parent.span_id == root.context.span_id
    la = _attrs(llm)
    assert (
        la["llm.input_messages.0.message.role"] == "system"
        and "DEAL FACTS" in la["llm.input_messages.0.message.content"]
    )
    assert la["llm.output_messages.0.message.tool_calls.0.tool_call.function.name"] == "search_knowledge"
    assert (
        la["llm.model_name"] == "claude-sonnet-5-5"
        and "search_knowledge" in la["llm.tools.0.tool.json_schema"]
    )
    assert la["session.id"] == str(conv)  # every span of the turn belongs to the session
    tool = _attrs(named["search_knowledge"])
    assert tool["openinference.span.kind"] == "TOOL" and "MOQ" in tool["output.value"]
    docs = _attrs(named["knowledge.search"])
    assert (
        docs["retrieval.documents.0.document.content"] == "MOQ is 10,000 pcs"
        and docs["input.value"] == "min order"
    )
    guard = _attrs(named["guard.price_number"])
    assert guard["openinference.span.kind"] == "GUARDRAIL" and guard["kx.guard.action"] == "rewritten"


def test_a_failed_turn_is_red_and_says_where_it_broke(phoenix: tuple[Tracer, InMemorySpanExporter]) -> None:
    tracer, exporter = phoenix

    def price_lookup() -> None:
        raise KeyError("unit_price")

    with pytest.raises(KeyError), tracer.turn("turn", text="hi", deal_ref="d-1", channel="telegram"):
        price_lookup()
    (root,) = exporter.get_finished_spans()
    attrs = _attrs(root)
    assert root.status.status_code is StatusCode.ERROR and attrs["kx.error.type"] == "KeyError"
    assert ":price_lookup:" in attrs["kx.error.where"]
    assert any(e.name == "exception" for e in root.events)  # the stack trace, in Phoenix's exception tab


async def test_a_failed_model_call_carries_the_vendor_error(
    phoenix: tuple[Tracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = phoenix
    (handler,) = tracer.callbacks()
    run = uuid.uuid4()
    with tracer.turn("turn", text="hi", deal_ref="d-1"):
        await handler.on_chat_model_start({}, [[HumanMessage("hi")]], run_id=run, name="ChatAnthropic")
        await handler.on_llm_error(RuntimeError("529 overloaded"), run_id=run)
    llm = _by_name(exporter.get_finished_spans())["ChatAnthropic"]
    assert llm.status.status_code is StatusCode.ERROR and _attrs(llm)["kx.error.message"] == "529 overloaded"


async def test_secrets_never_reach_phoenix(phoenix: tuple[Tracer, InMemorySpanExporter]) -> None:
    configure_logging("INFO", json=True, mask=False)
    register_secrets(["registered-secret-value"])
    tracer, exporter = phoenix
    (handler,) = tracer.callbacks()
    run = uuid.uuid4()
    with tracer.turn("turn", text=f"my token {BOT_TOKEN}", deal_ref="d-1"):
        await handler.on_tool_start({"name": "t"}, "x", run_id=run, name="t")
        await handler.on_tool_end("failed with registered-secret-value", run_id=run)
    text = str([_attrs(s) for s in exporter.get_finished_spans()])
    assert BOT_TOKEN not in text and "registered-secret-value" not in text and "[secret]" in text


def test_exception_events_are_scrubbed_and_masked(phoenix: tuple[Tracer, InMemorySpanExporter]) -> None:
    configure_logging("INFO", json=True)  # mask on
    register_secrets(["registered-secret-value"])
    tracer, exporter = phoenix
    with pytest.raises(ValueError), tracer.turn("turn", text="hi", deal_ref="d-1"):
        raise ValueError("call +971501234567 with registered-secret-value")
    (root,) = exporter.get_finished_spans()
    (event,) = [e for e in root.events if e.name == "exception"]
    text = str(dict(event.attributes or {}))
    assert "registered-secret-value" not in text and "+971501234567" not in text and "[secret]" in text


def test_a_turn_is_a_root_in_phoenix_even_inside_a_signoz_span(
    phoenix: tuple[Tracer, InMemorySpanExporter],
) -> None:
    from opentelemetry import trace

    tracer, exporter = phoenix
    outer = TracerProvider().get_tracer("signoz")
    with outer.start_as_current_span("run/task"), tracer.turn("turn", text="hi", deal_ref="d-1"):
        pass
    (root,) = exporter.get_finished_spans()
    assert root.parent is None
    assert trace.get_current_span() is trace.INVALID_SPAN


async def test_a_knowledge_search_hangs_under_the_tool_that_ran_it(
    phoenix: tuple[Tracer, InMemorySpanExporter],
) -> None:
    tracer, exporter = phoenix
    (handler,) = tracer.callbacks()
    run = uuid.uuid4()
    with tracer.turn("turn", text="hi", deal_ref="d-1") as trail:
        await handler.on_tool_start({"name": "search_knowledge"}, "q", run_id=run, name="search_knowledge")
        trail.retrieval("q", [], weak=True)
        await handler.on_tool_end("No approved answer found.", run_id=run)
    named = _by_name(exporter.get_finished_spans())
    retriever, tool = named["knowledge.search"], named["search_knowledge"]
    assert retriever.parent is not None and retriever.parent.span_id == tool.context.span_id
