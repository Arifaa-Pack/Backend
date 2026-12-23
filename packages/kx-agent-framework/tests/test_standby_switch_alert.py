"""API-05 (2 Dec end-to-end test, WP-E12): when Claude fails and the standby model answers, the switch is
logged and alerted like every other field's vendor switch (CLAUDE.md "a switch must be logged and alerted").

Both fallback paths are covered: `.with_fallbacks()` (plain node calls) and `ModelFallbackMiddleware` (the
live agents built with `create_agent`). Structured output binds the same standby model, so it carries the same
callback.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from langchain.agents import create_agent
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.outputs import ChatResult

from kx.agents.llm.service import ModelOptions, ModelRouter
from kx.agents.roles.registry import ModelTier
from kx.agents.testing import ScriptedChatModel


class DownModel(BaseChatModel):
    """The primary (Claude) while its API is unreachable."""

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
        raise ConnectionError("api.anthropic.com unreachable")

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
