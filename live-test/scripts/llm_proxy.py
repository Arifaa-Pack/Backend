"""Test-only stand-in for the Claude API: the platform's ChatAnthropic calls (ANTHROPIC_BASE_URL) are translated
to Groq (OpenAI-compatible) with Gemini (OpenAI-compatible endpoint) as the next step, so the platform's REAL
agent code (tools, structured output, price guard, hand-over) runs against real models without any code change.

Modes (POST /_mode {"mode": ...}):
  real  translate to Groq -> Gemini (default)
  fake  forward to the deterministic fake Claude in fake_services.py (capacity tests without rate limits)
  fail  answer 529 overloaded, like a Claude outage: the platform's own Gemini standby must take over
GET /_stats: calls per provider/model, 429s, errors, latency, tokens.  POST /_reset clears them.
Keys come from the environment only (GROQ_API_KEY, GEMINI_API_KEY); nothing secret is logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import statistics
import sys
import time
import uuid
from collections import defaultdict
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
FAKE_URL = os.environ.get("FAKE_CLAUDE_URL", "http://fakes:9000/v1/messages")
CHAIN = [
    ("groq", m) for m in os.environ.get("GROQ_MODELS", "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b").split(",")
] + [("gemini", m) for m in os.environ.get("GEMINI_MODELS", "gemini-3.5-flash-lite,gemini-2.5-flash").split(",")]

# 15 Dec (WP-H5): reasoning models spend their completion tokens thinking. Low effort keeps the reply whole
# (a website reply arrived as just "I") and the free-tier token budget lasts longer. A model that refuses the
# field is asked again without it.
REASONING: dict[str, dict[str, Any]] = {
    "openai/gpt-oss": {"reasoning_effort": "low"},
    "qwen/": {"reasoning_effort": "none"},
    "gemini-": {"reasoning_effort": "low"},
}
# Gemini (OpenAI-compatible endpoint) refuses a conversation whose earlier tool call has no thought signature:
# 400 "Function call is missing a thought_signature" on every turn after a tool call (live test 15 Dec: every
# Gemini call of the proxy failed, the platform answered "Let me check with our sales team."). Signatures
# Gemini gave are kept by tool-call id and sent back; a call another model made gets Google's documented
# placeholder, which skips the check.
SIGNATURES: dict[str, str] = {}
SKIP_SIGNATURE = "skip_thought_signature_validator"
# when every model is cooling down after a 429, wait for the first one rather than fail the buyer's turn
MAX_WAIT_S = float(os.environ.get("PROXY_MAX_WAIT_S", "15"))  # inside the platform's 30 s client timeout

LOG = logging.getLogger("llmproxy")


def _setup_logging() -> None:
    """stdout always (docker logs kxuser-llmproxy-1); SigNoz too (service kx-llmproxy) with PROXY_OTLP_ENDPOINT."""
    LOG.setLevel(logging.INFO)
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOG.addHandler(out)
    endpoint = os.environ.get("PROXY_OTLP_ENDPOINT", "").rstrip("/")
    if not endpoint:
        return
    try:
        from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource
    except ImportError as e:  # never silent: say why SigNoz gets nothing
        LOG.warning(f"llmproxy.otlp_unavailable error={type(e).__name__} fix=\"the image lacks the OTel SDK\"")
        return
    provider = LoggerProvider(resource=Resource.create({
        "service.name": "kx-llmproxy", "service.namespace": "pack", "deployment.environment": "local"}))
    provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{endpoint}/v1/logs")))
    LOG.addHandler(LoggingHandler(level=logging.INFO, logger_provider=provider))
    LOG.info(f"llmproxy.started otlp={endpoint} chain={','.join(f'{p}:{m}' for p, m in CHAIN)}")


_setup_logging()
app = FastAPI()
STATE: dict[str, Any] = {"mode": os.environ.get("PROXY_MODE", "real")}
COOLDOWN: dict[str, float] = {}
STATS: dict[str, Any] = defaultdict(int)
LAT: dict[str, list[float]] = defaultdict(list)
http = httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _find_schema(node: Any) -> dict[str, Any] | None:
    if isinstance(node, dict):
        if node.get("type") == "json_schema" and isinstance(node.get("schema"), dict):
            return node["schema"]
        for v in node.values():
            if (s := _find_schema(v)) is not None:
                return s
    elif isinstance(node, list):
        for v in node:
            if (s := _find_schema(v)) is not None:
                return s
    return None


def to_openai(req: dict[str, Any]) -> dict[str, Any]:
    msgs: list[dict[str, Any]] = []
    if req.get("system"):
        msgs.append({"role": "system", "content": _text(req["system"])})
    for m in req.get("messages", []):
        role, content = m["role"], m.get("content")
        if isinstance(content, str):
            msgs.append({"role": role, "content": content})
            continue
        texts, calls, results = [], [], []
        for b in content or []:
            t = b.get("type")
            if t == "text":
                texts.append(b.get("text", ""))
            elif t == "tool_use":
                calls.append({"id": b["id"], "type": "function",
                              "function": {"name": b["name"], "arguments": json.dumps(b.get("input", {}))}})
            elif t == "tool_result":
                c = b.get("content")
                results.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": c if isinstance(c, str) else _text(c) or json.dumps(c)})
        if role == "assistant":
            out: dict[str, Any] = {"role": "assistant", "content": "\n".join(texts) or None}
            if calls:
                out["tool_calls"] = calls
            msgs.append(out)
        else:
            msgs.extend(results)
            if texts:
                msgs.append({"role": "user", "content": "\n".join(texts)})
    body: dict[str, Any] = {"messages": msgs, "max_tokens": max(int(req.get("max_tokens", 1024)), 1024)}
    tools = [t for t in req.get("tools") or [] if isinstance(t, dict) and "input_schema" in t]
    if tools:
        body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                                           "parameters": t["input_schema"]}} for t in tools]
        tc = req.get("tool_choice") or {}
        if tc.get("type") == "any":
            body["tool_choice"] = "required"
        elif tc.get("type") == "tool":
            body["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}
    schema = _find_schema({k: v for k, v in req.items() if k not in ("tools", "messages")})
    if schema is not None:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}
        msgs[0:0] = [] if msgs and msgs[0]["role"] == "system" else [{"role": "system", "content": ""}]
        msgs[0]["content"] += "\nAnswer with one JSON object that matches the given schema, nothing else."
    return body


def for_model(body: dict[str, Any], provider: str, model: str, *, extras: bool = True) -> dict[str, Any]:
    """The request for one model: its reasoning setting and, for Gemini, the tool calls' thought signatures."""
    out = {**body, "model": model}
    if extras:
        for prefix, fields in REASONING.items():
            if model.startswith(prefix):
                out.update(fields)
    if provider == "gemini":
        msgs = []
        for m in body["messages"]:
            if not m.get("tool_calls"):
                msgs.append(m)
                continue
            calls = [{**c, "extra_content": {"google": {
                "thought_signature": SIGNATURES.get(c["id"], SKIP_SIGNATURE)}}} for c in m["tool_calls"]]
            msgs.append({**m, "tool_calls": calls})
        out["messages"] = msgs
    return out


