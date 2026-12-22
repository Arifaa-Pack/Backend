# Runbook: switch a field between the paid and the free version

Decision D41; the matrix is in `docs/PLATFORM_MODES.md`.

1. On the server, as root, open the app environment file `/opt/kx/secrets/pack.env` (every app service reads it through `env_file`, `KX_ENV_FILE` in `compose.app.yml`).
2. Change `KX_PLATFORM_PLAN` (every field) or one override, e.g. `KX_PLATFORM__STT=free`.
3. Make sure the vendor the new version needs is configured: free speech needs `KX_APP_SPEECH_URL` and the `speech` service healthy; paid speech needs `DEEPGRAM_API_KEY` / `ELEVEN_API_KEY`.
4. Redeploy `api`, `worker`, `worker-ai`, `beat` and `voice`.
5. Check: `kx platform show` in the api terminal; the `platform.resolved` log line in SigNoz; no `platform.paid_vendor_missing` warning.
6. Embeddings only (`KX_PLATFORM__EMBEDDINGS`): first change `EMBEDDING_MODEL_ID` (a variable of `compose.ai.yml`, default `BAAI/bge-m3`; set it on the ai resource in Coolify) and redeploy `embeddings`, then switch the app setting, then run `kx reindex` (outside sales hours; BGE-M3 ≈ 30 min per 2,500 chunks). Search uses full-text for chunks not re-embedded yet.

Going to the free speech version also caps voice calls at once (`KX_APP_VOICE_MAX_CONCURRENT_FREE`); above it visitors get chat.

## Switch the AI's first vendor (Claude or Gemini; 16 Dec, #315)

The AI has no free version. Which vendor answers first is `KX_PLATFORM__LLM_PRIMARY`: `claude` (the default) =
Claude, then Gemini only with `KX_PLATFORM__LLM_STANDBY=gemini`; `gemini` = Gemini, then Claude when its key is set.
**Production keeps `claude` until the side-by-side test (#294) decides the split**; the local test stack runs `gemini`.

1. In `/opt/kx/secrets/pack.env`, set `KX_PLATFORM__LLM_PRIMARY`. For `gemini`, `KX_APP_GEMINI_API_KEY` must hold a
   paid key, or start-up stops with a clear error (it never falls back to Claude silently). The Gemini model per tier
   is `KX_APP_GEMINI_MODEL_FAST` / `_SMART` / `_JUDGE` (default `gemini-3.8-flash`). Run `kx evals --vendor gemini`
   before Gemini answers buyers.
2. Redeploy `api`, `worker`, `worker-ai`, `beat` and `voice`.
3. Check: `kx platform show` gives `llm` = `gemini -> claude` (or `claude`, `claude -> gemini`) and the `llm_primary`
   row; the `platform.resolved` log line.
4. Spend: the daily AI cap (`KX_APP_SPEND_AI_USD_PER_DAY`, D34) counts every model with a price in
   `kx/agents/runtime/runs.py`: the Claude models by name, Gemini by family since 16 Dec (#328: Flash, Flash-Lite,
   Pro; Flash at its 2027 price, so the cap never counts less than the bill). A model without a price is not
   counted and logs `agent.model_unpriced` once (cause `model_unpriced`): add its official price before using it.
