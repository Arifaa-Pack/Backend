"""WP-H10, step 9 (16 Dec): how a call takes its turn and answers.

* #227: the paid version's speech-to-text fallback (Deepgram -> our faster-whisper) is built with the call's
  voice detector; without it LiveKit 1.8 refused to build it and calls got no answers.
* #228: the caller's turn ends after a 1.2 s pause (a setting), or with LiveKit's local end-of-turn model when
  switched on: the `v1-mini` model inside livekit-agents, never LiveKit's cloud.
* #314: an answer that takes over 1.5 s starts with a short spoken filler; the reply is then spoken sentence by
  sentence, after the last price check; an interruption cancels the turn.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from kx.agents.voice.service import VoiceRoute, VoiceTiming, spoken, spoken_sentences, turn_handling


async def _collect(answer: Any, *, after: float = 0.05) -> list[str]:
    async def filler() -> str:
        return "One moment, let me check the 8325 for you."

    async def check(reply: str, language: str) -> str:
        return reply.replace("AED 9", "our team will confirm the price")  # the last price check

    return [piece async for piece in spoken(answer, filler=filler, check=check, after=after)]


async def test_a_quick_answer_has_no_filler_and_is_spoken_sentence_by_sentence() -> None:
    async def answer() -> tuple[str | None, str]:
        return "Yes, we make the 8325. It holds 1 kg. How many do you need?", "en"

    assert await _collect(answer()) == ["Yes, we make the 8325.", "It holds 1 kg.", "How many do you need?"]


async def test_a_slow_answer_starts_with_the_filler_and_the_reply_is_checked() -> None:
    async def answer() -> tuple[str | None, str]:
        await asyncio.sleep(0.2)
        return "The price is AED 9. Shall I prepare the quotation?", "en"

    pieces = await _collect(answer())
    assert pieces[0] == "One moment, let me check the 8325 for you."
    assert pieces[1:] == ["The price is our team will confirm the price.", "Shall I prepare the quotation?"]


async def test_an_interruption_cancels_the_turn() -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def answer() -> tuple[str | None, str]:
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "never", "en"

    async def filler() -> str:
        return "One moment."

    async def check(reply: str, language: str) -> str:
        return reply

    pieces = spoken(answer(), filler=filler, check=check, after=0.01)
    assert await anext(pieces) == "One moment."
    await pieces.aclose()  # the caller spoke over us
    await asyncio.wait_for(cancelled.wait(), 1)
    assert started.is_set()


def test_sentences_split_in_every_script() -> None:
    assert spoken_sentences("نعم. كم تحتاج؟ شكراً") == ["نعم.", "كم تحتاج؟", "شكراً"]
    assert spoken_sentences("好的。您需要多少？") == ["好的。", "您需要多少？"]
    assert spoken_sentences("  ") == []


def test_the_pause_and_the_local_end_of_turn_model() -> None:
    assert turn_handling(VoiceTiming()) == {"endpointing": {"min_delay": 1.2}}
    options = turn_handling(VoiceTiming(pause_seconds=0.8, turn_detector=True))
    assert options["endpointing"] == {"min_delay": 0.8}
    detector = options["turn_detection"]
    assert detector.model == "turn-detector-v1-mini"  # local, on our server
    assert detector._cloud_opts is None  # never LiveKit's cloud (outside the server plan v2)


def test_the_speech_to_text_fallback_gets_the_calls_voice_detector(monkeypatch: pytest.MonkeyPatch) -> None:
    from livekit.agents import stt as lk_stt
    from livekit.plugins import silero

    from arifaa_pack.adapters import PlatformVoicePlugins

    monkeypatch.setenv("DEEPGRAM_API_KEY", "test-key")
    plugins = PlatformVoicePlugins("http://speech:8100")
    route = VoiceRoute("en")  # paid version: Deepgram -> faster-whisper
    with pytest.raises(ValueError, match="VAD"):  # what every paid call hit before (#227)
        lk_stt.FallbackAdapter([plugins._stt(v, "en") for v in route.stt])
    adapter = plugins.stt(route, silero.VAD.load())
    assert isinstance(adapter, lk_stt.FallbackAdapter) and adapter.capabilities.streaming
    single = plugins.stt(VoiceRoute("ar", stt=("whisper",)), silero.VAD.load())
    assert not single.capabilities.streaming  # one engine: the session wraps it with the same detector
