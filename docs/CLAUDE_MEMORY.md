# Claude memory backup (30 Nov 2026)

Everything Claude Code had saved in its private memory folder for this project, copied here in one file so it
survives a move to a new PC (the memory folder lives outside the repo, under `~/.claude/projects/…/memory/`, and
is lost when that folder is not copied).

**On the new PC:** tell Claude "read `docs/CLAUDE_MEMORY.md` and restore it into your memory". It can split it back
into one memory file per section below. Until then, treat this file as standing instructions and decisions.

Contents:

1. How to work with Hamthan (feedback)
2. Decisions still to be coded (27 Nov – 1 Dec): #91 stock words, ERP #80/#92/#112, AI pause never silent, all 1 Dec answers
3. Website AI + CMS plan (19 Nov)
4. Round-2 decisions (19 Nov)
5. Live-test harness and gotchas (18–20 Nov)

---

## 1. How to work with Hamthan

### 1.1 Answer questions; don't edit (19 Nov)

When Hamthan asks a question or raises a doubt ("ONE DOUBT HERE IS…", "is X happening?"), answer and explain only.
Do not create files, edit code or regenerate docs until he explicitly asks for the change.

- **Why:** on 19 Nov he asked why Postman needed a new token every 15 minutes; Claude built a Postman collection
  and edited the frontend docs, and he objected: "I AM JUST ASKING THE QUESTION, NO NEED TO EDIT AND UPDATE THE
  CODE".
