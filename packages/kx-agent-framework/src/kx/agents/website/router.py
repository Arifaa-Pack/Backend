"""§6 website conversation API (11 Nov plan WP19; D39 public-endpoint protection; D55 / D57 / D59).

`/v1/public/...`, called by the Next.js site (no staff login):

* `POST /sessions`: start a conversation after a Cloudflare Turnstile check. Pressing "Enter the factory" is
  the visitor's consent to voice (§6 step 1). Returns a short-lived session token (send it as
  `Authorization: Bearer`) and whether live voice exists for the language (Sinhala is text-only, D36).
* `POST /sessions/{id}/messages`: one chat turn through the same `AgentService` as WhatsApp and email (same
  router, graphs and price guard). The CRM deal is created on the first message, not when the page opens.
  The message carries the visitor's place on the site (`context`, D55); the answer carries site actions
  (show a family or a product, go to a page or section, the factory film, the enquiry list and desk, the
  contact card). With `Accept: text/event-stream` the answer streams (D57): `action` events first (the page
  moves while the assistant is still writing), then the reply in sentence `delta`s, then `done`; an `error`
  event replaces `done` when the turn fails. Without that header the answer is one JSON object.
* `POST /sessions/{id}/voice`: a LiveKit room token; its participant metadata carries `deal_ref`, `language`
  and `session_id`, which is what the voice worker reads.
* `POST /sessions/{id}/identify`: the phone or email the visitor typed. "Returning visitors are recognised by
  phone or email after they identify themselves. They are never recognised silently" (§6 step 7): the CRM
  merges the records; the answer is the same whether or not the buyer was known.
* `POST /sessions/{id}/contact`: the chat's contact card (name, company, phone, email) with the WhatsApp and
  email opt-ins and the words the visitor saw (D59, SRS §8 / §22). Same rules and same answer as identify.
* `POST /sessions/{id}/events`: the visitor moved (page, product, enquiry list, idle). The place is saved; the
  answer is a nudge (`reply` + `actions`) or nothing (`website/service.py` has the limits).
* `POST /enquiries`: the enquiry desk on the Contact page (CT-01) sends its own fields here instead of
  `mailto:`. A session token or a Turnstile token; the CRM opens a `web_form` deal, applies the contact rules
  and alerts the sales team.

Every call is rate-limited per IP and per session; messages and voice are refused once the daily AI spend
cap is reached (D34), and the site then shows WhatsApp click-to-chat (the documented last resort).
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Final, Literal, Protocol

import jwt
from fastapi import APIRouter, Header, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from kx.agents.orm import Visitor
from kx.agents.roles.language import normalise_language
from kx.agents.runtime.service import AgentService
from kx.agents.site.models import SiteAction, SiteContext
from kx.agents.voice.service import VoiceRouter
from kx.agents.website.enquiry import EnquiryIn, to_enquiry
from kx.agents.website.service import Emit, SiteEvent, WebsiteTurns
from kx.core.causes import FIXES
from kx.core.clientip import client_ip as _ip
from kx.core.contracts import AiRole, ContactPatch, CrmGateway, SiteManifestSource
from kx.core.db import Databases
from kx.core.errors import DomainError, Forbidden, RuleViolation, TooManyRequests, Unauthorized, Unavailable
from kx.core.identity import sha256_hex
from kx.core.logging import get_logger
from kx.core.settings import LogicalDb
from kx.core.signed import sign, verify

log = get_logger(__name__)
# the visitor typed it into the site; the CRM records the change under the contact-capture role
WEBSITE_ROLE: Final = AiRole.CONTACT_CAPTURE
Clock = Callable[[], datetime]


class HumanCheck(Protocol):
    """Cloudflare Turnstile (D39): the token the widget produced, checked server-side."""

    async def verify(self, token: str, remote_ip: str | None) -> bool: ...


# "ip" / "session": requests per minute (D39). M6: "global" = AI turns per minute from every visitor together,
# "ip_sessions" = new sessions per client IP per day.
PublicScope = Literal["ip", "session", "global", "ip_sessions"]


class PublicLimits(Protocol):
    async def allow(self, scope: PublicScope, key: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class LiveKitConfig:
    url: str
    api_key: str
    api_secret: str
    token_minutes: int = 30


@dataclass
class WebsiteDeps:
    databases: Databases
    service: AgentService
    gateway: CrmGateway
    secret: str  # KX_SERVICE_TOKEN_SECRET
    human_check: HumanCheck | None  # None only for local development (no Turnstile key)
    limits: PublicLimits
    ai_budget_left: Callable[[], Awaitable[bool]]  # D34 daily AI spend cap
    # D34 voice-minute cap and D35 kill switch at `text_only`: False -> the site uses chat instead
    voice_allowed: Callable[[], Awaitable[bool]] | None = None
    # #278 (16 Dec): the website assistant's own switch (and the ladder's `hold`): False -> the form instead
    chat_allowed: Callable[[], Awaitable[bool]] | None = None
    voice: VoiceRouter = field(default_factory=VoiceRouter)
    livekit: LiveKitConfig | None = None
    trusted_ip_header: str | None = None  # D53: "CF-Connecting-IP" on the server
    session_hours: int = 2
    clock: Clock = field(default=lambda: datetime.now(UTC))
    site_manifest: SiteManifestSource | None = None  # D55: None = the assistant answers but cannot move pages
    company: str = ""  # §8.1 step 3: named in the stop confirmation the chat shows


# ---------------------------------------------------------------- request / response models
class SessionIn(BaseModel):
    turnstile_token: str = Field(default="", max_length=4096)
    language: str | None = Field(default=None, max_length=16)  # the site's or the browser's language
    voice_consent: bool = False  # "Enter the factory" pressed (§6 step 1); voice is refused without it
    cookie_consent: bool = False  # the site's cookie banner answer
    country_code: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    context: SiteContext | None = None  # D55: the page the visit starts on
    # #182 (15 Dec): the random key the website keeps in localStorage for 90 days (only its hash is stored)
    visitor_key: str | None = Field(default=None, min_length=16, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    # #299 (15 Dec): the token of a "continue the chat" link (`?continue=` on the page address)
    continue_token: str | None = Field(default=None, max_length=2048)


class RenewIn(BaseModel):
    voice_consent: bool = False  # "Enter the factory" pressed in this visit (§6 step 1)


RENEW_GRACE: Final = timedelta(hours=24)


class SessionOut(BaseModel):
    session_id: uuid.UUID
    session_token: str
    expires_at: datetime
    language: str
    voice_available: bool  # false for Sinhala (text only) or when live voice is not configured
    continued: bool = False  # #299: the chat opened on the buyer's deal from a "continue the chat" link


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str | None = Field(default=None, max_length=16)  # the visitor switched language (§6 step 3)
    context: SiteContext | None = None  # D55: where the visitor is (omitted: the last one sent is used)


class MessageOut(BaseModel):
    reply: str | None  # None: the conversation is with a salesperson now; nothing to show
    language: str
    handed_over: bool  # the sales team takes over (show "you'll receive it on WhatsApp shortly")
    actions: list[SiteAction] = Field(default_factory=list, max_length=3)  # D55: do them in order, each once


class VoiceOut(BaseModel):
    livekit_url: str
    token: str
    room: str
    language: str
    expires_at: datetime


# #231 / #312 (16 Dec): what the visitor reads (what is wrong, how to put it right)
_NO_ADDRESS: Final = "Please type a phone number (with the country code) or an email address."
_BAD_ADDRESS: Final = (
    "That phone number or email does not look right: write the phone with the country code (for example "
    "+971 50 123 4567) and the email in full (for example name@company.com)."
)


class IdentifyIn(BaseModel):
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    name: str | None = Field(default=None, max_length=200)


class IdentifyOut(BaseModel):
    ok: bool = True  # same answer whether or not the buyer was known (§6 step 7)


class ContactIn(BaseModel):
    """The chat's contact card. The opt-ins are separate ticks (never pre-ticked on the site)."""

    name: str | None = Field(default=None, max_length=200)
    company: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    whatsapp_opt_in: bool = False
    email_opt_in: bool = False
    consent_wording: str | None = Field(default=None, max_length=2000)  # the words next to the ticks
    # WP-H7: "card" = the visitor typed it into the contact card (saved as typed); "chat" = the site's own
    # copy of details it read in a chat message (only name and company kept: the backend reads the message
    # itself). Without it, a post with no tick and no consent wording is read as a chat copy.
    source: Literal["card", "chat"] | None = None


