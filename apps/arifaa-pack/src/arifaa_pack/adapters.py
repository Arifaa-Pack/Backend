"""App-side implementations of package Protocols that need more than one package or an external service."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, Protocol, cast
from urllib.parse import urlsplit

import httpx
from sqlalchemy import text

from kx.agents import KbSource, PublicScope, ReplyAddress, VoiceRoute
from kx.automation import Bucket
from kx.cms import plain_document
from kx.core.causes import with_why
from kx.core.db import Databases
from kx.core.errors import Unavailable
from kx.core.fallback import FallbackChain
from kx.core.identity import normalise_address, recipient_hash
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb, RateLimit
from kx.core.texts import TEXTS
from kx.core.webpush import TTL_SECONDS, public_key_of, vapid_header
from kx.crm import BuyerReach, MemoryThrottle

log = get_logger(__name__)

# #116: a Telegram chat is a buyer thread too (live test 2 Dec: every bot message was skipped)
_THREAD_SQL = text("""
    SELECT ca.channel, t.external_key, t.contact_ref
    FROM automation.threads t JOIN automation.channel_accounts ca ON ca.id = t.channel_account_id
    WHERE t.id = :ref AND ca.channel IN ('whatsapp', 'email', 'telegram')
""")
# the chats somebody wrote in that are on this deal, or at one of the buyer's own addresses
_BUYER_CHATS_SQL = text("""
    SELECT ca.channel, t.external_key, t.deal_ref IS NOT DISTINCT FROM :deal AS on_deal, t.last_inbound_at
    FROM automation.threads t JOIN automation.channel_accounts ca ON ca.id = t.channel_account_id
    WHERE (t.deal_ref = :deal OR t.external_key = ANY(:keys))
      AND ca.purpose = 'customer' AND ca.channel IN ('whatsapp', 'email', 'telegram')
      AND t.last_inbound_at IS NOT NULL AND t.external_key NOT LIKE 'anon:%'
    ORDER BY on_deal DESC, t.last_inbound_at DESC
