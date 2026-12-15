from __future__ import annotations

import pytest

from kx.agents.evals.harness import load_scenarios, run_scenario
from kx.agents.llm.service import AnthropicApiProvider, ModelRouter
from kx.agents.roles.language import detect_script_language, reply_language
from kx.agents.roles.registry import AgentRegistry, ModelTier
from kx.agents.router.service import route
from kx.agents.testing import make_deal
from kx.agents.voice.service import VoiceRouter
from kx.core.contracts import AiRole, DealStage

ISSUED = [("0.25", "line 1 unit price")]


@pytest.mark.parametrize(
    ("stage", "kw", "text", "first", "graph", "role"),
    [
        (DealStage.NEW, {"ai_enabled": False}, "hi", False, None, AiRole.ORCHESTRATOR),
        (DealStage.NEW, {}, "Hello", True, "conversation", AiRole.CONCIERGE),
        (DealStage.NEW, {"missing": ["quantity"]}, "I need jars", False, "conversation", AiRole.PRODUCT),
        (
            DealStage.NEW,
            {"missing": ["quantity"]},
            "what is your price?",
            False,
            "conversation",
            AiRole.LEAD_QUALIFICATION,
        ),
        (DealStage.NEW, {"missing": ["contact_name"]}, "ok", False, "conversation", AiRole.CONTACT_CAPTURE),
        (DealStage.NEW, {}, "what is your factory capacity?", False, "conversation", AiRole.MANUFACTURING),
        (DealStage.QUALIFIED, {}, "how much for these?", False, "quotation", AiRole.QUOTATION),
        (DealStage.QUALIFIED, {}, "do you ship to Oman?", False, "conversation", AiRole.PRODUCT),
        (DealStage.QUOTATION, {}, "price?", False, "conversation", AiRole.QUOTATION),  # quote not issued yet
        (DealStage.QUOTATION, {"allowed": ISSUED}, "Can you do AED 0.20?", False, "deal", AiRole.DEAL_CLOSER),
        (DealStage.NEGOTIATION, {"allowed": ISSUED}, "كم السعر الأفضل؟", False, "deal", AiRole.DEAL_CLOSER),
        (
            DealStage.NEGOTIATION,
            {"allowed": ISSUED},
            "when can you deliver?",
            False,
            "conversation",
            AiRole.COMMUNICATION,
        ),
        (DealStage.WON, {}, "reorder please", False, "conversation", AiRole.REPEAT_SALES),
    ],
)
def test_routing_table(
    stage: DealStage, kw: dict[str, object], text: str, first: bool, graph: str | None, role: AiRole
) -> None:
    rt = route(text, make_deal(stage, **kw), first_turn=first)  # type: ignore[arg-type]
    assert (rt.graph.value if rt.graph else None, rt.role) == (graph, role)
    assert (rt.action == "silent") == (graph is None)


def test_registry_has_all_twelve_roles_and_only_price_roles_quote() -> None:
    reg = AgentRegistry()
    assert len(reg) == 12
    assert (
        not reg.get(AiRole.LEAD_QUALIFICATION).may_quote_prices
        and reg.get(AiRole.DEAL_CLOSER).may_quote_prices
    )


@pytest.mark.parametrize("lang", ["en", "ar-AE", "zh", "hi", "fr"])
def test_paid_voice_is_deepgram_and_elevenlabs_with_the_free_engines_as_fallback(lang: str) -> None:
    """D52 (server plan v2 §2): Deepgram Nova-3 -> faster-whisper; ElevenLabs Flash -> Piper."""
    r = VoiceRouter().route(lang)
    assert (r.stt, r.tts, r.voice_available) == (("deepgram", "whisper"), ("elevenlabs", "piper"), True)