def to_anthropic(model: str, data: dict[str, Any]) -> dict[str, Any]:
    choice = data["choices"][0]
    msg = choice["message"]
    content: list[dict[str, Any]] = []
    if msg.get("content"):
        content.append({"type": "text", "text": msg["content"]})
    for c in msg.get("tool_calls") or []:
        try:
            args = json.loads(c["function"].get("arguments") or "{}")
        except json.JSONDecodeError:
            args = {}
        call_id = c.get("id") or f"toolu_{uuid.uuid4().hex[:20]}"
        signature = ((c.get("extra_content") or {}).get("google") or {}).get("thought_signature")
        if signature:
            SIGNATURES[call_id] = signature
        content.append({"type": "tool_use", "id": call_id, "name": c["function"]["name"], "input": args})
    if not content:
        content = [{"type": "text", "text": ""}]
    stop = "tool_use" if msg.get("tool_calls") else ("max_tokens" if choice.get("finish_reason") == "length" else "end_turn")
    u = data.get("usage") or {}
    return {"id": f"msg_{uuid.uuid4().hex[:24]}", "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": u.get("prompt_tokens", 0), "output_tokens": u.get("completion_tokens", 0),
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}


# 15 Dec (WP-H5): nothing the proxy does is silent. Every failed attempt, fallback, wait and outage is one log
# line (stdout, and SigNoz as service kx-llmproxy when PROXY_OTLP_ENDPOINT is set) with cause= and fix=, and
# the reasons go back inside the 529, so the platform's own llm.error line in SigNoz names the real cause.
_FIXES = {
    "rate_limited": "Groq / Gemini free tier: few calls a minute; the next model answers, or wait for the cooldown",
    "vendor_down": "the vendor answered 5xx: the next model answers; retry later",
    "network": "the proxy cannot reach the vendor: check the internet connection from Docker",
    "bad_request": "the vendor refused the request: read the message (tool schema, thought_signature, model name)",
    "cut_off": "the reply hit the token limit: the next model answers",
    "all_failed": "every model failed or is cooling down: the platform's own standby (Gemini) answers next",
}