""")
_Written = Literal["whatsapp", "email", "telegram"]


class BuyerRecord(Protocol):
    """The CRM's word on who a deal's buyer is and where they can be written to (`CrmGatewayImpl`)."""

    async def buyer_reach(self, deal_id: uuid.UUID) -> BuyerReach: ...


def _is_theirs(buyer: BuyerReach, channel: _Written, key: str) -> bool:
    try:
        return recipient_hash(channel, key) in buyer.theirs
    except ValueError:  # a thread whose key is no address of this channel is nobody's
        return False


class ThreadAddressBook:
    """kx.agents ReplyAddressBook: agents never see raw addresses, the app resolves them here when a message
    is about to be queued: a reply goes back on the thread it came from (automation), and what the AI starts
    itself (an answer from our team, a special price, a quote's outcome) goes to the deal's buyer."""

    def __init__(
        self,
        databases: Databases,
        buyers: BuyerRecord,
        whatsapp_window: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db = databases
        self._buyers = buyers
        self._window = whatsapp_window
        self._now = clock

    async def for_thread(self, thread_ref: uuid.UUID) -> ReplyAddress | None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            row = (await s.execute(_THREAD_SQL, {"ref": thread_ref})).first()
        if row is None:
            return None
        return ReplyAddress(channel=cast("_Written", row[0]), address=row[1], contact_ref=row[2])

    async def for_deal(self, deal_ref: uuid.UUID) -> ReplyAddress | None:
        """#382 (27 Dec, live check): the newest thread that named the deal was taken for the buyer's. A
        notice to the salesperson named it too, so the team's answer to a buyer went to our own salesperson;
        a buyer known only from the website had no thread at all, and one with two enquiries in a chat was
        reached on the newer one only. The CRM says who the buyer is:

        1. a chat the buyer wrote in that can take a message now: the one on this deal first, then the newest.
           29 Dec: only at an address whose writer is this buyer: the last message of a chat may have been
           about the enquiry of somebody who only typed that address;
        2. else an address on their record, not WhatsApp: it takes our own words only within 24 hours of
           theirs;
        3. else their WhatsApp number: the sender refuses it, and the salesperson hears that nobody was told.

        A channel the buyer stopped counts again only when they wrote there after that (§8.1 step 7). None:
        nowhere is left, and the AI says it when the buyer writes again."""
        buyer = await self._buyers.buyer_reach(deal_ref)
        own = {normalise_address(channel, address) for channel, address in buyer.addresses}
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            chats = (await s.execute(_BUYER_CHATS_SQL, {"deal": deal_ref, "keys": sorted(own)})).all()
        now = self._now()
        for channel, key, _, heard_at in chats:
            if not _is_theirs(buyer, channel, key):
                continue  # somebody else's, or the same characters on another channel
            stopped = buyer.stopped.get(channel)
            if stopped is not None and heard_at <= stopped:
                continue
            if channel != "whatsapp" or now - heard_at < self._window:
                return ReplyAddress(channel=channel, address=key, contact_ref=buyer.contact_ref)
        left = [(channel, address) for channel, address in buyer.addresses if channel not in buyer.stopped]
        for channel, address in sorted(left, key=lambda found: found[0] == "whatsapp"):
            # our first email to them: say what it is about (a reply takes the buyer's own subject)
            subject = (
                TEXTS.get("buyer.enquiry_subject", buyer.language, number=buyer.deal_number)
                if channel == "email"
                else None
            )
            return ReplyAddress(channel, address, buyer.contact_ref, subject=subject)
        return None


# M8: an email whose sender failed the checks (raw.sender_verified = false) never joins a turn.
# `processed_at`: the AI's turn has read this message (29 Dec)
_MERGED_SQL = text(
    "SELECT m.processed_at IS NOT NULL OR EXISTS (SELECT 1 FROM inbound_messages i "
    "WHERE i.thread_id = :thread AND i.id <> :msg AND i.processed_at IS NULL AND i.text IS NOT NULL "
    "AND coalesce(i.raw->>'sender_verified', 'true') <> 'false' AND i.received_at > m.received_at) "
    "FROM inbound_messages m WHERE m.id = :msg"
)
_BURST_SQL = text(
    "SELECT i.text FROM inbound_messages i JOIN inbound_messages m ON m.id = :msg "
    "WHERE i.thread_id = :thread AND i.text IS NOT NULL AND i.received_at <= m.received_at "
    "AND (i.id = m.id OR (i.processed_at IS NULL AND i.received_at > m.received_at - interval '1 day' "
    "AND coalesce(i.raw->>'sender_verified', 'true') <> 'false' AND i.received_at > coalesce("
    "(SELECT max(received_at) FROM inbound_messages WHERE thread_id = :thread AND processed_at IS NOT NULL), "
    "(SELECT max(created_at) FROM outbound_messages WHERE thread_id = :thread), '-infinity'))) "
    "ORDER BY i.received_at DESC LIMIT :n"
)
_READ_SQL = text(
    "UPDATE inbound_messages SET processed_at = now() WHERE thread_id = :thread AND processed_at IS NULL "
    "AND received_at <= (SELECT received_at FROM inbound_messages WHERE id = :msg)"
)


class ThreadBurst:
    """kx.agents MessageBurst over automation.inbound_messages (19 Nov: merge quick buyer messages). The bus
    starts the agents' turn KX_APP_REPLY_MERGE_SECONDS after the message; by then a buyer who sent three
    lines in a row has sent all three. The turn of the newest one answers them together; the others step
    aside. 29 Dec: a turn marks what it has read (`answered`), so a message written during an answer is
    answered once, alone; before, "since our last message" gave the next turn both. A chat without a mark
    yet still goes by our last message."""

    def __init__(self, databases: Databases, max_messages: int = 10) -> None:
        self._db = databases
        self._max = max_messages

    async def unanswered(self, thread_ref: uuid.UUID, message_ref: uuid.UUID) -> tuple[str, ...] | None:
        args = {"thread": thread_ref, "msg": message_ref}
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            if (await s.execute(_MERGED_SQL, args)).scalar():
                return None
            texts = list((await s.execute(_BURST_SQL, {**args, "n": self._max})).scalars())
        return tuple(reversed(texts))

    async def answered(self, thread_ref: uuid.UUID, message_ref: uuid.UUID) -> None:
        async with self._db.transaction(LogicalDb.AUTOMATION) as s:
            await s.execute(_READ_SQL, {"thread": thread_ref, "msg": message_ref})


# Qwen3-Embedding model card: queries carry a one-line task instruction, documents do not. BGE-M3 takes plain
# text on both sides (no prefix, no instruction).
QWEN3_QUERY_INSTRUCTION = "Given a web search query, retrieve relevant passages that answer the query"

# D47: KX_PLATFORM__EMBEDDINGS -> (Hugging Face model id served by TEI, query instruction)
EMBEDDING_MODELS: dict[str, tuple[str, str | None]] = {
    "bge-m3": ("BAAI/bge-m3", None),
    "qwen3": ("Qwen/Qwen3-Embedding-0.6B", QWEN3_QUERY_INSTRUCTION),
}


class HttpEmbedder:
    """D47: BGE-M3 (or Qwen3-Embedding-0.6B) on Hugging Face Text Embeddings Inference, over the
    OpenAI-compatible `POST /v1/embeddings`. 1,024 dimensions (`kb_chunks.vector(1024)` stays); vectors are
    L2-normalised so pgvector cosine distance == 1 - dot product. The model name is stored on every chunk: a
    model change means `kx reindex`. The HTTP timeout is the *indexing* one (CPU re-index requests took ≈ 26 s
    under load in the bench); the 2 s query cut-off is applied by `KnowledgeBase`."""

    dimensions = 1024

    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout_seconds: float = 120.0,
        query_instruction: str | None = None,
        batch: int = 8,
    ) -> None:
        self._http = http
        self._url = base_url.rstrip("/") + "/v1/embeddings"
        self.model = model
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._timeout = timeout_seconds
        self._instruction = query_instruction
        self._batch = batch

    async def _embed(self, texts: Sequence[str]) -> list[list[float]]:
        r = await self._http.post(
            self._url,
            json={"model": self.model, "input": list(texts)},
            headers=self._headers,
            timeout=self._timeout,
        )
        r.raise_for_status()
        rows = sorted(r.json()["data"], key=lambda d: int(d["index"]))
        vectors = [_normalise([float(x) for x in row["embedding"]]) for row in rows]
        if any(len(v) != self.dimensions for v in vectors):
            raise ValueError(f"{self.model} returned vectors that are not {self.dimensions}-dimensional")
        return vectors

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            out += await self._embed(texts[i : i + self._batch])
        return out

    async def embed_query(self, text_: str) -> list[float]:
        query = f"Instruct: {self._instruction}\nQuery:{text_}" if self._instruction else text_
        return (await self._embed([query]))[0]


def _normalise(v: list[float]) -> list[float]:
    norm = sum(x * x for x in v) ** 0.5
    return [x / norm for x in v] if norm else v


class CmsContentSource:
    """kx.agents ContentSource over the CMS package (D54): only published documents are indexed, and a
    document that is no longer published answers None (the indexer then removes it from the knowledge
    base)."""

    def __init__(self, databases: Databases) -> None:
        self._db = databases

    async def fetch(self, collection: str, cms_id: str, language: str) -> KbSource | None:
        async with self._db.transaction(LogicalDb.CMS) as s:
            doc = await plain_document(s, collection, cms_id, language)
        if doc is None:
            return None
        return KbSource(
            collection=collection,
            cms_id=cms_id,
            cms_version=doc.version,
            language=language,
            title=doc.title,
            body=doc.text,
            approved_at=doc.published_at,
            url_path=doc.path,
        )


class S3UploadStorage:
    """kx.cms MediaStorage over the file store's S3 API (#360: MinIO on the server in v1; Cloudflare R2,
    D45, before v2): a 15-minute signed PUT URL for the editor's browser, and a HEAD to confirm the file
    arrived. Keys are content-addressed by the CMS (`cms/media/<sha256>.<ext>`). `signer` is a client for the
    address the browser can reach (KX_STORAGE__PUBLIC_ENDPOINT_URL), since a signature is valid for one host
    only; the HEAD goes over the containers' own address."""

    def __init__(self, s3: Any, bucket: str, *, signer: Any = None) -> None:
        self._s3 = s3
        self._signer = signer if signer is not None else s3
        self._bucket = bucket

    async def presign_put(self, key: str, content_type: str, size: int) -> tuple[str, dict[str, str]]:
        url = await self._signer.generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": content_type, "ContentLength": size},
            ExpiresIn=900,
        )
        return str(url), {"Content-Type": content_type}

    async def exists(self, key: str) -> bool:
        try:
            await self._s3.head_object(Bucket=self._bucket, Key=key)
        except Exception:
            return False
        return True