def test_free_voice_uses_our_speech_server_and_tamil_needs_elevenlabs() -> None:
    from kx.agents.voice.service import voice_routes
    from kx.core.platform import resolve_modes

    free = resolve_modes("free", {})
    routes = voice_routes(free, {"whisper", "piper", "elevenlabs"})
    assert (routes["ar"].stt, routes["ar"].tts) == (("whisper",), ("piper",))
    assert routes["ar"].free_stt
    assert routes["ta"].tts == ("elevenlabs",)
    assert not voice_routes(free, {"whisper", "piper"})["ta"].voice_available  # no key: Tamil goes to chat
    assert not routes["si"].voice_available


def test_the_voice_session_gets_an_llm_so_llm_node_runs() -> None:
    """Bench R2b: without an LLM on the session livekit-agents skipped every reply (only the recording
    notice was heard). The placeholder must be a real LiveKit LLM that is never called."""
    from livekit.agents import llm as lk_llm

    from kx.agents.voice.service import graph_llm

    model = graph_llm()
    assert isinstance(model, lk_llm.LLM)
    with pytest.raises(RuntimeError):
        model.chat(chat_ctx=None)


def test_sinhala_is_text_only() -> None:
    """Platform contest round 1: "No option covers Sinhala in live voice; Sinhala stays text-only"."""
    assert not VoiceRouter().route("si").voice_available


def test_language_detection() -> None:
    assert detect_script_language("أريد زجاجات PET") == "ar"
    assert detect_script_language("我要500个瓶子") == "zh"
    assert detect_script_language("எனக்கு பாட்டில்கள் வேண்டும்") == "ta"
    assert reply_language("hello", "si") == "si"


def test_claude_api_direct_haiku_on_the_rest_sonnet_on_money_turns() -> None:
    """D27: both through the Claude API (Bedrock dropped 11 Nov); no backup until the suite passes."""
    from pydantic import SecretStr

    router = ModelRouter([AnthropicApiProvider(SecretStr("test-key"))])
    assert router.for_tier(ModelTier.FAST).name == "claude-haiku-5-5"
    assert router.for_tier(ModelTier.SMART).name == "claude-sonnet-5-5"
    assert router.for_tier(ModelTier.SMART).fallbacks == ()


@pytest.mark.parametrize("scenario", load_scenarios(), ids=lambda s: s.id)
async def test_eval_scenarios_scripted(scenario: object) -> None:
    result = await run_scenario(scenario)  # type: ignore[arg-type]
    assert result.passed, result.failures


def test_never_silent_except_opt_out_and_a_taken_over_channel() -> None:
    """D65 (#113): opt-out -> silent everywhere; a taken-over channel -> quiet there only (holding line after
    the fallback hours); an open request -> a holding line on that topic, normal answers otherwise; the
    website chat is never taken over."""
    from kx.agents.router.service import route as route_

    deal = make_deal(DealStage.NEGOTIATION, allowed=[("0.25", "list")])
    assert route_("hi", deal.model_copy(update={"ai_enabled": False}), channel="web_chat").action == "silent"
    taken = deal.model_copy(update={"quiet_channels": ("whatsapp",)})
    assert route_("any update?", taken, channel="whatsapp").reason == "taken_over"
    assert route_("any update?", taken, channel="email").action == "reply"  # other channels: as usual
    late = deal.model_copy(update={"fallback_channels": ("whatsapp",)})
    assert (
        route_("hello?", late, channel="whatsapp").action,
        route_("hello?", late, channel="whatsapp").reason,
    ) == (
        "hold",
        "takeover_fallback",
    )
    special = deal.model_copy(update={"open_request": "special_price"})
    assert route_("Can you do 0.20?", special, channel="whatsapp").action == "hold"
    assert route_("what is the price now?", special, channel="web_chat").action == "hold"  # every channel
    assert route_("Do you have a 1 litre container?", special, channel="whatsapp").action == "reply"
    change = deal.model_copy(update={"open_request": "change_request"})
    assert route_("Can you deliver faster?", change, channel="email").action == "hold"
    assert route_("Tell me about your factory", change, channel="email").action == "reply"
    assert route_("what is the price now?", change, channel="email").action == "hold"  # the quote may change


