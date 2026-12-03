"""WP-E12 (API-03, 2 Dec end-to-end test): why the website refuses live voice.

"Not in this language" is only for a real language limit (Sinhala is text only, D36). With no voice server
configured at all, an English visitor was told the same thing; now the site says voice is not available right
now and asks for a typed question.
"""

from __future__ import annotations

from kx.agents.voice.service import VoiceRoute, VoiceRouter
from kx.agents.website.router import VOICE_NOT_CONFIGURED, VOICE_NOT_IN_LANGUAGE, voice_refusal

WITH_VOICE = VoiceRouter()  # the paid version: English and Arabic speak, Sinhala is text only
NO_VENDORS = VoiceRouter({"en": VoiceRoute("en", stt=(), tts=(), text_only=True)}, default="en")


def test_voice_starts_when_the_server_and_the_language_allow_it() -> None:
    assert voice_refusal(True, WITH_VOICE, "en") is None
    assert voice_refusal(True, WITH_VOICE, None) is None  # no language yet: the site's default


def test_no_voice_server_is_not_called_a_language_limit() -> None:
    assert voice_refusal(False, WITH_VOICE, "en") == VOICE_NOT_CONFIGURED  # LiveKit not configured
    assert voice_refusal(True, NO_VENDORS, "en") == VOICE_NOT_CONFIGURED  # no speech vendor at all


def test_a_text_only_language_is_told_so() -> None:
    assert not WITH_VOICE.route("si").voice_available
    assert voice_refusal(True, WITH_VOICE, "si") == VOICE_NOT_IN_LANGUAGE
