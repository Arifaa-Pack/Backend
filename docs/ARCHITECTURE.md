# Architecture (16 Nov v2; website AI, CMS package and ERP variants added 20 Nov; 15–16 Dec changes added)

This replaces `docs/Architecture-and-System-Design.docx` (12 Nov, AWS). Business rules: the SRS. Platforms: the server plan v2. Database: `docs/DATABASE.md`. Paid / free switch: `docs/PLATFORM_MODES.md`.

## 1. The system in one picture

```
                Buyers (browser, WhatsApp, email)            Staff (CRM screens, phone)
                         │                                          │
                 Cloudflare DNS + proxy (Turnstile on website chat)  │
                         │                                          │
   ┌─────────────────────▼──────────────────────────────────────────▼───────────────────┐
   │ Namecheap dedicated server (Ubuntu 24.04, Coolify)                                 │
   │                                                                                    │
   │  SafeLine WAF :80/:443 ──► Coolify proxy (Traefik) ──► services                    │
   │  CrowdSec (bans from logs)                                                         │
   │                                                                                    │
   │  ┌───────── app stack (one per project) ─────────┐   ┌──── shared services ───────┐ │
   │  │ api (FastAPI)       CRM API, website API,     │   │ PostgreSQL 18 + pgvector   │ │
   │  │                     webhooks, /healthz        │   │   via PgBouncer            │ │
   │  │ worker (Celery ×3)  outbox relay, sends,      │   │ Redis (broker, limits)     │ │
   │  │                     AI runs, PDFs, mail poll  │   │ TEI: BGE-M3 / Qwen3        │ │
   │  │ beat (exactly 1)    schedule sweep, heartbeat │   │ speech: faster-whisper +   │ │
   │  │ voice (LiveKit      website voice calls       │   │         Piper (free STT/TTS)│ │
   │  │        agent)                                 │   │ LiveKit server (media)     │ │
   │  │ (CMS = kx.cms, in api: content + admin API)   │   │ Stalwart mail (SMTP, JMAP) │ │
   │  │ web / crm-web       only if self-hosted       │   │ Phoenix (+ own Postgres)   │ │
   │  └───────────────────────────────────────────────┘   │ SigNoz (OTel, ClickHouse)  │ │
   │                                                      │ MinIO: files, backups (v1) │ │
   │                                                      └────────────────────────────┘ │
   └────────────────────────────────────────────────────────────────────────────────────┘
          │                │              │              │             │          │
     Claude API       Deepgram /     Telnyx (calls)  Meta WhatsApp  Amazon SES   Cloudflare R2
     (+ Gemini        ElevenLabs                     Cloud API      (relay)      (files, backups:
      standby)        (paid version)                                             before v2, #360)
```

The website and CRM screens (Next.js, not in this repo) run on Vercel Pro in the paid version, or as `web` / `crm-web` services on the server in the free version. Both call the same `api`.