class EventIn(BaseModel):
    type: SiteEvent
    context: SiteContext
    seconds: float | None = Field(default=None, ge=0, le=86_400)  # how long on the product, or idle


class EventOut(BaseModel):
    reply: str | None = None  # a nudge from the assistant (show it as an assistant message), or nothing
    actions: list[SiteAction] = Field(default_factory=list, max_length=3)


class EnquiryOut(BaseModel):
    ok: bool = True
    reference: str  # a short reference to show: "We have your enquiry (W-3F9A2C)"
    # #85: with the chat open, the assistant's thank-you and its question, if the enquiry still needs
    # something (show it as an assistant message); else null
    reply: str | None = None
    # #226 (16 Dec): the buyer chose Telegram: the signed link to tap (it joins the bot to this deal); null
    # when no Telegram bot is set up
    telegram_url: str | None = None


# ---------------------------------------------------------------- helpers
def livekit_token(
    cfg: LiveKitConfig, *, identity: str, room: str, metadata: dict[str, str], now: datetime
) -> tuple[str, datetime]:
    """A LiveKit access token (HS256 JWT, LiveKit's documented claims): join this one room only."""
    expires = now + timedelta(minutes=cfg.token_minutes)
    claims: dict[str, Any] = {
        "iss": cfg.api_key,
        "sub": identity,
        "nbf": int(now.timestamp()) - 5,
        "exp": int(expires.timestamp()),
        "name": "Website visitor",
        "metadata": json.dumps(metadata, separators=(",", ":")),  # read by the voice worker
        "video": {
            "room": room,
            "roomJoin": True,
            "canPublish": True,
            "canSubscribe": True,
            "canPublishData": True,
        },
    }
    return jwt.encode(claims, cfg.api_secret, algorithm="HS256"), expires