class OpenRatesFx:
    """kx.crm FxSource over a free public daily rates service (default open.er-api.com, no key; 18 Nov client
    decision "automatic rates": the UAE Central Bank has no official machine-readable feed). The answer gives
    units of each currency per 1 AED; the CRM stores AED per unit. Any failure raises (the daily job fails and
    quotes keep the latest stored rate, dated on the PDF)."""

    name = "open-er-api"

    def __init__(self, http: httpx.AsyncClient, url: str = "https://open.er-api.com/v6/latest/AED") -> None:
        self._http = http
        self._url = url

    async def latest(self) -> tuple[date, dict[str, Decimal]]:
        r = await self._http.get(self._url, timeout=20.0)
        r.raise_for_status()
        data = r.json()
        if data.get("result") != "success" or data.get("base_code", "AED") != "AED":
            raise Unavailable(f"FX source answered {data.get('result')!r}")
        as_of = datetime.fromtimestamp(int(data["time_last_update_unix"]), UTC).date()
        out: dict[str, Decimal] = {}
        for cur, per_aed in (data.get("rates") or {}).items():
            value = Decimal(str(per_aed))
            if value > 0:
                out[str(cur).upper()] = Decimal(1) / value
        return as_of, out


class PlatformVoicePlugins:
    """kx.agents VoicePlugins (D52). Each route's vendors (from the paid / free version, `kx.core.platform`)
    are
    wrapped in LiveKit's fallback adapter, so a vendor outage switches inside a live call: Deepgram ->
    faster-whisper when no transcript comes, ElevenLabs -> Piper when no audio comes. The free engines are our
    speech server (`services/speech`, OpenAI-compatible) reached through `livekit-plugins-openai`. Paid
    plug-ins
    read their keys from the environment (DEEPGRAM_API_KEY, ELEVEN_API_KEY). A vendor missing from the route
    is never built; every switch is reported to `on_switch` (logged, counted, ops alerted)."""

    def __init__(
        self, speech_url: str | None, on_switch: Callable[[str, str, str], None] | None = None
    ) -> None:
        self._speech = (speech_url or "http://speech:8100").rstrip("/") + "/v1"
        self._on_switch = on_switch

    def stt(self, route: VoiceRoute, vad: Any) -> Any:
        """#227 (16 Dec): the fallback adapter gets the call's own voice detector (Silero, loaded once per
        process): our faster-whisper backup is not a streaming engine, and LiveKit 1.8 refuses to build the
        adapter without one, so a paid-version call (Deepgram -> faster-whisper) never started and the caller
        got no answer. A single engine is wrapped by the session itself, with the same detector."""
        from livekit.agents import stt as lk_stt  # noqa: PLC0415 - voice process only

        engines = [self._stt(v, route.language) for v in route.stt]
        if len(engines) == 1:
            return engines[0]
        return self._watch(lk_stt.FallbackAdapter(engines, vad=vad), "stt", route)

    def tts(self, route: VoiceRoute) -> Any:
        from livekit.agents import tts as lk_tts  # noqa: PLC0415 - voice process only

        engines = [self._tts(v, route) for v in route.tts]
        return engines[0] if len(engines) == 1 else self._watch(lk_tts.FallbackAdapter(engines), "tts", route)

    def vad(self) -> Any:
        from livekit.plugins import silero  # noqa: PLC0415

        return silero.VAD.load()

    def _stt(self, vendor: str, language: str) -> Any:
        if vendor == "deepgram":  # Nova-3 Multilingual (en, ar, hi, ta, zh; no Sinhala)
            from livekit.plugins import deepgram  # noqa: PLC0415

            return deepgram.STT(model="nova-3", language="multi")
        from livekit.plugins import openai  # noqa: PLC0415

        # faster-whisper Small on our server; VAD-segmented (non-streaming) recognition
        return openai.STT(
            base_url=self._speech, api_key="local", model="small", language=language, use_realtime=False
        )

    def _tts(self, vendor: str, route: VoiceRoute) -> Any:
        if vendor == "elevenlabs":  # Flash: the low-latency model the plan prices
            from livekit.plugins import elevenlabs  # noqa: PLC0415

            if route.voice_id:
                return elevenlabs.TTS(model="eleven_flash_v2_5", voice_id=route.voice_id)
            return elevenlabs.TTS(model="eleven_flash_v2_5")
        from livekit.plugins import openai  # noqa: PLC0415

        return openai.TTS(
            base_url=self._speech, api_key="local", model="piper", voice=route.language, response_format="pcm"
        )

    def _watch(self, adapter: Any, field: str, route: VoiceRoute) -> Any:
        """Report a vendor going unavailable mid-call (LiveKit emits `availability_changed`)."""
        notify = self._on_switch
        if notify is not None and hasattr(adapter, "on"):
            vendors = route.stt if field == "stt" else route.tts

            def changed(event: Any) -> None:
                if not getattr(event, "available", True):
                    notify(field, vendors[0], vendors[-1])

            adapter.on("availability_changed", changed)
        return adapter


