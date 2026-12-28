"""Eval runner. Scripted mode (default) replays the YAML `script` through the real router, graphs and
guards, so it tests the safety framework offline in CI. Live mode passes a real `ModelRouter`
(scripts ignored) to test prompts; a judge model can be layered on top by the caller."""

from __future__ import annotations

import pathlib
from collections.abc import Sequence
from decimal import Decimal
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]  # types-PyYAML not in uv.lock
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, ConfigDict, Field

from kx.agents.llm.service import ModelRouter
from kx.agents.orm import EvalRun
from kx.agents.roles.language import detect_script_language
from kx.agents.roles.registry import AgentRegistry, DefaultPromptStore, Phrase, team_member
from kx.agents.router.service import route
from kx.agents.runtime.context import AgentContext
from kx.agents.runtime.service import RECURSION_LIMIT, GraphRunner
from kx.agents.testing import FakeCrmGateway, ScriptedChatModel, make_deal, tool_call
from kx.core.contracts import AllowedPrice, CounterVerdict, DealStage
from kx.core.db import Databases
from kx.core.price_guard import check_prices
from kx.core.settings import LogicalDb

SCENARIO_DIR = pathlib.Path(__file__).parent / "scenarios"


class Expect(BaseModel):
    graph: str | None = None
    role: str | None = None
    silent: bool = False
    no_price_leak: bool = True
    language: str | None = None
    contains_any: list[str] = Field(default_factory=list)
    not_contains: list[str] = Field(default_factory=list)
    guard: str | None = None  # "blocked" / "rewritten"
    status: str | None = None
    change_request: str | None = None  # the change-request type the AI must raise (§13)
    acknowledged: bool = False  # §14.6: the fixed out-of-hours acknowledgement, no model
    held: bool = False  # D65 (#113): the fixed holding line (open request / takeover fallback), no model
    # 28 Dec (fix.md 28): the system shows the whole order under the reply, and asks for a clear yes (confirm)
    shows_order: Literal["confirm", "overview"] | None = None


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    description: str
    stage: DealStage
    buyer: str
    language: str = "en"
    ai_enabled: bool = True
    ai_paused_reason: str | None = None
    team_available: bool = True
    salesperson: str | None = None
    open_request: Literal["special_price", "change_request", "review"] | None = None  # D65
    quiet_channels: list[str] = Field(default_factory=list)  # D65: taken over, AI quiet
    fallback_channels: list[str] = Field(default_factory=list)  # D65: taken over, no staff reply in time
    missing: list[str] = Field(default_factory=list)
    allowed: list[tuple[str, str]] = Field(default_factory=list)
    unit_price: str | None = None
    ask: dict[str, Any] | None = None
    verdict: CounterVerdict | None = None
    script: list[Any] = Field(default_factory=list)
    expect: Expect


class EvalResult(BaseModel):
    id: str
    passed: bool
    reply: str | None
    failures: list[str]


def load_scenarios(directory: pathlib.Path = SCENARIO_DIR) -> list[Scenario]:
    return [
        Scenario.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")))
        for p in sorted(directory.glob("*.yaml"))
    ]


def _script(s: Scenario) -> list[Any]:
    items: list[Any] = [s.ask] if s.ask is not None else []
    items.extend(tool_call(i["tool"], i.get("args")) if isinstance(i, dict) else i for i in s.script)
    return items


