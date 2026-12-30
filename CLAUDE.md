# CLAUDE.md: guide for Claude Code in this repo

Kairox platform: a reusable B2B sales system (CRM + automation + AI agents). The first client is Arifa Packing & Packaging LLC (Arifaa Pack, Ajman, UAE). Python 3.14, uv workspace.

## Read first (in this order, only what the task needs)

1. **The SRS** (business rules, read-only): `docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`. Quote its § numbers in commits. **Never edit it** (the only exceptions so far, each flagged for Arifa's approval and listed under "Changes since 5 Nov" at its top: the §4 / §22 hosting lines of 16 Nov; the six D54 / D59 / D61 / website-AI lines of 20 Nov in §2, §4, §5, §6, §7, §9, done with the user's one-time permission; and, with a second one-time permission on 20 Nov, reading aids that change no rule: Mermaid diagrams, the role map and role diagrams, §7A.7 and §18.1–18.3 on how each AI agent works; and, with a third one-time permission on 1 Dec, Hamthan's answers to every open question, each line marked *(updated 1 Dec)*; and, with a fourth one-time permission on 3 Dec, his answers to #126–#147, each line marked *(updated 3 Dec)*: a stop counts only on the channel it is said on, list-price quotes without an end date, and the rest listed at the top of the SRS; and, with a fifth one-time permission on 4 Dec, the 4 Dec bug report rules, each line marked *(updated 5 Dec)*: one deal per product kept apart, quantities in the ERP unit and shipping cartons, Telegram from the website, ERP import to the CMS, soft delete and one MD; and, with a sixth one-time permission on 9 Dec, the §22 log line, marked *(updated 9 Dec)*: the server logs show the conversation and the buyer's details, secrets never, 30 days, administrators only; and, with a seventh one-time permission on 16 Dec, Hamthan's 15–16 Dec decisions (OPEN_QUESTIONS #144–#173 and #175–#330), each line marked *(updated 15 Dec)* or *(updated 16 Dec)*; and, with an eighth one-time permission on 19 Dec, his decisions after the 18 Dec live test (one Telegram account per link, the channel from the buyer's words, the email copy, no automatic takeover, the double confirm and locked order, one order per product with its reference, the negotiation fixes), each line marked *(updated 19 Dec)*; and, with a ninth one-time permission on 23 Dec, the §4 / §22 lines on where files and backups live (the server's own MinIO in v1, Cloudflare R2 before v2, #360), marked *(updated 23 Dec)*; and, with a tenth one-time permission on 27 Dec, the 26-27 Dec decisions (#363-#407), each line marked *(updated 27 Dec)*; and, with an eleventh one-time permission on 28 Dec, the decisions after his live test of 28 Dec (`fix.md`, #409-#424), each line marked *(updated 28 Dec)*; the SRS names no work packages). Its Word copy (with the diagrams drawn) is made by `make word-docs`.
2. **The server plan v2** (platform per field, paid and free version, the server): `docs/Arifaa Platform — Platforms, Pricing & Fallbacks/Arifaa Platform — Accounts & Server Plan (for Arifa IT) v2.docx` §2–§5. It wins over every other platform file, with two exceptions (the .docx is unchanged): (23 Dec, #360) v1 keeps the app's files and the backups in MinIO (the Silo build) on the server itself instead of Cloudflare R2; R2 is commented out, not removed, and returns before v2; and (23 Dec, #361) production runs on Arifa's own cPanel server (AlmaLinux 9, Apache in front, Exim for mail, the stacks under rootless Podman as the `kx` user, deploys over SSH; no Coolify, Cloudflare or SES): `docs/DEDICATED_SERVER_SETUP.md`. The `.md` files in that folder (`Recommendation.md`, `Fallback plan.md` first) follow it; edit them only to follow it.
3. `docs/V1_CHANGE_PLAN.md`: Hamthan's fix list of 28 Dec (the plan is `fix.md` in the root, built 28-30 Dec: whose chat it is, one summary with one yes, one request per deal, the quotation forms; #409-#438, log in `docs/V1_PROGRESS.md` "28-30 Dec"), the 19 Dec frontend-list plan (FL1-FL6, built and pushed 19 Dec: the frontend team's backend list `docs/handoff/FRONTEND_REQUESTS_19DEC.md`, the CMS packing field and rich text #353 #354, the screen fixes on `Hamthan_Fix` in each frontend repo, `docs/handoff/improvment_frontend.md` section 0; the CMS `publish_at` still to build), the 19 Dec chat-flow plan (J1-J8, built; the final live test F1-F6 of 19 Dec: ten scenarios on e-mail, Telegram and the website chat, 10/10 after four fixes, `live-test/FINAL_TEST_19DEC.md`, AI_TESTED_REPORT §8a), the 16 Dec build plan ("Steps and hours" 0-17, WP-H8 … H12, branch `Debug_Logs`: steps 0-17 done 16-17 Dec (pushed), the SRS's ten scenarios passed live on 17 Dec (pass 3 on the pushed build 28/28), `docs/AI_TESTED_REPORT.md`; the screens on a `Hamthan_Fix` branch in each frontend repo, `docs/handoff/FRONTEND_CHANGES_16DEC.md` §0; `data/` is the safe data loader, #259), the 15 Dec website chat work (WP-H1 … H7, built), the 4 Dec bug report fixes (WP-F1 … F11, branch `Bug_Fix_1`; frontend to-do: `docs/handoff/BUGFIX1_FRONTEND_CHANGES.md`), the 2–3 Dec end-to-end test fixes, 3 Dec answers and live Telegram test fixes and the Windows terminal run (WP-E1 … E24, built) and the 1 Dec decisions plan (WP-D1 … 16, decisions D62–D77, built 2 Dec) above the 19 Nov (WP-C0 … C9), 16 Nov v2 (WP-V2-01 … 14, D41–D53), 11 Nov (WP13–WP29) and 5 Nov (WP1–WP12) plans. Log in `docs/V1_PROGRESS.md`; decisions and open questions in `docs/OPEN_QUESTIONS.md` (part 3 has every decision with the code it needs; part 1 only what still waits, mostly for Arifa, part 1.10). **Nothing is closed until the whole application passes several end-to-end scenarios (#316).**
4. `CONTRACTS.md`: package boundaries, shared helpers, hard safety rules.
5. `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/PLATFORM_MODES.md`: how the system, the databases and the paid / free switch work.
6. `docs/REUSE_CATALOGUE.md`: where each capability lives. Import, never rewrite.
7. Background only if needed: `docs/DEDICATED_SERVER_SETUP.md` (the production server, #361), `docs/DEPLOYMENT.md`, `docs/LOCAL_DEV.md`, `docs/MULTI_PROJECT.md`, `infra/server/README.md`. Every doc in one table: `docs/README.md`; superseded history in `docs/archive/`.
8. Hand-off pack for the frontend developer and the QA tester (generated from the code by `make handoff`): `docs/handoff/` (CRM_API, CMS_API, WEBSITE_API, OpenAPI, one Postman collection per package, TESTER_HELPER.docx, FRONTEND_GUIDE); hand-written beside them: `FRONTEND_CHANGES_16DEC.md` (the screen changes per owner: website Rizwan, CRM / CMS Nishath), `FRONTEND_REQUESTS_19DEC.md` (the frontend team's backend list, each item decided with its reason), `improvment_frontend.md` / `.docx` (the 19 Dec screen walk-through with screenshots, `live-test/scripts/fe_usability.mjs`) and `ARIFA_TICKETS_STATUS.md` (every tester item with its decision and state).

## Layout

- `packages/kx-core-db` → `kx.core`: shared core, contracts, price guard, auth tokens, job store, fallback/circuit breaker.
- `packages/kx-core-crm` → `kx.crm`: the CRM, one folder per feature (ADR-0001: `quotes/`, `deals/`, `approvals/`,
  `pricing/` …, shared code in `_shared/`, ORM in `models/`; map in `docs/arch/CRM_SLICES.md`); the app imports only
  `kx.crm` (its public surface). Staff login in `kx/crm/auth/service.py`. The pre-ADR-0001 paths
  (`kx/crm/services/*` …) are gone: import a feature from its own module.
- `packages/kx-core-db` → `kx.core` also holds the platform modes (`kx.core.platform`: paid / free order per field) and retention helpers (`kx.core.retention`).
- `packages/kx-core-automation` → `kx.automation`: one folder per feature (`outbound/` the gate, `inbound/`,
  `webhooks/`, `optout/`, `whatsapp/`, `email/` Stalwart → SES, `calls/` Telnyx, `alerts/`, `followups/`, `scraping/`,
  `cms/`, `admin/`; shared code in `_shared/`), `handlers.py`, `jobs.py`; the app imports only `kx.automation`.
- `packages/kx-agent-framework` → `kx.agents`: one folder per feature (`runtime/` the turn engine, `router/`,
  `graphs/`, `tools/`, `guard/`, `llm/`, `roles/`, `knowledge/`, `memory/`, `voice/`, `website/`, `site/` (the
  site map resolver and site actions, D55), `tracing/`, `evals/`), `handlers.py`; the app imports only `kx.agents`.
  Map: `docs/arch/AUTOMATION_AGENTS_SLICES.md`.
- `packages/kx-cms` → `kx.cms` (D54, ADR-0003): the CMS, its own database `cms`. `content/` (drafts, publish,
  versions; public `/v1/content/*`, admin `/v1/cms/*`), `media/` (S3: MinIO in v1, R2 before v2, #360), `manifest/` (the site map the AI moves the
  website with), `preview/`, `publish/` (website revalidation), `site_import/`; imports only `kx.core`; no
  prices in content (`kx.core.no_prices`).
- `apps/arifaa-pack` → `arifaa_pack`: wiring (`container.py`), vendor adapters (`adapters.py`), Celery app (`celery_app.py`), API, CLI `kx`, voice worker, telemetry, Alembic `migrations/`.
- `services/speech/`: the free speech server (faster-whisper + Piper), its own image (Python 3.12), outside the uv workspace.
- `db/ddl/0*.sql`: the v1 baseline. **Never edit it.** Schema changes are new Alembic revisions (`migrations/<db>/versions/00NN_*.py`).
- `infra/server/`: the dedicated-server stacks (Coolify compose files, Postgres / PgBouncer, backups, runbooks). No Terraform, no AWS except SES.
- `infra/cpanel/` (#361): the production server: a cPanel override per stack, `kx-stack.sh` (start, stop, deploy), the SSH deploy gate, the systemd user unit, cron and env examples; how-to in `docs/DEDICATED_SERVER_SETUP.md`.
- `tests/`: root unit, spec, DB and integration tests. Each package also has its own `tests/`.

## Commands

```bash
uv sync --all-packages --all-extras
make up                                   # local postgres (pgvector) + redis
export KX_TEST_PG_DSN=postgresql://postgres:postgres@localhost:5432/postgres
make test                                 # or: uv run pytest packages/kx-core-crm/tests -q
make lint                                 # ruff, ruff format --check, mypy --strict, lint-imports
make migrate                              # kx migrate (alembic, every DB)
kx api | kx worker | kx beat | kx voice   # API, Celery worker, the ONE Celery Beat, LiveKit voice worker
                                          # (kx reads ./.env itself; Windows: kx worker --pool solo)
kx platform show                          # D41: resolved paid / free version per field
kx reindex                                # D47: re-embed knowledge chunks after an embedding-model switch
kx content import-site                    # D54: the current website into the CMS (catalogue, pages, chapters)
kx catalogue import-erp <file> [--dry-run]  # D61: the ERP stock list into the CRM (the website products' variants)
make up-voice | up-mail | up-obs | up-embed   # one local profile at a time (docs/LOCAL_DEV.md, Docker on D:)
docker compose -p kxlocal --profile mail --profile storage --profile obs up -d
                                          # WP-H11: the authentic local test stack (project kxlocal), the server's
                                          # image and processes, only .env differs; every step, first build and data
                                          # load included: live-test/RUN_FROM_SCRATCH.md (kx inside it:
                                          # docker exec kxlocal-api-1 kx …)
uv run pytest tests/spec -m bench --benchmark-enable   # speed checks
uv run python live-test/scripts/live_scenarios.py      # step 14: the SRS's ten scenarios live on kxlocal, from outside,
                                                      # real AI (costs money); RUN_FROM_SCRATCH.md section 10
```

## Rules

- **Packages never import each other** (import-linter). They cross only through `kx.core.contracts` Protocols and events (`kx.core.events`, `kx.core.event_payloads`).
- **Inside a package** (ADR-0001, import-linter): new code goes in its feature slice; routers above services; a CRM slice reaches another slice only through that slice's `api.py` (its declared interface; adding a name there is a reviewed change), and shared code (`_shared/`) imports no slice; `kx map` / `docs/FEATURE_MAP.md` say where things are wired (`uv run kx map --write docs/FEATURE_MAP.md` after wiring changes).
- **Celery is imported only by the app** (`arifaa_pack`). Packages schedule work through `kx.core.jobs` (PostgreSQL schedule table) and the `TaskScheduler` protocol. Long waits are rows in the table, never Celery ETAs. Every task is idempotent (`acks_late` can redeliver).
- **Money:** Decimal only (`kx.core.money`), never float.
- **IDs:** `kx.core.identity.new_id`; hashes and phone/email normalisation come from `kx.core.identity`.
- **Every state change:** `kx.crm._shared.journal.record()` writes audit + timeline + outbox in the same transaction.
- **The backend builds every quote** (§11.1); the AI never calculates or types a price.
- **AI-visible data** (`DealContext` and DTOs) never contains cost, markup, the minimum price or ladder steps.
- **Every AI reply** passes `kx.core.price_guard.check_prices` (it fails closed), whichever model or vendor answered. Priced messages go out only through `OutboundService` with a single-use send grant.
- **No invented facts:** the claims guard (`kx.agents.guard.claims`) removes a certificate, standard or capacity a tool did not return; the language guard keeps the visitor's script; website replies are plain text.
- **No predefined keyword lists (16 Dec, #301):** the AI reads a buyer's message with the conversation's history and context; no fixed word list decides routing, negotiation, agreement, payment, change requests, stops or deletions. Fixed rules stay only for an exact STOP / UNSUBSCRIBE (#302), the safety checks on the AI's own replies (#304, #311), the fast page moves (#305), the voice pause words (#307), the Telegram link check (#310) and reading contact details (phone, email).
- **Website actions** (D55) are checked against the CMS site map (`kx.agents.site.actions`) before they leave the server: never a selector, a free URL or a price.
- **Opt-out (§8.1):** one suppression list checked before every message and call; the AI may add a stop, never remove one.
- **Errors say why (10 Dec):** every refusal and error line logs `cause=` and `fix=` (`kx.core.causes`). A refusal whose text is vague on purpose names its real cause where it is raised (`Unauthorized(SESSION_EXPIRED, cause="session_revoked")`) and the cause gets a `FIXES` entry. `cause` / `fix` go to the log and, since 27 Dec (#400), into the answer for signed-in staff; a visitor or a failed sign-in never sees them.
- **Approvals** use `require_human_mfa`: the two-step sign-in, either the authenticator or the email code (#333, 17 Dec; the break-glass admin needs its authenticator; replacing an active authenticator needs an authenticator sign-in).
- **Vendors:** call a field's adapter (`llm`, `stt`, `tts`, `calls`, `email`, `embeddings` …), never a vendor directly. The order comes from `kx.core.platform.order()` (env `KX_PLATFORM_PLAN` + `KX_PLATFORM__<FIELD>`: paid = paid → free alternative; free = free only); a switch must be logged and alerted. Only the platforms of the server plan v2 §2 belong in the code.
- **Databases:** each package uses only its own logical database (own DSN); no cross-database SQL. Big append-only tables need a retention rule (`docs/DATABASE.md`).
- **Style:** `from __future__ import annotations` (but **not** in FastAPI router modules: it breaks dependencies defined inside router factories); `mypy --strict`; ruff line length 110; small functions; docstrings that explain the business reason.
- **Tests:** pure logic gets spec or unit tests (hypothesis where useful); DB behaviour gets `@pytest.mark.db` tests using the root `databases` fixture.
- **Live tests run the real product (16 Dec, #315):** the root `docker-compose.yml` (project `kxlocal`), the server's image and processes, only `.env` differs; nothing may sit between the product and the outside world (no proxies, fakes or bridges); test scripts act only from outside, like a buyer or staff member (`live-test/RUN_FROM_SCRATCH.md`).
- **Dependencies:** don't add any without asking; everything needed is in `uv.lock`. After any `pyproject.toml` change, run `uv lock` and commit the lock.
- **Commits:** small, one work package (WP) at a time, with the § / D reference.

## Saving tokens

- Read only the files a WP names. Use `grep -n` before opening big files (the SRS is ~1,050 lines: grep its `## ` headings).
- Run the narrowest test target first (one package or one file), then `make test` once at the end.