@pytest.mark.parametrize("stage", [DealStage.NEW, DealStage.QUALIFIED])
def test_an_open_change_request_never_holds_the_first_quotation(stage: DealStage) -> None:
    """Live test 2 Dec (Claude): a delivery wish raised before any quote held every later "please prepare the
    quotation", so no quote was ever made. Before a quote, only the change topic itself is held (§13 rule 6:
    the AI keeps answering other questions)."""
    from kx.agents.router.service import route as route_

    deal = make_deal(stage).model_copy(update={"open_request": "change_request"})
    asked = route_("That's all. Please prepare the quotation for the 20,000 sets.", deal, channel="whatsapp")
    assert asked.action == "reply"
    assert route_("Can you deliver faster?", deal, channel="whatsapp").action == "hold"


@pytest.mark.parametrize("stage", [DealStage.NEW, DealStage.QUALIFIED])
def test_an_open_review_never_holds_the_first_quotation(stage: DealStage) -> None:
    """WP-H1 (live website test, 15 Dec): every model failed once, the deal got a review, and every later
    "please send me the quotation" got "Our sales team is looking into this ..." instead of the quotation.
    Before any quote a review is never what the buyer is asking about."""
    from kx.agents.router.service import route as route_

    deal = make_deal(stage).model_copy(update={"open_request": "review"})
    for text in ("Please send me the quotation", "send me the quatation through email", "what is the price?"):
        assert route_(text, deal, channel="web_chat").action == "reply"


def test_an_open_review_holds_price_talk_after_a_quote() -> None:
    from kx.agents.router.service import route as route_

    deal = make_deal(DealStage.NEGOTIATION).model_copy(update={"open_request": "review"})
    assert route_("Can you do a better price?", deal, channel="whatsapp").action == "hold"
    assert route_("Tell me about your factory", deal, channel="whatsapp").action == "reply"


def test_repeat_sales_is_v2_and_off() -> None:
    """§18 / D14: won customers are answered by the salesperson in v1."""
    from kx.agents.roles.registry import AgentRegistry
    from kx.agents.router.service import route as route_

    registry = AgentRegistry()
    assert registry.disabled() == frozenset({AiRole.REPEAT_SALES})
    won = make_deal(DealStage.WON)
    assert route_("I want to reorder", won, disabled=registry.disabled()).action == "silent"
    assert route_("I want to reorder", won).role is AiRole.REPEAT_SALES  # v2: switched back on


@pytest.mark.parametrize("tier", [ModelTier.FAST, ModelTier.SMART, ModelTier.JUDGE])
def test_claude_request_has_no_sampling_parameters_and_sets_effort(tier: ModelTier) -> None:
    """D51 / bench R1: Sonnet 5.5 and Haiku 5.5 return HTTP 400 for a non-default temperature, top_p or top_k,
    so every Sonnet (money-turn) call used to fail. The real request payload must carry none of them, must
    keep thinking adaptive and must set the tier's effort."""
    from langchain_core.messages import HumanMessage
    from pydantic import SecretStr

    from kx.agents.llm.service import DEFAULT_OPTIONS

    model = ModelRouter([AnthropicApiProvider(SecretStr("test-key"))]).for_tier(tier).primary
    payload = model._get_request_payload([HumanMessage("hello")])  # type: ignore[attr-defined]
    assert not {"temperature", "top_p", "top_k"} & set(payload)
    # WP-E2: a thinking block whose prefix changed mid-turn is dropped, not refused (2 Dec e2e, WEB-05)
    assert payload["thinking"] == {
        "type": "adaptive",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    }
    assert payload["betas"] == ["thinking-binding-controls-2026-08-01"]
    assert payload["output_config"]["effort"] == DEFAULT_OPTIONS[tier].effort
    assert payload["max_tokens"] == DEFAULT_OPTIONS[tier].max_tokens


def test_effort_settings_override_one_tier_only() -> None:
    from kx.agents.llm.service import DEFAULT_OPTIONS, tier_options

    opts = tier_options(smart="high")
    assert opts[ModelTier.SMART].effort == "high"
    assert opts[ModelTier.SMART].max_tokens == DEFAULT_OPTIONS[ModelTier.SMART].max_tokens
    assert opts[ModelTier.FAST] == DEFAULT_OPTIONS[ModelTier.FAST]


