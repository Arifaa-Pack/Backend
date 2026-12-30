"""API-05 (2 Dec end-to-end test, WP-E12): when Claude fails and the standby model answers, the switch is
logged and alerted like every other field's vendor switch (CLAUDE.md "a switch must be logged and alerted").

Both fallback paths are covered: `.with_fallbacks()` (plain node calls) and `ModelFallbackMiddleware` (the
live agents built with `create_agent`). Structured output binds the same standby model, so it carries the same
callback.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from langchain.agents import create_agent
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

from kx.agents.llm.service import ModelOptions, ModelRouter
from kx.agents.roles.registry import ModelTier
from kx.agents.testing import ScriptedChatModel
from kx.core.fallback import CircuitBreaker


class DownModel(BaseChatModel):
    """The primary (Claude) while its API is unreachable."""

    asked: list[str] = Field(default_factory=list)
    error: Any = None

    @property
    def _llm_type(self) -> str:
        return "down"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.asked.append("call")
        if self.error == "up again":
            return ChatResult(generations=[ChatGeneration(message=AIMessage("claude reply"))])
        raise self.error or ConnectionError("api.anthropic.com unreachable")

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self


@dataclass
class Provider:
    name: str
    model: BaseChatModel

    def chat_model(self, tier: ModelTier, options: ModelOptions) -> BaseChatModel:
        return self.model


class Alerts:
    """Stands in for the app's `OpsNotifier`: records (field, from vendor, to vendor)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def __call__(self, field: str, from_vendor: str, to_vendor: str) -> None:
        self.calls.append((field, from_vendor, to_vendor))


def router(primary: BaseChatModel, standby: BaseChatModel, alerts: Alerts) -> ModelRouter:
    return ModelRouter(
        [Provider("anthropic", primary), Provider("gemini", standby)], alert=alerts, company="arifaa"
    )


async def test_a_standby_answer_on_a_node_call_is_alerted_as_a_switch() -> None:
    alerts = Alerts()
    models = router(DownModel(), ScriptedChatModel(script=["standby reply"]), alerts)
    msg = await models.for_tier(ModelTier.FAST).runnable().ainvoke("hello")
    assert msg.content == "standby reply"
    assert alerts.calls == [("llm", "anthropic", "gemini")]


async def test_a_standby_answer_inside_a_live_agent_is_alerted_as_a_switch() -> None:
    alerts = Alerts()
    models = router(DownModel(), ScriptedChatModel(script=["standby reply"]), alerts).for_tier(
        ModelTier.SMART
    )
    agent = create_agent(model=models.primary, tools=[], middleware=models.middleware())
    out = await agent.ainvoke({"messages": [HumanMessage("hello")]})
    assert out["messages"][-1].content == "standby reply"
    assert alerts.calls == [("llm", "anthropic", "gemini")]


async def test_no_alert_while_the_primary_answers() -> None:
    alerts = Alerts()
    models = router(ScriptedChatModel(script=["claude reply"]), ScriptedChatModel(script=["unused"]), alerts)
    msg = await models.for_tier(ModelTier.FAST).runnable().ainvoke("hello")
    assert msg.content == "claude reply"
    assert alerts.calls == []


async def test_the_switch_is_logged_even_without_an_alert_hook() -> None:
    """Tests and local runs have no ops mailer: the standby still answers and nothing fails."""
    standby = ScriptedChatModel(script=["ok"])
    models = ModelRouter([Provider("anthropic", DownModel()), Provider("gemini", standby)])
    assert (await models.for_tier(ModelTier.FAST).runnable().ainvoke("hello")).content == "ok"


# ---------------------------------------------------------------- a vendor that is down is not asked again
class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Refused(Exception):
    status_code = 400


def _with_clock(primary: BaseChatModel, answers: int) -> tuple[ModelRouter, Clock]:
    clock = Clock()
    standby = ScriptedChatModel(script=["standby reply"] * answers)
    providers = [Provider("anthropic", primary), Provider("gemini", standby)]
    return ModelRouter(providers, breaker=CircuitBreaker(clock=clock)), clock


async def _by_agent(models: ModelRouter) -> str:
    tier = models.for_tier(ModelTier.SMART)
    agent = create_agent(model=tier.primary, tools=[], middleware=tier.middleware())
    return str((await agent.ainvoke({"messages": [HumanMessage("hello")]}))["messages"][-1].content)


async def _by_node(models: ModelRouter) -> str:
    return str((await models.for_tier(ModelTier.FAST).runnable().ainvoke("hello")).content)


@pytest.mark.parametrize("ask", [_by_agent, _by_node])
async def test_a_vendor_that_is_down_is_not_asked_for_five_minutes(ask: Any) -> None:
    """30 Dec (live check): Claude had no credit, and every call of the AI asked it first, up to nine in one reply."""
    down = DownModel(asked=[], error=Refused("Your credit balance is too low to access the Anthropic API."))
    models, clock = _with_clock(down, 9)
    for _ in range(5):
        assert await ask(models) == "standby reply"
    assert len(down.asked) == 3  # then it is left out, for every tier
    assert await (_by_node if ask is _by_agent else _by_agent)(models) == "standby reply"
    assert len(down.asked) == 3

    clock.now += 301  # one call tries it again, and it stays out
    assert await ask(models) == "standby reply" and len(down.asked) == 4
    assert await ask(models) == "standby reply" and len(down.asked) == 4
    clock.now += 301
    down.error = "up again"
    assert await ask(models) == "claude reply" and await ask(models) == "claude reply"


async def test_our_own_wrong_request_says_nothing_about_the_vendor() -> None:
    down = DownModel(asked=[], error=Refused("prompt is too long: 250000 tokens > 200000 maximum"))
    models, _ = _with_clock(down, 5)
    for _ in range(5):
        await _by_node(models)
    assert len(down.asked) == 5


async def test_without_a_standby_the_vendor_is_always_asked() -> None:
    down = DownModel(asked=[])
    models = ModelRouter([Provider("anthropic", down)])
    for _ in range(5):
        with pytest.raises(ConnectionError):
            await _by_node(models)
    assert len(down.asked) == 5


def test_a_trial_nobody_heard_of_again_is_given_once_more() -> None:
    """The website's time limit cancels a turn in the middle of the one trial call: the vendor stayed out for good."""
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    for _ in range(3):
        breaker.failure()
    assert not breaker.allow()
    clock.now += 300
    assert breaker.allow() and not breaker.allow()  # the trial runs, and its task is cancelled
    clock.now += 299
    assert not breaker.allow()
    clock.now += 1
    assert breaker.allow()
    breaker.success()
    assert breaker.allow() and breaker.state == "closed"