class VoiceNoteTranscriber:
    """#106 (WP-D15): kx.core SpeechToText for recorded voice notes (a buyer's WhatsApp audio), the stt field
    in the platform order (`kx.core.platform`): Deepgram's pre-recorded API (Nova-3, the paid version) -> our
    speech server's OpenAI-compatible `/v1/audio/transcriptions` (faster-whisper, the free version, which
    reads OGG / Opus). A switch is logged, counted and alerted by the `FallbackChain`; nothing is stored
    here."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        chain: FallbackChain[str],
        vendors: Sequence[str],
        *,
        speech_url: str | None,
        deepgram_key: str | None,
    ) -> None:
        self._http = http
        self._chain = chain
        self._vendors = tuple(vendors)
        self._speech = (speech_url or "http://speech:8100").rstrip("/") + "/v1/audio/transcriptions"
        self._deepgram_key = deepgram_key

    async def transcribe(self, audio: bytes, mime: str, language: str | None = None) -> str:
        _, text = await self._chain.run(self._vendors, lambda v: self._one(v, audio, mime, language))
        return text

    async def _one(self, vendor: str, audio: bytes, mime: str, language: str | None) -> str:
        if vendor == "deepgram":
            r = await self._http.post(
                "https://api.deepgram.com/v1/listen",
                params={"model": "nova-3", "smart_format": "true", "language": language or "multi"},
                content=audio,
                headers={"Authorization": f"Token {self._deepgram_key}", "Content-Type": mime},
                timeout=60.0,
            )
            r.raise_for_status()
            return str(r.json()["results"]["channels"][0]["alternatives"][0]["transcript"])
        form = {"model": "small", **({"language": language} if language else {})}
        r = await self._http.post(
            self._speech, files={"file": ("voice-note", audio, mime)}, data=form, timeout=120.0
        )
        r.raise_for_status()
        return str(r.json()["text"])


class PlainMailer(Protocol):
    async def send(self, *, to_address: str, subject: str, body: str) -> str: ...


class StaffCodeMailer:
    """kx.core StaffMailer (D26): a sign-in or recovery code to a staff work address, straight through the
    email field's vendors in order (Stalwart, then the SES API). Never through the buyer outbox, so a code is
    never
    stored in a message table. Every vendor failing is a 503 for the login screen ("use your
    authenticator")."""

    def __init__(self, senders: Sequence[PlainMailer]) -> None:
        self._senders = tuple(senders)

    async def send_code(self, to_email: str, subject: str, body: str) -> None:
        for index, sender in enumerate(self._senders):
            try:
                # ARIFA-008: an unreachable mail server gives 503 in seconds, not after the client's 30 s
                await asyncio.wait_for(
                    sender.send(to_address=to_email, subject=subject, body=body), timeout=STAFF_CODE_TIMEOUT
                )
            except Exception as exc:
                log.warning(
                    "staff_code_mail_failed",
                    vendor_index=index,
                    error=type(exc).__name__,
                    **with_why({}, exc),
                )
                continue
            if index:
                log.warning("vendor_switch", field="email", purpose="staff_code", vendor_index=index)
            return
        raise Unavailable("the sign-in code could not be emailed; use the authenticator app")


TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
STAFF_CODE_TIMEOUT = 8.0  # seconds per mail vendor for a staff sign-in code (ARIFA-008)


class TurnstileVerifier:
    """kx.agents.website.router.HumanCheck over Cloudflare Turnstile's server-side check (D39)."""

    def __init__(self, http: httpx.AsyncClient, secret: str) -> None:
        self._http = http
        self._secret = secret

    async def verify(self, token: str, remote_ip: str | None) -> bool:
        if not token:
            return False
        data = {"secret": self._secret, "response": token}
        if remote_ip:
            data["remoteip"] = remote_ip
        try:
            r = await self._http.post(TURNSTILE_URL, data=data, timeout=5.0)
            r.raise_for_status()
        except httpx.HTTPError:
            log.warning("turnstile.unreachable")
            return False  # fail closed: the public AI costs money (D34, D39)
        return bool(r.json().get("success"))


class PublicLimiter:
    """kx.agents.website.router.PublicLimits over automation's Redis token buckets (D39 app rate limits).
    Values per OPEN_QUESTIONS #61 until Arifa sets them: 30 requests per minute per IP, 12 per minute per
    session.
    M6 adds "global" (AI turns a minute from all visitors) and "ip_sessions" (new sessions per IP a day)."""

    def __init__(self, limiter: Any, buckets: dict[str, Any]) -> None:
        self._limiter = limiter
        self._buckets = buckets

    async def allow(self, scope: PublicScope, key: str) -> bool:
        decision = await self._limiter.take(f"public_{scope}", key, self._buckets[scope])
        return bool(decision.allowed)


class RedisAuthThrottle:
    """kx.crm.auth.throttle.AuthThrottle over automation's Redis token buckets and Redis counters (M3),
    shared by every API process. While Redis is unreachable it falls back to an in-process throttle: staff
    sign-in stays available and still limited."""

    def __init__(self, limiter: Any, redis: Any, company: str) -> None:
        self._limiter = limiter
        self._redis = redis
        self._prefix = f"kx:{company}:auth"
        self._rl = f"kx:{company}:rl"
        self._local = MemoryThrottle()

    async def take(self, scope: str, key: str, limit: RateLimit) -> bool:
        try:
            decision = await self._limiter.take(f"auth_{scope}", key, Bucket(limit.burst, limit.per_minute))
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="take")
            return await self._local.take(scope, key, limit)
        return bool(decision.allowed)

    async def count(self, key: str) -> int:
        try:
            value = await self._redis.get(f"{self._prefix}:{key}")
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="count")
            return await self._local.count(key)
        return int(value or 0)

    async def bump(self, key: str, ttl_seconds: int) -> int:
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(f"{self._prefix}:{key}")
                pipe.expire(f"{self._prefix}:{key}", ttl_seconds)
                n, _ = await pipe.execute()
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="bump")
            return await self._local.bump(key, ttl_seconds)
        return int(n)

    async def clear(self, key: str) -> None:
        await self._local.clear(key)
        try:
            await self._redis.delete(f"{self._prefix}:{key}")
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="clear")

    async def reset(self, scope: str, key: str) -> None:
        """The token bucket lives under automation's limiter key (`kx:<company>:rl:auth_<scope>:<key>`)."""
        await self._local.reset(scope, key)
        try:
            await self._redis.delete(f"{self._rl}:auth_{scope}:{key}")
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="reset")

    async def clear_prefix(self, prefix: str) -> None:
        await self._local.clear_prefix(prefix)
        try:
            keys = [k async for k in self._redis.scan_iter(match=f"{self._prefix}:{prefix}*", count=500)]
            if keys:
                await self._redis.delete(*keys)
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="clear_prefix")

    async def seconds_left(self, key: str) -> int:
        """#274: Redis' own time to live of the counter (-2 / -1: gone or no expiry -> 0)."""
        try:
            ttl = int(await self._redis.ttl(f"{self._prefix}:{key}"))
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="seconds_left")
            return await self._local.seconds_left(key)
        return max(0, ttl)

    async def entries(self, prefix: str) -> list[tuple[str, int, int]]:
        """#274: an account's per-PC counters for the Users screen (a SCAN: a few keys per account)."""
        start = f"{self._prefix}:{prefix}"
        found: list[tuple[str, int, int]] = []
        try:
            async for raw in self._redis.scan_iter(match=f"{start}*", count=500):
                key = raw.decode() if isinstance(raw, bytes) else str(raw)
                count, ttl = await self._redis.get(key), await self._redis.ttl(key)
                if count is not None and int(ttl) > 0:
                    found.append((key.removeprefix(start), int(count), int(ttl)))
        except Exception:
            log.warning("auth_throttle.redis_unavailable", op="entries")
            return await self._local.entries(prefix)
        return found


