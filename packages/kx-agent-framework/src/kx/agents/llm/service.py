"""Model factory: tier -> chat model, with provider fallback.

D27 (11 Nov): Claude Sonnet 5.5 on money turns (SMART) and Haiku 5.5 on the rest (FAST), called directly
through the Claude API (langchain-anthropic `ChatAnthropic`); Amazon Bedrock was dropped. Backup providers
(16 Nov: Gemini 3.8 Flash standby, `KX_PLATFORM__LLM_STANDBY`) are appended to the router's list only once
they pass the eval suite and the client agrees.

D51 (16 Nov): Claude Sonnet 5.5 and Haiku 5.5 reject non-default `temperature` / `top_p` / `top_k` with
HTTP 400 (the bench found every Sonnet call failing on `temperature=0.2`), so no sampling parameter is ever
sent. Depth and cost are steered with `output_config.effort` per tier; thinking stays adaptive (it cannot be
disabled on Sonnet 5.5) and `max_tokens` leaves room for it so replies are not cut short.

Live agents (`create_agent`) get fallbacks through `ModelFallbackMiddleware` (a `.with_fallbacks()`
runnable is not a chat model and cannot bind tools); plain node calls use `.with_fallbacks()`. On both paths
a standby model that answers is a vendor switch: logged, counted and alerted like every other field's
(`StandbyAnswered`, API-05). A primary that failed three times in a minute is not asked for five minutes
(`ModelSet.asks_primary`, 30 Dec: the breaker every other field had).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Final, Literal, Protocol, runtime_checkable

import anthropic
from langchain.agents.middleware import AgentMiddleware, ModelFallbackMiddleware
from langchain_anthropic import ChatAnthropic
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.runnables import Runnable, RunnableLambda
from pydantic import BaseModel, SecretStr

from kx.agents.roles.registry import ModelTier
from kx.core.causes import with_why
from kx.core.fallback import Alert, CircuitBreaker, FallbackChain
from kx.core.logging import content, get_logger

log = get_logger(__name__)

ANTHROPIC_MODEL_IDS: Final[dict[ModelTier, str]] = {
    ModelTier.FAST: "claude-haiku-5-5",
    ModelTier.SMART: "claude-sonnet-5-5",
    ModelTier.JUDGE: "claude-opus-5-5",
}

Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True, slots=True)
class ModelOptions:
    """Per-tier request options. No sampling parameters (D51): consistency comes from the prompts, the
    fixed phrases and the price guard, not from temperature."""

    effort: Effort = "medium"
    max_tokens: int = 4096  # room for adaptive thinking + the reply; replies themselves are short
    timeout_s: float = 30.0
    max_retries: int = 2


# OPEN_QUESTIONS #76: FAST answers routine turns quickly; SMART (money turns) thinks more; the judge most.
DEFAULT_OPTIONS: Final[dict[ModelTier, ModelOptions]] = {
    ModelTier.FAST: ModelOptions(effort="low", max_tokens=2048),
    ModelTier.SMART: ModelOptions(effort="medium", max_tokens=4096),
    ModelTier.JUDGE: ModelOptions(effort="high", max_tokens=8192, timeout_s=120.0),
}


def tier_options(
    fast: Effort | None = None, smart: Effort | None = None, judge: Effort | None = None
) -> dict[ModelTier, ModelOptions]:
    """DEFAULT_OPTIONS with the effort of some tiers replaced (settings `KX_APP_LLM_EFFORT_*`)."""
    out = dict(DEFAULT_OPTIONS)
    for tier, effort in ((ModelTier.FAST, fast), (ModelTier.SMART, smart), (ModelTier.JUDGE, judge)):
        if effort is not None:
            base = out[tier]
            out[tier] = ModelOptions(effort, base.max_tokens, base.timeout_s, base.max_retries)
    return out


@runtime_checkable
class ModelProvider(Protocol):
    name: str

    def chat_model(self, tier: ModelTier, options: ModelOptions) -> BaseChatModel: ...


class OwnClientChatAnthropic(ChatAnthropic):
    """ChatAnthropic with its own HTTP connection pool. langchain-anthropic caches one async httpx client per
    process (`lru_cache`), but the AI worker runs a thread pool with an event loop per thread (D-6): pooled
    connections crossed loops and calls failed with "Connection error" / "attached to a different event loop"
    (live load test 18 Nov: about 1 % of turns ended in the safe hand-over). Each instance belongs to one
    thread's container, so its pool stays on that thread's loop."""

    @cached_property
    def _async_client(self) -> anthropic.AsyncClient:
        return anthropic.AsyncClient(**self._client_params)


# A thinking block is signed against the conversation it was made in. Within one turn the role prompt changes
# between model calls (the site actions already shown, the deal facts a tool just updated), so the next call
# sent the earlier thinking block back with a different prefix and Claude refused it (400 "Invalid signature
# in thinking block ... bound to a different conversation"). Every later call then went to the standby model,
# which looped on tools until the step limit: the website's enquiry turns answered "the assistant is busy"
# (2 Dec e2e test, WEB-05, WP-E2). "drop_block" tells the API to drop such a block instead of refusing.
THINKING_BINDING_BETA: Final = "thinking-binding-controls-2026-08-01"
THINKING: Final[dict[str, Any]] = {
    "type": "adaptive",
    "block_binding": {"prefix_mismatch_behavior": "drop_block"},
}


class AnthropicApiProvider:
    name = "anthropic"

    def __init__(
        self, api_key: SecretStr | None = None, model_ids: Mapping[ModelTier, str] = ANTHROPIC_MODEL_IDS
    ) -> None:
        self._key = api_key
        self._ids = dict(model_ids)

    def chat_model(self, tier: ModelTier, options: ModelOptions) -> BaseChatModel:
        kwargs: dict[str, Any] = {"api_key": self._key} if self._key is not None else {}
        return OwnClientChatAnthropic(
            model_name=self._ids[tier],
            max_tokens_to_sample=options.max_tokens,
            timeout=options.timeout_s,
            max_retries=options.max_retries,
            stop=None,
            # effort via output_config, not `reasoning_effort`: that field would also switch the thinking
            # display to "summarized" (more output tokens for nothing a buyer sees).
            thinking=dict(THINKING),
            betas=[THINKING_BINDING_BETA],
            output_config={"effort": options.effort},
            **kwargs,
        )


GEMINI_MODEL_IDS: Final[dict[ModelTier, str]] = {
    ModelTier.FAST: "gemini-3.8-flash",
    ModelTier.SMART: "gemini-3.8-flash",
    ModelTier.JUDGE: "gemini-3.8-flash",
}
# Effort -> thinking tokens. `thinking_budget`, not `thinking_level`: the pinned google-ai-generativelanguage
# (0.12.1) has no `thinking_level` in ThinkingConfig, so every call with it failed, and langchain-google-genai
# 3.2 accepts only "low" / "high" there (live test 18 Nov, D-1: start-up crashed on "medium").
_GEMINI_THINKING_BUDGET: Final[dict[str, int]] = {
    "low": 512,
    "medium": 1024,
    "high": 2048,
    "xhigh": 4096,
    "max": 8192,
}


def gemini_thinking_budget(options: ModelOptions) -> int:
    """Thinking tokens for an effort, capped at half of `max_tokens` so the reply always has room."""
    return min(_GEMINI_THINKING_BUDGET[options.effort], options.max_tokens // 2)


class GeminiApiProvider:
    """18 Nov (client decision): Gemini 3.8 Flash as the standby when every Claude call fails
    (`KX_PLATFORM__LLM_STANDBY=gemini`, a PAID key: the free tier allows 20 requests a day). It only ever
    answers inside the same guards (price guard, fixed phrases, hand-over rules) as Claude."""

    name = "gemini"

    def __init__(self, api_key: SecretStr, model_ids: Mapping[ModelTier, str] = GEMINI_MODEL_IDS) -> None:
        self._key = api_key
        self._ids = dict(model_ids)

    def chat_model(self, tier: ModelTier, options: ModelOptions) -> BaseChatModel:
        from langchain_google_genai import ChatGoogleGenerativeAI  # noqa: PLC0415 - only with the standby on

        model: BaseChatModel = ChatGoogleGenerativeAI(
            model=self._ids[tier],
            google_api_key=self._key,
            max_output_tokens=options.max_tokens,
            timeout=options.timeout_s,
            max_retries=options.max_retries,
            thinking_budget=gemini_thinking_budget(options),
        )
        return model


class PrimarySkipped(Exception):
    """The primary vendor failed several times in a row and is not asked now (`ModelSet.asks_primary`)."""


class _StandbyWhileDown(ModelFallbackMiddleware):
    """The live agents' fallback, without a call to a primary that is known to be down."""

    def __init__(self, models: ModelSet) -> None:
        super().__init__(*models.fallbacks)
        self._set = models

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        if self._set.asks_primary():
            return await super().awrap_model_call(request, handler)
        calls = 0

        async def standby(asked: Any) -> Any:  # the library asks the primary first: that call is left out
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PrimarySkipped
            return await handler(asked)

        return await super().awrap_model_call(request, standby)


