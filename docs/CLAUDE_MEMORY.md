# Claude memory backup (17 Dec 2026)

Everything Claude Code has saved in its private memory folder for this project, copied here in one file so it
survives a move to a new PC (the memory folder lives outside the repo, under `~/.claude/projects/…/memory/`, and
is lost when that folder is not copied). Rebuilt on 16 Dec from the memory as it stands after the plan changed to a
single session (docs first, then the backend step by step, then the frontend); re-synced on 17 Dec (steps 15 and 17). Each note is copied as it was last
written; `docs/V1_CHANGE_PLAN.md` and `docs/OPEN_QUESTIONS.md` win over an older note.

**On a new PC:** tell Claude "read `docs/CLAUDE_MEMORY.md` and restore it into your memory". It can split it back
into one memory file per section below. Until then, treat this file as standing instructions and decisions.

Contents:

1. Live-test harness (18 Nov)
2. Round-2 decisions 19 Nov
3. Answer questions, don't edit
4. Decision #91 stock words (27 Nov)
5. ERP decisions #80/#92/#112 + real stock file (27 Nov)
6. AI pause never silent (28 Nov)
7. Website AI + CMS plan 19 Nov
8. Frontend end-to-end test (2 Dec, done 3 Dec)
9. Milestone updates (2 Dec)
10. All open questions answered (1 Dec)
11. Workflow usage limit (2 + 16 Dec)
12. Postman Local Mode YAML (3 Dec)
13. User runs his own stack (3 Dec)
14. Telegram live test (3 Dec)
15. Data folder + loader (4 Dec)
16. 3 Dec decisions (#126-#147)
17. State changes need preconditions (4 Dec)
18. Bug_Fix_1 run (4-5 Dec)
19. Debug logging (8-9 Dec)
20. Website chat quality (15 Dec)
21. Contact capture by chat text only (15 Dec)
22. Tester 5 Dec lists (15-16 Dec)
23. Build plan + process decisions (16 Dec)
24. Parallel-agent attempt 16 Dec (history)

---

## 1. Live-test harness (18 Nov)

*The 18 Nov live-test harness in live-test/ (kxlive stack, Groq/Gemini proxy, Stalwart via Hostinger, load + security scripts) and the gotchas that cost time* (`live-test-harness.md`)

`live-test/` (created 18 Nov 2026) holds a full live test of the platform with no platform code changed: `compose/live.yml`
(project `kxlive`, ports 38000 api / 38090 Stalwart / 39100 LLM proxy / 35432 pg), report `TEST_REPORT.md` +
`Kairox_Live_Test_Report.docx`, scripts for API matrix, flows, security probes, load matrix. Re-run them after fixing
the defects D-1…D-9 listed there.

Gotchas (non-obvious, learned the hard way):
- Never attach app containers to `kairox-platform_default` (SigNoz's network): the dev `postgres`/`redis` share those
  names, so the test app silently used the developer DB. Send OTLP to `host.docker.internal:4318` instead.
- pytest on the Windows host fails ~58 DB tests (WeasyPrint picks a GTK DLL from Tesseract-OCR; no Chromium):
  run `live-test/scripts/run_tests_linux.sh` in the app image instead (815 pass).
- Docker CLI from a background bash/Python on this PC hangs unless stdin is closed (`stdin=subprocess.DEVNULL`).
- Git Bash rewrites `/paths` in docker args: set `MSYS_NO_PATHCONV=1`.
- Stalwart v1 has no config file setup: use its JMAP admin API (`x:Bootstrap/set`, `x:Account/set`, `x:MtaRoute/set`,
  `x:MtaOutboundStrategy`); lists are index-keyed maps `{"0": {...}}`; add a `Stdout` tracer or there are no logs.
- kairoxaitech.com mail is at Hostinger (MX/SPF), so Stalwart must relay via smtp.hostinger.com:465 to reach Gmail.
- Secrets live in the git-ignored repo `.env` (GROQ/GEMINI keys, KX_MAIL_USER/PASSWORD); never print them.

- Fixes for D-1…D-9, M1, H1–H7 live on branch `fix/live-test-defects` (19 Nov); report §14 has the re-test.
- Celery `--pool threads` (worker-ai): every library that caches an async HTTP client per process breaks across
  the per-thread event loops (langchain-anthropic `lru_cache` → "different event loop"; fixed by
  `OwnClientChatAnthropic`). Check any new async client for this before adding it to the AI worker.
- kombu/Redis: an empty queue's key is deleted, so passive `queue_declare` raises NOT_FOUND; treat as 0.
- Load harness: run `run_load_matrix_v2.sh` once (it holds a lock); synthetic buyers write ~4 msgs/min, above the
  2/min recipient cap, so use `RECIPIENT_REFILL=10` for pure capacity runs. Never launch it with a trailing `&`
  inside a background task (the child survives and doubles the load).

Learned 19 Nov (round 2/3 fixes):
- Verifying a commit: run `sh live-test/scripts/pytest_in_linux.sh` with `KX_TEST_ADMIN_DSN` pointing at a
  throwaway `pgvector/pgvector:pg18` container (e.g. `kx-verify-pg`) on `kairox-platform_default`. On Windows the
  venv's editable install wins over `PYTHONPATH`, so "clean worktree" Python runs still import the main checkout.
- The Linux runner tars the checkout first: edit files only after `pytest` has started inside the container.
- Bash heredocs that write Python mangle `\n` / `\uXXXX` escapes; write code with the Edit/Write tools.
- docs/frontend/*.md are generated (`scripts/gen_frontend_docs.py`); hand-written notes go in
  scripts/frontend_heads/, or the next regeneration deletes them.
- Migrations with CREATE/DROP INDEX CONCURRENTLY use `op.get_context().autocommit_block()` and a `STATEMENTS`
  tuple; tests/db/test_migrations_v1.py re-runs those outside a transaction.
- Chromium `--blink-settings=scriptEnabled=false` makes headless --print-to-pdf write NO file (exit 0); block
  scripts with a CSP meta instead (kx.crm.pdf._locked).
- Root DB tests have no channel accounts: seed one (see tests/db/test_message_burst_db.py) before record_email.

Related: [[groq-gemini-free-tier-limits]] [[round2-decisions-19nov]]

Learned 19 Nov (round-2 re-test, final code on `arch/slices`, all pushed 19 Nov; main untouched):
- M3 sign-in limits trip the harness (all probes come from one IP): kxclient.login retries 429 and accepts
  `headers=`; sec_probes uses X-Forwarded-For per probe group and `reset_throttle()` (deletes `kx:pack:*auth*`).
- The website allows 20 new chat sessions per IP a day (M6): run the load matrix last, or later runs get 429s.
- `live-test/scripts/postman_run.py` runs the tester collection with newman (scratchpad `newman/`); tokens and
  secrets stay in the scratchpad; only `results/postman_run.json` (summary) is committed.
- No pdftoppm/pandoc here: Word COM (`docx2pdf.ps1`) + Git's `pdftotext -enc UTF-8` verify .docx output;
  `md2docx.js` (scratchpad, docx lib in `node/node_modules`) builds the Word test report from TEST_REPORT.md.
- Old CRM paths (`kx.crm.services.*`, some `kx.crm.api.*`) are alias shims (`sys.modules[old] = new`); 19 were
  removed. The 4 pinned `__module__` OpenAPI names need the api.company/records/screens/texts shims.

Learned 20 Nov (website AI live test, round 3, TEST_REPORT §16):
- Arifa's site is cloned OUTSIDE the repo at `../arifa-pack-website` (never pushed); `.env.local` has
  NEXT_PUBLIC_ARIFA_API_URL=http://localhost:38000; run `npx next dev --port 3100`. The adapter patch is applied
  there plus a LOCAL-ONLY test hook `window.__arifaHandle` (the site has no text box; headless has no mic).
  `git stash` in that clone while a browser test runs hot-reloads the page: don't.
- Browser driver: `live-test/scripts/website_live_browser.mjs` with playwright-core in the scratchpad (`npm i
  playwright-core`) + `CHROME=~/AppData/Local/ms-playwright/chromium-1243/chrome-win64/chrome.exe`.
- After any platform code change the live stack needs `docker build -t kxlive/app:local .` then
  `docker compose -p kxlive -f live-test/compose/live.yml --env-file .env up -d --force-recreate api worker worker-ai beat`.
- Root tests needing Redis use `KX_TEST_REDIS_URL` (throwaway container `kx-webai-redis` on :56379).
- pytest here prints no summary line with `-q`: drop `-q` (or use `-rA`) when grepping for "N passed".
- A full Linux run while the live stack is up gets one random DB-setup TimeoutError per run; re-run that file.
- Word builder: `docs/handoff/build/md2docx.js` (docx@9 in `$TEMP/kxdocx`; `docs/handoff/build` is git-ignored,
  so force-add new builders).

Learned 1 Dec (decisions check, TEST_REPORT §17):
- kxclient's staff state lived in a deleted scratchpad: staff sign-in no longer works on kxlive without re-creating
  users; read the live DBs (`docker exec kxlive-postgres-1 psql`) and use the public website API instead.
- `python -I` ignores PYTHONIOENCODING: write results to a UTF-8 file, never print non-ASCII to the Windows console.
- Package test files must run one package per pytest run (their `conftest` modules clash).
- Some docs in "docs/Arifaa Platform — …" can't be renamed over (os.replace → Access denied): `cp` the new file over.
- 16 Dec, slow DB test runs found and fixed: (1) the app image sets HOME=/tmp, so uv cached in /tmp/.cache/uv and
  the kxlive-uvcache volume (mounted at /root/.cache/uv) was never used: every run downloaded ~1 GB; fixed with
  `-e UV_CACHE_DIR=/root/.cache/uv` in pytest_in_linux.sh. (2) Through Docker Desktop, uv's many parallel
  downloads stall (a single 12 MB download is 3 MB/s); fixed with UV_CONCURRENT_DOWNLOADS=3 in
  run_tests_linux.sh (full sync then 90 s). `kairox/app:test` = kairox/app:local + uv preinstalled (optional,
  KX_TEST_IMAGE=kairox/app:test). Stopped helper containers kxcachefill2/3 left for the user to remove.

Learned 17 Dec (step 14, kxlocal, `live-test/scripts/live_*.py`):
- The Telegram webhook is `/webhooks/telegram` (no /v1). Read .env values the way Docker Compose does: an
  unquoted value ends at ` #` (the webhook secret line has an inline comment; the full line gave 401).
- The website's new-session limit is a Redis token bucket (`kx:pack:rl:public_ip_sessions:<docker gateway ip>`):
  raising `KX_APP_PUBLIC_SESSIONS_PER_IP_PER_DAY` does not refill it; delete the key on the test stack.
- psql rows: split on \x1f / \x1e, and never `.strip()` the output (Python counts \x1f as white space).
- Showing the §16 ladder live needs the CRM settings (PUT /v1/settings/approval.reminder_minutes, approval.alert_hours)
  AND `KX_AUTO_ALERTS__WINDOW_START/END` in .env; steps run ~9 s after due (30 s sweep), so never end a test
  window at 23:59.
- Run one model per pass and recollect with `live_scenarios.py --run X --recollect`; agent_runs.model now names
  the model that answered (a standby too).

---

## 2. Round-2 decisions 19 Nov

*Client decisions of 19 Nov 2026 for the second fix round, the architecture restructure and the tester pack* (`round2-decisions-19nov.md`)

Decisions the user took on 19 Nov 2026 (apply them; do not re-ask):

- Fix round (before the restructure, on `fix/live-test-defects`): security M2–M8 + L1–L8, D-8, infra M1–M16
  (repo side), monitoring gaps (Beat telemetry, trace_id on error logs, health check, picklable ChannelError),
  quote email/PDF polish (no "Hi Customer", PDF "To" block, "Re:" subject, AI greeting), merge quick buyer
  messages (8 s wait, WhatsApp AND email; website chat stays one-reply-per-message), code cleanup (~370 lines
  incl. an additive Alembic migration for indexes, CREATE INDEX CONCURRENTLY). TRN: leave placeholder.
- M6: website may spend at most 30 % of the daily AI budget. M7: layered (number-words detector added beside
  price_guard, prompt rule, FAST-model second opinion, all fail closed). M8: unverified mail stored + flagged,
  AI silent, no auto opt-out, no auto-link, alert manager AND salesperson.
- Restructure brief (Phases 0–2, no behaviour change): exactly two branches, nothing pushed/merged:
  `arch/phase0-tooling` (Phase 0 only, no moves) and `arch/slices` (from phase0; one commit per slice, slice
  named in the message), tag each slice commit `arch-slice/<pkg>-<slice>`.
- Re-test after the restructure: a few (≤5) real emails to the user's Gmail are allowed. Any test step stuck
  > 30 min: find where, fix, re-run.
- Tester pack: Word guide + Postman collection + environment files, for a QA tester who knows Postman but not
  the code; targets both a staging server and this PC's live stack ({{base_url}} variables); tester enrols
  their own authenticator (no secrets in the guide); buyer side simulated with signed test webhooks (secret
  only in the environment file).
- Docker RAM: user will add `.wslconfig` (memory=11GB, swap=4GB) themselves; if not, keep the stack lean.

**Why:** the user answered these explicitly and asked not to be blocked; **How to apply:** follow them as the
spec for the next steps. Related: [[live-test-harness]]

Later on 19 Nov (after the re-test), the user decided:
- Quote emails continue the buyer's Gmail thread ("Re: <buyer subject>" + In-Reply-To); the test buyer is the
  user. Done in kx/automation/outbound (PRICED_KINDS threaded).
- CODEOWNERS: Hamthan (`@muhammadhamthan`) owns the whole backend.
- Arifaa Auto is parked: keep only one note, docs/ARIFAA_AUTO_NOTES.md; do not develop for Auto now.
- Paid Gemini key is in .env (GEMINI_API_KEY; KX_APP_GEMINI_API_KEY set to the same value).
- Office lock files were purged from the history of the 5 pushed branches + 25 tags (force-pushed with lease;
  main untouched). The final integration branch is `docs/tester-pack` (checked out in the main folder).
- Vendor keys (Claude, Meta, Telnyx, SES) and the TRN: the user will provide them later.
- Phase 2b (user asked: "every feature its own folder" so the codebase can be reviewed feature by feature):
  done and pushed. Every kx.automation / kx.agents feature has a folder; public surfaces
  kx/automation/__init__.py and kx/agents/__init__.py; 12 import-linter contracts; 49 arch-slice tags.
  docs/tester-pack takes arch/slices by MERGE (it is pushed; a rebase would need a force-push, not authorised).
- Phase 2c (user: "move the tests to new paths and remove the old shims"): done and pushed (arch/slices
  2423c3e, docs/tester-pack merge 0e3a79f). No old import path exists any more (52 alias modules, 14 folder
  re-exports, handlers.FollowUps all gone); import a feature from its own module (e.g. kx.crm.quotes.service).
  The 4 `__module__ = "kx.crm.api.<x>"` lines in CRM routers are OpenAPI name pins, not shims: keep them.
  Lesson: the Windows test run skips DB tests, so only the Linux suite proves a test-import change.
- Phase 2d (user: "fix this" on the found-not-fixed list): every import-linter baseline is gone. A CRM slice
  reaches another only through that slice's lazy `api.py` (rule 5 = `kx.crm.** -> kx.crm.*.api`); shared code
  imports no slice; `kx.core.events.NO_SUBSCRIBER` records why an event has no handler (OPEN_QUESTIONS #78 =
  v2 stale-price alert, the one real gap). mypy covers `scripts/`.
  Lesson: in a second worktree, plain `lint-imports` also reads the main folder's copy of the `kx` namespace
  package (and its cache is in the main folder): drop the main folder's paths from sys.path and use --no-cache.

---

## 3. Answer questions, don't edit

*When the user asks a question or raises a doubt, answer it only; do not edit code or docs unless they ask for a change* (`answer-questions-dont-edit.md`)

When the user asks a question or voices a doubt ("ONE DOUBT HERE IS...", "is X happening?"), answer and explain only. Do not create files, edit code or regenerate docs until they explicitly ask for the change.

**Why:** 19 Nov the user asked why Postman needed a new token every 15 minutes; I built a Postman collection and edited the frontend docs, and they objected: "I AM JUST ASKING THE QUESTION, NO NEED TO EDIT AND UPDATE THE CODE".

**How to apply:** for a question, give the answer plus the options as text and offer to implement ("shall I…?"). Act only on an explicit request (do it, fix it, add it, update it).

---

## 4. Decision #91 stock words (27 Nov)

*OPEN_QUESTIONS #91 (stock words to buyers) decided 27 Nov; written into the doc; built 2 Dec (WP-D12)* (`decision-91-stock-words.md`)

Decided by Hamthan 2026-11-27 and written into `docs/OPEN_QUESTIONS.md` part 3 row #91 (same day). Code NOT changed yet: wait until Hamthan says to build.

The buyer never hears about Arifa's stock (no "limited", no "not enough", no quantity). The backend compares free stock of the exact item (PartNo + Brand + Unit, ARF only until #109) with the buyer's quantity or MOQ in pcs/kg; short = AI says "made to order" and the order goes ahead.

**Why:** a flat 10 in the ERP unit meant 10,000 containers but 15 kg of foil; Arifa won't reveal stock levels.
**How to apply:** the code list is in row #91 itself. Related: [[decision-92-erp-website-links]], [[answer-questions-dont-edit]].

---

## 5. ERP decisions #80/#92/#112 + real stock file (27 Nov)

*27 Nov ERP decisions (#80 PartNo+Brand+Unit key, #92 model-number links, #112 cost manager/MD-only) and where the real ERP stock file is; doc updated; built 2 Dec (WP-D12)* (`decision-92-erp-website-links.md`)

Arifa's real ERP stock file is `docs/arifa-actual-current-stock.xlsx` (AppSoft "Stock Status – Location": PartNo, Item Description, Brand, Unit, Quantity, CostPrice, CostValue; 320 rows). Since 17 Dec it is NOT in git (it holds the costs, #112): git-ignored, on the PC only (copy in kairox-platform-v1/arifa-private-files/); the committed copy without costs is `data/crm/erp-stock.xlsx` (#259). The current import cannot read it (0 rows). My earlier partial `docs/Arifa ERP stock list 27 Nov 2026.xlsx` is the other report (Stock Movement – Category) and is superseded.

Hamthan's answers 27 Nov, written into `docs/OPEN_QUESTIONS.md` (#80, #91, #92, #112 in part 3; open #109, #110; go-live #111). Code NOT changed yet.
- Key = PartNo + Brand + Unit (PartNo + Brand alone repeats in 8 rows). Odd PartNos (`2`, `838.9`) stay.
- One location; never store or show location.
- ARF = Arifa's own brand; NJM, NESTO etc. are other companies (whether they may be sold = open #109).
- 8389 E, LS, R are separate products, all on the website; plain PartNo `8389` read as R (to confirm, #110).
- Add 83185, 45 cm cling film, crystal plate 24 cm, plastic rectangular lid, 1500 ml to the website (#111).
- CRM may hold ERP cost: manager and MD only (#112).
- Manual website links by admin/manager only.
- 28 Nov FINAL (Hamthan): buyer talks in PIECES (AI chat, website). Quote shows both: qty in pcs rounded up to whole cartons ("50,000 pcs = 100 cartons of 500") and price per pc plus per carton ("AED 0.25 / pc (AED 125.00 per carton of 500)"). Inside: one unit (pcs, as SRS §10 and the import already do), backend converts via pieces-per-pack from the ERP Unit text; #112 cost check = CostPrice per pack ÷ pieces vs minimum per pc, by the backend; the AI never converts. Hamthan will write it into OPEN_QUESTIONS himself, with other rows, and share; don't add it. Code pending.

**Why:** the matcher on the real file links 66 of 105 finished rows; misses: cc vs ML, colour in Brand, retail only in PartNo, unlinked items reported as counts only.
**How to apply:** each row lists the code to change. Related: [[decision-91-stock-words]], [[answer-questions-dont-edit]].

## 6. AI pause never silent (28 Nov)

*28 Nov FINAL - AI never goes silent on a pause; holding line + follow-up question; special price stops only scheduled follow-ups; salesperson takeover silences only that channel (12 h fallback, no pricing); salesperson/manager/MD resume. Built 2 Dec (WP-D4); reopen follows it since 3 Dec (WP-E11).* (`decision-ai-pause-never-silent.md`)

Hamthan's final rule (28 Nov 2026), proposed as OPEN_QUESTIONS #113 (he writes it in himself; replaces SRS "the AI stops replying", lines 864, 947, 962, so it needs Arifa's OK; SRS is read-only):
1. AI can't decide (below minimum, special price, change request): salesperson alerted; buyer gets "Our sales team is reviewing your special price request. They will get back to you shortly." + a follow-up question; chat continues normally on every channel for any other question; the AI never decides price on that topic.
2. While that request is open, only the scheduled day 2/5/10 follow-ups stop, until the salesperson, manager or MD resumes.
3. Salesperson takeover of a channel (e.g. WhatsApp): AI quiet on that channel, follow-ups stopped, until resumed. If the buyer writes on another channel (email, website), the AI answers as usual (any question). If no staff reply within 12 hours on the taken-over channel, the AI replies only to engage (holding line + follow-up question), never price.
4. Website never silent. Opt-out stays fully silent (§8.1), agreed.
5. Resume: salesperson, manager or MD (code today: manager/MD only).
6. Change requests follow the special-price rule (confirmed 28 Nov).
7. Cross-channel context: the AI on any channel uses the buyer's conversations from all channels when it needs them (only once the visitor is confirmed as that buyer, D-4; never cost/minimum/staff notes). Today history is per thread; DealContext has deal facts only; the deal summary is not fed back to the AI.

Code today: router `route` -> silent on all channels when ai_enabled is False; website nudges stop; follow-ups cancelled only on LOST/opt-out/unclear stop. Related: [[answer-questions-dont-edit]].

**Why:** a dead chat loses the buyer; follow-ups during our own review look wrong.
**How to apply:** when coding pause/takeover/router/follow-ups, follow this, not the SRS "stops replying" lines.

---

## 7. Website AI + CMS plan 19 Nov

*Approved 19 Nov plan for website AI navigation, separate kx-cms package, voice=chat, docs/handoff pack; user decisions and preference to be asked questions* (`website-ai-cms-plan-19nov.md`)

On 19 Nov 2026 the user approved the plan in `~/.claude/plans/pasted-content-id-4672-here-there-pure-swing.md`
(WP-C0…C8: docs/handoff merge, `packages/kx-cms` package, site import, Website API v2 with context/actions/SSE,
agents drive site + specialists-as-tools, voice data-channel parity, opt-in consent, hand-off docs).

Decisions: CMS is its OWN package (`kx.cms`, own `cms` DB), never inside kx-crm or kx-agents. Backend + hand-off
spec only; the website repo (github.com/rizwankairoxaitech/Arifa-Pack, Rizwan) is not edited.
Products (19 Nov, superseding "sku = ref": refs repeat in the site catalogue): the website product (`id` ac-8325)
is the marketing record; the CRM holds its sellable VARIANTS = ERP items (Arifa's ERP has no codes: item =
description + unit, e.g. "45 CM ALUMINIUM FOIL" "1*1.400 KG"; ~20 weights per foil item; RETAIL packs). CRM code
generated from description+unit (8325-ALUMINIUM-CONTAINER-1X1000-PCS, hash if >64). ERP import loads ALL
categories into the CRM (packing material, raw material, scrap kept but marked not sellable, never on the website),
keeps unit/measure and closing stock. Container + lid = two quote lines. AI on a product explains its variants
dynamically; stock as words only (in stock / limited / made to order); tiers as quantity breaks only, never prices. Branch `feat/website-ai` from
`docs/tester-pack`, one local commit per WP, no push. Docker allowed for DB tests / live-test stack. Proactive
nudges: 20 s on a product / enquiry add / 45 s idle on Contact, max 3 per session, after the visitor engaged.

**Why:** user answered explicitly. **How to apply:** follow without re-asking.

User preference: "if you have questions or doubts, ask me — as many as needed" (asked 19 Nov). Prefer asking via
AskUserQuestion over guessing on decisions. Related: [[round2-decisions-19nov]]

---

## 8. Frontend end-to-end test (2 Dec, done 3 Dec)

*2 Dec frontend + full-product live e2e test: DONE 3 Dec, report docs/handoff/E2E_TEST_REPORT.md, fixes WP-E1..E5; WP-E6..E13 built 3 Dec, pushed to Hamthan_Dev 80649ef* (`frontend-e2e-test-plan.md`)

**Done 3 Dec 2026 (00:30 IST).** Report: `docs/handoff/E2E_TEST_REPORT.md` (for testers + frontend devs); evidence
JSON in `live-test/results/e2e/` (screenshots git-ignored, local only); scripts `live-test/scripts/e2e/`.

- Backend fixes made, via the change plan (`docs/V1_CHANGE_PLAN.md` "2 Dec end-to-end test fixes"): WP-E1 CMS
  draft conflict, WP-E2 website AI 503 (Claude thinking-block `drop_block` + step limit + hand-over), WP-E3 KB
  indexing without vectors (`agents_0009`), WP-E4 CRM price tiers, WP-E5 dashboard "waiting for me".
- **Built 3 Dec:** WP-E6 … WP-E13 (commits `cc6cfac` code, `80649ef` docs; pushed to `origin/Hamthan_Dev`); 1,545
  tests, 0 failures; not yet re-checked live (Hamthan's own Postman run). WP-E13 = #138 staff final quote.
- Decided 3 Dec by Hamthan: CRM-09/#138 (staff alerted, may make the final quote, worst case only), CRM-21 (no
  change). Still a question for Arifa: WEB-04 ("can supply" wording vs #91). Next: Telegram negotiation scenarios.

**Commits (user chose 3 Dec):** two commits on local `Hamthan-Dev`: `7592d84` (the other session's 1 Dec work
WP-D1…D16) and `837fb6e` (the e2e test + fixes); pushed as a fast-forward to `origin/Hamthan_Dev`;
`origin/Hamthan-Dev` left at `02e4145`.

**Test-stack lessons:** DB tests must run in the Linux runner (`live-test/scripts/pytest_in_linux.sh` with
`KX_TEST_ADMIN_DSN=…@kx-verify-pg:5432`), one package per run; C: filled up mid-test (Docker vhdx ~79 GB) and
crashed the website dev server; RAM ~1 GB, so one browser at a time; the account's 5-hour limit cut a workflow
twice. See [[live-test-harness]], [[workflow-usage-limit]], [[postman-local-mode]].

**4 Dec re-clone:** `frontend/` is now `CRM` (branch Nishath, :3100), `CMS` (Nishath, :3300), `Website` (rizwan,
:3000); `live-test/FRONTEND_SETUP.md` still names the old lowercase clones. `.env.local` values = FRONTEND_SETUP §2,
except `NEXT_PUBLIC_MEDIA_URL=http://localhost:39500/kx-live` (Node on Windows can't resolve the old host). With the
`kxuser` stack up, free RAM is ~0.5–1.7 GB: three `npm ci` at once all crashed out of memory; run them **one at a
time**. The user wants each dev server in its own visible PowerShell window.

---

## 9. Milestone updates (2 Dec)

*User wants a short update after every finished piece of work (milestone style) plus % pending; long silent tool runs feel like being stuck* (`milestone-updates.md`)

Give a short milestone update (what finished, what's next, % pending) after each piece of work, and never run long
silent commands without saying so first. On 2 Dec the user interrupted a multi-minute live-test script with "it feels
like you are stuck, loading for a long time".

**Why:** the user follows progress live and reads silence as a hang; they repeatedly ask "what is pending, out of 100%".
**How to apply:** before a run longer than ~1 minute, say what it is and how long it takes, run it in the background,
post one line per finished step; keep a running pending list with percentages. Related: [[answer-questions-dont-edit]].

---

## 10. All open questions answered (1 Dec)

*1 Dec 2026: Hamthan answered every open question; decisions in OPEN_QUESTIONS part 3, SRS updated, code plan WP-D1..D16; don't re-ask* (`decisions-1dec-all-answered.md`)

On 1 Dec 2026 Hamthan answered every OPEN_QUESTIONS row (#2–#110) plus new decisions #113 (never silent), #114
(pieces/cartons), #115 (one deal per product, several deals per buyer), #116 (Telegram = v1 buyer channel, added to
server plan v2 §2). Written into `docs/OPEN_QUESTIONS.md` part 3 with "Code to change (not done yet)"; SRS updated
with his one-time permission (*(updated 1 Dec)*, Arifa approval = #119); code plan `docs/V1_CHANGE_PLAN.md`
WP-D1…WP-D16 / D62–D77. **No code changed yet.** Still open (for Arifa only): #110 a/c/d (ERP links, warnings raised) and #122
(working-hours clock of the below-minimum ladder). #117 and #118 were decided the same evening (see below).

Key choices from the follow-up questions: follow-ups days 2/5/10/17/24 fixed in code (no env/CRM setting), 2-in-7
cap stays; buyer reply cancels pending, then new quote's sequence or (buyer keeps old quote) a fresh one — see evening; expiry loop switch per deal;
READY_TO_CLOSE = takeover of buyer's channel; AI judges ladder steps 2–3; below-min 0 both / 30 salesperson preferred
channel / 60 call / 120 manager; qualification basic (product + 1 channel → manual quote) vs full (auto quote),
country/city/company optional; AED reference line once under the total; brand on quote line only; Hindi stop words
removed (EN + AR only).

Cross-check answers (1 Dec evening, after 3 independent doc reviews): #98 buyer keeps old quote + goes quiet → fresh
2/5/10/17/24 from their last message; #73 nothing deleted OR anonymised (§22 business rules + CRM `run_retention` off);
#7 advance amount optional v1, required v2; #101 ladder in working hours (Arifa to confirm = #122), a declined special
price is told by the salesperson, AI keeps buyer engaged, never says "rejected" (AI handles decline in v2); #100 expired
quote's follow-ups cancelled, quote kept as AI context; contact name REQUIRED; container+lid may share a deal (optional);
follow-up themes + knowledge-gap task kept; #117 decided (catalogue model numbers never a capacity claim); #118 decided
(stop read by meaning: all channels or one channel; no nudges after opt-out; anon → stop nudges if meant; one-channel
stop conflicts with §8.1 → Arifa approval). He was irritated by many questions ("countless doubts").

2 Dec (second whole-repo cross-check): only the manager or MD declines a special price (salesperson proposes, counters,
takes over); a declined change request is told by the AI with the salesperson's reason while it keeps the buyer
interested (history, quality, related product) = OPEN_QUESTIONS #123; pausing the AI = a takeover (one channel or all,
12 h fallback). Open for Arifa: #110, #122, plus #119 approvals (incl. the #118 one-channel stop).
2 Dec evening: one fresh follow-up sequence per quote then salesperson only; expiry checks catalogue price (changed →
re-quote + approval ladder; unchanged → same quote continues; price change mid-validity → manager one-click re-price
+ resend); website chat cannot be taken over; 12 h fallback = working hours; verified channel qualifies, name NOT
required (reverses morning); AI never jumps to minimum, monitored; holding line "as soon as possible"; #124 deletion
request → opt-out + manager deletes; Telegram buyer gives phone or email; #125 quote shows date + "prices valid on that
date" + team mobile; bank details stay on quote. Still for Hamthan: #126 other-brand no price row, #127 WhatsApp cost,
#128 READY_TO_CLOSE idle reminder.

**Why:** the user was annoyed when re-asked things already answered ("everything I have mentioned ... very clearly").
**How to apply:** read OPEN_QUESTIONS part 3 before asking; ask only contradictions or true gaps. Implement per
WP-D order when told to build. Related: [[decision-ai-pause-never-silent]], [[decision-92-erp-website-links]],
[[decision-91-stock-words]], [[answer-questions-dont-edit]], [[live-test-harness]].

---

## 11. Workflow usage limit (2 + 16 Dec)

*Big multi-agent workflows hit the account's 5-hour usage limit on 2 Dec and stalled all work; keep delegation small; 16 Dec again: 14 agents used the 5-hour budget in ~20 min, Hamthan then chose a SINGLE session* (`workflow-usage-limit.md`)

On 2 Dec a 9-agent Telegram build workflow used about 1M subagent tokens in 20 minutes and hit the account's
5-hour usage limit; every agent died mid-edit (half-written files left on disk) and a second, read-only design
workflow failed at once. Work stopped until the reset (1:30 pm IST), which the user experienced as "stuck".

**Why:** the user's plan has a 5-hour usage cap shared by the main session and all subagents; the user reads any
stall as being stuck (see [[milestone-updates]]).
**How to apply:** do critical-path work directly in the main session; if delegating, use one to three agents
with narrow scopes, never fan-outs of eight or more. After any interrupted agent, check the files it touched
(lint, mypy, tests) before building on them.

**16 Dec again:** a docs sweep + an 11-unit build ran 14 agents at once and used the whole 5-hour budget in about 20 minutes (every agent failed with "You've hit your 5-hour limit"). After trying 4, 6 and 3 agents, Hamthan said: no agents, continue in a single session. Do not start agents or workflows unless he asks again.

---

## 12. Postman Local Mode YAML (3 Dec)

*The user's Postman app (Local Mode) writes YAML copies into docs/handoff/postman/; user keeps them, git-ignored; the generated .json files stay the originals* (`postman-local-mode.md`)

On 2 Dec the user's Postman desktop app (Local Mode, workspace "arifa pack") converted `docs/handoff/postman/*.json`
to v3 YAML (deleted the JSON once, wrote `.postman/` and `postman/collections/…`).

Decided 3 Dec (user):
- keep the YAML folders for their Postman app, but out of git: `.gitignore` has `docs/handoff/postman/.postman/` and
  `docs/handoff/postman/postman/`;
- the `.json` files from `make handoff` stay the originals (Newman, testers' Import and CI need JSON).

**Why:** Local Mode only reads v3 YAML and edits the folder in place; Newman cannot run YAML.
**How to apply:** after `make handoff`, check the 8 `.json` files still exist; never commit the YAML; if the JSON
files vanish again, regenerate them and restore the hand-made `Kairox-CRM-quickstart` from git. A first copy of the
YAML sits in `F:\postman-arifa-local`. Related: [[frontend-e2e-test-plan]].

---

## 13. User runs his own stack (3 Dec)

*Hamthan runs the backend from scratch himself (kxuser stack, F:\\kairox-user clone) and tests with Postman by hand; every command must be explained; one stack at a time* (`user-runs-own-stack.md`)

Hamthan wants to type every command himself to run the app from scratch and test it with Postman by hand, with
each command explained side by side ("I want to run the application from scratch myself, each and every
command"). He tests separately from Claude; if both stacks cannot run at once, Claude finishes first, then he goes.

**Why:** he is the tester and owner of the run; a stack Claude starts for him hides how it works, and two stacks
on the same ports clash.

**How to apply:**
- His runbook is `live-test/RUN_FROM_SCRATCH.md` (PowerShell tables: command | what it does). Keep it current
  whenever an endpoint, command or set-up step changes, and point him at the exact Postman folder and request names.
- His stack: compose project `kxuser`, from his own clone `F:\kairox-user` (branch `Hamthan_Dev`; 3 Dec: a clone,
  because Claude keeps editing the Desktop repo); he pulls and rebuilds `kxlive/app:local` after each push. Claude
  never builds that image name while he tests. Claude's stack is `kxlive`; RAM allows one Kairox stack at a time.
  Same ports (API 38000): only one runs at a time. Stop `kxlive` before he starts; never touch `kxuser`.
- DB tests in the Linux runner (`kx-verify-pg`) do not clash with his stack (no published ports), so they can run
  while he tests.
- He expects to start only after Claude has pushed everything: say clearly when it is pushed and what to pull.
- 3 Dec: he also runs the backend from a Windows terminal (`uv run kx migrate|api|worker --pool solo`) from a
  second clone `F:\arifaPack\Backend` (compose project `backend`; he had hand-edited Postgres to `54321:54321`).
  Since WP-E24 `kx` reads `./.env` itself and uses a Windows-safe event loop; `KX_DEV_PG_PORT` sets the host port.
  Steps in RUN_FROM_SCRATCH.md §9.
- 3-4 Dec: at his request every Kairox + SigNoz container and image was deleted (data volumes kept, build cache
  kept) so he rebuilds everything himself (RUN_FROM_SCRATCH §1-§2, project `kxuser`). Claude's `kxlive` stack is
  gone too: rebuild `kxlive/app:local` before any live test of Claude's. He finds staff sign-in + Postman hard:
  §5-§6 explain no sign-up, the three-round first sign-in, variables, role per folder, errors.
- See [[live-test-harness]], [[frontend-e2e-test-plan]], [[milestone-updates]].

---

## 14. Telegram live test (3 Dec)

*Real-Telegram test (3 Dec) - Hamthan = salesperson, colleague = buyer on @ArifaPackbot; part 1 done live, full flow verified with a scripted buyer, colleague's re-test pending* (`telegram-live-test-roles.md`)

Hamthan asked (2-3 Dec) for a live test inside the real Telegram app, including negotiation. Roles (3 Dec):
**Hamthan = the salesperson** (Claude acts for him through the CRM API with real MFA: approvals, special price),
**a colleague = a typical buyer** writing to **@ArifaPackbot** from his own Telegram. `.env` names their numbers
`LIVE_SALESPERSON_PHONE` / `LIVE_BUYER_PHONE` (never print them).

Status 3 Dec evening: part 1 ran live with the colleague (deal D-2026-00022, 6 defects); the whole flow (range,
foil, quote, ladder, special price via manager, accept, final quote, READY_TO_CLOSE, /stop) then passed with
the scripted buyer (`live-test/scripts/telegram_sim_buyer.py`, stack on the fake Bot API, real Claude) after
WP-E23 fixes. Still open: the colleague's re-test on the real bot (report part 3,
`live-test/TELEGRAM_LIVE_TEST_3DEC.md`). Helpers: `telegram_live_3dec.py status|inbox|approve [user]|special
<price>|watch`; `telegram_forward.py` must run; Git Bash needs `MSYS_NO_PATHCONV=1` to send "/stop".

**Why:** he judged the AI's answers unclear ("couldn't find a match for the general word packaging") and wants
prompt, tools, workflow and backend verified end to end, not only unit tests. **How to apply:** after any prompt or
tool change, run the scripted buyer through the real webhook and read every reply before calling it done; then
switch back to the real bot (`telegram.yml`) and restart the forwarder. See [[user-runs-own-stack]],
[[decisions-3dec]].

---

## 15. Data folder + loader (4 Dec, safe 17 Dec)

*data/ folder + data/load_data.ps1: CMS content, AI site map/KB, ERP, TEST prices, test channels; committed safe 17 Dec (#259): no cost columns, made-up prices, no real address* (`data-folder-4dec.md`)

4 Dec 2026: the website chat could not move pages because the kxuser stack's CMS was empty (fresh DB, `kx content
import-site` never run), so the AI site map was empty and every action was dropped ("unknown family"). Built
`data/` (README, `load_data.ps1`, `build/build_data.py`, `loaders/load_prices.py`) and loaded it into kxuser:
128 CMS docs, 223 KB docs, 320 ERP items, 105 quotable, 3 channels, 32 templates. Chat actions verified working.

User's choices (4 Dec): **TEST prices** for every for-sale item from the ERP cost (x1.30/x1.15, 10+ packs
x1.22/x1.10), never Arifa's real prices; **test channel stand-ins** (same as e2e_seed_channels.sql).

**Why it matters / how to apply:**
- On a fresh stack, point the user at `data\load_data.ps1` (also in RUN_FROM_SCRATCH §4).
- The api container's rootfs is read-only: `docker cp` fails; the loader streams a tar into /tmp via `cmd /c`
  (PowerShell 5.1 corrupts piped bytes).
- Only `add_tier` makes an item quotable; the bulk price-list import does not.
- **17 Dec (#259, commit 37a93c4):** `data/` is committed. `build_data.py` writes the ERP list WITHOUT CostPrice/CostValue (checked with the CRM's parser, fails closed) and made-up test prices (price points per unit by a hash of the PartNo stem; 650ML pinned to list 0.1127 / min 0.1016 for 5,000+ pcs because live_scenarios.py uses them); channels.json has `{sales_email}` (loader fills it from KX_AUTO_SES__FROM_ADDRESS or -SalesEmail); the loader runs in pwsh on macOS/Linux too; .gitignore re-includes data/build/. The 4 Dec cost-derived prices are gone.
- See [[frontend-e2e-test-plan]], [[user-runs-own-stack]].

## 16. 3 Dec decisions (#126-#147)

*Hamthan's 3 Dec answers (#126-#147) - quote expiry rule A, a stop counts only where said, website chat never stopped, deletion deletes, Telegram first; built as WP-E14..E22* (`decisions-3dec.md`)

Decided by Hamthan on 3 Dec 2026 (recorded in OPEN_QUESTIONS part 3; built as WP-E14..E22 in V1_CHANGE_PLAN):

- **Quote expiry "rule A" (#129-#131, confirmed by a direct question):** a list-price quote has NO end date; it
  expires only when the CRM price of one of its products changes (rise or drop) and the updated quote is re-sent.
  Negotiated / special-price quotes expire after 7 days and are never re-priced in one click. The PDF's "prices
  valid on <date>, check with our team" line covers old quotes. SRS §16/§24 still say 7 days (needs his permission).
- **Stops (#140 + #147):** a stop counts ONLY on the channel it is said on (WhatsApp STOP -> WhatsApp, e-mail
  unsubscribe -> e-mail, Telegram /stop -> Telegram, call -> calls). Nothing is stopped from another channel or
  from the website; the website chat is NEVER stopped. A data-deletion request still stops everything. Replaces
  SRS §8.1 "all channels" and #118 (SRS text needs his permission + Arifa approval #119).
- #126 every product must have a price, else warn the manager; #128 remind the salesperson at READY_TO_CLOSE
  (2 working days, manager at 4); #132 a deletion request deletes the buyer's data incl. files; #133 nameless
  greeting = plain "Hello"; #139 Telegram sends WhatsApp wording as plain text; #141 SigNoz silence alert;
  #142 comment out unused switches now, delete before go-live; #127 Telegram first, WhatsApp cost later;
  #136 go-live blockers decided by Claude (GO_LIVE_CHECKLIST top).
- He wants live tests on the real platforms (real Telegram with a colleague as buyer, real Gmail), Telegram first.
- Built and pushed 3 Dec: `185cbdb` (code, 1,558 tests 0 failures) + `97d0a15` (docs) on origin/Hamthan_Dev.
  The SRS text (§8.1, §16, §24 …) was updated the same evening with his one-time permission (lines marked
  *(updated 3 Dec)*, ⚠ Arifa must approve). Then the live Telegram test → WP-E23 (12 AI/CRM defects, incl. a
  Telegram buyer's quote routed to WhatsApp) and WP-E24 (`kx` reads .env; Windows loop). Still open: #144, #145,
  and the new #148-#151; the colleague's re-test on the real bot.

**Why:** his business decisions; the SRS text still says the old rules. **How to apply:** don't re-ask these; when
touching quotes or opt-outs follow these rules; ask before editing the SRS. See [[decisions-1dec-all-answered]],
[[telegram-live-test-roles]].

---

## 17. State changes need preconditions (4 Dec)

*Every state change (stage, status, payment, order) must check its SRS precondition from the DB; never write a test that asserts a move passes with no facts (WP-E28, 4 Dec)* (`state-changes-need-preconditions.md`)

Hamthan spent 3 days of CRM testing finding that the stage button moved a deal with no product, contact or quote
NEW → QUALIFIED → QUOTATION → NEGOTIATION (all 200). He was angry: "this kind of backend mistake should and must not
happen ever again". Root cause: `check_transition` only checked the stage map, and `test_happy_path_is_allowed`
asserted every move passes with no facts, so the test locked the hole in. Fixed in WP-E28 (`rules.STAGE_GATES`,
`StageFacts` fail-closed, `next_stages`); the same audit found 6 more state changes without their SRS check.

**Why:** the SRS gives each state a proof (§5 stage rules, §7A.1, §8, §13.4, §15); a generic "move" endpoint that
skips it lets staff (and the AI) put records in states they have not earned, and the frontend can't save us.

**How to apply:**
- For any endpoint that changes a stage/status/flag: name the SRS precondition, read it from the database inside
  the service (never trust the caller), fail closed, and give a 422 `reason` code the screen can switch on.
- Tests must prove the refusal (no facts → refused) as well as the happy path; add a meta-test when there's a table
  (every stage has a gate). Never write a happy-path test that passes with "nothing proven".
- After a fix, sweep the sibling endpoints for the same kind of hole before saying done.
- Related: [[frontend-e2e-test-plan]], [[milestone-updates]].

---

## 18. Bug_Fix_1 run (4-5 Dec)

*4 Dec night run - Bug_Fix_1 branch, frontend repos, live test limits, soft delete + deleted-items view, Telegram deep link* (`bugfix1-4dec-decisions.md`)

Decisions Hamthan gave on 4 Dec 2026 (23:13) before an overnight autonomous run:

- Backend work goes on branch **Bug_Fix_1** (pushed), never Hamthan_Dev. Frontend fixes (optional) go on branch **hamthan_fixed_bugs** in the frontend repos.
- Frontend repos: github.com/Arifaa-Pack/CRM, /CMS, /Website (branch VERCEL_VERSION1); local copy in `frontend/` inside the backend repo.
- Live test: run from the Desktop repo with its .env; real email/Telegram only to the test contacts in `data/` (Claude plays the buyer). Never message real Arifa buyers.
- Delete = **soft delete** everywhere, with audit; manager and MD see a "deleted items" view in CRM and CMS (what, who, when, how) and can restore. Only one MD, MD can never be deleted. Manager has near-MD access.
- Telegram from website: website AI gives a t.me/<bot>?start=<token> deep link; tapping it joins the Telegram chat to the same contact and conversation context (bots can't message a phone number first).
- Quantity is talked in the product's ERP unit (column D of docs/arifa-actual-current-stock.xlsx: PCS, 1*1000, KG...); cartons come in only at the shipping/packing step: AI suggests a carton count, buyer confirms or customises (e.g. 100 pcs/carton).
- Doubts go to OPEN_QUESTIONS for later; he answers after 11:00 the next day.

**Why:** he is asleep during the run and wants the work done without stopping.
**How to apply:** follow these without re-asking; see [[decisions-3dec]], [[decision-92-erp-website-links]], [[workflow-usage-limit]].

**Status 5 Dec (night run done):** WP-F1..F11 built, tested and pushed to `origin/Bug_Fix_1` (16 commits from
3be639d; last c42938c). Questions for him: OPEN_QUESTIONS #158-#173. Frontend to-do: docs/handoff/BUGFIX1_FRONTEND_CHANGES.md
(frontend: CRM ef0a560 and Website b586aa9 pushed on hamthan_fixed_bugs; the rest in the hand-off). SRS lines *(updated 5 Dec)*. Live harness:
live-test/scripts/bugfix1_live.py + staff_reset.py (kxlive, image kxlive/app:bugfix1; kxlive stopped after the run).

---

## 19. Debug logging (8-9 Dec)

*Debug_Logs branch (8-9 Dec) - step-by-step logging WP-G1..G7, kx debug deal, debug.yml; decisions and what is still pending* (`debug-logging-8dec.md`)

Hamthan could not see why an email negotiation froze (SigNoz showed only request spans). Decided 8 Dec: docker logs **and** a local SigNoz; buyer texts / AI answers in logs only in local debug mode (KX_LOG_CONTENT, masked, 2,000 chars, production refuses); `kx debug deal` command; new branch `Debug_Logs` from `Bug_Fix_1`.

Built 8-9 Dec, 9 commits WP-G1..G7 (2cde358..2bdbe02), not pushed: one log line per business step, ids bound per request/job (bind_ids / bound_ids / ids_of), `kx debug deal <id|number> [--texts]` + `kx debug recent`, `live-test/compose/debug.yml`, `live-test/signoz/start.ps1`, `live-test/scripts/capture_logs.ps1`, how-to `live-test/DEBUGGING.md`.

**Why:** a freeze must be explainable from one deal id. **How to apply:** new code logs `<area>.<what>` at INFO per step, texts only via `content()`, state only via `safe_fields()`; never log prices/cost/min/ladder.

9 Dec WP-G8 (1168c1b): Hamthan's rule "no restriction in local tests; on the server only secrets hidden" -> KX_LOG_MASK=false / KX_LOG_LOCALS / full state with KX_LOG_CONTENT (all prod-refused, on in debug.yml); library records in the same format; error messages always in the line; capture_logs writes _errors.log.

9 Dec evening, server plan WP-G9..G15 built (21842fd..b245d6d, not pushed): Hamthan decided the SERVER shows the same as local (texts, unmasked, locals), only secrets hidden (scrubber always on; KX_LOG_SQL still refused), INFO + runtime DEBUG window (`kx log debug`, /v1/admin/logging/debug, max 4 h), where=/raised_at=/user_id on lines, SigNoz logs 30 d, SRS §22 changed with his one-time permission (OQ #174). He also asked that Phoenix show every AI detail: done as WP-G15 (turn trace with memory, router, LLM chat messages, tools, retriever, guards, errors+where). Collector transform not yet run on a real SigNoz (Docker off).

Pending at the end of 9 Dec: the DB tests (incl. tests/db/test_debug_story_db.py) need Docker Desktop for the Linux runner ([[live-test-harness]]); push and merge only when Hamthan asks. Found: structlog JSON tracebacks carried frame locals (fixed in WP-G3).

10 Dec WP-G16 (e2aacba, not pushed), after Hamthan's live login check in his local SigNoz (F:\kx-signoz\v129; its admin account was made by Claude on 16 Nov): the SigNoz body is now the whole docker-style line (event name also in attribute `event`, so saved views filter `event = '...'`, not `body = '...'`); every 4xx is WARNING, 5xx ERROR (he wants a 401 to stand out); the phone mask no longer cuts trace/span/request/job ids; route keeps /v1 (`route_of`). His kxuser stack runs from the Desktop repo (live.yml + frontends.yml + telegram.yml). Worker start-up lines every ~4 min are Celery's worker_max_tasks_per_child=200 recycling, not crashes.

10 Dec WP-G17 (c99e3c1, not pushed): Hamthan wants every error to say WHY and HOW TO FIX, for the entire codebase and every endpoint. Built as kx.core.causes (FIXES catalogue + explain(exc) for crashes); DomainError takes log-only cause=/fix=; the problem handler, every exception line (ours + libraries), vendor.http (+vendor_said=), llm.error, failed jobs' last_error, Phoenix kx.error.cause/fix all carry it. New code must follow the CLAUDE.md rule "Errors say why". DB tests not yet run (Docker was off); his kxuser image not rebuilt with G17.

---

## 20. Website chat quality (15 Dec)

*15 Dec website chat fixes WP-H1..H6 (channel-first rule, always a follow-up question, proxy Gemini fix, email speed); committed 16 Dec (0f08664, 1cfb2d3, local; push at the end); #175 decided* (`website-chat-quality-15dec.md`)

15 Dec: Hamthan's live website tests (live.yml; later also the root docker-compose.yml stack) showed "Let me check with our sales team." loops, hold lines on "send me the quotation", contact promised before a channel, no page moves, visitors sent to the contact card after typing details in chat, slow email.

Rules he set (apply to all future AI-chat work):
- Never promise "our team will contact / send it on X" before the visitor has chosen WhatsApp / email / Telegram (ask it once, after product + quantity). An address typed is not a choice.
- Every AI reply ends with one relevant follow-up question; never stop on a fixed line.
- Nothing silent in logs: every issue / action / in-progress step and error with detail (cause= / fix=) in SigNoz and Phoenix.
- Email send / receive must be as fast as possible.

**Why:** visitors left with no answer and no next step; he debugs only from SigNoz / Phoenix.
**How to apply:** built as WP-H1..H6 (docs/V1_CHANGE_PLAN.md "15 Dec", V1_PROGRESS); committed locally on 16 Dec (0f08664 code, 1cfb2d3 live-test tools; push to Debug_Logs at the very end). Root cause of the "Let me check" loops was the test proxy (live-test/scripts/llm_proxy.py): Groq free-tier 429 + Gemini 400 "missing thought_signature". OPEN_QUESTIONS #175 (visitor phone + email on two different contacts → no quotation channel, D-4) awaits his decision. Replay script used: scratchpad webchat_replay.py (not in repo). Related: [[decision-ai-pause-never-silent]], [[debug-logging-8dec]], [[live-test-harness]].

---

## 21. Contact capture by chat text only (15 Dec)

*15 Dec rule from Hamthan: contact details only by plain chat text on every channel (no card/form/ticks), never ask again; summary check ✓✓; pipeline by buyer; OQ #175-#188 + #295-#300 all decided 15-16 Dec; built in WP-H8 (steps 6-7 of the single-session plan)* (`contact-capture-conversational.md`)

Contact details (name, phone, email, company, channel) are captured like ChatGPT / Claude / Gemini: the AI asks in
plain words, the buyer types them in the normal message box, the system reads them from the message. On every
channel (website, WhatsApp, Telegram, email): no contact card, no form, no "ticks", no "fill the enquiry form",
no sending the buyer to a page to type them. Once a detail is given it is never asked again (no loop). Extraction
must be reliable for every contact detail, not only email.

Decided 15 Dec (OPEN_QUESTIONS part 3, #175-#180, planned as WP-H8): consent from the buyer's typed words (D59,
Arifa must approve); #175 option (b) but first tell the visitor the detail is already registered (never whose) and
let them check; same phone + different email after confirming → new buyer + new deal; one short "Just to confirm,
is X your email?" only when in doubt; enquiry desk page kept but the AI never sends anyone there; after gathering
everything the AI shows a summary in chat and the buyer confirms ("double tick like WhatsApp" = confirmed by the
buyer, shown ✓✓ in the CRM; he said it's a cross-check in words, not a button); CRM pipeline shows the buyer card
first with their deals inside; anonymous visitor deals move under the buyer once identified.
Decided 16 Dec (part 3; #181-#188, #295-#300, #327; all answered): shared phone storage, returning-visitor ideas (pitched: same-browser key + "continue
the chat" link), second-detail ask, collect order, signature name, small model, does the quote wait for the yes,
"already registered" wording.

**Why:** live website tests (15 Dec): after typing everything in the chat the visitor was told again and again to
share contact details / fill the card; it felt like a broken form loop.
**How to apply:** he said "explain what you understood and what you will update; build only after I approve; ask
as many questions as you want". Returning-visitor recognition: "pitch me, once I approve we do that". Update the
frontend hand-off together with the backend change. Related: [[website-chat-quality-15dec]].

---

## 22. Tester 5 Dec lists (15-16 Dec)

*Fathima's 5 Dec issue PDFs (102 items) checked vs code 15 Dec, all answered 16 Dec (OPEN_QUESTIONS part 3 rows 189-290); nothing closed before the full end-to-end test (#316)* (`tester-5dec-lists-oq.md`)

Fathima Nishath's two 5 Dec PDFs ("ARIFA – Fixed Issues", "ARIFA – Not Fixed Issues", 102 items, not in the repo)
were checked against the Debug_Logs code on 15 Dec (3 read-only agents) and written into docs/OPEN_QUESTIONS.md
part 1.9, rows 189-290 (refs F-n, F-Rn, N-n, N-Rn, K-n; ★ = recommended option). Counts: fixed 21, partly 11, not
fixed 12, not a bug 15, already decided 10, superseded 1 (N-67 by #176), needs decision 18, cannot check 14 (need
WhatsApp Images 1-3, frontend or live server). Raw per-item results: workflow wf_61996f89-c0e journal.

**Why:** Hamthan wants every tester item as a question he answers later.
**How to apply:** when he asks, run the question rounds with AskUserQuestion: max 4 a round, recommended option
first, each question self-contained (row #, ref, one line of context); open with #181-#188 and one batch "close
the 21 fixed after re-test?"; write each answer into the doc right after the round (move to part 3, "Decided <date>
(Hamthan)"), cross-checked with SRS / decisions / code; flag conflicts with the SRS instead of recording silently;
no code changes during the rounds. Afterwards offer a tester-facing status file like
docs/handoff/ARIFA_TICKETS_STATUS.md. Related: [[contact-capture-conversational]], [[bugfix1-4dec-decisions]].

**Status 16 Dec:** all 102 answered in 29 rounds and recorded in part 3 (commit a29812c, local); nothing closes until the whole application passes multi-scenario end-to-end tests (#316). Client questions collected in OPEN_QUESTIONS part 1.10. Still open for Hamthan: 19 older rows from 2-5 Dec (#144 #145 #148-#151 #154 #157 #158 #161 #162 #164 #165 #167-#170 #172 #173).

---

## 23. Build plan + process decisions (16 Dec)

*16 Dec plan: SINGLE session (no agents); ALL steps 0-17 done 17 Dec: Debug_Logs pushed 7e803b1, Hamthan_Fix pushed in CRM/CMS/Website; left: Claude re-run (no credit), #290 SES, #316 full E2E* (`build-plan-16dec.md`)

Hamthan's answers on 16 Dec (after the WP-H1..H7 local commits 0f08664, 1cfb2d3, 6160b60 on Debug_Logs):

1. **SRS:** seventh one-time permission: update the SRS lines the 15-16 Dec decisions change (greeting §6
   step 2, no card + consent from words §6 step 8 / D59, STOP confirm §8.1, win-back after LOST §16, soft
   delete then erase #303, …), each marked *(updated 16 Dec)* + "⚠ Arifa must approve", listed under
   "Changes since 5 Nov"; add the permission to CLAUDE.md's exception list.
2. **Build order:** A (test models) → WP-H9 (AI reads messages, no keywords, chat style) → WP-H8 (contact
   flow) → WP-H10 (voice, clear errors) → live end-to-end test → tester CRM/platform fixes.
3. **Authentic testing:** test the real product exactly as it runs in production: same images and compose,
   only the .env differs, no source change and nothing inserted in the product path (live-test's llm_proxy,
   fakes container and imap_bridge are not authentic). Test helpers may only act from outside like a buyer
   or staff member.
4. **Frontend owners:** website = Rizwan; CRM and CMS = Nishath. Pull the latest code of each frontend repo
   locally, make the frontend changes locally if not too much so Hamthan can test the whole product, and
   write crystal-clear hand-off documents per owner.
5. **Push:** commit and push to Debug_Logs only at the very end. Frontend work goes to a `Hamthan_Fix` branch in the website, CRM and CMS repos (pushed at the end too).
6. He wants the remaining question rounds done now, not left pending.

**How to apply:** follow without re-asking; record product decisions in OPEN_QUESTIONS. Related:
[[contact-capture-conversational]], [[tester-5dec-lists-oq]], [[bugfix1-4dec-decisions]].

**Current plan (16 Dec, after the agent runs, Hamthan's words):** no agents, ONE session. Priority: (1) every .md
document, the hand-off folder, Claude's memory notes + docs/CLAUDE_MEMORY.md and CLAUDE.md; (2) the backend step by
step (V1_CHANGE_PLAN "Steps and hours": 2 AI router → 3 reply style → 4 CRM stages → 5 website → 6 AI contact tools →
7 CRM identity → 8 checkpoint → 9 WP-H10 → 10-13 WP-H12 → 14 checkpoint 2 → 15 hand-off/docs); (3) then the frontend
code (branch Hamthan_Fix in each frontend repo). Word copies (docs/word-documents, the Word architecture guide with
its 16 Dec chapter moved to the front) only when the product is finished. Each step: tests pass, local commit, a
short update with % done. All questions answered up to #330 (OPEN_QUESTIONS part 1 holds only Arifa's items).
Partial unit work from the agent runs is backed up: scratchpad unit_wt3.patch (AI router, 27 files) and
unit_wt5.patch (AI runtime, 4 files); the worktrees .claude/worktrees/wf_37ef68d2-bc2-3 and -5 still hold them.
kxlocal stack and the user's SigNoz are stopped (restart for checkpoints).

**Progress (16 Dec):** step 1 docs `84e9a2e`; step 2 WP-H9a router/deal graph/cover note/Gemini cap `4feb1b1`; step 3 WP-H9b reply style/intro/emoji/closing read/question order/delivery_terms crm_0032 `2a409bc` (contact check #179 moved to step 7); step 4 WP-H9c stage flow, no PAYMENT (crm_0033), badge, separate order `b0ab4a6`; step 5 WP-H9d website: part 1 `8050cb1` (status events, 25 s, Telegram card, family moves, 5 products, errors), part 2 `9642478` (visitor_key hash agents_0011, continue link kx.core.signed + CrmDeps.continue_link, AI greeting without a deal, nudge fixes; WhatsApp summary template = GO_LIVE A13b). Step 6 WP-H8a `0c9d2e5` (ContactOutcome from set_contact, #188 lines, #300 work contact, #241 note, name_from_email_address, wa.me link + link_whatsapp; #148 second channel moved to step 11). Step 7 WP-H8b `dfdab40` (crm_0034 contacts.confirmed_at + contact_check hashes + contact_expired_details; kx.crm.deals.identity; GET /v1/deals/buyers; PATCH contacts phone/email/telegram 409 + POST claim-details; contact check appended by runtime `_with_contact_check`, history keeps only the kinds, FAST CheckAnswer reading; note_probable_buyer; check needs name + country + phone OR email: flagged 'to confirm' for Hamthan in OQ #179). Step 8 checkpoint 1 `e8174a4`: kxlocal rebuilt from the Desktop repo (Claude runs kxlocal; no other stack was up), live-test/scripts/checkpoint1_website.py 13/13; fixes: check reading runs beside the answer, 'order confirmed' base rule. Open for Hamthan: latency (SMART price re-check on any digit 4-6 s, many tool rounds; turns 9-17 s), '20 units' wording vs #92, mail #290 needs his test addresses. ~23 h of ~59 h (39%). Step 9 WP-H10 `18e3999` (voice: STT fallback gets the VAD #227, pause 1.2 s / local v1-mini turn detector (no new lib) #228, filler + sentences #314; sign-in: auth.* lock-out settings crm_0035 + Retry-After + PC lockouts list, 24 h one-time password + re-issue, TOTP hints, kx md transfer/reset-mfa; clear 422 reason invalid #231/#312). Real calls wait for checkpoint 2 (a person on the call). Full DB suites run from worktree ../kx-step9-test. ~27.5 h of ~59 h (47%). Step 10 WP-H12a `350e02f` (optout.match exact STOP/UNSUBSCRIBE only; webhook passes stop_word, AI asks ai.stop_confirm / ai.delete_confirm and reads the answer (only yes stops; no answer not a stop; old 24 h job stops nothing); deletion: soft delete buyer + deals, erase_after 30 d (crm_0036), nightly reminder + erase in retention.requested_erasures, restore cancels; PUT /v1/admin/kill-switch/channels/{channel}, web_chat gate; manager: kill switch, channel accounts, takeover/handback). ~31 h of ~59 h (53%). Step 11 WP-H12b `cb69015` (quotes/views.py versions_out + approvals_out; tier edit overlap names tier; price-list dry_run preview + 422 price_list_rows + confirm above pricing.big_change_pct 30 (crm_0037); #209 manager only below min; ladder 2 dp (per-piece test ladder now 0.25/0.24/0.23, scenarios 2/3 updated; buyer ask kept as typed); freight line quote_lines.line_type + QuoteEdits.freight + QuoteView.freight; quotes/terms.py clauses_for + texts buyer.quote_terms_* + quote.extra_terms setting; company.yaml mock bank REPLACE; summary plain_spec; pricing refusals name line/cause, kx.core.errors.problem_response keeps the manager notice; #148 tool quote_by_email_too + deals.quote_also_email + QuoteResendRequested.why). Scenario harness world.py allows accepted-round prices. ~35.5 h of ~59 h (60%). Step 12 part 1 `5979d5c` (v2 routes 404 in price_list mode; crm_0038 deletes 4 flags + FLAG_INFO purpose/default; GET /v1/companies/{id}; POST /v1/products via workbook plan + _write_products; GET /v1/deleted/{kind}/{id} details+history; products.erp_raw + Category column + no_category warning + product packing_items; GET /v1/catalogue/imports with file_name). Hamthan's step-8 answers (16 Dec): #179 keep waiting for name+country (phone OR email), #331 AI reads quantities in figures/words from context + clarifies when unclear (build with units), #332 price re-check stays SMART, #290 waits for his SES creds + domain. Decisions now to #332. Step 12 part 2 `1039602` (#282 unit names beside carton names; #284 products.units_per_carton crm_0039, plan_cartons counts units, CartonPlan.units/units_per_carton, AI shipping_cartons(units_per_carton), staff PATCH requirement units_per_carton; #173 unlinked for-sale ERP items -> CMS draft via website_key + link on publish, website_not_in_erp warning; #331 AI rule + "20 units (20,000 pcs)"; fixed "3E+1"). DB: CRM 281, agents+scen 126, auto 130, root 41, CMS 15. ~40 h of ~59 h (68%). Step 13 WP-H12d `c5807d1` (16 Dec; DB: CRM 287, agents+scen 126, auto 133, root 41, CMS 15; non-DB 1,437; ~42.5 h of ~59 h, 72%; next: step 14 checkpoint 2 E2E on a rebuilt kxlocal, ideally in a FRESH session to cut cache-read cost): #273 403; #258 Reader names MD; #257 known_parameters 422 unknown_parameter; #271 texts message; #256 mailer test; #275/#276 CMS 503s; #144 DnsDomainCheck + KX_AUTO_EMAIL_MX_CHECK; #145 Junk folder (MessageReceived.junk, CRM message_in_unverified + alert); #149 staff Telegram link (crm_0040, GET /v1/auth/me/telegram-link) + email alerts for everyone (crm_0043); #279 bodies in access log; #323 English: journal.record -> kx.crm._shared.english.ask emits timeline.message_recorded.v1 -> AgentService.write_english (FAST, staff_english.py) -> CrmGateway.save_english -> timeline_events.summary_en (crm_0041), TimelineOut.summary_en, inbox title_en; #232 win-back: kx.crm.deals.winback (daily crm.winback 09:13 Dubai, task kind winback, deal.winback_due.v1 -> AgentService.write_winback via _written_line -> CrmGateway.save_winback; GET/POST /v1/deals/{id}/winback; template `winback`; settings winback.enabled/template crm_0042); #330 FollowUpWriter (kx.core.contracts) = AgentService.followup_line, FollowUps(writer=agent_service) for followup_d10, fallback text buyer.followup_reason; outbound template_values trims params to placeholders. Non-DB 1,437 passed. Hamthan answered the step-8 questions (16 Dec): #179 keep waiting, #331, #332 SMART, #290 waits for SES creds + domain. Test helpers that qualify deals need needed_by (FULL needs the date since #319). DB tests: Linux runner, test Postgres container kx-h-testpg on the default bridge (172.17.0.2), KX_TEST_NET=bridge; run each package in its own session (CRM tests import from `conftest`). Hand-off: FRONTEND_CHANGES_16DEC.md + ARIFA_TICKETS_STATUS 5 Dec section (scratchpad tickets_5dec.py regenerates it). `kx map --write` uses code defaults (relay 2 s, mail 10 s since WP-H6); regenerate and commit with wiring changes. Ultracode shows as on, but Hamthan said single session, no agents (usage limit): keep that.

**Progress (17 Dec):** step 13b `50eb69c` (#333 either sign-in step for everything, #334 one-time passwords by admin/manager/MD any time, #335 delivery asked once). Step 14 checkpoint 2 `2c0ea27` + `61dadc3` (local, not pushed): the SRS §23 scenarios live per model (live-test/scripts/live_scenarios.py s01..s10 + s06b ladder, results git-ignored in live-test/results/live_10_scenarios/run_gemini_pro_pass1 | run_claude_sonnet | run_gemini_pro | run_ladder_live, proofs debug_log_<scenario>_<seq>.png, report docs/AI_TESTED_REPORT.md from ai_report.py + live-test/ai_report_notes.md). 9 product fixes found live (ladder per ERP unit #151, §16 ladder job key per step, #243 offer said in fixed words, printing before a quote saved on the requirement, email dot rule, guard rewrite note, buyer zone from phone/delivery country, run names the answering model, range = families: search before denying). Results: Claude Sonnet 57/58 (s03 last step), Gemini Pro pass 2 54/55 (s10 ran after credit ran out), ladder live 5/5; Claude median reply 7.6 s vs Gemini Pro 16.7 s. **Both AI accounts ran out on 17 Dec 19:46-19:48 UTC** (Gemini "429 quota"; Anthropic "credit balance is too low"): no AI runs until Hamthan tops up. Local .env put back (primary gemini, FAST flash, cap 4); KX_APP_SPEND_PUBLIC_AI_SHARE=1 still set (added 16 Dec). ~80% of ~59 h. Next: step 15 (make handoff, Word docs, CLAUDE.md / CLAUDE_MEMORY re-sync), 16 frontend (GitHub 403 until Hamthan fixes access), 17 push.

**Progress (17 Dec, step 15):** hand-off and docs done, committed locally `46e24ed` (DB agents+scen 128, non-DB 1,450): `make handoff` regenerated (CRM 127 paths,
200 OpenAPI ops; the pack had not been regenerated since step 1); #333/#334 wording fixed in the generators, crm_head,
the email-verify docstring; Postman SAVE_TOKEN now saves token_<role> always + token_<role>_emailcode when amr has
email (N06 had an empty token); CRM_API explains #200-#203; TESTER_HELPER.docx rebuilt (build_tester_guide.js:
overview, stages, roles, 5.4 every sign-in case #261/#263, scenarios S2-S4/S7-S9/S14/S15/S17/S21/S25, section 8 for
the authentic stack); ARIFA_TICKETS_STATUS 5 Dec lists with "State on 17 Dec" (scratchpad tickets_17dec.py; 68
built, 1 still to do = #259 safe data loader: test prices derive from ERP cost x1.10-1.30, Hamthan to decide);
FRONTEND_CHANGES_16DEC 2.14 (step 14 screen items); FRONTEND_GUIDE step 5 no card (+ docx); prompt defect fixed
(WEBSITE_GUIDE named ask_for_contact + card ticks; new test); ARCHITECTURE/CONTRACTS/DATABASE/V1_CHANGE_PLAN/README/
RUN_FROM_SCRATCH (section 10: live scenarios) re-synced; Word guide: the 15-17 Dec chapter updated and moved to the
front (scratchpad arch_17dec.py, python-docx via `uv run --no-project --with python-docx`; Word 2013 COM export
checks it opens: scratchpad docx2pdf.ps1); word-docs builder lists 6 more docs. Flag for Hamthan:
docs/arifa-actual-current-stock.xlsx in git holds CostPrice/CostValue. ~84% of ~60 h. GitHub READ access to Arifaa-Pack/CRM, /CMS, /Website works again (ls-remote, 17 Dec); push still only at step 17.

**Progress (17 Dec, steps 16-17):** step 16 frontend on local branch `Hamthan_Fix` (from CRM/CMS `vercel_version1`,
website `rizwan`; earlier hamthan_fixed_bugs already merged): CRM `c5ca2b2` + docs `edf72d7` (API types, no PAYMENT/WON
advance, Quotation in progress badge, ✓✓, time zone, #333 texts, one-time password, summary_en/title_en, win-back
panel, Telegram alerts, kill switch per channel + manager, v2 rate panels removed), Website `9031e44` (status lines,
40 s greeting, visitor_key, ?continue=, API detail errors, ask_contact ignored + source chat, pre-line), CMS `5a51975`
+ docs `24699a6`. All tsc/eslint/next build OK (website needed `npm ci` + clearing .next for Rizwan's Tailwind).
Backend step 16 docs `f45d53a` (FRONTEND_CHANGES_16DEC.md section 0 = done vs left). Step 17: `git push -u origin
Debug_Logs` → 403 "Permission to Arifaa-Pack/Backend.git denied to muhammadhamthan" (read works). Frontend branches
not pushed (need Hamthan's go-ahead). Don't work around; Hamthan fixes access.

**Progress (17 Dec, step 17, done):** Hamthan fixed GitHub write access and pushed Debug_Logs f45d53a himself; then
everything was finished and pushed: backend `37a93c4` (#259 safe data loader), `8f58814` (pass 3: Gemini Pro on the
pushed build 28/28, fix 9 seen live, script UTF-8 + exact scenario names), `7e803b1` (#180 `products` on deal rows,
#182 timeline `ref_type`/`ref_id`, #199 CMS `GET /v1/cms/deleted/{collection}/{key}`); Debug_Logs = 7e803b1 on GitHub.
Frontend `Hamthan_Fix` pushed (new branches): CRM `585414d` (every section 2 item), CMS `619cdd8`, Website `feb6d3d`.
Claude account still "credit balance is too low" (17 Dec 11:20 UTC): Hamthan will give a new key at the end if asked;
Claude's s03 re-run waits. Done on Hamthan's YES (17 Dec): docs/arifa-actual-current-stock.xlsx out of git on
Debug_Logs (git-ignored, kept on the PC + copy in kairox-platform-v1/arifa-private-files/; still in history and on
older branches: a history purge needs a force push, his call); the two stale `.claude/worktrees` removed (patches in
kairox-platform-v1/agent-worktree-backups-16dec/), `ruff check .` clean again. Still open: GitHub's Dependabot
notice on Backend and Website. Frontend edit helper: scratchpad fe_edit.js keeps each file's
line endings (the repos mix CRLF and LF).

## 24. Parallel-agent attempt 16 Dec (history)

*HISTORY: 16 Dec parallel-agent attempt (14, 4, 6, 3 agents) stopped; now single session; the interface names and migration numbers designed for it still apply* (`parallel-build-16dec.md`)

Hamthan (16 Dec, late) asked to build the code side by side with the docs sweep, up to 15 agents (overrides the
2 Dec "1-3 agents" limit for this run). Base commit 14e81ea (Debug_Logs; dnspython 2.9.2 pinned, Linux test runner
uses kairox/app:local). kxlocal stack and the user's SigNoz were STOPPED to free RAM (16 GB PC): restart them
(`docker start` / `docker compose -p kxlocal ... up -d`) for live tests.

**Workflows:** docs sweep `wf_415114de-ad1` (edits the main working tree's docs, CLAUDE.md, SRS, scripts/handoff_heads,
live-test docs; regenerate after: gen_handoff.py, `kx map --write docs/FEATURE_MAP.md`, word docs with
NODE_PATH=$TEMP/kxword/node_modules + CHROME=chrome.exe). Build `wf_f4df267b-a9a`: 11 units, each in its own git
worktree/branch, then a reviewer fixing in that worktree. Units: crm-stages, crm-identity, ai-router,
ai-runtime-style, ai-tools-contact, website-ux, optout-deletion-rights, crm-records-catalogue-cms,
crm-quotes-pricing, automation-followups, voice-auth-errors.

**Migration ids (all with down_revision = the db's head; chain them at integration):** crm_0032 stages,
crm_0033 identity, crm_0034 deletion, crm_0035 catalogue/records, crm_0036 quotes/pricing, crm_0037 staff
telegram/win-back, crm_0038 sign-in settings; agents_0011 visitor_key, agents_0012 translations; automation_0012
stop confirm, automation_0013 (if any); cms_0004 (if any).

**Fixed interfaces:** ContactPatch.confirmed / .probable_contact_ref, ContactView.confirmed, ContactOutcome
(saved, registered_elsewhere, kept_as_new_buyer, note), no DealStage.PAYMENT, quotation_in_progress on deal DTOs,
requirement delivery_terms collect|deliver, deal extra_quote_channels, kx.core.signed continue_token /
whatsapp_code, SSE "status" event. Duplicate identical definitions from several units: keep one.

**Integration (me):** merge branches in order crm-stages, crm-identity, crm-quotes-pricing,
crm-records-catalogue-cms, optout-deletion-rights, ai-router, ai-runtime-style, ai-tools-contact, website-ux,
automation-followups, voice-auth-errors; resolve shared-file conflicts; re-chain migrations; full ruff, mypy,
lint-imports, unit+spec tests, DB tests via live-test/scripts/pytest_in_linux.sh with its own Postgres; rebuild
image; rerun website_live_api.py; then docs for what was built; push to Debug_Logs only at the very end.
Related: [[build-plan-16dec]].

**STATUS 16 Dec 06:34 IST:** the account hit its 5-hour limit (resets 06:50 IST). Every docs agent failed with the
limit; the build workflow was stopped by me before any builder wrote code (11 worktrees removed, 0 commits).
Partial docs edits stay UNCOMMITTED in the main tree (8 files: SRS, ARCHITECTURE, CLAUDE_MEMORY, GO_LIVE_CHECKLIST,
README, V1_CHANGE_PLAN, V1_PROGRESS, live-test/TEST_REPORT; backup patch scratchpad/docs_partial_16dec.patch):
unverified, never commit them before the verifier runs. Hamthan chose (token use): **4 builders at a time**,
priority order ai-router, ai-runtime-style, crm-stages, website-ux, then ai-tools-contact, crm-identity,
optout-deletion-rights, crm-quotes-pricing, crm-records-catalogue-cms, automation-followups, voice-auth-errors;
**no separate reviewer agents** (I review while merging); the docs agents finish. Restart after 06:50: resume the
docs workflow (resumeFromRunId wf_415114de-ad1, its script path in the workflows/scripts folder) and relaunch the
build script (workflows/scripts/build-16dec-wp-h8-h12-wf_f4df267b-a9a.js) edited to a 4-worker pool without the
review stage. Tokens: 14 parallel sessions burned the 5-hour budget in about 20 minutes; keep agents few.

**Restarted 16 Dec 06:40 IST** (Hamthan: max 4 agents at a time in total, no waiting): ONE combined workflow run `wf_f4d7d6ac-450` (script workflows/scripts/combined-16dec-pool4.js): a 4-worker pool, code units first (ai-router, ai-runtime-style, crm-stages, website-ux, ...), the 4 doc editors resuming from the partial edits, the 2 doc verifiers after their editors. Builders commit in worktrees .claude/worktrees/wf_f4d7d6ac-450-N; then integrate as above.

**16 Dec 06:48 IST:** Hamthan asked for 2 more agents: run wf_f4d7d6ac-450 stopped (7 min in, nothing written), relaunched as `wf_a5f22598-497` with a 6-worker pool (same script file combined-16dec-pool4.js, edited to 6).

**16 Dec 06:58 IST:** Hamthan reduced to 2-3 agents: relaunched as `wf_37ef68d2-bc2`, pool of 3, order: docs:srs+claude, docs:plans+progress, build:ai-router, docs:system, build:ai-runtime-style, docs:handoff, crm-stages, website-ux, verify:srs+plans, ai-tools-contact, crm-identity, verify:system+handoff, optout, quotes, records, automation, voice. Restarts so far lost nothing (no builder had written code).

**Ended 16 Dec 07:28 IST:** Hamthan stopped the agents ("move to single session"). Done by agents: the docs editors
for the SRS + CLAUDE.md, the plans / progress files and the system docs (checked and finished by me in the docs
step). Not done: the hand-off editor, the verifiers, every code unit (the AI router and AI runtime builders left
partial work, see [[build-plan-16dec]]). The fixed interface names and migration numbers above stay the design for
the single-session build (renumber migrations sequentially as each step lands).
