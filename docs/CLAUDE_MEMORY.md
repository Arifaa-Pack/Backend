# Claude memory backup (3 Dec 2026, evening)

Everything Claude Code has saved in its private memory folder for this project, copied here in one file so it
survives a move to a new PC (the memory folder lives outside the repo, under `~/.claude/projects/…/memory/`, and
is lost when that folder is not copied). Refreshed on 3 Dec from the memory as it stands (it replaces the 30 Nov
copy, whose "decisions still to be coded" were all built on 2-3 Dec).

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
11. Workflow usage limit (2 Dec)
12. Postman Local Mode YAML (3 Dec)
13. User runs his own stack (3 Dec)
14. Telegram live test (3 Dec)
15. 3 Dec decisions (#126-#147)

---

## 1. Live-test harness (18 Nov)

*live-test/ stack, report, scripts; network-name clash, Windows test, docker-stdin and Stalwart v1 gotchas* (`live-test-harness.md`)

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

---

## 2. Round-2 decisions 19 Nov

*scope, M6/M7/M8 rules, arch branch layout, tester pack, re-test rules* (`round2-decisions-19nov.md`)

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

*a question or doubt gets an answer only; change code/docs only when asked* (`answer-questions-dont-edit.md`)

When the user asks a question or voices a doubt ("ONE DOUBT HERE IS...", "is X happening?"), answer and explain only. Do not create files, edit code or regenerate docs until they explicitly ask for the change.

**Why:** 19 Nov the user asked why Postman needed a new token every 15 minutes; I built a Postman collection and edited the frontend docs, and they objected: "I AM JUST ASKING THE QUESTION, NO NEED TO EDIT AND UPDATE THE CODE".

**How to apply:** for a question, give the answer plus the options as text and offer to implement ("shall I…?"). Act only on an explicit request (do it, fix it, add it, update it).

---

## 4. Decision #91 stock words (27 Nov)

*buyer never hears stock levels; "made to order" only; built 2 Dec (WP-D12)* (`decision-91-stock-words.md`)

Decided by Hamthan 2026-11-27 and written into `docs/OPEN_QUESTIONS.md` part 3 row #91 (same day). Code NOT changed yet: wait until Hamthan says to build.

The buyer never hears about Arifa's stock (no "limited", no "not enough", no quantity). The backend compares free stock of the exact item (PartNo + Brand + Unit, ARF only until #109) with the buyer's quantity or MOQ in pcs/kg; short = AI says "made to order" and the order goes ahead.

**Why:** a flat 10 in the ERP unit meant 10,000 containers but 15 kg of foil; Arifa won't reveal stock levels.
**How to apply:** the code list is in row #91 itself. Related: [[decision-92-erp-website-links]], [[answer-questions-dont-edit]].

---

## 5. ERP decisions #80/#92/#112 + real stock file (27 Nov)

*PartNo+Brand+Unit key; docs/arifa-actual-current-stock.xlsx; cost manager/MD only; 28 Nov final: talk pcs, quote pcs + cartons; built 2 Dec (WP-D12)* (`decision-92-erp-website-links.md`)

Arifa's real ERP stock file is `docs/arifa-actual-current-stock.xlsx` (AppSoft "Stock Status – Location": PartNo, Item Description, Brand, Unit, Quantity, CostPrice, CostValue; 320 rows). The current import cannot read it (0 rows). My earlier partial `docs/Arifa ERP stock list 27 Nov 2026.xlsx` is the other report (Stock Movement – Category) and is superseded.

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

---

## 6. AI pause never silent (28 Nov)

*FINAL: never silent; special price stops follow-ups only; takeover silences that channel, 12 h fallback; sales/manager/MD resume; change requests same; cross-channel context; built 2 Dec (WP-D4)* (`decision-ai-pause-never-silent.md`)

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

*approved WP-C0…C8, kx-cms separate package, sku=ref, branch/commit rules; user wants to be asked questions* (`website-ai-cms-plan-19nov.md`)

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

*report docs/handoff/E2E_TEST_REPORT.md; fixes WP-E1..E5; WP-E6..E13 built 3 Dec, pushed Hamthan_Dev 80649ef; Linux runner for DB tests* (`frontend-e2e-test-plan.md`)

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

---

## 9. Milestone updates (2 Dec)

*short update after every finished piece + % pending; long silent runs feel stuck* (`milestone-updates.md`)

Give a short milestone update (what finished, what's next, % pending) after each piece of work, and never run long
silent commands without saying so first. On 2 Dec the user interrupted a multi-minute live-test script with "it feels
like you are stuck, loading for a long time".

**Why:** the user follows progress live and reads silence as a hang; they repeatedly ask "what is pending, out of 100%".
**How to apply:** before a run longer than ~1 minute, say what it is and how long it takes, run it in the background,
post one line per finished step; keep a running pending list with percentages. Related: [[answer-questions-dont-edit]].

---

## 10. All open questions answered (1 Dec)

*decisions in OPEN_QUESTIONS part 3, SRS updated, WP-D1..D16 built 2 Dec (commit 7592d84); don't re-ask answered points* (`decisions-1dec-all-answered.md`)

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

## 11. Workflow usage limit (2 Dec)

*9-agent workflow hit the 5-hour cap and stalled everything; work directly, delegate to 1-3 agents max* (`workflow-usage-limit.md`)

On 2 Dec a 9-agent Telegram build workflow used about 1M subagent tokens in 20 minutes and hit the account's
5-hour usage limit; every agent died mid-edit (half-written files left on disk) and a second, read-only design
workflow failed at once. Work stopped until the reset (1:30 pm IST), which the user experienced as "stuck".

**Why:** the user's plan has a 5-hour usage cap shared by the main session and all subagents; the user reads any
stall as being stuck (see [[milestone-updates]]).
**How to apply:** do critical-path work directly in the main session; if delegating, use one to three agents
with narrow scopes, never fan-outs of eight or more. After any interrupted agent, check the files it touched
(lint, mypy, tests) before building on them.

---

## 12. Postman Local Mode YAML (3 Dec)

*user keeps the YAML in docs/handoff/postman, git-ignored; the .json files stay the originals* (`postman-local-mode.md`)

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

*Hamthan runs the backend from scratch himself (kxuser stack, F:\kairox-user clone) and tests with Postman by hand; every command must be explained; one stack at a time* (`user-runs-own-stack.md`)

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

## 15. 3 Dec decisions (#126-#147)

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