class OpsNotifier:
    """D41 / D30 alert hook for `FallbackChain` and the voice fallback adapters: a vendor switch is logged and
    emailed to the ops address list, at most once per field every 15 minutes (Redis key with TTL), so an
    outage pages someone without flooding the inbox. The `VendorSwitch` metric is written by the chain itself
    and SigNoz alerts on it too."""

    def __init__(
        self,
        redis: Any,
        company: str,
        mailer: PlainMailer | None,
        to: tuple[str, ...],
        quiet_seconds: int = 900,
    ) -> None:
        self._redis = redis
        self._company = company
        self._mailer = mailer
        self._to = to
        self._quiet = quiet_seconds

    async def __call__(self, field: str, from_vendor: str, to_vendor: str) -> None:
        log.warning("vendor_switch", field=field, from_vendor=from_vendor, to_vendor=to_vendor)
        if self._mailer is None or not self._to:
            return
        try:
            first = await self._redis.set(
                f"kx:{self._company}:ops:switch:{field}", "1", nx=True, ex=self._quiet
            )
        except Exception:
            log.warning("ops_alert.redis_unavailable", field=field)
            first = True
        if not first:
            return
        subject = f"[{self._company}] {field}: switched from {from_vendor} to {to_vendor}"
        body = (
            f"The {field} field of {self._company} switched from {from_vendor} to {to_vendor} at "
            f"{datetime.now(UTC).isoformat(timespec='seconds')}.\n"
            "Check the vendor's status page and SigNoz (VendorSwitch). Further switches of this field are "
            "not emailed for 15 minutes."
        )
        for address in self._to:
            try:
                await self._mailer.send(to_address=address, subject=subject, body=body)
            except Exception:
                log.warning("ops_alert.mail_failed", field=field)