Which AI vendor answers first is a setting since 16 Dec (`KX_PLATFORM__LLM_PRIMARY`, #315): Claude in production
until the side-by-side test decides the split (#294); the local test stack runs Gemini first with Claude as the
standby (§6, `docs/PLATFORM_MODES.md`).

## 2. Code layout and boundaries

| Layer | Package | Owns | Talks to others through |
| --- | --- | --- | --- |
| Core | `kx.core` (`packages/kx-core-db`) | settings, DB engines, money, ids, events / outbox / inbox, job store, auth, fallback + circuit breaker, **platform modes**, **retention helpers**, metrics (OTel API), price guard, contracts, the contact-text rules (`kx.core.contact_text`, 15 Dec) | — |
| CRM | `kx.crm` | `crm` DB: deals, quotes, approvals, grants, pricing, settings, staff login | `kx.core.contracts` protocols, events |
| Automation | `kx.automation` | `automation` DB: WhatsApp, email (Stalwart → SES), calls (Telnyx), opt-out, outbound gate, jobs | same |
| Agents | `kx.agents` | `agents` DB: LangGraph graphs, tools, guard, memory, knowledge search, voice routing, website sessions, the site map resolver and site actions, the website contact reader (15 Dec) | same |
| CMS | `kx.cms` (`packages/kx-cms`, D54) | `cms` DB: website content (drafts, versions, publish), media, the site map, preview, revalidation | same |
| App | `arifaa_pack` | wiring (`container.py`), vendor adapters, Celery app, API, CLI, voice worker, telemetry, migrations | imports everything; imported by nothing |
| Speech | `services/speech` | free STT/TTS server (own image) | HTTP only |

import-linter enforces: `kx.core` imports no other `kx.*`; the four packages (`kx.crm`, `kx.automation`, `kx.agents`, `kx.cms`) are independent; nothing imports the app. Celery is imported only by the app.

Inside each package the code is organised by feature (slice folders; a public surface in `kx/crm/__init__.py`, `kx/automation/__init__.py`, `kx/agents/__init__.py` and `kx/cms/__init__.py`, the only names the app imports; import rules in `pyproject.toml`; see `CONTRACTS.md` §1). The decision is [ADR-0001](adr/0001-modular-monolith-with-feature-slices.md); where each Protocol, event handler, route and job is implemented today is generated in [`FEATURE_MAP.md`](FEATURE_MAP.md) (`kx map`).

## 3. Processes

| Process | Command | Replicas | Does |
| --- | --- | --- | --- |
| api | `kx api` | 1–2 | HTTP: CRM API, website API (`/v1/public`, SSE), CMS (`/v1/content` public, `/v1/cms` editors), webhooks (Meta, Telnyx; the old Payload CMS webhook, to be removed: D54 was approved on 1 Dec, #79, WP-D16), health |
| worker | `kx worker --queues kx` | 1 (concurrency 3) | Celery tasks: outbox relays, sends, PDFs, ingest, mail poll, retention |
| worker-ai | `kx worker --queues kx.ai --pool threads` | 1 (10 threads, `KX_AI_WORKER_THREADS`) | buyer turns that call the model, so a send never waits behind them |
| beat | `kx beat` | **exactly 1** | sweeps the PostgreSQL schedule table every 30 s, starts the outbox relays every 2 s and the mailbox read every 10 s (WP-H6, 15 Dec; were 5 s and 30 s), periodic jobs, heartbeat |
| voice | `kx voice` | 1 (idle processes 2) | LiveKit agent: website voice calls |
| migrate | `kx migrate` | one-off before each release | Alembic for every DB + LangGraph checkpointer tables |

Long waits (follow-ups day 2/5/10, days 2/5/10/17/24 from WP-D1; the 30/60/120-minute ladder) are rows in `automation.scheduled_jobs`, never Celery ETAs. Every task is idempotent (`acks_late`).

Since 16 Dec (WP-H11, #315) the local stack runs the same processes from the root `docker-compose.yml`: `worker`
on queue `kx` and `worker-ai` on queue `kx.ai` in threads, plus api, beat and migrate (`docs/LOCAL_DEV.md` §6).

## 4. A buyer turn, end to end

```
buyer message ─► webhook (Meta / website API) ─► automation.inbound_messages + outbox
   ─► relay ─► EventBus ─► scheduled_jobs ─► worker: AgentService.run
        ├─ whose message it is: the enquiry this account may go on with (28 Dec, `CrmGateway.deal_of_chat`)
        ├─ website only: the visitor's email / phone read by rules first, the name by the AI (WP-H7, #423, §5a)
        ├─ knowledge search: TEI embedding (2 s) + full-text, RRF; same-model chunks only
        ├─ LLM: the first vendor (KX_PLATFORM__LLM_PRIMARY; production: Claude, Sonnet for money turns,
        │       Haiku otherwise) [→ the other vendor as standby] [→ safe reply + the next question]
        ├─ price guard (fails closed) on the reply, whichever model answered
        ├─ the order summary, written by the backend, when it is due (28 Dec, runtime/order_summary.py)
        ├─ the next question only when the order still needs something (28 Dec, #421, runtime/next_step.py)
        └─ reply ─► OutboundService (consent, quiet hours, opt-out, rate limit, send grant for priced kinds)
                  ─► channel: WhatsApp (Meta) | email (Stalwart → SES) ─► status webhooks / mail poll
```

Quotes are built by the backend (§11.1); the AI never calculates or types a price. Approvals need the two-step sign-in: the authenticator or, since 17 Dec, the email code (#333).

**Built 16 Dec (decided 16 Dec, WP-H9, steps 2-5):** no fixed keyword list decides what a message means. The
router's price, counter, agreement, payment and change words go; the model reads each message with the
conversation's history and context (#301). What stays fixed: a message that is exactly STOP / UNSUBSCRIBE, with
one confirm question before the stop (#302); the guards on the AI's own replies (#304, #311); the instant page
moves on a product number (#305, #379); the voice pause words (#307); the Telegram link check (#310); reading contact details. A money turn
makes one strong-model call to read the buyer's intent and numbers, the backend's ladder sets the price and the
fast model writes the reply (#326, target under 10 s); a website turn stops waiting after 25 s (#243).

**Built 28-29 Dec (`fix.md`, #409-#424): one order, one summary, one yes.**

- **The order as it is discussed now** is worked out in one place (`kx.crm.quotes.order`): the enquiry's lines say
  what the buyer wants, the quotation's lines what was quoted. The AI, the summary, the negotiation, the forms and the
  final quotation all read it. A change the buyer says is saved on the enquiry at once (`negotiation/enquiry.py`).
- **The summary** (`negotiation/summary.py`) is text of the backend, never of the model: every line, price, total, date
  and place. It keeps a key of what was shown last; a yes counts only for that key. The yes to the first summary marks
  the quotation "confirmed by the buyer"; the yes to a later one makes the final quotation (`negotiation/service.py`).
- **Stages:** every save looks at the whole list of §8 and moves the deal to QUALIFIED itself (`deals/qualify.py`).
- **Requests:** one card per deal for all changes (`change_requests/changes.py`), one price request for the manager
  (`change_requests/prices.py`), questions with the AI's own suggestion. Each says who acts next: team, buyer or approval.
  What the team decides goes back to the buyer through the AI (`kx.agents.runtime.team_news`).
- **Who a visitor is** (`deals/visitors.py`): a website visit has a record of its own. A typed phone or email only marks
  the likely buyer for our staff; what the chat may see and change stays that of the visit until the buyer is proven
  (`deals/whose_chat.py`). Row locks go deal first, then card, approval and version, then contact.

## 5. Website voice call

```
browser ─(Turnstile, consent)─► api /v1/public/sessions/{id}/voice ─► LiveKit room web-{session}
LiveKit server ◄──► voice worker (AgentSession: Silero VAD + turn detector)
     STT: Deepgram ─► faster-whisper (speech server)      [free version: faster-whisper only]
     reply: the visit's own website turn (kx.agents.voice.bridge → WebsiteTurns.turn): the instant resolver,
            the agent with its site tools, price / claims / language guards, one more price check before TTS
     TTS: ElevenLabs ─► Piper (speech server)             [free version: Piper; Tamil ElevenLabs; Sinhala text]
     data channel: kx.site.actions + kx.captions ─► browser;  kx.chat.in + kx.site.context ◄─ browser
```

A call is the same visit and conversation as the chat (thread `web:{session}`, D58). The recording notice plays
once per visit, so a page reload that rejoins the room neither repeats it nor greets again (WP-C5).

LiveKit's fallback adapters switch vendors inside a live call. In free STT mode the number of calls at once is capped (`KX_APP_VOICE_MAX_CONCURRENT_FREE`); above it the visitor gets chat.

**Built 16 Dec (decided 16 Dec, WP-H10, step 9; the real calls and the 10-call load test are still to run):** the speech-to-text backup gets the call's voice detector
(Silero) (#227); a longer pause (about 1.2 s) and LiveKit's turn-detector model are tried in real calls and the
better one kept (#228); when an answer takes over about 1.5 s the AI says a short filler, then speaks the reply
sentence by sentence as it is written (#314); 10 calls at once are load-tested on the server before voice goes live
(#230).

## 5a. Website assistant: the page moves with the conversation (D55–D61, 20 Nov)

```
browser (Arifa-Pack)  ── POST /v1/public/sessions/{id}/messages {text, context}  (Accept: text/event-stream)
   │                         │
   │                         ├─ layer 1: kx.agents.site.resolver   product code / family / page words ── action (~50 ms)
   │                         ├─ layer 2: AgentService turn (one thread web:{session}) with the site tools,
   │                         │           find_products, product_variants (CRM, D61), the two specialists ── actions
   │                         │           guards: price (fails closed), claims (no invented certificates /
   │                         │           capacities), language (the visitor's script), plain text
   │  ◄── SSE: action … delta … done
   ├─ POST /events (nudges: after the first message, at most 3, 30 s apart; #86: once a kind, 90 s)   POST /contact (consent ticks)
   └─ POST /v1/public/enquiries ──► CrmGateway.website_enquiry ──► web_form deal, assigned, English note
voice: the same turn over LiveKit (kx.agents.voice.bridge): kx.site.actions, kx.captions, kx.chat.in, kx.site.context
content: kx.cms ──publish──► outbox ──► website /api/revalidate · site map rebuilt · CRM website_products + variants
```

Every action is checked against the site map the CMS builds (`GET /v1/content/manifest`) and sent once (intent
id). The live test of 20 Nov ran the current website against this flow with the real model
(`live-test/TEST_REPORT.md` §16).

**Built 15 Dec (WP-H1 … H7, after Hamthan's live website test):** the visitor's email and phone are read
from their own words by rules (the name by the stronger model since 28 Dec, #423) before the AI answers (`kx.core.contact_text`, `kx.agents.website.contact_reader`):
what is sure is saved, a doubt goes to the SMART model, and a doubt that remains is asked once ("Just to confirm,
is … your email?", kept in `agents.visitors.pending_contact`, agents_0010). Nothing is qualified, requested or
promised before the visitor chose WhatsApp, email or Telegram, in their own words (WP-H2); a reply asks
only for something the order still needs (28 Dec, #421; before: a question under every reply, WP-H3); an empty site map counts as none and the instant layer also moves on "navigate",
"go", "redirect", "page" and plurals (WP-H4). On 16 Dec the website test passed against the authentic local stack
(#315): 76 model calls, all Gemini 3.8 Flash, pages moved, Arabic answered, no price in a reply.

**Built 16 Dec (decided 15–16 Dec, WP-H8 / WP-H9, steps 3-7):** contact details by chat text only, on every channel: no contact
card, form or tick boxes, and the buyer's own typed words are the channel consent (WP-H8, #176, #177, #306); one
contact check in words, shown in the CRM as ✓✓ (#179); returning visitors known by a browser key (90 days) or a
"continue the chat" link (30 days) (#182, #299). A product or family named opens its page and up to five products
are listed (WP-H9, #293, #296, #305; since 26 Dec a product number at once, the rest by the AI a little later, #379); short "thinking steps" stream while the AI works (#313); one AI-written
greeting for a new visitor after about 40 s (#233, #308).

## 6. Paid / free switch

`kx.core.platform.order(field)` turns `KX_PLATFORM_PLAN` + `KX_PLATFORM__<FIELD>` + the configured keys into an ordered vendor list. The app builds each field's adapter chain from it (`FallbackChain` for email, LiveKit fallback adapters for voice, the model router for the LLM). Every switch is logged, counted (`VendorSwitch`) and alerted (`OpsNotifier`). Details: `docs/PLATFORM_MODES.md`.

The LLM order also follows `KX_PLATFORM__LLM_PRIMARY` (16 Dec, #315): `claude` (the default, and production until
#294) = Claude, then Gemini only when it is the standby; `gemini` = Gemini, then Claude when its key is set. The
Gemini model per tier is `KX_APP_GEMINI_MODEL_FAST` / `_SMART` / `_JUDGE`; start-up refuses `gemini` without
`KX_APP_GEMINI_API_KEY`.

## 7. Safety backbone (unchanged by the platform move)

- **Outbox / inbox:** every state change writes audit + timeline + outbox in one transaction; relays publish exactly once; inboxes dedupe.
- **OutboundService:** the only way out; checks suppression (§8.1), consent, quiet hours, rate limits, kill switch and, for priced kinds, consumes a single-use send grant.
- **Price guard:** every AI reply and every staff reply on a handed-over deal. Since 15 Dec (WP-H7) the digits
  inside a real email address are not read as an amount. These guards on the AI's own replies stay fixed (#304).
- **Claims and language guards (20 Nov):** a certificate, standard or capacity stands only when a tool result of the turn contains it; the reply's script matches the visitor's; website replies are plain text.
- **Site actions (D55):** every action the AI sends to the website is checked against the CMS site map; never a selector, a free URL or a price.
- **No prices in content (D54):** the CMS refuses price fields; the CRM mirror drops price-like keys; variants reach the AI as availability words and quantity breaks.
- **Spend caps:** AI USD, voice minutes, WhatsApp templates per company per day (80 % alert, 100 % degrade).
- **Kill-switch ladder:** marketing → calls → text only → hold. Planned (decided 16 Dec, WP-H12): each channel
  switched on its own through an API and a screen (#278), and the manager may use the kill switch as well as the
  MD (#168).

## 8. Observability

| Signal | Path | Where to look |
| --- | --- | --- |
| App logs (PII-masked JSON on stdout) | also OpenTelemetry → OTLP → SigNoz, after masking, with the trace id of the request / job and the exception type + stack trace | SigNoz → Logs (filter `service.name`) |
| Other containers' logs (Postgres, Stalwart, LiveKit, …) | Docker json-file logs → SigNoz collector (filelog, named by compose service); app containers skipped (label `kx.logs=otlp`) | SigNoz → Logs |
| Metrics (`VendorSwitch`, `QueueLagSeconds`, `SpendCap`, `OutboundStuck`; stored lowercase) from api, worker and voice | OpenTelemetry SDK → OTLP → SigNoz | SigNoz dashboards + alert rules (email via Stalwart) |
| Traces: every API request (health checks excluded), Celery publish + run (Beat → job in one trace), Claude calls (metadata only) | OpenTelemetry FastAPI / Celery instrumentation → OTLP → SigNoz | SigNoz → Traces |
| Server and container metrics (CPU, memory, disk, network, per container) | SigNoz collector: hostmetrics (`/hostfs`), docker_stats (Docker socket) | SigNoz → Infrastructure / dashboards |
| AI audit trail (prompts masked, model, tokens, guard result) | OpenTelemetry → Phoenix (or Langfuse) | Phoenix UI |
| Uptime | UptimeRobot (outside) → `/healthz`, `/healthz/beat` | UptimeRobot alerts |

Python warnings arrive as one named `python.warning` line, and an AI hand-over (`turn.handover`) carries `cause=`
and `fix=` (WP-H5, 15 Dec). While the collector is unreachable, the exporter's own retry messages show once per 5
minutes, not every few seconds (#154, WP-H11, 16 Dec); the local stack exports only when `KX_APP_OTLP_ENDPOINT` is
set (SigNoz runs on its own there, as on the server: `live-test/signoz/start.ps1`, #269). Planned (decided 16 Dec,
WP-H12): the request and response bodies in the logs too, secrets always hidden (#279).

## 9. Deployment

- **Image:** one `linux/amd64` image (`Dockerfile`) for api / worker / beat / voice / migrate; the speech server has its own image (`services/speech/Dockerfile`).
- **Coolify** builds or pulls images and runs the compose stacks in `infra/server/stacks/`; secrets are Coolify's encrypted environment variables.
- **Release:** CI (lint, tests, image build) → push image to GHCR → Coolify deploy webhook → `migrate` job → rolling restart of api / worker / worker-ai / voice; Beat restarts last.
- **Traffic:** Cloudflare (proxied) → SafeLine (80/443) → Coolify proxy. Direct ports: 25 (Stalwart MX), LiveKit media (7881/tcp, 3478/udp, 50000–50100/udp), 22 from admin IPs only. Everything else is on internal Docker networks.

## 10. Security

- Staff: Argon2 passwords, RS256 access tokens (15 min), rotating refresh (12 h), TOTP for approvals; break-glass admin alerted.
- Webhooks: Meta HMAC signature; Telnyx signed per-attempt URL + Ed25519 signature; CMS HMAC (the Payload webhook, removed in WP-D16); Telegram secret token (planned, WP-D16).
- Edge: SafeLine WAF rules + CrowdSec bans; webhook paths allow-listed but rate-limited; client IP from `CF-Connecting-IP` only when `KX_TRUSTED_CLIENT_IP_HEADER` is set.
- Data at rest: server disks (LUKS recommended at provisioning); the files are in MinIO on the same disks in v1 (#360; R2, which encrypts at rest, before v2); backups are encrypted before they are written (WAL-G libsodium, rclone crypt); TOTP seeds encrypted with a Fernet key.
- Location: USA server (Phoenix, AZ); Arifa must approve (OPEN #69).
- Planned (decided 16 Dec, WP-H12): a one-time password works 24 hours and can be re-issued (the manager and the
  MD at any time, the admin after the 24 hours, #280); the lock-out numbers move to the CRM settings, changeable by
  the manager, MD or admin (#274); a new MD or a lost MD authenticator is handled by a server command, logged in the
  audit, with no screen (#169); every error a person sees says what is wrong and how to fix it, only the security
  cases stay vague (#312, WP-H10).

## 11. Known limits

- One server: no automatic failover. Recovery = restore from WAL-G on a new server (runbook). Website can show a static "contact us on WhatsApp" page meanwhile.
- No GPU: CPU speech-to-text is slower; Deepgram is the quality path.
- Monitoring on the same server goes down with it; UptimeRobot covers that from outside.
- Website AI (20 Nov live test): product specifications are protected by the prompt only (the claims guard covers
  certificates, standards and capacity); the knowledge base has no approved certificates or capacities yet; voice
  and Claude were not run live (OPEN_QUESTIONS #87, #88, #94, #95).
- The website (Arifa-Pack `0e160eb`) does not yet show the site actions, stream, send its context, or post the
  enquiry desk to the API (FRONTEND_GUIDE; `docs/handoff/WEBSITE_API.md` §5).
- **A website turn is slow (16 Dec test):** about 8 model calls a turn, so turns took 5–22 s on Gemini 3.8 Flash
  (`live-test/TEST_REPORT.md` §18). Fewer calls per turn (#326, target under 10 s for a money turn), a 25 s turn
  limit (#243) and thinking-step lines (#313) came with WP-H9 (built 16 Dec); in the live test of 17 Dec the median
  website reply took 7.6 s on Claude Sonnet and 16.7 s on Gemini Pro, none over 25 s (`docs/AI_TESTED_REPORT.md`).
- **15–17 Dec decisions, built 16–17 Dec** (WP-H8, WP-H9, WP-H10, WP-H12 and #333–#335: `docs/V1_CHANGE_PLAN.md`
  "16 Dec build plan", steps 2–13b; OPEN_QUESTIONS part 3); the SRS's ten scenarios passed live on 17 Dec (step 14,
  `docs/AI_TESTED_REPORT.md`). Nothing counts as closed until the whole application, its screens included, passes
  several end-to-end scenarios (#316). The biggest design changes they brought: the AI reads every
  message instead of the router's word lists (#301, §4); the stage flow (QUOTATION only once Approval 1 is given and
  the quote is sent, NEGOTIATION when the buyer replies, no PAYMENT stage: WON straight from READY_TO_CLOSE,
  #319–#321); contact details by chat text on every channel with consent from the buyer's own words (#176, #177);
  voice speaking as it writes (§5); per-channel kill switches and the manager's extra rights (#278, #168).
- **1 Dec decisions, built 2 Dec** (`docs/V1_CHANGE_PLAN.md` WP-D1 … WP-D16, commit `7592d84`; OPEN_QUESTIONS part 3;
  corrected 16 Dec: this line said "not built yet"). The biggest design changes they brought: the AI is never silent (open requests and per-channel
  takeover replace the single `ai_enabled` flag; the router, memory and website nudges change, #113); follow-ups
  get one job key each and new stop rules (#97, #98); one deal per product and several requirement lines (#115);
  Telegram as a fourth buyer channel in `kx.automation` (#116); staff notifications (in-app table, Web Push, #2); a
  spec guard next to the claims guard (#87); website nudges once a kind, 90 s after the latest message, none during voice or after an opt-out (#86); follow-ups on days 2/5/10/17/24 (#32); nothing deleted or anonymised for now and no audio kept, WhatsApp voice notes transcribed (#73, #106); no "limited" stock word (#91); a manager/MD-only ERP cost table (#112). Found live on 1 Dec and decided the same day: a claims-guard false positive on a
  model number pauses the deal (#117: model numbers from the catalogue are never a capacity claim, and a guard block
  never pauses), and a stop counts only on the channel it is said on and the website chat is never stopped (#147, 3 Dec, replacing #118).