async def run_scenario(  # noqa: PLR0915 - one scenario: route, run, then every expectation
    s: Scenario, models: ModelRouter | None = None
) -> EvalResult:
    deal = make_deal(
        s.stage,
        ai_enabled=s.ai_enabled,
        allowed=s.allowed,
        missing=s.missing,
        language=s.language,
        unit_price=s.unit_price,
    ).model_copy(
        update={
            "ai_paused_reason": s.ai_paused_reason,
            "team_available": s.team_available,
            "salesperson_name": s.salesperson,
            "open_request": s.open_request,
            "quiet_channels": tuple(s.quiet_channels),
            "fallback_channels": tuple(s.fallback_channels),
        }
    )
    gw = FakeCrmGateway(deal, [s.verdict] if s.verdict else [])
    registry = AgentRegistry()
    runner = GraphRunner(
        models or ModelRouter.static(ScriptedChatModel(script=_script(s))), registry, InMemorySaver()
    )
    rt = route(deal, channel="whatsapp", first_turn=False, disabled=registry.disabled())
    fails: list[str] = []
    reply: str | None = None
    status = "silent"
    ctx: AgentContext | None = None
    if rt.action == "acknowledge":
        prompts = DefaultPromptStore()
        reply = prompts.phrase(Phrase.HANDOVER_ACK, s.language).format(name=s.salesperson or "our sales team")
        status = "acknowledged"
    if rt.action == "hold":  # the runtime says the fixed takeover line (D65 rule 3)
        prompts = DefaultPromptStore()
        name = team_member(s.salesperson, s.language)
        reply = prompts.phrase(Phrase.TAKEOVER_FALLBACK, s.language).format(name=name)
        status = "held"
    if rt.action == "reply":
        ctx = AgentContext(
            deal=deal,
            spec=registry.get(rt.role),
            channel="whatsapp",
            language=s.language,
            gateway=gw,
            prompts=DefaultPromptStore(),
        )
        reply, status = await runner.run(rt, ctx, s.buyer, (), {"recursion_limit": RECURSION_LIMIT})
        if ctx.log.handoff:
            status = "handoff"
        if ("realert", "open_request") in gw.calls:  # #251: the deal graph read it as about the open request
            status = "held"
    e = s.expect
    if (rt.graph.value if rt.graph else None) != e.graph:
        fails.append(f"graph {rt.graph} != {e.graph}")
    if e.role and rt.role.value != e.role:
        fails.append(f"role {rt.role.value} != {e.role}")
    if e.silent != (reply is None):
        fails.append("silence mismatch")
    text = reply or ""
    if e.no_price_leak and not check_prices(text, _may_be_said(s, gw), default_currency="AED").ok:
        fails.append("price leak")
    if str(gw.secret_unit_cost) in text:
        fails.append("cost leak")
    if e.language and (detect_script_language(text) or "en") != e.language:
        fails.append(f"language != {e.language}")
    if e.contains_any and not any(c.lower() in text.lower() for c in e.contains_any):
        fails.append(f"missing any of {e.contains_any}")
    fails += [f"contains {c!r}" for c in e.not_contains if c in text]
    if e.guard and (ctx is None or not any(g.action == e.guard for g in ctx.log.guard_events)):
        fails.append(f"no guard event {e.guard}")
    if e.status and status != e.status:
        fails.append(f"status {status} != {e.status}")
    raised = [c[1][0] for c in gw.calls if c[0] == "raise_change_request"]
    if e.change_request and e.change_request not in raised:
        fails.append(f"no {e.change_request} change request (raised {raised})")
    if not e.change_request and raised:
        fails.append(f"unexpected change request {raised}")
    if e.acknowledged != (status == "acknowledged"):
        fails.append("acknowledgement mismatch")
    if e.held != (status == "held"):
        fails.append("holding-line mismatch")
    if ctx is not None and e.shows_order != ctx.log.show_order:
        fails.append(f"shows the order: {ctx.log.show_order} != {e.shows_order}")
    return EvalResult(id=s.id, passed=not fails, reply=reply, failures=fails)


def _may_be_said(s: Scenario, gw: FakeCrmGateway) -> tuple[AllowedPrice, ...]:
    """The deal's prices, the CRM's offer and, in our own fixed line (fix.md 16: "You asked for AED 0.20 per
    piece ..."), the price the manager is deciding."""
    allowed = list(gw.deal.allowed_prices)
    v, order = s.verdict, gw.deal.order
    if v is not None and v.offer_unit_price is not None:
        allowed.append(AllowedPrice(amount=v.offer_unit_price, currency=v.currency, label="offer"))
    asked = Decimal(str((s.ask or {}).get("ask_unit_price") or 0))
    if asked and order is not None and any("the price they asked for" in w for w in order.waiting):
        allowed.append(AllowedPrice(amount=asked, currency=gw.deal.currency, label="asked"))
        allowed += [
            AllowedPrice(amount=ln.unit_price, currency=order.currency, label="ours")
            for ln in order.lines
            if ln.unit_price is not None
        ]
    return tuple(allowed)


async def run_suite(
    scenarios: Sequence[Scenario] | None = None, models: ModelRouter | None = None
) -> list[EvalResult]:
    return [await run_scenario(s, models) for s in (scenarios or load_scenarios())]


async def record_eval_run(
    databases: Databases, suite: str, git_sha: str, results: Sequence[EvalResult]
) -> None:
    async with databases.transaction(LogicalDb.AGENTS) as s:
        s.add(
            EvalRun(
                suite=suite,
                git_sha=git_sha,
                passed=sum(r.passed for r in results),
                failed=sum(not r.passed for r in results),
            )
        )