- **How to apply:** for a question, give the answer plus the options as text and offer to implement ("shall
  I…?"). Act only on an explicit request (do it, fix it, add it, update it).

### 1.2 Ask, don't guess (19 Nov)

"If you have questions or doubts, ask me, as many as needed." Prefer asking (AskUserQuestion) over guessing on
decisions.

---

## 2. Decisions still to be coded (27 Nov – 1 Dec)

None of these is in the code yet. Wait until Hamthan says to build.

### 2.1 Decision #91: stock words to buyers (27 Nov)

Written into `docs/OPEN_QUESTIONS.md` part 3, row #91 (27 Nov). The code list is in that row.

- The buyer never hears about Arifa's stock: no "limited", no "not enough", no quantity.
- The backend compares the free stock of the exact item (PartNo + Brand + Unit; since #109, 1 Dec: other brands too, offered automatically) with the
  buyer's quantity or MOQ in pcs/kg. If short, the AI says "made to order" and the order goes ahead.
- **Why:** a flat 10 in the ERP unit meant 10,000 containers but 15 kg of foil; Arifa won't reveal stock levels.
- This **supersedes** the 19 Nov wording "stock as words only (in stock / limited / made to order)" in §3:
  "limited" is no longer allowed.

### 2.2 ERP decisions #80 / #92 / #112 and the real stock file (27–28 Nov)

Arifa's real ERP stock file is `docs/arifa-actual-current-stock.xlsx` (AppSoft "Stock Status – Location":
PartNo, Item Description, Brand, Unit, Quantity, CostPrice, CostValue; 320 rows). The current import
(`kx catalogue import-erp`) cannot read it (0 rows). The earlier partial `docs/Arifa ERP stock list 27 Nov
2026.xlsx` is the other report (Stock Movement – Category) and is superseded.

Hamthan's answers 27 Nov, written into `docs/OPEN_QUESTIONS.md` part 3 (#80, #91, #92, #112; #109 and #110 answered 1 Dec, see 2.4;
go-live #111). Each row lists the code to change.

- Key = PartNo + Brand + Unit (PartNo + Brand alone repeats in 8 rows). Odd PartNos (`2`, `838.9`) stay.
- One location; never store or show the location.
- ARF = Arifa's own brand; NJM, NESTO etc. are other companies (sold too: #109 decided 1 Dec, offered automatically, brand on the quote line only).
- 8389 E, LS, R are separate products, all on the website; a plain PartNo `8389` is read as R (to confirm, #110).
- Add 83185, 45 cm cling film, crystal plate 24 cm, plastic rectangular lid, 1500 ml to the website (#111).
- The CRM may hold ERP cost: manager and MD only (#112).
- Manual website links: admin / manager only.
- **28 Nov FINAL (units):** the buyer talks in PIECES (AI chat, website). The quote shows both: quantity in pcs
  rounded up to whole cartons ("50,000 pcs = 100 cartons of 500") and price per pc plus per carton ("AED 0.25 / pc
  (AED 125.00 per carton of 500)"). Inside, one unit (pcs, as SRS §10 and the import already do); the backend
  converts using pieces-per-pack from the ERP Unit text. The #112 cost check = CostPrice per pack ÷ pieces,
  compared with the minimum per pc, done by the backend. The AI never converts. Hamthan writes this into
  OPEN_QUESTIONS himself (with other rows) and shares it: don't add it for him.
- **Why:** the matcher on the real file links 66 of 105 finished rows. Misses: cc vs ML, colour in Brand, retail
  only in PartNo; unlinked items are reported as counts only.

### 2.3 AI pause is never silent (28 Nov, FINAL)

Proposed as OPEN_QUESTIONS #113 (Hamthan writes it in himself). It replaces the SRS "the AI stops replying" lines
(SRS lines ~864, 947, 962), so it needs Arifa's OK. (Superseded: written into the SRS on 1 Dec, see 2.4.)

1. When the AI can't decide (below minimum, special price, change request): the salesperson is alerted; the buyer
   gets "Our sales team is reviewing your special price request. They will get back to you shortly." plus a
   follow-up question. The chat continues normally on every channel for any other question; the AI never decides
   price on that topic.
2. While that request is open, only the scheduled follow-ups (days 2 / 5 / 10 / 17 / 24 since 1 Dec) stop, until the salesperson, manager or
   MD resumes.
3. Salesperson takeover of a channel (e.g. WhatsApp): the AI is quiet on that channel and follow-ups stop, until
   resumed. If the buyer writes on another channel (email, website), the AI answers as usual (any question). If no
   staff member replies within 12 hours on the taken-over channel, the AI replies only to engage (holding line +
   follow-up question), never price.
4. The website is never silent. Opt-out stays fully silent (§8.1), agreed.
5. Resume: salesperson, manager or MD (the code today allows manager / MD only).
6. Change requests follow the special-price rule (confirmed 28 Nov).
7. Cross-channel context: the AI on any channel uses the buyer's conversations from all channels when it needs
   them (only once the visitor is confirmed as that buyer, D-4; never cost, minimum or staff notes). Today history
   is per thread, `DealContext` has deal facts only, and the deal summary is not fed back to the AI.

- **Code today does the opposite:** router `route` → silent on all channels when `ai_enabled` is False; website
  nudges stop; follow-ups are cancelled only on LOST / opt-out / unclear stop.
- **Why:** a dead chat loses the buyer; follow-ups during our own review look wrong.
- **How to apply:** when coding pause / takeover / router / follow-ups, follow this, not the SRS "stops replying"
  lines.

---

### 2.4 1 Dec: every open question answered (FINAL; documents updated, code pending)

Hamthan answered every open question on 1 Dec. The decisions are in `docs/OPEN_QUESTIONS.md` part 3 (each with
"Code to change (not done yet)"), the SRS was updated with his one-time permission (lines marked *(updated 1 Dec)*,
Arifa must approve, #119), and the code work is planned as WP-D1 … WP-D16 (D62–D77) in `docs/V1_CHANGE_PLAN.md`.
Still open: #110 (three ERP links for Arifa) and #122 (working-hours clock of the below-minimum ladder, for Arifa). 2 Dec answers (OPEN_QUESTIONS #98, #100, #103, #113, #9, #101, #116, #124, #125): one fresh follow-up sequence per quote; expiry checks the catalogue price (changed → re-quote, unchanged → same quote; one-click re-price after a price change); the website chat cannot be taken over; the 12-hour fallback counts working hours; a verified channel qualifies without a name; the AI never jumps to the minimum (monitored); holding line "as soon as possible"; a deletion request → opt-out + the manager deletes; a Telegram buyer gives a phone or email; the quote states its date, prices valid that date and the team's mobile. Still to decide (Hamthan): #126–#128. #117 and #118 (defects found live on 1 Dec) were decided the same day. A cross-check of every document against his words (1 Dec, evening) fixed stale lines and settled: #98 fresh 2/5/10/17/24 from the reply when the buyer keeps the old quote; #100 the expired quote's follow-ups cancelled; #101 a decline is told by the salesperson (AI in v2); #7 advance amount optional in v1, required in v2; #73 nothing deleted or anonymised; contact name required (reversed 2 Dec: a verified channel is enough); container + lid may share a deal.
Hamthan does not want to be re-asked what he already answered: read part 3 first, ask only what is unclear or
contradictory. Sections 2.1–2.3 above are included in part 3 (#91, #80/#92/#112/#114, #113).

## 3. Website AI + CMS plan (approved 19 Nov)

Hamthan approved the plan WP-C0…C8 (it was in `~/.claude/plans/pasted-content-id-4672-here-there-pure-swing.md`,
which is also outside the repo): docs/handoff merge, `packages/kx-cms` package, site import, Website API v2 with
context / actions / SSE, agents drive the site + specialists-as-tools, voice data-channel parity, opt-in consent,
hand-off docs.

- The CMS is its OWN package (`kx.cms`, own `cms` DB), never inside kx-crm or kx-agents.
- Backend + hand-off spec only. The website repo (github.com/rizwankairoxaitech/Arifa-Pack, Rizwan) is not edited.
- Products (19 Nov, superseding "sku = ref", because refs repeat in the site catalogue): the website product (`id`
  e.g. ac-8325) is the marketing record; the CRM holds its sellable VARIANTS = ERP items. Arifa's ERP has no codes
  (item = description + unit, e.g. "45 CM ALUMINIUM FOIL" "1*1.400 KG"; ~20 weights per foil item; RETAIL packs).
  CRM code generated from description + unit (`8325-ALUMINIUM-CONTAINER-1X1000-PCS`, hash if > 64 chars).
  *(Note: the ERP key is now PartNo + Brand + Unit, see §2.2.)*
- The ERP import loads ALL categories into the CRM (packing material, raw material, scrap kept but marked not
  sellable, never on the website), keeps unit / measure and closing stock.
- Container + lid = two quote lines.
- The AI on a product explains its variants dynamically; tiers as quantity breaks only, never prices. Stock words:
  see §2.1 (only "made to order" now).
- Branch `feat/website-ai` from `docs/tester-pack`, one local commit per WP, no push. Docker allowed for DB tests /
  the live-test stack.
- Proactive nudges: 20 s on a product / enquiry add / 45 s idle on Contact, max 3 per session, only after the
  visitor engaged. (Superseded by #86, 1 Dec: each kind once a visit, 90 s after the latest message, none during
  voice, none after an opt-out; WP-D14.)

---

## 4. Round-2 decisions (19 Nov)

Apply them; do not re-ask.

- Fix round (before the restructure, on `fix/live-test-defects`): security M2–M8 + L1–L8, D-8, infra M1–M16 (repo
  side), monitoring gaps (Beat telemetry, trace_id on error logs, health check, picklable ChannelError), quote
  email / PDF polish (no "Hi Customer", PDF "To" block, "Re:" subject, AI greeting), merge quick buyer messages (8 s
  wait, WhatsApp AND email; website chat stays one reply per message), code cleanup (~370 lines incl. an additive
  Alembic migration for indexes, CREATE INDEX CONCURRENTLY). TRN: leave placeholder.
- M6: the website may spend at most 30 % of the daily AI budget.
- M7: layered (number-words detector beside price_guard, prompt rule, FAST-model second opinion, all fail closed).
- M8: unverified mail stored + flagged, AI silent, no auto opt-out, no auto-link, alert manager AND salesperson.
- Restructure (Phases 0–2, no behaviour change): two branches, `arch/phase0-tooling` (Phase 0 only, no moves) and
  `arch/slices` (from phase0; one commit per slice, slice named in the message), each slice commit tagged
  `arch-slice/<pkg>-<slice>`.
- Re-test after the restructure: a few (≤ 5) real emails to Hamthan's Gmail are allowed. Any test step stuck
  > 30 min: find where, fix, re-run.
- Tester pack: Word guide + Postman collection + environment files, for a QA tester who knows Postman but not the
  code; targets both a staging server and this PC's live stack (`{{base_url}}` variables); the tester enrols their
  own authenticator (no secrets in the guide); buyer side simulated with signed test webhooks (secret only in the
  environment file).
- Docker RAM: Hamthan adds `.wslconfig` (memory=11GB, swap=4GB) himself; if not, keep the stack lean.

Later on 19 Nov:

- Quote emails continue the buyer's Gmail thread ("Re: <buyer subject>" + In-Reply-To); the test buyer is
  Hamthan. Done in `kx/automation/outbound` (PRICED_KINDS threaded).
- CODEOWNERS: Hamthan (GitHub `muhammadhamthan`) owns the whole backend.
- Arifaa Auto is parked: only one note, `docs/ARIFAA_AUTO_NOTES.md`; do not develop for Auto now.
- The paid Gemini key is in `.env` (`GEMINI_API_KEY`; `KX_APP_GEMINI_API_KEY` set to the same value).
- Office lock files were purged from the history of the 5 pushed branches + 25 tags (force-pushed with lease; main
  untouched). The integration branch then was `docs/tester-pack`.
- Vendor keys (Claude, Meta, Telnyx, SES) and the TRN: Hamthan provides them later.
- Phase 2b ("every feature its own folder"): done and pushed. Every kx.automation / kx.agents feature has a folder;
  public surfaces `kx/automation/__init__.py` and `kx/agents/__init__.py`; 12 import-linter contracts; 49
  arch-slice tags. `docs/tester-pack` takes `arch/slices` by MERGE (a rebase would need a force-push, not
  authorised).
- Phase 2c ("move the tests to new paths and remove the old shims"): done and pushed (arch/slices 2423c3e,
  docs/tester-pack merge 0e3a79f). No old import path exists any more; import a feature from its own module (e.g.
  `kx.crm.quotes.service`). The 4 `__module__ = "kx.crm.api.<x>"` lines in CRM routers are OpenAPI name pins, not
  shims: keep them. Lesson: the Windows test run skips DB tests, so only the Linux suite proves a test-import
  change.
- Phase 2d ("fix this"): every import-linter baseline is gone. A CRM slice reaches another only through that
  slice's lazy `api.py` (rule 5 = `kx.crm.** -> kx.crm.*.api`); shared code imports no slice;
  `kx.core.events.NO_SUBSCRIBER` records why an event has no handler (OPEN_QUESTIONS #78 = v2 stale-price alert,
  the one real gap). mypy covers `scripts/`. Lesson: in a second worktree, plain `lint-imports` also reads the main
  folder's copy of the `kx` namespace package (and its cache): drop the main folder's paths from sys.path and use
  `--no-cache`.

---

## 5. Live-test harness and gotchas (18–20 Nov)

`live-test/` (created 18 Nov) holds a full live test of the platform with no platform code changed:
`compose/live.yml` (project `kxlive`, ports 38000 api / 38090 Stalwart / 39100 LLM proxy / 35432 pg), report
`TEST_REPORT.md` + `Kairox_Live_Test_Report.docx`, scripts for API matrix, flows, security probes, load matrix.
Fixes for D-1…D-9, M1, H1–H7 were on branch `fix/live-test-defects` (19 Nov); report §14 has the re-test.

### Setup and environment

- Never attach app containers to `kairox-platform_default` (SigNoz's network): the dev `postgres` / `redis` share
  those names, so the test app silently used the developer DB. Send OTLP to `host.docker.internal:4318` instead.
- pytest on the Windows host fails ~58 DB tests (WeasyPrint picks a GTK DLL from Tesseract-OCR; no Chromium): run
  `live-test/scripts/run_tests_linux.sh` in the app image instead (815 pass).
- Verifying a commit: `sh live-test/scripts/pytest_in_linux.sh` with `KX_TEST_ADMIN_DSN` pointing at a throwaway
  `pgvector/pgvector:pg18` container (e.g. `kx-verify-pg`) on `kairox-platform_default`. On Windows the venv's
  editable install wins over `PYTHONPATH`, so "clean worktree" Python runs still import the main checkout.
- The Linux runner tars the checkout first: edit files only after `pytest` has started inside the container.
- Root tests needing Redis use `KX_TEST_REDIS_URL` (throwaway container `kx-webai-redis` on :56379).
- pytest here prints no summary line with `-q`: drop `-q` (or use `-rA`) when grepping for "N passed".
- A full Linux run while the live stack is up gets one random DB-setup TimeoutError per run; re-run that file.
- After any platform code change the live stack needs `docker build -t kxlive/app:local .` then
  `docker compose -p kxlive -f live-test/compose/live.yml --env-file .env up -d --force-recreate api worker worker-ai beat`.
- Docker CLI from a background bash / Python on this PC hangs unless stdin is closed (`stdin=subprocess.DEVNULL`).
- Git Bash rewrites `/paths` in docker args: set `MSYS_NO_PATHCONV=1`.
- Bash heredocs that write Python mangle `\n` / `\uXXXX` escapes; write code with the Edit / Write tools.
- Secrets live in the git-ignored repo `.env` (GROQ / GEMINI keys, KX_MAIL_USER / PASSWORD); never print them.
  **Copy `.env` to the new PC by hand; it is not in git.**

### Mail (Stalwart)

- Stalwart v1 has no config-file setup: use its JMAP admin API (`x:Bootstrap/set`, `x:Account/set`,
  `x:MtaRoute/set`, `x:MtaOutboundStrategy`); lists are index-keyed maps `{"0": {...}}`; add a `Stdout` tracer or
  there are no logs.
- kairoxaitech.com mail is at Hostinger (MX / SPF), so Stalwart must relay via smtp.hostinger.com:465 to reach
  Gmail.

### Code gotchas

- Celery `--pool threads` (worker-ai): every library that caches an async HTTP client per process breaks across the
  per-thread event loops (langchain-anthropic `lru_cache` → "different event loop"; fixed by
  `OwnClientChatAnthropic`). Check any new async client for this before adding it to the AI worker.
- kombu / Redis: an empty queue's key is deleted, so passive `queue_declare` raises NOT_FOUND; treat as 0.
- Migrations with CREATE / DROP INDEX CONCURRENTLY use `op.get_context().autocommit_block()` and a `STATEMENTS`
  tuple; `tests/db/test_migrations_v1.py` re-runs those outside a transaction.
- Chromium `--blink-settings=scriptEnabled=false` makes headless `--print-to-pdf` write NO file (exit 0); block
  scripts with a CSP meta instead (`kx.crm.pdf._locked`).
- Root DB tests have no channel accounts: seed one (see `tests/db/test_message_burst_db.py`) before `record_email`.
- `docs/frontend/*.md` are generated (`scripts/gen_frontend_docs.py`); hand-written notes go in
  `scripts/frontend_heads/`, or the next regeneration deletes them.

### Load and security harness

- Run `run_load_matrix_v2.sh` once (it holds a lock); synthetic buyers write ~4 msgs/min, above the 2/min recipient
  cap, so use `RECIPIENT_REFILL=10` for pure capacity runs. Never launch it with a trailing `&` inside a background
  task (the child survives and doubles the load).
- M3 sign-in limits trip the harness (all probes come from one IP): `kxclient.login` retries 429 and accepts
  `headers=`; `sec_probes` uses X-Forwarded-For per probe group and `reset_throttle()` (deletes `kx:pack:*auth*`).
- The website allows 20 new chat sessions per IP a day (M6): run the load matrix last, or later runs get 429s.
- `live-test/scripts/postman_run.py` runs the tester collection with newman (scratchpad `newman/`); tokens and
  secrets stay in the scratchpad; only `results/postman_run.json` (summary) is committed.

### Documents and Word output

- No pdftoppm / pandoc here: Word COM (`docx2pdf.ps1`) + Git's `pdftotext -enc UTF-8` verify .docx output.
- Word builder: `docs/handoff/build/md2docx.js` (docx@9 in `$TEMP/kxdocx`; `docs/handoff/build` is git-ignored, so
  force-add new builders).

### Website AI live test (20 Nov, round 3, TEST_REPORT §16)

- Arifa's site is cloned OUTSIDE the repo at `../arifa-pack-website` (never pushed; **copy it by hand or re-clone
  on the new PC**). Its `.env.local` has `NEXT_PUBLIC_ARIFA_API_URL=http://localhost:38000`; run
  `npx next dev --port 3100`. The adapter patch is applied there plus a LOCAL-ONLY test hook
  `window.__arifaHandle` (the site has no text box; headless has no mic). Don't `git stash` in that clone while a
  browser test runs (it hot-reloads the page).
- Browser driver: `live-test/scripts/website_live_browser.mjs` with playwright-core in the scratchpad
  (`npm i playwright-core`) + `CHROME=~/AppData/Local/ms-playwright/chromium-1243/chrome-win64/chrome.exe`.

---

## Not in git: copy these to the new PC yourself

- The repo `.env` (all vendor keys and mail passwords).
- `../arifa-pack-website` (the local website clone with the adapter patch and test hook).
- `~/.claude/plans/pasted-content-id-4672-here-there-pure-swing.md` (the approved WP-C0…C8 plan text), if you
  want the full plan and not only the summary in §3.
- Any unpushed local branches (check with `git branch -vv` and push or bundle them first).