@dataclass(frozen=True, slots=True)
class ModelSet:
    """A tier's primary model plus ordered fallbacks. `breaker`: the primary vendor's, one for every tier."""

    primary: BaseChatModel
    fallbacks: tuple[BaseChatModel, ...] = ()
    breaker: CircuitBreaker | None = None

    def asks_primary(self) -> bool:
        """D30 (Fallback plan: "after 3 failures in 60 seconds the vendor is skipped for 5 minutes; then one
        test call decides"). 30 Dec (live check): every call of the AI first asked the vendor without credit,
        five to nine times a reply; while one hangs it would be its whole time limit each time."""
        return not self.fallbacks or self.breaker is None or self.breaker.allow()

    @property
    def name(self) -> str:
        return str(
            getattr(self.primary, "model", None)
            or getattr(self.primary, "model_name", None)
            or type(self.primary).__name__
        )

    def _in_order[T](
        self, build: Callable[[BaseChatModel], Runnable[LanguageModelInput, T]]
    ) -> Runnable[LanguageModelInput, T]:
        """The models in their order, chosen again at every call."""
        first, standby = build(self.primary), [build(m) for m in self.fallbacks]
        if not standby:
            return first
        whole = first.with_fallbacks(standby)
        others = standby[0].with_fallbacks(standby[1:]) if standby[1:] else standby[0]

        async def choose(_: LanguageModelInput) -> Any:
            return whole if self.asks_primary() else others  # a lambda's Runnable is run on the same input

        return whole if self.breaker is None else RunnableLambda(choose)

    def runnable(self) -> Runnable[LanguageModelInput, BaseMessage]:
        return self._in_order(lambda m: m)

    def structured[T: BaseModel](self, schema: type[T]) -> Runnable[LanguageModelInput, T]:
        """Native JSON-schema structured output (Claude 5.5 models refuse forced tool_choice)."""

        def build(m: BaseChatModel) -> Runnable[LanguageModelInput, T]:
            return m.with_structured_output(schema, method="json_schema")  # type: ignore[return-value]

        return self._in_order(build)

    def middleware(self) -> list[AgentMiddleware[Any, Any]]:
        return [_StandbyWhileDown(self)] if self.fallbacks else []