def say(event: str, level: int = logging.INFO, **kv: Any) -> None:
    cause = kv.get("cause")
    if cause in _FIXES and "fix" not in kv:
        kv["fix"] = _FIXES[cause]
    parts = " ".join(f"{k}={json.dumps(v) if isinstance(v, str) and (' ' in v or not v) else v}"
                     for k, v in kv.items() if v is not None)
    LOG.log(level, f"{event} {parts}")


async def _call(provider: str, model: str, body: dict[str, Any], why: list[str]) -> dict[str, Any] | None:
    """One model; None = try the next one (rate limit, error, or a reply cut off by the token limit). Each
    failure is logged and added to `why`."""
    key = f"{provider}:{model}"
    url, auth = (GROQ_URL, os.environ["GROQ_API_KEY"]) if provider == "groq" else (GEMINI_URL, os.environ["GEMINI_API_KEY"])
    for extras in (True, False):
        t0 = time.perf_counter()
        try:
            r = await http.post(url, headers={"Authorization": f"Bearer {auth}"},
                                json=for_model(body, provider, model, extras=extras))
        except httpx.HTTPError as e:
            STATS[f"neterr:{key}"] += 1
            STATS["last_error"] = f"{key} {type(e).__name__}"
            why.append(f"{key} network {type(e).__name__}")
            say("llmproxy.attempt_failed", logging.WARNING, model=key, error=type(e).__name__, cause="network")
            return None
        dt = time.perf_counter() - t0
        if r.status_code == 429 or r.status_code >= 500:
            STATS[f"http{r.status_code}:{key}"] += 1
            wait = min(max(float(r.headers.get("retry-after", "20") or 20), 5.0), 120.0)
            COOLDOWN[key] = time.time() + wait
            cause = "rate_limited" if r.status_code == 429 else "vendor_down"
            why.append(f"{key} {r.status_code} {cause} (cooling {wait:.0f}s)")
            say("llmproxy.attempt_failed", logging.WARNING, model=key, status=r.status_code, cooldown_s=round(wait),
                error=r.text[:300], cause=cause)
            return None
        if r.status_code == 400 and extras and "reasoning" in r.text:
            STATS[f"no_reasoning_field:{key}"] += 1
            say("llmproxy.retry_without_reasoning", model=key)
            continue  # this model does not take the reasoning field: ask again without it
        if r.status_code >= 400:
            STATS[f"http{r.status_code}:{key}"] += 1
            STATS["last_error"] = f"{key} {r.status_code} {r.text[:300]}"
            why.append(f"{key} {r.status_code} {r.text[:160]}")
            say("llmproxy.attempt_failed", logging.WARNING, model=key, status=r.status_code, error=r.text[:600],
                cause="bad_request")
            return None
        data = r.json()
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length" and not (choice.get("message") or {}).get("tool_calls"):
            STATS[f"cut_off:{key}"] += 1  # the reply was cut by the token limit: never send half a sentence
            why.append(f"{key} reply cut off by the token limit")
            say("llmproxy.attempt_failed", logging.WARNING, model=key, cause="cut_off")
            return None
        STATS[f"ok:{key}"] += 1
        LAT[key].append(dt)
        u = data.get("usage") or {}
        STATS["tokens_in"] += u.get("prompt_tokens", 0)
        STATS["tokens_out"] += u.get("completion_tokens", 0)
        say("llmproxy.answered", model=key, ms=round(dt * 1000), tokens_in=u.get("prompt_tokens"),
            tokens_out=u.get("completion_tokens"), tool_calls=len((choice.get("message") or {}).get("tool_calls") or []),
            after_failures=len(why) or None)
        return data
    return None