_RUNNING: set[asyncio.Task[None]] = set()  # streamed turns run to the end even when the browser goes away


SSE_EXAMPLE: Final = (  # API-04: what the website reads from a streamed chat turn
    'event: delta\ndata: {"text":"Yes, we make 750 ml containers."}\n\n'
    'event: done\ndata: {"language":"en","handed_over":false}\n\n'
)
VOICE_NOT_CONFIGURED: Final = "Voice isn't available right now. Please type your question."
VOICE_NOT_IN_LANGUAGE: Final = "live voice is not available in this language; use the chat"


def voice_refusal(livekit_ready: bool, voice: VoiceRouter, language: str | None) -> str | None:
    """Why live voice is refused (reason `text_only`), or None when it can start (WP-E12 / API-03).

    "Not in this language" is said only for a real language limit (Sinhala is text only, D36): voice works
    in the site's default language but not in the visitor's. When no voice server is configured (no LiveKit,
    or no speech vendor even for the default language), an English visitor was told the same thing, which
    is wrong: the site then says voice is not available right now and asks for a typed question."""
    if livekit_ready and voice.route(language).voice_available:
        return None
    if not livekit_ready or not voice.route(None).voice_available:
        return VOICE_NOT_CONFIGURED
    return VOICE_NOT_IN_LANGUAGE


# #312 / #224 (16 Dec): the visitor sees what happened and what to do, never a vague "not available"
TURN_FAILED: Final = (
    "Sorry, something went wrong on our side while answering. Please send your message again in a moment."
)