class VoiceSlots:
    """D52: free-version voice calls at once (CPU speech-to-text) are capped. A Redis counter is raised when a
    call starts and lowered when it ends (the key expires after an hour, so a crashed worker cannot hold
    slots forever); the token endpoint refuses voice when the cap is reached and the visitor gets chat."""

    def __init__(self, redis: Any, company: str, cap: int) -> None:
        self._redis = redis
        self._key = f"kx:{company}:voice:free_calls"
        self._cap = cap

    async def available(self) -> bool:
        try:
            current = int(await self._redis.get(self._key) or 0)
        except Exception:
            return True  # the cap protects CPU, not money: never block voice on a Redis hiccup
        return current < self._cap

    async def on_call(self, route: VoiceRoute, started: bool) -> None:
        if not route.free_stt:
            return
        try:
            if started:
                await self._redis.incr(self._key)
                await self._redis.expire(self._key, 3600)
            elif int(await self._redis.decr(self._key)) < 0:
                await self._redis.set(self._key, 0)
        except Exception:
            log.warning("voice_slots.redis_unavailable")


@dataclass(frozen=True, slots=True)
class WebPushSender:
    """D71 (#2): kx.core.contracts.PushSender over Web Push (VAPID, kx.core.webpush). Sends one empty push.
    Returns the push service's HTTP status: 201 sent, 404 / 410 the subscription is gone (the caller deletes
    it), anything else a temporary failure."""

    http: httpx.AsyncClient
    private_pem: str
    subject: str  # mailto: or https: contact the push services can reach (RFC 8292 §2.1)

    @property
    def public_key(self) -> str:
        return public_key_of(self.private_pem)

    async def push(self, endpoint: str) -> int:
        if urlsplit(endpoint).scheme != "https":
            return 400  # a push endpoint is always HTTPS; anything else is not a real subscription
        response = await self.http.post(
            endpoint,
            headers={
                "Authorization": vapid_header(self.private_pem, endpoint, self.subject),
                "TTL": str(TTL_SECONDS),
                "Urgency": "high",
                "Content-Length": "0",
            },
            timeout=10.0,
        )
        return response.status_code