# our own request was wrong (a prompt too long, a bad schema): the next one may be fine
_OUR_REQUEST: Final = frozenset({400, 413, 422})
_NO_CREDIT: Final = ("credit balance", "insufficient_quota", "billing")  # answered with a 400 too


class VendorHealth(AsyncCallbackHandler):
    """Tells the primary vendor's breaker how each call ended."""

    def __init__(self, breaker: CircuitBreaker) -> None:
        self._breaker = breaker

    async def on_llm_end(self, response: LLMResult, **_: Any) -> None:
        self._breaker.success()

    async def on_llm_error(self, error: BaseException, **_: Any) -> None:
        text = str(error).lower()
        ours = getattr(error, "status_code", None) in _OUR_REQUEST or "invalid_argument" in text
        if ours and not any(sign in text for sign in _NO_CREDIT):
            self._breaker.release()
        else:
            self._breaker.failure()


class StandbyAnswered(AsyncCallbackHandler):
    """API-05 (2 Dec end-to-end test, WP-E12): "a switch must be logged and alerted" (CLAUDE.md, D41). Set
    on the standby models only, so it runs only after the primary failed and a standby answered, on both
    paths (`ModelFallbackMiddleware` for the live agents, `.with_fallbacks()` for node calls). It goes through
    the same switch hook as the other fields: the `VendorSwitch` metric, a warning, and the ops e-mail
    (`OpsNotifier`, at most once per field every 15 minutes)."""

    def __init__(self, switches: FallbackChain[None], tier: ModelTier, primary: str, standby: str) -> None:
        self._switches = switches
        self._tier = tier
        self._primary = primary
        self._standby = standby

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        log.warning(
            "llm.standby_answered", tier=self._tier.value, primary=self._primary, standby=self._standby
        )
        await self._switches.switched(self._primary, self._standby)