async def real(req: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    body = to_openai(req)
    why: list[str] = []
    deadline = time.time() + MAX_WAIT_S
    while True:
        for provider, model in CHAIN:
            if COOLDOWN.get(f"{provider}:{model}", 0) > time.time():
                STATS[f"skip_cooldown:{provider}:{model}"] += 1
                continue
            if (data := await _call(provider, model, body, why)) is not None:
                if why:  # a fallback inside the proxy: the platform only sees a normal answer
                    say("llmproxy.fell_back", logging.WARNING, answered_by=f"{provider}:{model}",
                        failed="; ".join(why)[:900], cause="rate_limited" if "429" in " ".join(why) else None)
                return 200, to_anthropic(req.get("model", "claude"), data)
        now = time.time()
        cooling = [t for p, m in CHAIN if (t := COOLDOWN.get(f"{p}:{m}", 0)) > now]
        first_free = min(cooling, default=0)
        if not cooling or first_free > deadline:
            break  # every model failed outright, or none is free again before the deadline
        STATS["waited_for_cooldown"] += 1
        say("llmproxy.waiting", wait_s=round(first_free - now, 1), reason="every model is cooling down after 429")
        await asyncio.sleep(first_free - time.time() + 0.2)
    STATS["all_failed"] += 1
    detail = "; ".join(why)[:900] or "every model is cooling down"
    say("llmproxy.all_failed", logging.ERROR, failed=detail, cause="all_failed")
    return 529, {"type": "error", "error": {"type": "overloaded_error",
                                            "message": f"all backends busy (test proxy): {detail}"}}


@app.post("/v1/messages")
async def messages(request: Request) -> Response:
    raw = await request.body()
    req = json.loads(raw)
    STATS["requests"] += 1
    STATS["tier:" + str(req.get("model"))] += 1
    mode = STATE["mode"]
    if mode == "fail":
        STATS["forced_529"] += 1
        say("llmproxy.forced_outage", logging.WARNING, cause="test_mode_fail",
            fix="POST /_mode {\"mode\": \"real\"} to end the simulated outage")
        return Response(json.dumps({"type": "error", "error": {"type": "overloaded_error", "message": "test outage"}}),
                        status_code=529, media_type="application/json")
    if mode == "fake":
        r = await http.post(FAKE_URL, content=raw, headers={"content-type": "application/json"})
        STATS["fake"] += 1
        return Response(r.content, status_code=r.status_code, media_type="application/json")
    code, body = await real(req)
    return Response(json.dumps(body), status_code=code, media_type="application/json")


@app.post("/_mode")
async def set_mode(request: Request) -> dict[str, Any]:
    STATE["mode"] = (await request.json())["mode"]
    return STATE


@app.get("/_stats")
async def stats() -> dict[str, Any]:
    lat = {k: {"n": len(v), "p50": round(statistics.median(v), 2),
               "p95": round(sorted(v)[max(0, int(len(v) * 0.95) - 1)], 2), "max": round(max(v), 2)}
           for k, v in LAT.items() if v}
    return {"mode": STATE["mode"], "counts": dict(STATS), "latency_s": lat}


@app.post("/_reset")
async def reset() -> dict[str, str]:
    STATS.clear()
    LAT.clear()
    COOLDOWN.clear()
    return {"ok": "reset"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9100, log_level="warning")