def test_a_claude_refusal_is_no_answer_so_the_buyer_gets_the_hand_over() -> None:
    from langchain_core.messages import AIMessage

    from kx.agents.graphs.conversation import final_reply

    declined = AIMessage("I can't help with", response_metadata={"stop_reason": "refusal"})
    assert final_reply([declined]) is None
    assert final_reply([AIMessage("Hello!", response_metadata={"stop_reason": "end_turn"})]) == "Hello!"


@pytest.mark.parametrize("effort", ["low", "medium", "high", "xhigh", "max"])
@pytest.mark.parametrize("tier", [ModelTier.FAST, ModelTier.SMART, ModelTier.JUDGE])
def test_gemini_standby_builds_for_every_tier_and_effort(tier: ModelTier, effort: str) -> None:
    """D-1 (live test 18 Nov): "medium" crashed start-up and `thinking_level` failed every call, because the
    pinned API types have no such field. The standby must build for every setting and send a thinking budget
    that leaves room for the reply."""
    from pydantic import SecretStr

    from kx.agents.llm.service import DEFAULT_OPTIONS, GeminiApiProvider, ModelOptions

    base = DEFAULT_OPTIONS[tier]
    opts = ModelOptions(effort, base.max_tokens, base.timeout_s, base.max_retries)  # type: ignore[arg-type]
    model = GeminiApiProvider(SecretStr("test-key")).chat_model(tier, opts)
    config = model._prepare_params(stop=None)  # type: ignore[attr-defined]
    budget = config.thinking_config.thinking_budget
    assert 0 < budget <= base.max_tokens // 2
    assert config.max_output_tokens == base.max_tokens
    assert "thinking_level" not in type(config.thinking_config).meta.fields


def test_a_gemini_failure_counts_as_every_model_failing() -> None:
    """D-1: with the standby last in line, its error must lead to the safe reply, not an HTTP 500."""
    from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError

    from kx.agents.runtime.service import is_model_error

    assert is_model_error(ChatGoogleGenerativeAIError("429 quota"))
    assert not is_model_error(KeyError("bug in our code"))


def test_every_website_visitor_who_gave_one_identifier_is_asked_for_the_other() -> None:
    """D-4 (client rule 18 Nov): linking to a known buyer needs the phone AND the email, so the AI casually
    asks for the missing one. It depends only on what the visitor typed, so it reveals nothing about us."""
    from kx.agents.tools.service import _ask_for_the_other
    from kx.core.contracts import ContactPatch

    assert "email address" in _ask_for_the_other("web_chat", ContactPatch(phone="+971501234567"))
    assert "mobile number" in _ask_for_the_other("web_voice", ContactPatch(email="a@b.ae"))
    assert _ask_for_the_other("web_chat", ContactPatch(phone="+971501234567", email="a@b.ae")) == ""
    assert _ask_for_the_other("whatsapp", ContactPatch(email="a@b.ae")) == ""  # WhatsApp proves the number


def test_each_claude_model_has_its_own_http_pool() -> None:
    """Load test 18 Nov: langchain-anthropic shares one async HTTP client per process; with the AI worker's
    thread pool (one event loop per thread) pooled connections crossed loops and calls failed, so about 1 %
    of turns ended in the safe hand-over. Every model instance now builds its own client."""
    from langchain_anthropic import ChatAnthropic
    from pydantic import SecretStr

    def router() -> ModelRouter:
        return ModelRouter([AnthropicApiProvider(SecretStr("test-key"))])

    a, b = (router().for_tier(ModelTier.FAST).primary for _ in range(2))
    assert a._async_client._client is not b._async_client._client  # type: ignore[attr-defined]
    plain = [
        ChatAnthropic(model_name="claude-haiku-5-5", api_key=SecretStr("k"), stop=None) for _ in range(2)
    ]
    assert plain[0]._async_client._client is plain[1]._async_client._client  # the library default we avoid