class LogCalls(AsyncCallbackHandler):
    """WP-G4b (8 Dec): one `llm.done` line per model call (model, time, tokens), on every model of every
    tier, so calls outside a run (stop reading, summaries, the price second opinion) show too. The last
    message sent and the answer only with KX_LOG_CONTENT."""

    def __init__(self, tier: ModelTier, provider: str) -> None:
        self._tier = tier.value
        self._provider = provider
        self._started: dict[uuid.UUID, float] = {}

    async def on_chat_model_start(
        self, serialized: dict[str, Any], messages: list[list[BaseMessage]], *, run_id: uuid.UUID, **_: Any
    ) -> None:
        self._started[run_id] = time.perf_counter()
        last = messages[-1][-1].text if messages and messages[-1] else None
        log.debug("llm.start", tier=self._tier, provider=self._provider, **content(last_message=last))

    async def on_llm_end(self, response: LLMResult, *, run_id: uuid.UUID, **_: Any) -> None:
        started = self._started.pop(run_id, None)
        gen = response.generations[0][0] if response.generations and response.generations[0] else None
        msg = gen.message if isinstance(gen, ChatGeneration) else None
        usage = getattr(msg, "usage_metadata", None) or {}
        meta = getattr(msg, "response_metadata", None) or {}
        log.info(
            "llm.done",
            tier=self._tier,
            provider=self._provider,
            model=str(meta.get("model_name") or meta.get("model") or ""),
            ms=round((time.perf_counter() - started) * 1000) if started else None,
            tokens_in=usage.get("input_tokens"),
            tokens_out=usage.get("output_tokens"),
            stop=str(meta.get("stop_reason") or meta.get("finish_reason") or ""),
            **content(answer=msg.text if msg is not None else None),
        )

    async def on_llm_error(self, error: BaseException, *, run_id: uuid.UUID, **_: Any) -> None:
        self._started.pop(run_id, None)
        log.warning(  # the vendor's own message (rate limit, overloaded, bad request ...), never the key
            "llm.error",
            tier=self._tier,
            provider=self._provider,
            error_type=type(error).__name__,
            error=str(error)[:1000],
            **with_why({}, error),
        )


@dataclass
class ModelRouter:
    """Tier -> ModelSet. The first provider is primary (the Claude API), the rest fall back. `alert` is the
    app's vendor-switch hook (`OpsNotifier`), told when a standby model answers."""

    providers: Sequence[ModelProvider]
    options: Mapping[ModelTier, ModelOptions] = field(default_factory=dict)
    alert: Alert | None = None
    company: str = ""
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)  # of the first provider, for every tier
    _cache: dict[ModelTier, ModelSet] = field(default_factory=dict, init=False)

    def for_tier(self, tier: ModelTier) -> ModelSet:
        if tier not in self._cache:
            opts = self.options.get(tier) or DEFAULT_OPTIONS.get(tier, ModelOptions())
            models = [p.chat_model(tier, opts) for p in self.providers]
            switches = FallbackChain[None]("llm", self.company, alert=self.alert)
            primary = self.providers[0].name
            models[0].callbacks = [LogCalls(tier, primary), VendorHealth(self.breaker)]
            for provider, standby in zip(self.providers[1:], models[1:], strict=True):
                standby.callbacks = [
                    StandbyAnswered(switches, tier, primary, provider.name),
                    LogCalls(tier, provider.name),
                ]
            self._cache[tier] = ModelSet(models[0], tuple(models[1:]), self.breaker)
        return self._cache[tier]

    @classmethod
    def static(cls, model: BaseChatModel) -> ModelRouter:
        """Every tier answered by one model (tests, evals with a fake model)."""
        router = cls(providers=())
        for tier in ModelTier:
            router._cache[tier] = ModelSet(model)
        return router
