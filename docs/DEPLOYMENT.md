# Deployment guide (16 Nov v2: dedicated server + Coolify)

Server stacks and runbooks: `infra/server/README.md`. Platforms, paid / free version and costs: the server plan v2 and `docs/Arifaa Platform — Platforms, Pricing & Fallbacks/Recommendation.md`. The switch: `docs/PLATFORM_MODES.md`. Databases: `docs/DATABASE.md`. This page is the run order.

## Topology (one Namecheap dedicated server per environment)

| Runs | Compose stack | What |
|---|---|---|
| `api` | `compose.app.yml` | CRM API `/v1`, staff login `/v1/auth`, website API `/v1/public`, CMS `/v1/content` (public) and `/v1/cms` (editors), webhooks `/webhooks/{whatsapp,telnyx,cms}` (`cms` = the old Payload webhook, to be removed: D54 was approved on 1 Dec, #79, WP-D16), `/.well-known/jwks.json`, `/healthz`, `/healthz/beat` |
| `worker` | `compose.app.yml` | Celery worker, queue `kx` (concurrency 3): deliveries, ladder steps, follow-ups, event handlers, ingest, mail poll, retention |
| `worker-ai` | `compose.app.yml` | Celery worker, queue `kx.ai` (threads pool, `KX_AI_WORKER_THREADS`, default 10): buyer turns that call the model, so a send never waits behind them |
| `beat` | `compose.app.yml`, **exactly 1** | sweeps `automation.scheduled_jobs` every 30 s, relays outboxes every 2 s and starts the mailbox read every 10 s (WP-H6, 15 Dec; were 5 s and 30 s), periodic jobs, heartbeat to Redis |
| `voice` | `compose.app.yml` | LiveKit agent worker (paid: Deepgram / ElevenLabs → free fallback; free: speech server) |
| `redis` | `compose.app.yml` | Celery broker, rate limits, kill switches, spend counters (`noeviction`, AOF) |
| `cms` | `compose.app.yml` | **Payload, to be removed: D54 was approved on 1 Dec** (OPEN_QUESTIONS #79; removal in WP-D16): since 19 Nov the CMS is the `kx.cms` package inside `api`, database `pack_cms`; the website reads `/v1/content/*` |
| `web`, `crm-web`, `cms-web` | `compose.web.yml`, its own Coolify resource | the website and the CRM / CMS screens, self-hosted (Arifa's choice, 22 Dec; the paid version would be Vercel Pro); images from each frontend repo's image workflow |
| `postgres`, `pgbouncer` | `compose.data.yml` | PostgreSQL 18 + pgvector, WAL-G to R2; PgBouncer (transaction mode) |
| `phoenix-postgres` | `compose.obs.yml` | Phoenix's own database (Telemetry tier) |
| `embeddings` | `compose.ai.yml` | TEI `cpu-1.8`: BGE-M3 (or Qwen3), private |
| `speech` | `compose.ai.yml` | faster-whisper Small + Piper (free STT / TTS), private |
| `livekit` | `compose.voice.yml` | LiveKit server (signalling through Cloudflare + Coolify proxy; media ports open) |
| `stalwart` | `compose.mail.yml` | mail server: MX, JMAP for the app, relays out through SES |
| `phoenix`, `signoz` | `compose.obs.yml` | AI audit trail; logs / metrics / traces + alerts |
| `safeline`, `crowdsec` | `compose.edge.yml` | WAF on 80/443 in front of Coolify's proxy; IP bans |

Outside the server (processors Arifa must approve): Anthropic (Claude), Meta (WhatsApp), Telegram (Bot API; planned, #116), Telnyx, Amazon SES, Cloudflare (DNS, R2, Turnstile), and in the paid version Deepgram, ElevenLabs, Vercel; Google only if Gemini is approved (as the standby, or as the first vendor after the side-by-side test, #294; production keeps Claude first, `KX_PLATFORM__LLM_PRIMARY=claude`, 16 Dec). **Server location: USA (OPEN #69).**

## First deploy (once per server)

1. Order the server (v2 §5), Ubuntu 24.04, reverse DNS for the public IP; harden SSH (keys only, admin IPs).
2. Install Coolify (`infra/server/README.md` §2): dashboard and realtime ports on 127.0.0.1, proxy on 127.0.0.1:8080 / 8443 and on `kx-proxy`, the trust-zone networks (`kx-data`, `kx-ai`, `kx-obs`, `kx-mail`, `kx-proxy`), the `DOCKER-USER` backstop (Docker-published ports bypass ufw), secrets in `/opt/kx/secrets/` outside the checkout. Create a project *pack* with environments *staging* / *production*.
3. Cloudflare: DNS records (`api.`, `cms.`, `voice.` **proxied** like the others: signalling goes through Cloudflare, only the media ports are direct; `mail.` + MX), origin certificate for SafeLine, Authenticated Origin Pulls; R2 buckets, an app access key, and separate backup tokens with a bucket lock (`infra/server/README.md` §7).
4. Deploy `compose.data.yml` (needs `WALG_LIBSODIUM_KEY`: backups are encrypted; keep the key offline; and the superuser password as the root-only file `/opt/kx/secrets/postgres_password`, not an environment variable, M8); run `infra/server/postgres/db_bootstrap.sh` inside the postgres container (prefix `pack_`; the superuser logs in over the local socket only): roles, databases, extensions, per-role `search_path` / `statement_timeout`. Confirm WAL-G pushes to R2. The container's health check asks over TCP (`pg_isready -h 127.0.0.1`, 16 Dec): on the first start the image's temporary set-up server answers on the socket only, so a socket check passed too early.
5. Deploy `compose.ai.yml`, `compose.voice.yml`, `compose.mail.yml`, `compose.obs.yml`, `compose.edge.yml`. Finish Stalwart's setup wizard: domain, DKIM, SES smarthost, the sending account (`sales@`, the JMAP login of the app), sending limits.
6. Fill the app environment (below; template `infra/server/stacks/env/pack.env.example`) into `/opt/kx/secrets/pack.env` (root, 0600; never in the Git checkout), including `KX_PLATFORM_PLAN` (the CMS is the app's own package, D54: no separate CMS service or env file since WP-D16); compose variables such as `REDIS_PASSWORD` and `PHOENIX_SECRET` in Coolify as *encrypted*, plus `KX_APP_IMAGE` (`…:<tag>@sha256:<digest>`, required by `compose.app.yml`).
7. Deploy `compose.app.yml`: `migrate` runs first (Alembic for every DB + checkpointer tables), then api / worker / worker-ai / beat / voice, each with `KX_ENV=production` set by the compose file itself.
8. `kx platform show` in the api terminal: check the resolved matrix (`llm_primary claude`: Claude answers first in production until the side-by-side test, #294).
9. `kx first-run --md-email … --md-name … --admin-email … --admin-name …` (18 Nov): checks every database is at the code's head, creates the MD and the admin (one-time passwords printed once; each person enrols an authenticator app), shows the letterhead still missing (TRN) and the platform matrix; safe to run again. Then create the break-glass admin with `kx create-user --email … --name … --role admin --break-glass` and store its TOTP seed offline. The ordered launch list is `docs/GO_LIVE_CHECKLIST.md`.
10. UptimeRobot: HTTP monitors on `https://api.<domain>/healthz` and `/healthz/beat` (2-minute interval).

## Every release

`git tag vX.Y.Z && git push --tags` → CI (ruff, format, mypy strict, import-linter, pytest on pgvector Postgres, amd64 image build, speech image build, `docker compose config` of every stack, shellcheck, actionlint, zizmor, hadolint) → images pushed to GHCR → the workflow sets `KX_APP_IMAGE=ghcr.io/<owner>/app:<tag>@sha256:<digest>` on the Coolify app resource, starts the deploy, waits for Coolify to report it finished and for `/healthz` to answer 200, and fails otherwise (M1) → staging. Production: run the `release` workflow by hand with `target=production` **on the tag** (refused from a branch).

**Not a rolling restart (M5).** Coolify's Docker Compose deploy recreates each changed container in place: `migrate` first, then api / workers / voice / beat are stopped (api 30 s, workers 120 s to finish running jobs, voice up to 300 s for calls in progress) and started on the new image. The api is down for a few seconds per release: deploy outside sales hours, and keep migrations expand / contract (the old code must still run against the new schema). Details: `infra/server/README.md` §10.

### Release pipeline settings (GitHub, once; M2 / M3)

- **Environments** (Settings → Environments): `staging` and `production`. `production`: required reviewers (the Kairox lead + one more), deployment branches and tags = **selected**, tag rule `v*` only, "prevent self-review" on. `staging`: tag rule `v*`.
- **Secrets / variables**: `COOLIFY_TOKEN` (Coolify API token with *write* + *deploy*, not root), `CF_ACCESS_CLIENT_ID` / `CF_ACCESS_CLIENT_SECRET` (Cloudflare Access service token), `COOLIFY_URL` (the Access-protected API hostname, never the dashboard), `COOLIFY_STAGING_UUID`, `COOLIFY_PRODUCTION_UUID`, and per environment `KX_HEALTH_URL` (`https://api.<domain>/healthz`). The Coolify API is reachable only through Cloudflare Tunnel + Access: `infra/server/README.md` §2 step 9.
- **Branch protection on `main`**: PRs only, CI required. Actions: "Allow GitHub Actions to create and approve pull requests" off; workflow permissions default *read*.
- Actions are pinned by commit SHA; Dependabot (`.github/dependabot.yml`) proposes updates weekly, `image-scan.yml` rebuilds and scans the images every Monday (M16).

### Website, CRM and CMS screens (self-hosted, 22 Dec)

Each frontend repo (`Arifaa-Pack/Website`, `/CRM`, `/CMS`) has its own `Dockerfile` (Next.js run with `next start`, Node 24, uid 10003) and `.github/workflows/image.yml`: a pull request to `main` only builds; a push to `main` builds `ghcr.io/<owner>/<website|crm|cms>:sha-<12>`, sets `KX_WEB_IMAGE` / `KX_CRM_WEB_IMAGE` / `KX_CMS_WEB_IMAGE` on the `compose.web.yml` Coolify resource (by digest) and redeploys **staging**; a `v*` tag does the same for **production** after the reviewers approve. Per repo, once: environments `staging` (deployment branch `main`) and `production` (tag rule `v*`, required reviewers); secrets `COOLIFY_TOKEN`, `CF_ACCESS_CLIENT_ID`, `CF_ACCESS_CLIENT_SECRET`; variables `COOLIFY_URL`, `COOLIFY_WEB_UUID`, `HEALTH_URL`, and the build-time addresses (Website: `NEXT_PUBLIC_ARIFA_API_URL`, `NEXT_PUBLIC_MEDIA_URL`, `NEXT_PUBLIC_TURNSTILE_SITE_KEY`, `NEXT_PUBLIC_WHATSAPP_NUMBER`; CRM / CMS: `API_URL` only if not `http://api:8000`). Next.js writes these into the image when it builds, so a changed address needs a new build. Until `COOLIFY_URL` is set the workflow pushes the image and says it did not deploy. The server pulls the private images with a read-only GitHub token (`read:packages`) entered once in Coolify; run each repo's workflow once before the first deploy of the resource (it needs all three images).

## Local development

`docs/LOCAL_DEV.md` (Docker Desktop on D:, one profile at a time).

## Environment variables

Every key with its default and a comment is in `.env.example`. On the server they are in the root-only file `/opt/kx/secrets/pack.env` (template `infra/server/stacks/env/pack.env.example`); compose-level secrets (`REDIS_PASSWORD`, `WALG_LIBSODIUM_KEY`, …) are Coolify environment variables marked encrypted (`infra/server/README.md` §2 step 5).

| Group | Prefix | Keys |
|---|---|---|
| Platform modes (D41) | `KX_PLATFORM` | `KX_PLATFORM_PLAN`, `KX_PLATFORM__STT`, `__TTS`, `__EMAIL`, `__LLM`, `__CALLS`, `__WHATSAPP`, `__LLM_STANDBY`, `__LLM_PRIMARY` (16 Dec, #315: `claude` in production until #294), `__EMBEDDINGS`, `__AI_TRACE` |
| Core | `KX_` | `ENV`, `COMPANY_CODE`, `COMPANY_TIMEZONE`, `BASE_CURRENCY`, `CRM_DSN`, `AUTOMATION_DSN`, `AGENTS_DSN`, `CMS_DSN` (`postgresql+asyncpg://` to PgBouncer), `DB_PGBOUNCER`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_STATEMENT_TIMEOUT_MS`, `REDIS_URL`, `LOG_LEVEL`, `LOG_JSON`, `SERVICE_TOKEN_SECRET`, `TRUSTED_CLIENT_IP_HEADER` |
| Storage (R2) | `KX_STORAGE__` | `ENDPOINT_URL`, `REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY`, `BUCKET` |
| Retention | `KX_RETENTION__` | `PLUMBING_DAYS`, `FAILED_JOB_DAYS`, `AGENT_RUNS_MONTHS`, `PARTITION_HOT_MONTHS`, `ARCHIVE` |
| Staff login | `KX_` | `JWT_ISSUER`, `JWT_AUDIENCE`, `JWT_PRIVATE_KEY`, `JWT_KEY_ID`, `AUTH__ENCRYPTION_KEY`, `AUTH__*` lifetimes and lockout |
| Channels | `KX_AUTO_` | `PUBLIC_BASE_URL`; `WHATSAPP__*`; `STALWART__*` (url, username, password, authserv_id, timeout_seconds, poll_batch); `SES__FROM_ADDRESS`, `SES__CONFIGURATION_SET` (+ `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `KX_AUTO_SES__REGION` for the SES API backup); `TELNYX__*` (api_key, account_sid, from_number, public_key, callback_secret, callback_ttl_seconds, voice, language, ring_timeout_seconds); `COMPANY_NAME`; `ALERTS__*`, `FOLLOWUP__*`, `RATE_LIMIT__*`, `OPTOUT__*` |
| App | `KX_APP_` | `FORWARDED_ALLOW_IPS`, `CORS_ORIGINS`, `CORS_PUBLIC_ORIGINS`, `WEBSITE_URL`, `WEBSITE_REVALIDATE_SECRET`, `MEDIA_PUBLIC_URL` (below), `FX_RATES_AUTO`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GEMINI_MODEL_FAST` / `_SMART` / `_JUDGE` (16 Dec; default `gemini-3.8-flash`), `LLM_EFFORT_FAST` / `_SMART` / `_JUDGE`, `MAIL_POLL_SECONDS` (15 Dec, 10 s), `PRICE_SECOND_OPINION`, `REPLY_MERGE_SECONDS`, `EMBEDDING_URL`, `EMBEDDING_API_KEY`, `EMBEDDING_QUERY_TIMEOUT_SECONDS`, `EMBEDDING_INDEX_TIMEOUT_SECONDS`, `AI_TRACE_ENDPOINT`, `AI_TRACE_HEADERS`, `PHOENIX_PROJECT`, `OTLP_ENDPOINT`, `BEAT_MAX_LAG_SECONDS`, `OPS_ALERT_EMAILS`, `TURNSTILE_SECRET_KEY`, `LIVEKIT_URL` / `_API_KEY` / `_API_SECRET`, `SPEECH_URL`, `VOICE_MAX_CONCURRENT_FREE`, `VOICE_IDLE_PROCESSES`, `VOICE_PAUSE_SECONDS` / `VOICE_TURN_DETECTOR` / `VOICE_FILLER_SECONDS` (16 Dec, #228 / #314), `CELERY_BROKER_URL`, `WORKER_CONCURRENCY`, `SPEND_*`, `PUBLIC_TURNS_PER_MINUTE`, `PUBLIC_SESSIONS_PER_IP_PER_DAY`, `PDF_RENDERER`, `CHROMIUM_PATH` |
| Voice plug-ins | (none) | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `DEEPGRAM_API_KEY`, `ELEVEN_API_KEY` (read by the LiveKit plug-ins themselves) |
| Migrations | | `KX_MIGRATE_<DB>_DSN` (direct to Postgres :5432, not PgBouncer), `KX_DDL_DIR` (set in the image) |

## v1 business settings (crm.settings, seeded by migrations)

Unchanged: changed in the CRM by the manager, MD or admin, not through env vars.

| Group | Keys and defaults |
|---|---|
| Pricing | `pricing.mode=price_list` |
| Quote defaults | `quote.vat_pct_domestic=5`, `quote.vat_pct_export=0`, `quote.validity_days=7` (only negotiated, special-price and hand-priced quotes; a list-price quote has no end date, #129–#131), `quote.default_incoterm=EXW`, `quote.payment_terms_text`, `quote.currency_by_country={}` |
| Negotiation and change requests | `negotiation.max_steps=3`, `negotiation.free_samples_allowed=false`, `change_request.sla_working_hours=4` |
| Approvals | `approval.reminder_minutes=[30,60,120]`, `approval.md_value_limit_aed=null` (off) |
| Follow-ups and assignment | `followup.lost_after_days=14`, `followup.weekend_days_by_country`, `assignment.rules=[]`. *(Decided 1 Dec, #99, WP-D1: the follow-up days, the weekly cap and the LOST delay become constants in code, so `followup.lost_after_days` goes; LOST is proposed at day 38.)* |
| Takeover *(planned 1 Dec, #113, WP-D4)* | `takeover.ai_fallback_hours=12`: on a channel a salesperson took over (or paused), the AI sends a holding line if no staff reply within 12 working hours of the buyer's message; never on the website chat |
| Notifications | `notifications.order_status_to_buyer=false` |
| Opt-out (§8.1) | `optout.ask_reason=false`, `optout.live_minutes=10`, `optout.unclear_answer_hours=24` |
| v2 features | **off in v1:** `features.scraping=false`, `features.delivery_calc=false`, `features.news_digest=false` |
| *Planned (decided 16 Dec, WP-H12, not built)* | the sign-in lock-out numbers move here from `KX_AUTH__*`, changeable by the manager, MD or admin (#274, #277); the quotation terms and Arifa's bank details as editable texts (#219); the price change that needs an extra confirm in the price-list preview (#212) |

**Regional WhatsApp numbers:** each is an `automation.channel_accounts` row with `region` and `countries[]`.

## Manual / external steps before go-live

- Arifa approves the **USA server location** (OPEN #69), the processor list and consent text in en / ar / hi / ta / zh; yes or no to **Gemini** standby; Claude API account in Arifa's name with prepaid credit and a monthly spend cap.
- **Meta:** Tech Provider onboarding, a number per region, approved templates (every name in `AutomationSettings.alerts`, the follow-ups, `requirement_summary`, the 24-hour re-open template, EN/AR); webhook `https://api.<domain>/webhooks/whatsapp`.
- **Amazon SES:** domain identity + Easy DKIM, production access, SMTP credentials for Stalwart's relay, an IAM key limited to `ses:SendEmail` for the API backup; email feedback forwarding on (bounce and complaint reports go to the sending address, `sales@`, where the mail poller reads them).
- **Stalwart:** MX, SPF (`include:amazonses.com`), DKIM, DMARC, reverse DNS; sending limits raised (OPEN #71).
- **Telnyx:** account + caller-ID number, API key, the account SID for TeXML, the public key for webhook signatures; live test calls to du and e& (OPEN #70). **TDRA:** no AI call to UAE numbers that did not ask for one.
- **Paid version keys:** Deepgram, ElevenLabs; Vercel Pro project pointing at `https://api.<domain>`.
- **Telegram bot** *(planned 1 Dec, #116, #120, WP-D16)*: create the bot with @BotFather, store the token, register the webhook `/webhooks/telegram` with its secret token.
- **Web Push keys** *(planned 1 Dec, #2, #121, WP-D9)*: one VAPID key pair for the CRM's browser notifications.
- **Retrieval test** for BGE-M3 (en / ar / hi / ta / zh / si); **Haiku 5.5** pass mark on the 50 negotiation scenarios.
- **faster-whisper Small** measured on the server; set `KX_APP_VOICE_MAX_CONCURRENT_FREE` (OPEN #72).
- **Backups:** WAL-G running, first restore test done (`infra/server/runbooks/restore.md`).
- Live switch-off test of every vendor, once in `paid` and once in `free` (Fallback plan, "Test before go-live").

## Website and CMS settings (19–20 Nov, D54–D61)

| Setting | Value | Why |
|---|---|---|
| `KX_APP_CORS_PUBLIC_ORIGINS` | `["https://www.arifapack.com","https://arifapack.com"]` | the website calls `/v1/public/*` and `/v1/content/*` from the browser |
| `KX_APP_WEBSITE_URL`, `KX_APP_WEBSITE_REVALIDATE_SECRET` | the site's address; a long random secret shared with the site | every CMS publish asks the site to refresh (HMAC-signed) |
| `KX_APP_MEDIA_PUBLIC_URL` | the R2 media bucket's public address (e.g. `https://media.arifapack.com`) | images in CMS content |
| `KX_CMS_DSN`, `KX_MIGRATE_CMS_DSN` | the `pack_cms` database | the CMS package's own database |

After the first deploy: `kx content import-site` (the current website into the CMS, idempotent) and
`kx catalogue import-erp <export>` (the ERP stock list; `--dry-run` first).