def sse_event(name: str, data: dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


async def stream_turn(run: Callable[[Emit], Awaitable[object]]) -> AsyncIterator[str]:
    """The turn's events as Server-Sent Events. The turn is recorded either way, so it is not cancelled
    when the browser disconnects; a failure becomes one `error` event with the code the JSON answer has."""
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def emit(name: str, data: dict[str, Any]) -> None:
        await queue.put((name, data))

    async def work() -> None:
        try:
            await run(emit)
        except DomainError as exc:
            await queue.put(("error", {"status": exc.status, "code": exc.code, "message": exc.detail}))
        except Exception:
            log.exception(
                "website.stream_failed", cause="website_turn_failed", fix=FIXES["website_turn_failed"]
            )
            await queue.put(("error", {"status": 503, "code": "unavailable", "message": TURN_FAILED}))
        finally:
            await queue.put(None)

    task = asyncio.create_task(work())
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)
    while (item := await queue.get()) is not None:
        yield sse_event(*item)


def build_router(deps: WebsiteDeps) -> APIRouter:  # noqa: PLR0915 - one small handler per step
    r = APIRouter(prefix="/v1/public", tags=["website"])
    turns = WebsiteTurns(
        deps.databases,
        deps.service,
        deps.gateway,
        deps.site_manifest,
        deps.clock,
        company=deps.company,
        secret=deps.secret,  # #299: the "continue the chat" links are signed like the session tokens
    )

    async def limit(scope: PublicScope, key: str) -> None:
        if not await deps.limits.allow(scope, key):
            raise TooManyRequests("too many requests; slow down")

    def claims_for(session_id: uuid.UUID, authorization: str | None) -> dict[str, Any]:
        token = (authorization or "").removeprefix("Bearer ").strip()
        claims = verify(deps.secret, token, now=deps.clock()) if token else None
        if claims is None:
            raise Unauthorized("session expired; start again")
        if claims.get("sid") != str(session_id):
            raise Forbidden("this token belongs to another session")
        return claims

    async def deal_of(session_id: uuid.UUID) -> uuid.UUID:
        """The visitor's open deal (created on first need; the CRM keys it on the visitor id): the one the
        visit's conversation is on (4 Dec, #115), else the newest."""
        return await turns.current_deal(session_id)

    async def human(token: str, ip: str) -> None:
        if deps.human_check is not None and not await deps.human_check.verify(token, ip):
            raise Forbidden("the human check failed; reload the page")

    @r.post("/sessions", response_model=SessionOut, status_code=201)
    async def start(body: SessionIn, request: Request) -> SessionOut:
        """§6 step 1: start a website conversation (Turnstile-checked)."""
        ip = _ip(request, deps.trusted_ip_header)
        await limit("ip", ip)
        await human(body.turnstile_token, ip)
        await limit("ip_sessions", ip)  # M6: a few new sessions per IP per day (each one solved Turnstile)
        language = normalise_language(body.language)
        now = deps.clock()
        expires = now + timedelta(hours=deps.session_hours)
        async with deps.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = Visitor(
                cookie_consent=body.cookie_consent,
                voice_consent_at=now if body.voice_consent else None,  # OPEN_QUESTIONS #57
                country_code=body.country_code,
                language=language,
                site_context=body.context.model_dump(mode="json") if body.context else None,
                visitor_key_hash=sha256_hex(body.visitor_key.encode()) if body.visitor_key else None,
            )
            s.add(visitor)
            await s.flush()
            session_id = visitor.id
        continued = False
        if body.continue_token:  # #299: the chat opens as the buyer, on their deal
            continued = await turns.continue_on(session_id, body.continue_token, language)
        route = deps.voice.route(language)
        token = sign(
            deps.secret,
            {"sid": str(session_id), "lang": language, "vc": body.voice_consent},
            expires_at=expires,
        )
        return SessionOut(
            session_id=session_id,
            session_token=token,
            expires_at=expires,
            language=language,
            voice_available=route.voice_available and deps.livekit is not None,
            continued=continued,
        )

    @r.post("/sessions/{session_id}/renew", response_model=SessionOut)
    async def renew(
        session_id: uuid.UUID,
        body: RenewIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> SessionOut:
        """4 Dec (the owner: "in the same visit the second product replaced the first"): a new token for the
        SAME session, so the visit keeps its contact, deals and chat. Use it instead of `POST /sessions` when
        the token expired (up to 24 h after) or when the visitor turns voice on (`voice_consent: true`). A
        new session is a new visitor, with new deals and an empty conversation."""
        token = (authorization or "").removeprefix("Bearer ").strip()
        claims = verify(deps.secret, token, now=deps.clock(), grace=RENEW_GRACE) if token else None
        if claims is None or claims.get("sid") != str(session_id):
            raise Unauthorized("this session cannot be renewed; start a new one")
        await limit("ip", _ip(request, deps.trusted_ip_header))
        now = deps.clock()
        expires = now + timedelta(hours=deps.session_hours)
        voice = bool(claims.get("vc")) or body.voice_consent
        async with deps.databases.transaction(LogicalDb.AGENTS) as s:
            visitor = await s.get(Visitor, session_id)
            if visitor is None:
                raise Unauthorized("this session cannot be renewed; start a new one")
            if body.voice_consent and visitor.voice_consent_at is None:
                visitor.voice_consent_at = now
            visitor.expires_at = max(visitor.expires_at, now + timedelta(days=90))
            language = visitor.language or str(claims.get("lang") or "en")
        route = deps.voice.route(language)
        return SessionOut(
            session_id=session_id,
            session_token=sign(
                deps.secret, {"sid": str(session_id), "lang": language, "vc": voice}, expires_at=expires
            ),
            expires_at=expires,
            language=language,
            voice_available=route.voice_available and deps.livekit is not None,
        )

    @r.post(
        "/sessions/{session_id}/messages",
        response_model=MessageOut,
        responses={
            200: {
                "description": "One JSON object, or with `Accept: text/event-stream` a stream of "
                "Server-Sent Events: `action` (a site action, first, so the page moves while the reply is "
                'written), `delta` (`{"text"}`, a sentence of the reply), then `done` (`{"language", '
                '"handed_over"}`) or `error` (`{"status", "code", "message"}`, codes as in JSON).',
                "content": {"text/event-stream": {"schema": {"type": "string"}, "example": SSE_EXAMPLE}},
            }
        },
    )
    async def message(
        session_id: uuid.UUID,
        body: MessageIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> Any:
        """One chat turn (§6 steps 2-6) through the same agents, guard and router as WhatsApp; the page
        moves with it (D55). `Accept: text/event-stream` streams `action`, `delta`, `done` / `error`."""
        claims = claims_for(session_id, authorization)
        await limit("ip", _ip(request, deps.trusted_ip_header))
        await limit("session", str(session_id))
        await limit("global", "all")  # M6: AI turns per minute from all visitors together
        if not await deps.ai_budget_left():
            raise Unavailable(  # #312: what happened and what to do (the reason, for us, in the log)
                "Our online assistant has reached its limit for today. Please send your enquiry with the "
                "form on this page and our sales team will reply.",
                cause="ai_public_spend_cap",
            )
        if deps.chat_allowed is not None and not await deps.chat_allowed():
            raise Unavailable(  # #278: switched off by the MD or the manager (the kill switch)
                "Our online assistant is paused just now. Please send your enquiry with the form on this "
                "page and our sales team will reply.",
                cause="website_chat_switched_off",
            )
        deal_id = await deal_of(session_id)
        language = body.language or claims.get("lang")

        async def run(emit: Emit | None = None) -> MessageOut:
            started = time.perf_counter()
            out = await turns.turn(
                session_id, deal_id, body.text, language=language, context=body.context, emit=emit
            )
            log.info("website.turn", ms=int((time.perf_counter() - started) * 1000), actions=len(out.actions))
            return MessageOut(
                reply=out.reply, language=out.language, handed_over=out.handed_over, actions=list(out.actions)
            )

        if "text/event-stream" not in request.headers.get("accept", ""):
            return await run()
        return StreamingResponse(
            stream_turn(run),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @r.post("/sessions/{session_id}/voice", response_model=VoiceOut)
    async def voice(
        session_id: uuid.UUID,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> VoiceOut:
        """A LiveKit room token for live voice (participant metadata: deal_ref, language, session_id)."""
        claims = claims_for(session_id, authorization)
        await limit("ip", _ip(request, deps.trusted_ip_header))
        await limit("session", str(session_id))
        await limit("global", "all")  # M6
        if not claims.get("vc"):
            raise RuleViolation("press Enter the factory to start voice", reason="no_voice_consent")
        route, livekit = deps.voice.route(claims.get("lang")), deps.livekit
        refusal = voice_refusal(livekit is not None, deps.voice, claims.get("lang"))
        if refusal is not None or livekit is None:
            raise RuleViolation(refusal or VOICE_NOT_CONFIGURED, reason="text_only")
        if not await deps.ai_budget_left() or (
            deps.voice_allowed is not None and not await deps.voice_allowed()
        ):
            raise Unavailable("voice is busy; please use the chat")
        deal_id = await deal_of(session_id)
        room = f"web-{session_id}"
        token, expires = livekit_token(
            livekit,
            identity=f"visitor-{session_id}",
            room=room,
            metadata={"deal_ref": str(deal_id), "language": route.language, "session_id": str(session_id)},
            now=deps.clock(),
        )
        await turns.voice_opened(session_id, expires)  # #86: no nudge during a voice session
        return VoiceOut(
            livekit_url=livekit.url, token=token, room=room, language=route.language, expires_at=expires
        )

    async def save_contact(session_id: uuid.UUID, patch: ContactPatch) -> None:
        deal_id = await deal_of(session_id)
        try:  # #231: the CRM refuses a bad phone or email itself, with reason `invalid` and how to write it
            await deps.gateway.for_visit(session_id).set_contact(deal_id, patch, WEBSITE_ROLE)
        except ValueError as exc:
            raise RuleViolation(_BAD_ADDRESS, reason="invalid", cause="contact_invalid") from exc

    @r.post("/sessions/{session_id}/identify", response_model=IdentifyOut)
    async def identify(
        session_id: uuid.UUID,
        body: IdentifyIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> IdentifyOut:
        """§6 step 7: the visitor typed their phone or email; a returning buyer is recognised now, never
        before. The answer does not say whether the buyer was known."""
        claims_for(session_id, authorization)
        await limit("ip", _ip(request, deps.trusted_ip_header))
        await limit("session", str(session_id))
        if not (body.phone or body.email):
            raise RuleViolation(_NO_ADDRESS, reason="empty")
        await save_contact(session_id, ContactPatch(phone=body.phone, email=body.email, name=body.name))
        return IdentifyOut()

    @r.post("/sessions/{session_id}/contact", response_model=IdentifyOut)
    async def contact(
        session_id: uuid.UUID,
        body: ContactIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> IdentifyOut:
        """The chat's contact card (D59): details plus the WhatsApp / email opt-ins with their wording. The
        same rules as identify (a typed phone or email is a claim, D-4) and the same answer."""
        claims_for(session_id, authorization)
        await limit("ip", _ip(request, deps.trusted_ip_header))
        await limit("session", str(session_id))
        from_chat = body.source == "chat" or (
            body.source is None and not (body.whatsapp_opt_in or body.email_opt_in or body.consent_wording)
        )
        if from_chat:
            # WP-H7 (15 Dec): the site's own copy of what it read in a chat message, sent after the reply. The
            # backend read the same message first (kx.agents.website.contact_reader) and saved or asked about
            # its email and phone: the copy never writes them (it saved an address the visitor had just taken
            # back). Its name and company are kept.
            log.info("website.contact_chat_copy", email=body.email is not None, phone=body.phone is not None)
            if body.name or body.company:
                await save_contact(session_id, ContactPatch(name=body.name, company=body.company))
            return IdentifyOut()
        if not (body.phone or body.email):
            raise RuleViolation(_NO_ADDRESS, reason="empty")
        # WP-H2 (15 Dec): one tick is the visitor's choice of channel for the quotation; with both (or none)
        # ticked the assistant asks which one
        chosen: Literal["whatsapp", "email"] | None = None
        if body.whatsapp_opt_in != body.email_opt_in:
            chosen = "whatsapp" if body.whatsapp_opt_in else "email"
        patch = ContactPatch(
            name=body.name,
            company=body.company,
            phone=body.phone,
            email=body.email,
            preferred_channel=chosen,
            whatsapp_opt_in=body.whatsapp_opt_in,
            email_opt_in=body.email_opt_in,
            consent_wording=body.consent_wording,
            consent_via="web_chat",
        )
        await save_contact(session_id, patch)
        # the card is a form: saved as typed; a mistyped-looking email gets a note for the salesperson (WP-H7)
        try:
            await turns.check_enquiry_email(None, await deal_of(session_id), body.email)
        except Exception:
            log.warning("website.card_email_check_failed", exc_info=True)
        return IdentifyOut()

    @r.post("/sessions/{session_id}/events", response_model=EventOut)
    async def event(
        session_id: uuid.UUID,
        body: EventIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> EventOut:
        """The visitor moved on the site. Their place is saved; the assistant may nudge (rarely, and only
        after the visitor has spoken: `website/service.py`)."""
        claims_for(session_id, authorization)
        await limit("ip", _ip(request, deps.trusted_ip_header))
        await limit("session", str(session_id))
        if body.type in ("page_view", "product_open") or not await deps.ai_budget_left():
            await turns.remember(session_id, body.context)
            return EventOut()
        nudge = await turns.nudge(session_id, body.type, body.context, body.seconds)
        if nudge is None:
            return EventOut()
        return EventOut(reply=nudge.reply, actions=list(nudge.actions))

    @r.post("/enquiries", response_model=EnquiryOut, status_code=201)
    async def enquiry(
        body: EnquiryIn,
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> EnquiryOut:
        """CT-01 enquiry desk (replaces `mailto:`). With a session token the enquiry joins that visit's deal;
        without one a Turnstile token is required. The CRM gets English labels (design doc §6)."""
        ip = _ip(request, deps.trusted_ip_header)
        await limit("ip", ip)
        if body.session_id is not None:
            claims_for(body.session_id, authorization)
            await limit("session", str(body.session_id))
            visitor_ref = body.session_id
        else:
            await human(body.turnstile_token, ip)
            await limit("ip_sessions", ip)  # an enquiry without a session counts like a new session
            visitor_ref = uuid.uuid7()
        if not (body.phone or body.email):
            raise RuleViolation(_NO_ADDRESS, reason="empty")
        manifest = await turns.manifest()
        try:
            deal_id = await deps.gateway.website_enquiry(visitor_ref, to_enquiry(body, manifest))
        except ValueError as exc:
            raise RuleViolation(_BAD_ADDRESS, reason="invalid", cause="contact_invalid") from exc
        # WP-H7: the form's fields are saved as typed; a mistyped-looking email is asked about (chat) or noted
        pending = None
        try:
            pending = await turns.check_enquiry_email(body.session_id, deal_id, body.email)
        except Exception:
            log.warning("website.enquiry_email_check_failed", deal_ref=str(deal_id), exc_info=True)
        # #85: with the chat open the assistant goes on: its follow-up question comes back with the answer.
        # The enquiry is saved already: if the AI cannot write the question (a model outage), the answer is
        # still 201
        reply = None
        if body.session_id is not None:
            try:
                reply = await turns.after_enquiry(body.session_id, deal_id, pending)
            except Exception:
                log.warning("website.after_enquiry_failed", deal_ref=str(deal_id), exc_info=True)
        telegram_url = None
        if body.channel == "telegram":  # #226: the card shows the link to tap
            links = turns.service.channel_links
            telegram_url = links.telegram_url(deal_id) if links is not None else None
            if telegram_url is None:
                log.warning(
                    "website.enquiry_no_telegram", cause="no_telegram_bot", fix=FIXES["no_telegram_bot"]
                )
        return EnquiryOut(reference=f"W-{deal_id.hex[-6:].upper()}", reply=reply, telegram_url=telegram_url)

    return r
