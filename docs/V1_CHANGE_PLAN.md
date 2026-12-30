# v1 change plan

Fourteen plans live in this file. The work of 26-27 Dec (units everywhere, the Telegram link, the phone's country, the
delivery date and revisions, the twelve loopholes; OPEN_QUESTIONS #362-#383) has no plan of its own: what was built,
tested and left open is in `docs/V1_PROGRESS.md`, "26-27 Dec".

**28-30 Dec, Hamthan's fix list:** the plan is `fix.md` in the root of the repository: 47 problems of his live test
of 28 Dec, his new flow for the order summary (28) and his answers to twenty questions (OPEN_QUESTIONS #409-#437).
What was built, tested and left open: `docs/V1_PROGRESS.md`, "28-30 Dec". Branch `Debug_Logs`; the CRM screens on
`Hamthan_Fix` in `frontend/CRM`.

* **23 Dec file store plan (branch `Debug_Logs`, WP-S1, built 23 Dec):** Hamthan's decision #360: no Cloudflare R2 in
  v1; the files and the backups go to MinIO (the Silo build) on the server itself, R2 commented out and back before v2.
  Below, first.
* **19 Dec frontend-list plan (branch `Debug_Logs` + `Hamthan_Fix` in each frontend repo, built and pushed 19 Dec):**
  Hamthan's answers 1-9 (OPEN_QUESTIONS #351-#355): the frontend team's backend list (FRONTEND_REQUESTS_19DEC.md),
  the CMS packing field and rich text, the screen fixes of improvment_frontend.md. Work packages FL1-FL6, below, first.
* **19 Dec chat-flow plan (branch `Debug_Logs`, J1-J8 built 19 Dec; the final live test F1-F6 run 19 Dec):** Hamthan's decisions after his 18 Dec live
  Telegram and website test (OPEN_QUESTIONS #337-#344). Below, first.
* **16 Dec build plan (branch `Debug_Logs`; steps 0-15 built 16-17 Dec, the frontend and the push to come):**
  Hamthan's answers of 15-17 Dec (OPEN_QUESTIONS part 3: the 19 older questions #144-#173, #175-#188, the tester's
  102 items #189-#290, #291-#336) in build order: WP-H11 (the authentic test stack, built `f004ea7`), WP-H9, WP-H8,
  WP-H10, WP-H12, Hamthan's 17 Dec review, the live end-to-end test (the SRS's ten scenarios, passed 17 Dec), the
  hand-off. Below, first.
* **15 Dec website chat quality (branch `Debug_Logs`, built 15 Dec, committed `0f08664`):** the website chat never
  stops on a fixed line, asks the channel before any promise, moves the page, reads the visitor's contact details.
  Work packages WP-H1 ... WP-H7.
* **9 Dec detailed server logs (branch `Debug_Logs`, built 9 Dec):** the server shows what a local debug run shows,
  only secrets hidden; a runtime DEBUG switch; where / who on every line; the whole AI turn in Phoenix. WP-G9 ...
  WP-G15, below, first. How to use them: `live-test/DEBUGGING.md` section 9 (the server) and 10 (Phoenix).
* **8 Dec debug logging (branch `Debug_Logs`, built 8-9 Dec):** full step-by-step logs for Hamthan's local
  end-to-end tests. Work packages WP-G1 ... WP-G8. How to use them: `live-test/DEBUGGING.md`.
* **4 Dec bug report fixes (branch `Bug_Fix_1`, built 4-5 Dec):** Hamthan's 4 Dec report: website deals replaced,
  "no such product" at approval, units and cartons, grammar, Telegram from the website, the ERP import not reaching
  the CMS, CRUD and soft delete, one MD. Work packages WP-F1 ... WP-F11, below, first.
0. **2 Dec end-to-end test fixes:** backend defects found by the live test of the CRM, CMS and website frontends
   against the backend (report: `docs/handoff/E2E_TEST_REPORT.md`), then Hamthan's 3 Dec answers. Work packages
   WP-E1 … WP-E13 (built 2-3 Dec), WP-E14 … WP-E22 (built 3 Dec), WP-E23 (the live Telegram test fixes) and
   WP-E24 (running from a Windows terminal), 3 Dec, and WP-E28 (a stage needs what it stands for, 4 Dec), below,
   first.
1. **1 Dec decisions plan (done 2 Dec: WP-D1 … WP-D16, commit `7592d84`):** the code changes for Hamthan's answers
   to every open question (OPEN_QUESTIONS part 3, 1 Dec) and the 1 Dec live check. Decisions D62–D77.
2. **19 Nov website AI + CMS plan (done 20 Nov):** the AI drives the website, a CMS package, voice = chat, one hand-off
   pack. Work packages WP-C0 … WP-C9, decisions D54–D61.
3. **16 Nov v2 platform plan (done 16 Nov):** move the platform to the *Accounts & Server Plan v2* (one dedicated server, a free/paid switch per field, database tiers). Work packages WP-V2-01 … WP-V2-14, decisions D41–D53.
4. **11 Nov plan (done 12 Nov except WP26; WP26's daily FX rates followed on 18 Nov from an open rates source, not CBUAE, and its voice part was replaced by D52):** bring the code in line with the updated SRS and the 11 Nov platform decisions. WP13–WP29.
5. **5 Nov plan (done 6 Nov):** WP1–WP12, kept below for history. Log: `docs/V1_PROGRESS.md`.

**Sources of truth:**

| Short name | File | What it decides |
|---|---|---|
| **SRS** | `docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md` | Business rules. "§" numbers below refer to it. Read-only, except the lines changed with the owner's permission, each flagged for Arifa's approval and listed under "Changes since 5 Nov" at its top (16 Nov: the §4 / §22 hosting lines; 20 Nov: §2, §4, §5, §6, §7, §9, plus reading aids that change no rule; 1 Dec: Hamthan's answers, marked *(updated 1 Dec)* in §2–§26; then 3, 5 and 9 Dec; 15–16 Dec: the decisions of the 16 Dec build plan, marked *(updated 15 Dec)* / *(updated 16 Dec)*, decided, not built) |
| **Server plan v2** | `docs/Arifaa Platform — Platforms, Pricing & Fallbacks/Arifaa Platform — Accounts & Server Plan (for Arifa IT) v2.docx` | **The platform per field (§2), paid version cost (§3), free version cost (§4), the server (§5).** Wins over every other platform file |
| **Platform docs** | same folder: `Recommendation.md`, `Fallback plan.md`, `Options by field.md` (+ `Options by field — alternatives and usage.docx`), `Platform contest.md`, `Official sources.md` | Vendors, fallbacks, costs and measurements. Updated to v2 on 16 Nov; edit them only to follow the server plan |

When this plan and those files disagree, those files win. Where they are silent, the build takes the option that blocks, alerts or hands over to a person (never the one that sends, discounts or promises) and records the choice in `docs/OPEN_QUESTIONS.md`.

Keep the rules in `CONTRACTS.md`: packages never import each other; shared helpers come from `kx.core`; money is Decimal; every state change writes audit + timeline + outbox in one transaction (`kx.crm._shared.journal.record`).

The 11 Nov and 5 Nov sections keep the file paths of their day (`kx/crm/services/*`, `services/…`, `docs/frontend/…`).
Since 19 Nov (ADR-0001) each feature has its own folder: `docs/arch/CRM_SLICES.md`,
`docs/arch/AUTOMATION_AGENTS_SLICES.md`.

---

## 23 Dec file store plan (WP-S1, #360)

Hamthan, 22-23 Dec: Cloudflare R2 is not used in v1 (no Cloudflare account from Arifa yet; get the server running
first). The app's files and the backups go to MinIO on the same server; R2 returns before v2 by changing settings only.
Every other Cloudflare use stays. Accepted: the backups sit on the server they protect (no off-server copy for now).

| WP | What | State |
|---|---|---|
| S1a | Decision #360 (OPEN_QUESTIONS part 3 and 1.10); SRS §4 / §22 *(updated 23 Dec)* with the ninth one-time permission; CLAUDE.md | done 23 Dec |
| S1b | Code: `KX_STORAGE__PUBLIC_ENDPOINT_URL` (browser uploads signed for the public address), `S3UploadStorage` (was `R2MediaStorage`), comments say "file store"; the CMS video cap 95 MB (Cloudflare's 100 MB body limit) with its test | done 23 Dec |
| S1c | Server: `compose.storage.yml` (Silo, pinned; `kx-files` + `kx-proxy`), `storage/setup.sh` (buckets, versioned backups 7 days, three keys), WAL-G and the volume scripts on MinIO (`backup/remotes.sh`, `volumes-backup.sh`), R2 kept as commented lines; the disk check watches `/srv/kx-storage` | done 23 Dec |
| S1d | Local stack on the same image (`minio` + `minio-setup`); `local-stack.env.example` | done 23 Dec |
| S1e | Docs: `infra/server/README.md`, runbooks, DEPLOYMENT, DATABASE, ARCHITECTURE, GO_LIVE_CHECKLIST, LOCAL_DEV, the platform files, the CMS hand-off | done 23 Dec |
| S1f | Checks: lint, mypy, unit tests; every key's rights, WAL-G and rclone against Silo on this PC; kxlocal moved to Silo (149 files kept) and the CMS upload checked live from outside | done 23 Dec |

## 19 Dec frontend-list plan (FL1-FL6)

Usability only (Hamthan's rule): no product flow, AI chat, tool, agent, guard or restriction changes.

| WP | What | State |
|---|---|---|
| FL1 | Decisions: #345, #347, #349 confirmed; #351 (sales keep the minimum and FX), #352 (no attachments), #353 (one packing field), #354 (rich text), #355 (Claude fixes the screens on `Hamthan_Fix`) | done 87fa827 |
| FL2 | CRM list items: BE-04 (pending authenticator, crm_0046), BE-03, 07, 08, 09, 10, 20, 21, 24, 25, 27, 29, BE-31 answer | done 020aa0a c3e5f08 afce451 |
| FL3 | CMS: one packing field (cms_0004), rich text, x-format / x-admin, bulk, order, search, one version, media usage / rename / deleted, list fields | done d1ae7bf; `publish_at` still to build |
| FL4 | The approver's agreement line per unit (2.3); hand-off and feature map regenerated | done 2f93d54 52ba495 |
| FL5 | Screens on `Hamthan_Fix`: CRM 6a19510, CMS 9f93449, Website 8990872 (improvment_frontend.md section 0) | done, pushed |
| FL6 | Live check on `kxlocal`: migrations, the CMS endpoints from outside, the walk-through after the fixes | done (`live-test/results/fe_usability_fixed/`) |

## 19 Dec chat-flow plan (branch `Debug_Logs`, J1-J8)

From Hamthan's 18 Dec live test (his Telegram and website chat, quote Q-2026-00003). One commit each, the §
and # in the message; % done after each in the session.

| J | What | Commit |
|---|---|---|
| J1 | One Telegram account (or WhatsApp number) per website link; a second phone is its own buyer; the "don't share the link" line (#116, #165) | 3d41cfe |
| J2 | No automatic takeover; a buyer message on a channel taken over by hand alerts the salesperson (#113, D65; crm_0044) | cdcea8a |
| J3 | Terms read back, then a clear yes drafts the final quote and locks the order; locked-order line with the work phone (§12.2, §14; crm_0045) | 204765b |
| J4 | One order per product, its reference told to the buyer and printed on the quotation; only the matching lid joins (#115, D6b) | 01997b5 |
| J5 | The preferred channel only from the buyer's words, the AI asks; the email copy of an approved quote when the email is the buyer's (#184, #148, #147) | e966703 |
| J6 | A target total becomes a price per piece in code; no invented quantity; ex-works said plainly (§12.2, §14.2, #322) | 2044a2c |
| J7 | The negotiation note a system line per unit; the waiting line in complete sentences | 70cfdb9 |
| J8 | SRS *(updated 19 Dec)* lines, OPEN_QUESTIONS, this plan, the hand-off notes, full tests; then the final 3x live test (#344) | e8dec82 |
| F1 | The final live test (#344): three runs, 10 scenarios on email (Stalwart + the IMAP bridge, test only), Telegram and the website chat; `live-test/FINAL_TEST_19DEC.md` | the test-tooling commit |
| F2 | Bug: the quote line printed the CRM's own keys ("— erp_units: 100") (#346) | 3ea27c0 |
| F3 | Bug: two products in one chat, the second order stayed NEW without a quotation (#347) | 3ae500d |
| F4 | Usability: a NEW deal with no salesperson says why it is refused (#348) | e6b5cde |
| F5 | Bug: a stop after the quotation was read as a refusal; on a locked order no stop question (#350) | bb697e5 |
| F6 | The hand-off pack, the feature map and every .md for the final test | the docs commit |

## 16 Dec build plan (branch `Debug_Logs`; steps 0-15 built 16-17 Dec, the frontend and the push to come)

### Why

Hamthan answered every open point on 15-16 Dec, in question rounds: the website contact details (#175-#188), the
tester's two 5 Dec issue lists (102 items, rows #189-#290, refs F- / N- / K-, 29 rounds), the 19 older questions
(#144-#173) and the new decisions #291-#330 (#327-#330 from the open-points check of 16 Dec). Each answer is in `docs/OPEN_QUESTIONS.md` part 3 ("Decided 15 Dec" /
"Decided 16 Dec (Hamthan)"), with the work package that builds it in "Code to change (not done yet, WP-Hx)"; the
questions for Arifa are in part 1.10, each with what is built meanwhile. The 15 Dec tests also showed that the test
stack was not the product: an AI proxy (a main cause of the weak replies, #291), fake vendors and a mail bridge sat
in its path (#315); and the tester's keyword bugs (K-1 … K-8) showed fixed word lists deciding what the AI does
(#301). Hamthan set the build order on 16 Dec: the authentic test stack first (milestone A), then the AI reading
every message, the contact details, voice and clear errors, the live end-to-end test, the CRM / CMS fixes.

**State on 17 Dec:** steps 0 to 16 are built (16-17 Dec; the log is `docs/V1_PROGRESS.md`) and `Debug_Logs` is
pushed (Hamthan, `f45d53a`); the SRS's ten scenarios passed live on 17 Dec (step 14, and pass 3 on the pushed build:
`docs/AI_TESTED_REPORT.md`); #259 (the safe data loader) is built; every screen change of the 15-17 Dec decisions is
built on `Hamthan_Fix` in the three frontend repos (`FRONTEND_CHANGES_16DEC.md` section 0). Left: Claude's live
re-run (its account has no credit), the SES test (#290, the credentials) and the full end-to-end test (#316).

### How the work runs (Hamthan, 16 Dec)

- **Order:** first every `.md` document, the hand-off folder, Claude's memory notes and `CLAUDE.md`; then the backend,
  step by step; then the frontend code (locally, branch `Hamthan_Fix` in each frontend repo). The Word copies
  (`docs/word-documents/`, the Word architecture guide) are regenerated only when the product is finished.
- **One session, no agents:** after parallel agents used the 5-hour token budget in about 20 minutes (16 Dec,
  06:30 IST), Hamthan chose to continue in a single session; each step ends with its tests passing and a local
  commit, then a short update with the % done. Push to `Debug_Logs` only at the very end.

### Steps and hours (single session, as given to Hamthan on 16 Dec; estimates)

| # | Step | What is built or done | Hours |
|---|---|---|---|
| 0 | Record the last answers | #327-#330 and the confirmed suggestions into OPEN_QUESTIONS and the SRS | 0.5 (done) |
| 1 | Documents | check and finish the 16 Dec document updates, the hand-off folder, the memory notes, `CLAUDE.md`; commit | 2 |
| 2 | WP-H9 a: AI router | the AI reads intent with the history (no keyword lists), one SMART reading + a FAST reply per money turn, Gemini prices in the cap (#328) | 3 |
| 3 | WP-H9 b: AI reply style | 1-3 sentences + one question, one emoji, the AI intro line, ask once, channel read by the AI, transport and date questions, no contact card (built 16 Dec; the contact check moved to step 7) | 3.5 |
| 4 | WP-H9 c: CRM stages | the new stage flow, no PAYMENT (migration), automatic first quote, NEGOTIATION on the reply, a revised quote stays in NEGOTIATION (#327), payment at WON, separate-order deals  (built 16 Dec) | 3 |
| 5 | WP-H9 d: website | thinking steps, the greeting for new visitors, browser key, continue link, page moves on names, 5-product lists, Telegram on the enquiry card, 25 s limit, clear errors (built 16 Dec in two parts: status lines, 25 s, Telegram card, page moves and five products, website errors; the browser key, the continue link, the greeting) | 3.5 |
| 6 | WP-H8 a: AI contact tools | the 'already registered' line, the salesperson's work contact, names from email, the stronger model for hard reads, wa.me link (built 16 Dec; the second channel for a quote, #148, moved to step 11 with the CRM side) | 2.5 |
| 7 | WP-H8 b: CRM identity | keep only the unregistered detail, staff edit and 'expired details' action, the contact check (#179: the backend shows the buyer their stored details, which the AI never sees) and ✓✓ stored, browser-key match (built 16 Dec: the board by buyer, the check and ✓✓, the phone / email / Telegram edit and 'these details now belong to a new buyer', 'probably <buyer>') | 3 |
| 8 | Checkpoint 1 | full lint, types and database tests; rebuild; the real stack; the live website test (done 16 Dec: 13 of 13 live checks; two fixes; the mail test #290 waits for the addresses) | 2.5 |
| 9 | WP-H10 | voice (speech-to-text fix, pause setting, filler, sentence by sentence, one call measured); sign-in (lock-out settings, 24 h one-time passwords, authenticator hints, unlock, MD command); clear errors (built 16 Dec; the real calls with a person on the call move to checkpoint 2) | 4.5 |
| 10 | WP-H12 a | stops with one confirm (no answer is not a stop), deletion soft then erase (reminder the day before), per-channel kill switch, the manager's rights (built 16 Dec) | 3 |
| 11 | WP-H12 b | quotes and pricing: preview, approver names, quotes page, the hand-price rule, terms and bank details, 2 decimals per unit, freight line, summary PDF, two channels, quote failures that name the cause (built 16 Dec) | 4.5 |
| 12 | WP-H12 c | records, catalogue, CMS: add product, company page, deleted items, flags, v2 routes hidden, ERP category / Excel names / import history, units, units per carton, ERP items as CMS drafts, quantities read from the context (#331) (built 16 Dec) | 4.5 |
| 13 | WP-H12 d | automation: MX check, junk mail, staff Telegram and email alerts, webhook 403, wa.me code (built in step 6), win-back, translations for the salesperson, the day-10 reason (#330), clear CMS errors, request and response bodies in the logs (built 16 Dec) | 4.5 |
| 13b | Hamthan's 17 Dec review | either second sign-in step for everything (#333), one-time passwords from the admin, manager or MD (#334), the delivery asked once (#335) (built 17 Dec) | 1 |
| 14 | Checkpoint 2 | every test; rebuild; the live scenarios (website, email in and out, Telegram through the tunnel, voice timing); fixes (#316) (done 17 Dec, #336: the SRS's ten scenarios live per AI model, Claude Sonnet 57/58 and Gemini Pro 54/55 checks, the approval ladder 5/5; nine defects fixed; the real calls with a person and the SES mail test still to run) | 3.5 |
| 15 | Hand-off and docs | the frontend changes per owner, the tester status, the regenerated API docs, feature map and Word copies (done 17 Dec) | 2.5 |
| 16 | Frontend code | pull the three frontend repos; the screen changes on branch `Hamthan_Fix` (done 17 Dec: every item; CRM `c5ca2b2`, `5003fa9`; website `9031e44`, `feb6d3d`; CMS `5a51975`, `e27c11b`; `FRONTEND_CHANGES_16DEC.md` section 0) | 6-10 |
| 17 | Push | `Debug_Logs`, and the frontend branches if Hamthan approves (`Debug_Logs` pushed by Hamthan on 17 Dec, `f45d53a`; the later commits and the frontend branches at the end) | 0.5 |
| | **Total** | backend and docs about 51 h; frontend 6-10 h | **about 57-61 h** |

### Work packages

| WP | Scope | Decisions it builds (OPEN_QUESTIONS part 3) | Main files | State |
|---|---|---|---|---|
| WP-H11 (milestone A) | Test the real product exactly as it runs on the server, only `.env` differs: the root `docker-compose.yml` with the server's processes (worker, worker-ai), a `storage` profile (MinIO, the S3 API of R2) and a `tunnel` profile (Cloudflare quick tunnel, so Telegram calls the real webhook), the API port a setting (`KX_DEV_API_PORT`); `KX_PLATFORM__LLM_PRIMARY` (claude / gemini) and the Gemini model per tier (`KX_APP_GEMINI_MODEL_FAST` / `_SMART` / `_JUDGE`); Postgres health checks over TCP (local and server); the OTLP exporter's retries shown once per 5 minutes; `live-test/` cleaned: the AI proxy and the mail bridge removed, the old stack and dated scripts in `live-test/archive/`, `local-stack.env.example`, `RUN_FROM_SCRATCH.md` rewritten (project `kxlocal`), `scripts/telegram_tunnel.ps1` | #315, #154, #326 (the model settings; the per-turn split is WP-H9); the test side of #171 and #291 (the product calls the paid Gemini key first, Claude capped by the US$4 daily AI limit); still open: #259 (commit the data loader without the cost column, real contacts or secrets and without its two fake WhatsApp channel accounts; a "fill a dev stack" step in FRONTEND_GUIDE) | `kx/core/platform.py`, `kx/core/settings.py`, `arifaa_pack/config.py`, `container.py`, `telemetry.py`, `docker-compose.yml`, `infra/server/stacks/compose.data.yml`, `compose.obs.yml`, `pack.env.example`, `live-test/` | **built 16 Dec** (`f004ea7`) except #259 |
| WP-H9 | The AI reads every buyer message with the conversation's history and context; no fixed word list decides what happens, except what Hamthan kept fixed (an exact STOP / UNSUBSCRIBE with one confirm question, the safety checks on the AI's own replies, the fast page moves, the voice pause words, the Telegram link check, reading contact details). Chat style (one to three sentences, then one question), page moves on any product or family named, thinking-step lines while the AI works, one greeting before a new visitor writes, a win-back message after LOST, the automatic stage flow without a PAYMENT stage, transport asked once, prices rounded per unit; fewer model calls per turn (one Pro call reads a money turn, Flash writes the reply; target under 10 s) and a 25 s limit per website turn | #301 with #244-#249, #250, #251; #302, #252, #253 (STOP); #303 (deletion: hidden at once, erased after 30 days); #307, #309; kept fixed: #304, #305, #310, #311; #292, #296, #150, #229; #293 (page moves); #313; #233, #308 (greeting); #226; #232 (win-back); #223 (separate order = new deal); #238 (needed-by date); #319, #320, #321, #198, #193 (stages, payments); #322; #151; #326, #171; #243 | `kx/agents/router/service.py`, `graphs/deal.py`, `runtime/` (`service.py`, `next_step.py`, `middleware.py`), `roles/registry.py`, `site/resolver.py`, `tools/site.py`, `website/` (`service.py`, `router.py`, `enquiry.py`), `voice/service.py`, `llm/service.py`; `kx/core/optout.py`, `texts.py`, `contracts.py` (`DealStage`); `kx/crm/rules.py`, `deals/service.py`, `quotes/`, `orders/service.py`, `pricing/`, `retention/service.py`; `kx/automation/inbound/`, `followups/`; a CRM migration; `docs/handoff/` (status events, the greeting timer, the badge) | built 16 Dec: part a (step 2: the router, the deal graph's one SMART reading, FAST replies, Gemini in the AI cap) part b (step 3: reply style, question order, the AI's intro, emoji, closing read by the AI, date and transport) part c (step 4: the stage flow without PAYMENT, the badge, a separate order) and part d (step 5: the website) built 16 Dec |
| WP-H8 | Contact details by chat text on every channel (website, WhatsApp, Telegram, email), like ChatGPT: no contact card, form or tick boxes, nothing asked twice; consent from the buyer's own typed words (kept as proof); one short check when in doubt; the contact check in one message, shown as a double tick (✓✓) in the CRM; the "already registered" flow (never whose); returning visitors (a 90-day browser key, a 30-day "continue the chat" link); a name from an email signature or address; at most one emoji; the CRM pipeline by buyer; staff edit a buyer's phone, email or Telegram id; a WhatsApp click-to-chat (wa.me) link | #176, #177, #306, #178, #179, #187, #175, #181, #188, #297, #300, #182, #299, #183, #184, #298, #185, #186, #295, #180, #216, #217, #241, #165; closed with the end-to-end test: #222, #225, #235, #237, #239, #240 | `kx/agents/tools/` (`service.py`, `site.py`), `runtime/` (`next_step.py`, `middleware.py`), `roles/registry.py`, `guard/text.py`, `website/` (`service.py`, `router.py`, `contact_reader.py`); `kx/core/contact_text.py`, `signed.py`, `texts.py`; `kx/crm/deals/` (`service.py`, `router.py`), `records/router.py`; `kx/automation/inbound/`, the email inbound path; a CRM revision; `docs/handoff/` (CRM_API, BUGFIX1_FRONTEND_CHANGES) | built 16 Dec (steps 6-7) |
| WP-H10 | Voice: the speech-to-text backup gets the call's voice detector (Silero); a longer pause tried in real calls; LiveKit's turn detector only if it runs on our own server (the app's notes say the plug-in is deprecated and its replacement calls LiveKit Cloud, which is outside the server plan v2), so it is checked first and not added otherwise; a spoken filler when an answer takes over about 1.5 s, then the reply spoken sentence by sentence; each step of a call measured (Phoenix) and the slow ones fixed; the 10-call load test on the server before voice goes live. Clear errors everywhere: every error a person sees says what is wrong and how to put it right; only the security cases stay vague on purpose, with the full cause in the log | #227, #228, #314, #230; #312, #231 (with #224, #236: the widget shows the real error, frontend hand-off) | `kx/agents/voice/service.py`, `arifaa_pack/adapters.py` (`stt`), `voice_worker.py`, `uv.lock` (the turn-detector plug-in); `kx/core/errors.py` and the routers of `kx.crm`, `kx.agents.website`, `kx.cms`; `kx/crm/deals/service.py` `patch_contact`, `kx/agents/website/router.py` `save_contact` | built 16 Dec (step 9; the real calls and the 10-call load test still to run) |
| Live end-to-end test (checkpoint 2, step 14) | The whole application on the authentic stack: a scripted buyer on the website and by email, people on Telegram (the real bot through the tunnel), the CRM and CMS screens, voice; the negotiation by the scripted buyer, then by the tester by hand; the side-by-side Claude / Gemini test; money turns measured against the 10 s target and reported to Hamthan; every tester item re-tested | #316, #234, #294, #326; re-tests #172, #236, #290; the items fixed in the code but open until then (#221, #224, #242); #266, #285, #286 checked in it | `live-test/scripts/`, `live-test/results/`, `live-test/TEST_REPORT.md` | done 17 Dec (#336) |
| WP-H12 | CRM, CMS and platform fixes from the tester items and the older questions: create / edit / soft delete on almost every field, five records read-only (sent quotes, approvals, audit history, consent proofs, messages); add a product; a price-list preview, 422 with every bad row; a "Deleted items" section with details and history; an import history; the Excel's own names and a Category column; units everywhere and units per shipping carton; names on approvals; one company by id; the quotes page; the manager's extra rights; an MD-transfer server command; a kill switch per channel; lock-out settings; unlock frees the PCs; authenticator hints; one-time passwords for 24 h; English translations for the salesperson; ERP items into the CMS; hand-typed prices to the manager only below the minimum; editable quotation terms and bank details; quote failures that name the cause; the v2 material-rate routes hidden; the email MX check (`dnspython`); the Junk folder read; two-channel quotes; staff alerts on Telegram; request and response bodies in the logs; smaller API fixes | #317, #318, #166; #205, #213; #212, #210; #199; #288; #287, #283; #282, #284, #266, #286; #214; #211; #218; #168; #169; #278; #274, #277; #272; #270, #260, #262; #280; #323, #324; #173; #209; #219; #206; #207, #204; #192, #197; #256; #257; #258; #264; #271; #273; #275, #276; #279; #144; #145; #148; #149; frontend hand-off (Nishath): #215, #220; TESTER_HELPER: #261, #263 | `kx/crm/` (`records/`, `trash/`, `screens/`, `pricing/`, `catalogue/`, `quotes/`, `deals/`, `auth/`, `operations/`, `assignment/`, `admin/`, `reports/`, `_shared/`), `kx/automation/` (`email/`, `alerts/`, `webhooks/`), `kx/cms/` (`content/`, `preview/`, `media/`), `kx/agents/memory/` (the translations, #323), `arifaa_pack/accesslog.py`, `kx/core/` (`logging.py`, `settings.py`, `texts.py`), CRM / CMS migrations, the hand-offs; `dnspython` 2.9.2 already in `kx-core-automation`'s `pyproject.toml` and `uv.lock` (`14e81ea`, 16 Dec) | built 16 Dec (steps 10-13) |

Three rows name WP-H9 for work that sits elsewhere here: the test-stack part of #171 and #291 (the paid Gemini key
first, Claude capped) was done by WP-H11, and the production split between Claude and Gemini (#294) is chosen
after the side-by-side test of the live end-to-end test (no code until then).

**Rules for this plan (Hamthan, 16 Dec):**

- **Nothing is closed until the whole application is built and passes several end-to-end scenarios** (website,
  Telegram, email, voice, CRM, CMS) (#316). "Fixed in the code" or "decided" only means ready for that test.
- **Authentic testing** (#315): the same image and processes as the server (the root `docker-compose.yml`), only
  `.env` differs, nothing inserted in the product's path; test scripts act only from outside, like a buyer or a
  staff member (`live-test/RUN_FROM_SCRATCH.md`).
- **Frontend owners:** the website is Rizwan's; the CRM and CMS screens are Nishath's (Fathima Nishath, also the
  tester). Each gets a clear hand-off; where a frontend change is small Claude makes it locally so Hamthan can test
  the whole product, on a `Hamthan_Fix` branch in the website, CRM and CMS repos (#259).
- **Push at the end:** everything stays local on `Debug_Logs` and is pushed only at the very end (the frontend
  branches with it).
- **Production keeps Claude first** (`KX_PLATFORM__LLM_PRIMARY=claude`) until the side-by-side test (#294); the local
  test stack runs Gemini first.
- **SRS:** the lines these decisions change (e.g. §5 stages, §6 steps 2 and 8, §8.1, §16; D59) are marked
  *(updated 15 Dec)* or *(updated 16 Dec)*, the day of the decision, with Hamthan's seventh one-time permission
  (16 Dec), and listed under "Changes since 5 Nov"; built 16-17 Dec like this plan. ⚠ Arifa must approve
  them (#119; OPEN_QUESTIONS part 1.10).

---

## 15 Dec website chat quality (live test with live.yml, Groq / Gemini through llm_proxy)

### Why

Hamthan's live website tests (15 Dec): the chat said "Let me check with our sales team." again and again and
stopped there, then "Our sales team is looking into this ..." on every "please send me the quotation"; it promised
"our team will contact you / send it on WhatsApp" before the visitor had said how to reach them; "show the product",
"go to that page", "foils page can you navigate" did not move the page; a visitor who typed name, email and phone
was sent to the contact card and the enquiry desk; replies ended without a follow-up question. Causes found by
replaying his conversations against the stack: the test proxy failed every Gemini call (400 "missing
thought_signature") once Groq's free tier rate-limited (429), so every model failed; a review opened by our own
failure held every later price ask; nothing stopped the model promising contact or choosing a channel (and an
opt-in) itself; an empty site map on a stack without CMS content; weak models forgetting the question.

### Work packages

| WP | What | Where |
|---|---|---|
| WP-H1 | A review (our own failure, a guard, a person asked for) holds price talk only after a quote; before it, "send me the quotation" is the first quotation; the per-turn facts no longer mention it before a quote | `kx/agents/router/service.py`, `runtime/middleware.py` |
| WP-H2 | Website: nothing qualified, requested or promised before the visitor chooses WhatsApp, email or Telegram (`try_qualify`, `request_quote`, `handoff_to_human` ask first); a channel or an opt-in only in the visitor's own words (an address is not a choice; D59); one card tick = the choice; the card and the Contact nudge not when we have their details; never sent to the card / enquiry form to retype; the per-turn facts say what we have; a promised Telegram link is always there; the CRM's possible-match note once per deal, saying which detail belongs to whom; no "Contact details captured" when nothing changed | `tools/service.py`, `tools/site.py`, `runtime/next_step.py`, `runtime/middleware.py`, `runtime/service.py`, `website/router.py`, `website/service.py`, `kx/crm/deals/service.py` |
| WP-H3 | The chat never stops on a fixed line: the safe reply, the price-guard line and the last-resort line carry the next question from the deal (editable texts `ai.next_*`, en + ar); an answer without a question gets one; an empty model answer gets one plain retry before any fixed line; the website is never handed over for our own failure; guards add "Our team will confirm ..." only when the buyer asked about it; prompts and tool results stop telling the model to "say the team will confirm"; hand over only on request or complaint | `runtime/service.py`, `runtime/next_step.py`, `handlers.py`, `guard/*`, `roles/registry.py`, `tools/*`, `kx/core/texts.py` |
| WP-H4 | Website actions: an empty site map is treated as none (logged with cause / fix); the instant resolver knows "navigate", "go", "redirect", "page" and plurals, and a section keyword alone no longer jumps to the Contact form; the prompt says to show what it talks about and never to say it cannot move pages; internal product ids never reach the buyer | `site/actions.py`, `site/resolver.py`, `runtime/middleware.py` |
| WP-H5 | Logs: the test proxy logs every attempt, fallback, wait and outage with cause / fix (stdout and SigNoz service `kx-llmproxy`) and puts the reasons in the 529, keeps Gemini's thought signatures, low reasoning effort, waits up to 15 s for a cooled-down model; `turn.handover` and the last-resort line carry cause / fix; Python warnings are a named `python.warning` event; tool calls and guard events are bulk-inserted (the "<sys>:0: SAWarning" flood is gone); explaining an httpx error never raises; the country field tells the model "two-letter ISO code" | `live-test/scripts/llm_proxy.py`, `live.yml`, `runtime/service.py`, `runtime/runs.py`, `orm.py`, `kx/core/logging.py`, `kx/core/causes.py`, `kx/core/contracts.py` |
| WP-H6 | Email speed: the live-test IMAP bridge stays connected and uses IMAP IDLE (copies a reply the moment Hostinger has it; `*` = any sender); the Stalwart inbox poll 30 -> 10 s (`KX_APP_MAIL_POLL_SECONDS`); outbox relays 5 -> 2 s | `live-test/scripts/imap_bridge.py`, `arifaa_pack/config.py`, `schedule.py` |
| WP-H7 | The website visitor's email, phone and name from their own words, saved before the AI answers (the email was saved only when the model chose to, and the site sent its copy after the reply). A rule layer (`kx.core.contact_text`: plain, spaced and spelled-out emails, provider slips such as gmial.com, real endings, `phonenumbers`, a name said outright) saves what is sure; the stronger (SMART) model checks a doubt; a doubt that remains is asked once with a fixed editable text (`ai.confirm_email`, `ai.confirm_email_typo`, `ai.confirm_phone`), kept in `visitors.pending_contact` (agents_0010) and answered yes / no / a new value. The enquiry desk stays a form (its fields saved as typed); a mistyped-looking email there is the question after the form, or a salesperson note. The model may not save a doubtful email itself; the site's own post-turn copy of one is held. The price guard no longer reads the digits of an email address as an amount | `kx/core/contact_text.py`, `kx/core/price_guard.py`, `kx/agents/website/contact_reader.py`, `website/service.py`, `website/router.py`, `runtime/*`, `tools/service.py`, `migrations/agents/0010` |

**State:** built 15 Dec and committed on `Debug_Logs` (local; pushed at the end of the 16 Dec plan): `0f08664`
(WP-H1 … H7 in the product: 979 unit / spec tests passed; ruff, mypy --strict, import-linter clean) and `1cfb2d3`
(the live-test parts of WP-H5 and WP-H6: the proxy's logs and Gemini signatures, the IMAP bridge). The proxy and the
bridge were removed again on 16 Dec by WP-H11: the product is now tested without them (#315).

#175 (a visitor whose phone and email belong to two different contacts gets no quotation channel) was decided by
Hamthan on 15 Dec (with #181, #188): the visitor is asked to check the detail, then a new buyer and deal are made with
the detail that is not registered. Built in WP-H8 (16 Dec, step 6).

---

## 9 Dec detailed server logs (branch `Debug_Logs`)

### Why

After deploy Hamthan works only from SigNoz (logs, traces) and Phoenix (AI calls). The server was quieter than a
local debug run (no texts, masked phones, allow-listed state, stack traces without variables), so a live buyer's
problem could not be traced. Hamthan's decisions (9 Dec): full detail on the server now, only secrets hidden (SRS
§22 changed with his one-time permission, ⚠ Arifa must approve, OPEN_QUESTIONS #174); INFO on the server plus a
runtime DEBUG switch; stack-trace variables with secret scrubbing; SigNoz logs 30 days (was 15), traces 30, Phoenix
60. And: Phoenix must show every detail of the AI calls (memory, history, summaries, channel, endpoint, errors and
where).

### Work packages

| WP | What | Where |
|---|---|---|
| WP-G9 | Secret scrubber on every line, in every environment: registered secret values (`register_secrets`; `arifaa_pack.secrets_scan` walks the settings and env at start), credential formats, secret-named fields and stack-trace variables -> `[secret]`; before the PII mask; on stdout, the SigNoz forwarder, library records, FastAPI span URLs and Phoenix (`redact`) | `kx/core/logging.py`, `arifaa_pack/secrets_scan.py`, `telemetry.py`, `kx/agents/tracing` |
| WP-G10 | Production allows `KX_LOG_CONTENT`, `KX_LOG_MASK=false`, `KX_LOG_LOCALS`; still refuses `KX_LOG_SQL` and refuses the detail switches when no secret was registered; `pack.env.example` set; JSON locals cut at 200 characters | `kx/core/logging.py`, `pack.env.example`, `debugstory.py` |
| WP-G11 | Runtime DEBUG window (all, or one deal, at most 4 h): `_debug_gate`; Redis `kx:<company>:log_debug`, read every 15 s by each process; `kx log debug`; `GET/POST/DELETE /v1/admin/logging/debug` (admin / MD, MFA); a WARNING `logging.debug_window` line per change | `kx/core/logging.py`, `arifaa_pack/logswitch.py`, `logswitch_api.py`, `cli.py` |
| WP-G12 | `where=module:function:line` on every line; `raised_at=` on every exception line and on `http.refused`; `(at …)` in a failed job's last_error; `user_id` / `user_role` on staff requests; Python warnings as WARNING lines (closes #153) | `kx/core/logging.py`, `errors.py`, `auth.py`, `jobs.py` |
| WP-G13 | Second layer: `transform/kx_secrets` in the SigNoz collector (logs, traces, container logs). To check once in the local SigNoz v0.129.0 (Docker was off on 9 Dec) | `infra/server/signoz/otel-collector-config.yaml` |
| WP-G14 | Server SigNoz / Phoenix setup (retention 30 / 30 / 60 days, accounts, tunnel, saved views, alerts), DEBUGGING.md sections 9-11, SRS §22, OPEN_QUESTIONS #174, this plan, the progress log | docs |
| WP-G15 | Phoenix: one trace per turn (AGENT root: session = conversation, user = buyer, channel, trigger, request / job / endpoint, SigNoz trace id, deal as the AI sees it, outcome, tokens, cost, tools, guards, hand-over reason, error + where), memory and router spans, every model call as chat messages with tools and tokens, TOOL / RETRIEVER / GUARDRAIL spans, the summary calls; `endpoint` bound on every request line | `kx/agents/tracing/service.py`, `runtime/service.py`, `memory/service.py`, `tools/service.py`, `accesslog.py` |

## 8 Dec debug logging (branch `Debug_Logs`, from `Bug_Fix_1`)

### Why

During the end-to-end test a buyer's e-mail reply in a negotiation "froze" and nothing showed why: SigNoz held only
the API request spans and `docker logs` almost nothing. The code wrote about 90 log lines in all (none in the CRM
services, the router, the guards or the AI graphs), no line carried a deal or message id, and most refusals were
silent. Hamthan's decisions (8 Dec): docker logs **and** a local SigNoz; message texts and AI answers in the logs
in local debug mode only (masked, cut at 2,000 characters, refused in production); a `kx debug deal` command; a new
branch `Debug_Logs` from `Bug_Fix_1`.

### Work packages

| WP | What | Where |
|---|---|---|
| WP-G1 | Logging core: `bind_ids` / `bound_ids` (the ids every line carries), `content()` (texts, `KX_LOG_CONTENT`), `safe_fields()` (state allow-list: never a price, cost, markup, minimum or ladder), `KX_LOG_SQL`; production refuses the local-only switches; libraries never below INFO | `kx/core/logging.py`, `kx/core/settings.py` |
| WP-G2 | Library logs to SigNoz from `KX_APP_OTLP_LIBRARY_LOG_LEVEL`; Celery follows `KX_LOG_LEVEL` | `arifaa_pack/telemetry.py`, `cli.py` |
| WP-G3 | Request id + one `http.request` line; `http.refused` / `http.invalid`; jobs bind job, task, deal, message (`job.*` lines); `event.published`; no local variables in stack traces (they held job args and quote figures) | `arifaa_pack/accesslog.py`, `kx/core/errors.py`, `kx/core/jobs.py`, `container.py` |
| WP-G4a | Automation: `message.received`, `email.parsed`, `outbound.requested / queued / refused / sent / failed`, `followup.scheduled`, approval ladder, `vendor.http` (Telegram token cut out) | `kx.automation`, `arifaa_pack/vendorlog.py` |
| WP-G4b | AI: `turn.started / routed / handover / finished`, `llm.done` on every model, `tool.call`, `guard.price`, `deal.ask / verdict` | `kx.agents` |
| WP-G4c | CRM / CMS: `state.changed` from `journal.record` (audit rows now keep the trace id), `deal.resolved`, `quote.needs_person`, `followup.on_hold`, `cms.changed` | `kx.crm`, `kx.cms` |
| WP-G5 | `kx debug deal <id or number>` (`--texts`, `--since-hours`) and `kx debug recent`: one deal's rows from three databases in time order, then "Waiting for:" | `arifaa_pack/debugstory.py` |
| WP-G6 | `live-test/compose/debug.yml`, `live-test/signoz/start.ps1` (SigNoz v0.129.0), `live-test/scripts/capture_logs.ps1` | `live-test/` |
| WP-G7 | `live-test/DEBUGGING.md`, RUN_FROM_SCRATCH §7, this plan, the progress log, FEATURE_MAP | docs |

Level rule: INFO = one line per business step, DEBUG = detail and texts, WARNING = a refusal or retry a person may
need to see, ERROR = a step failed for good (with its stack trace).

## 4 Dec bug report fixes (branch `Bug_Fix_1`)

### Why

Hamthan's report of 4 Dec (23:13), tested in Chrome against the CRM frontend (`vercel_version1`) and on a colleague's
stack: (1) on the website, a second product in the same visit replaced the first deal's product; (2) approving the
AI's quotation for a catalogue item said the product was not in the catalogue; (3) quantities must be talked in the
item's ERP unit (column D of the stock list), cartons only at packing, suggested by the AI and confirmed by the
buyer; (4) the AI's answers read as grammatically bad; (5) Telegram is not connected from the website and the
context must be one across channels; (6) an ERP import in the CRM does not update the CMS; (7) CRUD for all data,
every delete soft, a deleted-items view for the manager and the MD, exactly one MD who is never deleted. Decisions he
gave before the run (4 Dec, 23:13): soft delete + deleted view; Telegram by deep link; live test from the Desktop
repo with test contacts only; doubts go to OPEN_QUESTIONS (part 1.7).

Each finding was reproduced or traced in the code first. The live test (Claude as the buyer, real Claude model,
`live-test/scripts/bugfix1_live.py`) checks every scenario and fails loudly; results in `live-test/results/bugfix1/`.

### Work packages

| WP | Finding | Root cause (checked) | Change | State |
|---|---|---|---|---|
| WP-F1 | (1) The second product replaced the first (#115 rule, decided 1 Dec, built WP-D6) | a. Every website message went to the visitor's NEWEST open deal: after the AI moved back to the first product's deal, the next message landed on the second deal. b. A line was matched by its words even when the item code named another product ("aluminium container" for both); a named line (`requirement_id`) took any other product. c. A product already on another deal opened a duplicate deal. d. A bare "make it 8" went to the current deal's line even when the buyer meant another deal. e. The AI never saw the line ids or the other deals in its turn. | `resolve_deal(current=)`; the conversation keeps the deal it moved to (`TurnStore.set_deal`, website `current_deal`, written channels too); `ProductKey` (item, website product, model numbers): a line never changes product, a product on another deal sends the AI there (`other_deal`), no duplicate deal; with several deals a quantity must name its line (`which_line` + `requirement_id`); line ids and other deals in every turn. | **done 4 Dec** (`15cb0cb`); live: two products = two deals, "back to the 8325, make it 8" updates deal 1 only |
| WP-F2 | (4) Grammar: "Arifa Pack.Yes, we make ..." on every website reply | `website/service.sentences()` dropped the space between sentences; the widget joins the SSE deltas | pieces keep their separator (`"".join(pieces) == reply`, hypothesis test) | **done** (`ac44539`); live: no glued sentence in any scenario |
| WP-F3 | (3) Quantities in units | the ERP unit (`1*1000 PCS`) was shown to the AI as "packing" and called a carton; "8 units" was saved as 8 with the unit "units", which the quote reads as 8 pieces (not 8,000) | the AI talks and saves quantities in the item's unit ("sold by the unit: 1 unit = 1*1000 PCS"); the line keeps pieces for pricing plus `spec.erp_units`; units given before the item is matched are converted once it is; the quote PDF says "units of 1000" instead of "cartons of 1000" (#114 wording) | **done** (`cc5e56c`); live: "1 unit is 1,000 pieces", 4 units saved as 4,000 pcs |
| WP-F4 | (3) Shipping cartons | no such step | `shipping_cartons` tool: the AI suggests a size (the product's `spec.shipping_carton_pcs`, else its own packaging knowledge, said as a suggestion), the buyer confirms or chooses; the backend counts whole cartons (rounded up) and keeps the plan on the line (`carton_pcs`, `cartons`, `carton_plan`); the AI sees it in the deal facts | **done** (`cc5e56c`); live: cartons only at the packing question |
| WP-F5 | (2) "No such product in the catalogue" at approval | the deal line named the website product ("Container & Lid (8342)": several ERP items) but no catalogue item; pricing refused with "requirement needs a matched catalogue product" and staff had no way to pick the item (lines were AI-only). The stock list has no 8345: the report is taken as the 8342 (OPEN_QUESTIONS #158) | 422 `line_not_matched` names the line (`requirement_id`) and the candidate items; `POST /v1/deals/{id}/requirements` and `PATCH .../requirements/{line}` for staff | **done** (`c5c6c2b`); live: the AI-quoted 8342 container approved by the salesperson (200) |
| WP-F6 | (7) One MD, never removed; the manager near-MD | unlimited MDs (an MD could create MDs); an MD could deactivate itself or demote another; an admin could edit the MD's details | `create_user` refuses a second MD (`md_exists`; API, CLI, first-run); the MD row: no role change, no deactivation, no delete, edited by the MD only (`md_protected`); the manager manages users (not the admin's or the MD's account); `users_one_md` index (crm_0031, guarded) | **done** (`027cbec`, `45753fd`) |
| WP-F7 | (7) CRUD, soft delete, deleted-items view | no delete routes; the few deletes were hard (CMS drafts, never-published documents) | crm_0031 / cms_0003 columns; CRM `DELETE` deals, lines, contacts, companies, products, tasks, users; `GET /v1/deleted` (what, who, when, why, how), history, restore (manager / MD, MFA); CMS `DELETE` document (unpublished first), media soft delete, `GET /v1/cms/deleted`, restore as a draft; deleted rows leave every list, the AI's lookups and deal edits. Never deleted: a deal with an order or payment, a contact with open deals, the MD, your own account | **done** (`45753fd`); gaps listed in OPEN_QUESTIONS #166 |
| WP-F8 | (6) ERP import does not reach the CMS | only the product workbook sent content to the CMS | `catalogue.erp_packings_changed.v1` per linked website product (packings only; no price, cost or stock); the CMS saves the packing text (`qty`) as a draft; nothing created, no draft when unchanged; `cms_products_updated` in the import's answer | **done** (`59eb6e6`) |
| WP-F9 | (5) Telegram from the website | a bot cannot message a phone number first; `/start <payload>` was turned into "Hello" and dropped | `offer_telegram_link` (website): a t.me link with a signed 24 h token (`kx.core.signed.link_token`, nothing stored); `/start <token>` joins the chat to the same contact and deal (`link_telegram`), the conversation continues there with the website chat as context; the payload is never stored | **done** (`40e19fe`) |
| WP-F10 | (1) A visit opened new deals | every new website session is a new visitor (a mic tap after typing, an expired token, a new tab); after a D-4 merge the empty stub kept the visit, so the next message opened a new empty deal | `POST /v1/public/sessions/{id}/renew` (same session; voice consent; up to 24 h after expiry); the merge moves the visit to the matched buyer | **done** (`fa38562`); the widget change is in the hand-off |
| WP-F11 | (4) Grammar: odd replies | the claims / spec guards glued lists into one line and each added its own "Our team will confirm" line; no clarity rule; "so the quotation can reach them there as well" contradicted one-channel quotes | one confirm line in all, before the closing question, line breaks kept (`guard/text.py`); the prompt asks for complete sentences, no internal words, at most three sentences and one question | **done** (`5a67b7e`) |

The frontend changes these need are in `docs/handoff/BUGFIX1_FRONTEND_CHANGES.md` (CRM, CMS, website).

---

## 2 Dec end-to-end test fixes

### Why

The 2 Dec live test ran the three frontends (CRM, CMS, website) against the backend on a fresh database. It found
backend defects. Each one is checked against the code and the documents before the code changes. Frontend defects
are not changed here: they go to the frontend developers in `docs/handoff/E2E_TEST_REPORT.md`.

### Work packages

| WP | Finding | Checked against | Change | State |
|---|---|---|---|---|
| WP-E1 | CMS-CONFLICT-01: two editors open the same published document (no draft yet). A saves, which creates the draft. B then saves with `revision: null` and silently overwrites A's draft. | CMS_API.md: "Send the `revision` you loaded; if a colleague saved meanwhile the answer is 409 and nothing is overwritten" and "`revision` … null for a new draft". SRS §7 (draft → preview → publish). The internal callers (`drafts.py`, `site_import`, `restore`) already send the open draft's revision. | `kx/cms/content/service.py` `save_draft`: when a draft exists and `revision` is null, answer 409 Conflict. A DB test for the two-editor case. | **code done 2 Dec**: `packages/kx-cms` tests 29/29 pass in the Linux runner (`test_two_editors_from_the_live_version_cannot_overwrite_each_other`); **re-checked live**: CMS guard run 25/25 |
| WP-E2 | WEB-05 (blocker): the website AI answered "the assistant is busy" (503) when a buyer asked for a quotation or gave contact details (S2 turns 2-3). Cause, from the Phoenix traces: Claude's adaptive thinking block is signed against the conversation prefix; the role prompt changes between model calls of one turn (site actions shown, deal facts after `update_requirement`), so Claude refused the next call (400 "Invalid `signature` in `thinking` block ... bound to a different conversation"). Every later call fell back to Gemini, which kept calling tools until LangGraph's step limit (30): `GraphRecursionError`, before the agent's own 10-call limit could hand over. Hidden with it: when the 10-call limit does end a run, the middleware's note "Model call limits exceeded: run limit (10/10)" would have been sent to the buyer as the reply. | WEBSITE_API.md §4 (errors are for real failures); the never-silent decision (OPEN_QUESTIONS part 3, 28 Nov); `runtime/service.py` ("call limit hit or empty answer: hand over rather than go quiet"); CLAUDE.md (every reply passes the guards; vendors through the field adapter). Reproduced against the real Claude API: without the setting the second call is refused with exactly this 400; with it the turn ends normally. | `kx/agents/llm/service.py`: Claude gets `thinking.block_binding.prefix_mismatch_behavior = "drop_block"` and the `thinking-binding-controls-2026-08-01` beta. `kx/agents/runtime/service.py`: `RECURSION_LIMIT = 100` (room for the 10-call limit); a `GraphRecursionError` in the conversation agent hands over instead of failing the turn. `kx/agents/graphs/conversation.py`: `final_reply` treats the call-limit note as no answer (hand-over line). Tests in `tests/test_graphs.py`, `tests/test_routing.py`. | **done 2 Dec**: `kx-agent-framework` 278/278 (Linux); **re-checked live**: the S2 quotation and contact turns answer (no 503) |
| WP-E3 | KB-01 (major): the AI's knowledge base stayed empty for the whole test (0 documents, 0 chunks): all 243 `kb.content_published` jobs failed with "Name or service not known". The stack had no embedding server, and indexing has no fallback: `kb_chunks.embedding` was NOT NULL, so a publish while the embedding server is unreachable is retried five times and dropped. The same would happen in production during any embedding outage: newly published content would silently never reach the AI. | Fallback plan (Knowledge search: "Full-text only" when the embedding call fails; "a vendor without its key or URL is left out"); D28 / D47 (`kx reindex` re-embeds chunks of another model); the search already reads chunks of another model with full-text. | Alembic `agents_0009`: `kb_chunks.embedding` may be NULL. `kx/agents/knowledge/service.py`: when embedding fails, the indexer stores the chunks with no vector and `embedding_model = 'none'` (warning `kb.indexed_without_vectors`); full-text finds them at once; `kx reindex` or the next publish of the same document adds the vectors. `orm.py` follows. DB test in `tests/test_db.py`. | **done 2 Dec**: 278/278 + migrations 36/36 (Linux); **re-checked live**: the 243 failed jobs re-run gave 223 documents |
| WP-E4 | CRM-01 (major) + CRM-14 (minor): price tiers added one at a time in the CRM product panel each became their own price-list version (`valid_from = now` per tier), so only the last one priced: 20,000 pcs got 422 "outside the price tiers" although a 1,000-49,999 tier was entered. The panel also listed superseded tiers as current, and a panel-priced item stayed unquotable. | SRS §10 (tiers pick the price; a change affects new quotes only), §11.1 step 1, §7A.2 and §20 item 7 (tier editing on screen); D8 (an imported item is quotable once a manager prices it); D22 (the manager's own quotable switch stays theirs); CRM_API.md price-tier routes. Verified by the analyst and an adversarial reviewer (2 Dec workflow). | `kx/crm/pricing/price_list_service.py`: a tier without a date joins the version in force; a dated tier that starts a new version copies the tiers in force on that date, minus the ones it replaces; the first price makes the item quotable, removing the last current tier makes it unquotable; `tiers_for` returns the current and scheduled versions with `status` (`?history=true` adds superseded ones). `screens/router.py`: `PriceTierOut.status`, the `history` query parameter. DB test in `tests/test_screens_db.py`. `make handoff` afterwards. In the live data, 8325-01 and 8325-02 must be priced again (their two old one-tier versions stay). | **done 2 Dec**: `kx-core-crm` 366/366 (Linux); **re-checked live**: two current tiers, 20,000 pcs priced at 0.42 |
| WP-E5 | CRM-04 (major): the salesperson's home said "3 waiting for you" while the inbox was empty. The dashboard counted approvals by `approver_user_id` (the manager's special-price step names the deal owner as approver) and open tasks of every kind, including `phone_unreached`, which the inbox does not show. | SRS §20.2 (the salesperson's dashboard), §8.2 step 4; CRM_API.md (both endpoints). Verified by the analyst and an adversarial reviewer. | `kx/crm/reports/dashboards.py`: "waiting for me" counts approvals ASSIGNED to the salesperson and only the task kinds the inbox shows (`inbox.TASK_KINDS`, exported in `inbox/api.py`, a reviewed interface addition); buyer messages and unverified e-mails are not counted (they have no closing condition). DB test in `tests/test_records_reports_db.py`. Not in this change (planned, below): showing `phone_unreached` and `optout_review` tasks in the inbox with a way to close them. | **done 2 Dec**: `kx-core-crm` 366/366 (Linux); **re-checked live**: waiting for me = inbox |

**Verification of WP-E1 … WP-E5 (2 Dec):** Linux runner (production image): `kx-cms` 29/29, `kx-agent-framework` 278/278,
`tests/db` (migrations up and down) 36/36, `kx-core-crm` 366/366; ruff, mypy --strict and import-linter clean. Live, on
the rebuilt image: the 243 failed indexing jobs re-run gave 223 documents and chunks (WP-E3); the 8325-01 panel tier
joined the current price list and the 20,000-pcs quote priced at 0.42 (WP-E4); "waiting for me" equalled the inbox
(WP-E5); WP-E1 and WP-E2 in `docs/handoff/E2E_TEST_REPORT.md` section 6.

**Built 3 Dec (found by the test, checked by the analyst and the reviewer; built at Hamthan's request):**

| WP | Finding | Change |
|---|---|---|
| WP-E6 | CRM-10: a manual deal with a FULL requirement gets no first quote (#103) | `on_deal_qualified` (automation `jobs.py`) also drafts the first quote through a shared `quotes.api.draft_first_quote` (moved from `gateway.request_quote`: `PricingNeeded` opens `pricing_needed`, `QuantityOutsideTiers` the quantity change request), inside a savepoint so the Requirement Summary still goes out |
| WP-E7 | API-01: a fresh install has no way to create the company's WhatsApp numbers, sales address or templates | a `kx channels add` command (or an admin `POST /v1/admin/channel-accounts`) and the templates from the Meta / SES set-up; go-live checklist step |
| WP-E8 | CRM-04 (rest): `phone_unreached` and `optout_review` tasks are never shown in the inbox | add both to the inbox kinds; one open `phone_unreached` per deal (keep the strongest reason); close it when the number becomes reachable ("not confirmed": when the buyer answers); `POST /v1/tasks/{id}/done` for the assignee, manager and MD |
| WP-E9 | CRM-03, CRM-15, CRM-16, CRM-17, CRM-18b: data the CRM screens need | quote lines with `brand`, `carton_qty`, `cartons`, `carton_price`; the company on the contact; `GET /v1/quote-versions/{id}/pdf`; no `payment_terms_text` on v1 quotes (#7); `team_mobile` in `PATCH /v1/company` (#125); refuse to issue a quote while the letterhead has placeholders in production (CRM-18) |
| WP-E10 | CMS-PREVIEW, CMS-AUTHOR | `POST /v1/cms/preview-token` takes `{collection, key, locale}` and returns the URL with the page path; staff name as a token claim, stored as `author_name` / `published_by_name` (cms migration) |
| WP-E11 | CRM-07b, CRM-19b | reopening a LOST deal pauses follow-ups instead of taking over every channel (update `test_srs_11nov_db.py`); the ERP auto-link refuses a colour mismatch |
| WP-E12 | API-02 … API-05 | the Postman environment's `quote_sku` default; voice 422 text when no voice server is configured; OpenAPI: problem+json 422, content 404s, the chat stream events; log and alert a switch to the standby model |
| WP-E13 | CRM-09 / #138 (decided 3 Dec): when the AI does not make the final quote, alert the staff; the staff then make it, as the worst case only | (1) `POST /v1/deals/{deal_id}/final-quote` `{note?}`: the deal's salesperson, the manager or the MD (admin 403); only when the latest quote version was sent and the deal is in QUOTATION or NEGOTIATION; idempotent (a pending final version is returned, not doubled); it calls the AI's own `negotiation.mark_agreed`, so the final version and Approval 2 (MFA) are the same; audit and timeline say "staff fallback". (2) The alert: when a buyer writes on a deal with a sent quote and the AI does not answer (an unverified e-mail, a taken-over channel, the AI paused or handing over), one open `final_quote_needed` task for the salesperson (in the inbox, counted in "waiting for me") and a staff notification; it closes when a final version exists. SRS §14 step 10 stays the normal path |

**Verification of WP-E6 … WP-E13 (3 Dec):** Linux runner (production image), every package: `kx-core-crm` 390/390,
`kx-core-automation` 281 (0 failed, 4 skipped: no local redis-server), `kx-cms` 29/29, `kx-agent-framework` 285/285,
root `tests/` 560 (unit, spec, migrations up and down incl. `crm_0029` and `cms_0002`; 1 skipped: needs Redis):
1,545 tests, 0 failures. ruff, ruff format, mypy --strict (360 files) and import-linter (13 contracts): clean.
Found and fixed on the way: a hand-entered deal's own test sent no buyer name (#103 needs it while the phone is
unverified: the code was right); a "not confirmed" phone task now stays open until the buyer answers (a number
that only takes deliveries may still be someone else's), while "not sent" closes when the number works;
`test_won_lost_db.py` expected the old reopen takeover (WP-E11 now pauses the follow-ups); a 1 Dec automation
test drew random `+9715x` numbers, some of them invalid. Handoff pack regenerated (`make handoff`): every CRM and
CMS operation documents its problem+json errors. Not yet re-checked live: Hamthan's Postman run
(`live-test/RUN_FROM_SCRATCH.md` §6) covers them.


**3 Dec answers (Hamthan) and what Claude missed: WP-E14 … WP-E22.** The answers to OPEN_QUESTIONS #126 … #142
(recorded in OPEN_QUESTIONS part 3, 3 Dec) and two clarifications asked the same day. Built in this order; each
with unit or DB tests; then the live tests on the real platforms (Telegram first, then e-mail to outside addresses).

| WP | Decision | Change |
|---|---|---|
| WP-E14 | #133: no buyer name → a plain general greeting | `kx/crm/quotes/pdf.py`: when the name is empty the greeting becomes the editable text `buyer.greeting_nameless` ("Hello" / "مرحباً") for the quote message **and** the Requirement Summary caption (which said "Hi , here's …") |
| WP-E15 | #142: the four switches no code reads are commented out now, deleted before go-live | `kx/crm/admin/router.py` and `_shared/settings.py`: `price_scraping`, `news_digest`, `indicative_price_range`, `ai_outbound_calls_uae` are left out of the Settings screen and refused by PATCH (`RETIRED_FLAGS`, marked "delete before go-live"); the rows stay until the go-live migration (GO_LIVE_CHECKLIST) |
| WP-E16 | #126: every product must have a price; a missing one warns the manager | when a quote cannot be priced because a catalogue item has no price (no tier, not quotable, no list price; not a printed or custom request), the manager and the MD get a staff notice (once per product a day) besides the salesperson's "Pricing needed" task; `GET /v1/catalogue/unpriced` lists every sellable item without a current price (manager / MD) |
| WP-E17 | #128: a deal sitting at READY_TO_CLOSE is reminded | entering READY_TO_CLOSE schedules (job table) a reminder to the salesperson after 2 working days and to the manager after 4, each only if the deal is still READY_TO_CLOSE with no payment recorded; a new notice key per step so a replay sends once |
| WP-E18 | #129, #130, #131 (rule A, confirmed 3 Dec): a list-price quote has **no end date**; it expires only when a CRM price of one of its products changes, and the updated quote is re-sent. A quote with a negotiated step or an approved special price expires after 7 days (validity) and is left out of the re-price. The PDF's "prices valid on <date>, check with our team" line stays | `issuing.py`: `valid_until` only for a negotiated / special-price version; the PDF's "Valid until" row and the message's "valid until" only when set (new text `buyer.quote_body_open`); no expiry reminder (day 5 is a normal follow-up) without an end date. `expiry.py`: no silent extension; a CRM price change (event `price_list.changed` from tier create / update / delete and the price-list import) expires every open list-price quote whose price changed, stops its follow-ups and drafts the re-quote at today's prices for approval (the usual approval 1 and reminders, the manager notified); the manager's one click re-prices rises as well as drops (still never a negotiated one, never another item); a negotiated quote at its 7-day end expires (re-quote when the price changed; otherwise the salesperson is told) |
| WP-E19 | #140 and the 3 Dec stop rule: **a stop counts only on the channel it is said on** (WhatsApp STOP stops WhatsApp, an e-mail unsubscribe stops e-mail, Telegram /stop stops Telegram, "stop calling me" on a call stops calls). **The website chat is never stopped** and carries on; nothing is stopped from it or from another channel. A deletion request (#124, #132) still stops everything | `kx/core/optout.py` `where_said(stop, channel)` replaces `on_channel` (website → no stop; a phrase naming another channel → no stop there); WhatsApp / e-mail / Telegram inbound, the e-mail unsubscribe link and header, the AI's stop reading and its `record_stop` tool use it (no "all" scope from a buyer's words); the confirmation says the stop is for this channel; the AI's prompt tells a buyer how to stop another channel there; website turns record no stop |
| WP-E20 | #132: a buyer's deletion request deletes their information | `retention.anonymise_contact` also deletes the buyer's stored files (sent quote PDFs, payment proofs) and clears payment references and notes; numbers and amounts stay without any personal data |
| WP-E21 | #141: monitoring that stops must alert | `infra/server/signoz/alerts/kx-api-no-logs.json` (no `kx-api` log for 15 minutes → alert) with the import command in `infra/server/README.md`; created and tested on the local SigNoz |
| WP-E22 | #127 (Telegram first; the WhatsApp template cost is discussed once real WhatsApp access exists), #136 (go-live blockers, decided by Claude from the business flow), #139 (Telegram sends the WhatsApp wording as plain text: confirmed), the stale lines found on 3 Dec | OPEN_QUESTIONS, this plan's header, GO_LIVE_CHECKLIST ("Blocks go-live" / "After go-live"), V1_PROGRESS, the hand-off pack |

**Verification of WP-E14 … WP-E22 (3 Dec):** `kx-core-crm` 399/399, root `tests/` 561 (560 passed, 1 skipped: needs Redis; scenarios, spec, unit, migrations up and down incl. `crm_0030`), `kx-core-automation` 281 (277 passed, 4 skipped: no local redis-server), `kx-agent-framework` 288/288, `kx-cms` 29/29: 1,558 tests, 0 failures (5 skipped). ruff, ruff format, mypy --strict (362 files) and import-linter (13 contracts): clean. Found and fixed by the run: a stop for calls was confirmed with a WhatsApp message (now only on the channel the stop was said on), the tests that still expected "every channel", and three set-up slips in the new tests. Hand-priced lines keep the 7 days like negotiated ones (found in review: their price is a person's decision, so a catalogue change would never end them). Not yet tested live: the real Telegram and outside e-mail tests (`live-test/RUN_FROM_SCRATCH.md` §8) and the SigNoz alerts on Hamthan's SigNoz.

**3 Dec live Telegram test fixes: WP-E23.** Found by the real Telegram test (Hamthan the salesperson, a colleague the
buyer on @ArifaPackbot, the real Claude model; report `live-test/TELEGRAM_LIVE_TEST_3DEC.md`). One work package,
four defects, each with a unit test.

| WP | Defect found live | Change |
|---|---|---|
| WP-E23 | (1) A message the system starts (the quote's cover note, a hand-over, the reply when an approval ends) sent the model an **empty user message**; Claude and Gemini refuse it (400), every model failed and the buyer got only "Let me check with our sales team." (2) A buyer asking for **foil** was shown only containers: "foil" is also a container synonym ("foil container"), so 30+ containers tied with the 4 foil rolls, which sort last and fell off the list of 8. (3) The AI **added the lid** the buyer never asked for (the prompt said a container and its lid are two lines). (4) The AI promised the quotation **"by email"**; the CRM sends it once, to one channel (the buyer's preferred one: Telegram); and it recorded the buyer's e-mail consent as given in the **website chat** | (1) `graphs/compose.py`: an empty buyer turn carries a plain prompt (`NO_BUYER_TEXT`). (2) `tools/site.py` `_score`: a word in the product's own name, reference or packing counts twice a family synonym. (3) `roles/registry.py` and `describe_variants`: save only what the buyer asked for; a matching lid may be asked about once, never added. (4) `tools/service.py`: `request_quote` tells the AI the one channel the quote goes to (`quote_destination`, the CRM's rule) and forbids promising a second; `set_contact` records consent on the conversation's channel, never the model's guess |
| WP-E23 (cont.) | Found by the scripted Telegram buyer (the same stack on the fake Bot API, real Claude, every message through the real webhook, CRM and guards; `live-test/scripts/telegram_sim_buyer.py`). (5) "list the products" got no list: the fast model (D27) knew nothing of the range. (6) The AI talked about its tools ("I couldn't find a match for the general word 'packaging'"). (7) "Hello again" in later replies, and a request for phone or email in every reply. (8) "AED 0.406700 per piece": the database's six places copied from the prompt. (9) "Total: AED 1,500.00" beside a quotation of AED 1,575.00 (VAT included). (10) **A Telegram buyer who wrote "my mobile +971…" got no quotation**: the AI set `preferred_channel` "phone", the CRM's fallback order put WhatsApp first (its address falls back to the phone) and the quote went to a WhatsApp the buyer never used, blocked (window closed); the AI also told the buyer "to the channel you chose, which is phone" | (5) `runtime/middleware.deal_facts`: ARIFA'S PRODUCT RANGE from the CMS site map on every channel. (6) `find_products` with no match returns the range to offer; base rule: never talk about tools or searches. (7) `AgentContext.replied_before` → "you have already greeted this buyer"; the contact question at most once every three replies on every channel (it was website-only). (8) `kx.core.money.plain` wherever an amount enters a prompt. (9) the agreed terms say "total before VAT". (10) `quotes/grants.py`: without a written preference Telegram comes before WhatsApp (a Telegram chat exists only when the buyer wrote to the bot; #116, #127); the order update likewise (`orders/service._buyer_chat`); `ContactView.quote_channel` carries the CRM's own answer and `request_quote` tells the AI exactly that; `set_contact` sets a preference only when the buyer states one |
| WP-E24 | Running the backend from a Windows terminal (Hamthan, 3 Dec: "my code won't load .env"): nothing read `.env` outside Docker, so `uv run kx migrate` used the defaults (`crm_app:dev@localhost:5432/crm`); after that, psycopg refused Windows' default event loop; and a hand-edited `54321:54321` port mapping reached nothing | `arifaa_pack/envfile.py` + the `kx` console script's `entrypoint()`: `.env` of the current folder, never over a variable already set (`KX_ENV_FILE`, `none`); tests call `cli.main` and read no `.env`. `arifaa_pack/aio.py`: every loop the app starts is a SelectorEventLoop on Windows (`aio.run`, the Celery worker's loop, uvicorn's `loop=`); Linux unchanged. `docker-compose.yml`: `KX_DEV_PG_PORT` / `KX_DEV_REDIS_PORT` set the host side only. Runbook `RUN_FROM_SCRATCH.md` §9, `LOCAL_DEV.md`, `.env.example` |

**Planned before go-live (decided 4 Dec, Hamthan; OPEN_QUESTIONS #152): WP-E25.** Not built yet; documents only.

| WP | Decision | Change |
|---|---|---|
| WP-E25 | **Stalwart on the server is set up by a script, not its admin page.** Stalwart Community (free) stays the mail server (server plan v2). After its first set-up Stalwart accepts its admin page only from its own address, so the page through an SSH tunnel fails ("Unknown client id"); its API does everything the page does (proven locally 3-4 Dec by `live-test/scripts/stalwart_setup.py`, `stalwart_unban.py`, `stalwart_webadmin.py`). The paid Enterprise edition is not needed: the message history is in `automation.outbound_messages` / `inbound_messages`, the deal timeline and Stalwart's log in SigNoz | A server script (e.g. `infra/server/stalwart/setup.py`), run once inside the api container on the server (Stalwart's admin port is never public), with the one-time recovery admin: finish the first set-up (server name `mail.<domain>`, domain, DKIM keys, logs to the container output, restart); the `sales@<domain>` account (password = `KX_AUTO_STALWART__PASSWORD` in `/opt/kx/secrets/pack.env`); the relay route `ses` (`email-smtp.<region>.amazonaws.com:587`, STARTTLS, the SES SMTP user, secret from the variable `SES_SMTP_PASSWORD`); the delivery rule (own domain -> local, else -> `ses`); a real certificate for `mail.<domain>` (other mail servers check it on port 25; how: ACME through Cloudflare DNS or a certificate file, chosen when built); the never-ban list = the `kx-mail` network only (outside scanners stay bannable); the send limit raised (#71); the DNS records printed for Cloudflare (MX, SPF, DKIM from Stalwart's keys, DMARC); Stalwart's own admin password saved to `/opt/kx/secrets/` (0600), never printed. Then the recovery-admin variable is deleted and Stalwart redeployed (M13). Safe to run again. Updates: `infra/server/README.md` §3 step 4, the `compose.mail.yml` header, `docs/GO_LIVE_CHECKLIST.md` C5, `docs/DEPLOYMENT.md` first-deploy step 5 |

**To do (found 4 Dec in the Postman test; OPEN_QUESTIONS #153, #154, Hamthan answers later): WP-E26, WP-E27.**
Not decided, not built; documents only.

| WP | Problem | Proposed change |
|---|---|---|
| WP-E26 | **Logs that say what happened, why, and exactly where** (#153; Hamthan 4 Dec: "proper reason in each log and error: which function, code, line, file, package, library; easy and fast to understand the action, the issue and the warning"). Today a refused request writes no log line (only uvicorn's access line `"POST /v1/auth/mfa/totp HTTP/1.1" 401`, the reason only in the answer body); no line names its file, function or line; library lines print only their message (no library, level or time); Python warnings and business actions are not in the logs; the local logs are JSON | **One shape for every line**, readable on the PC and searchable in SigNoz: `time  LEVEL  event  why  at package/file.py:line function  [library]  request= user= role= deal= job=`. (1) `kx/core/logging.py` `configure_logging`: structlog `CallsiteParameterAdder` (module, file, function, line) on every app line; the standard-library loggers (uvicorn, Celery, SQLAlchemy, httpx, OpenTelemetry) through the same structlog `ProcessorFormatter`, so they show time, level and the library's name; `logging.captureWarnings(True)` for Python warnings; the console renderer (one coloured line) when `KX_LOG_JSON=false`, JSON with the same fields when true. (2) `kx/core/errors.py` `install_problem_handlers`: one WARNING line per refused request (status, error code, `detail`, method and path, user id and role) with **where it was refused**: file, function and line of the `raise`, taken from the exception's traceback (the call site of the log would only name the handler); a `RequestValidationError` handler that logs which field was wrong and why (never its value); a catch-all for unexpected errors: ERROR with type, message, full stack and a one-line summary "failed at <our file:line function>, inside <library>" (the last frame in `kx`/`arifaa_pack`, and the library of the frame that raised). (3) `kx/crm/auth/router.py` `_refuse`: names the sign-in step (password, email code, authenticator, change password) and the reason. (4) `kx/crm/_shared/journal.py` `record`: one INFO line per business action (action, entity, id, actor role), so the log tells the story of a deal. (5) `arifaa_pack/celery_app.py`: a failed or retried job logs task name, job id, attempt, deal id and the same "where" summary. (6) `live-test/compose/live.yml`: `KX_LOG_JSON` from `.env`, default `false` locally (readable); the server keeps JSON. (7) Masking unchanged (`mask_pii`): never a password, code, token, email, phone or request body. (8) Runbook `RUN_FROM_SCRATCH.md` §7 "Reading the logs": the fields, and filters such as `Select-String "WARN|ERROR"`. Tests: one per refused status, a 500, a library warning, a job failure, and that no secret appears in any line |
| WP-E27 | **Monitoring-export noise on the local stack** (#154). Without SigNoz running, every app container prints "host.docker.internal:4318 ... Network is unreachable" several times a minute | `live-test/compose/live.yml`: `KX_APP_OTLP_ENDPOINT: ${KX_APP_OTLP_ENDPOINT:-}` (empty = no export), set in `.env` only when `make up-obs` runs; `arifaa_pack/telemetry.py`: the `opentelemetry.exporter.otlp` loggers at ERROR, so an outage shows once. Runbook `RUN_FROM_SCRATCH.md` §7 |

**Built 4 Dec (Hamthan's CRM test, 3 days: deals moved through stages with nothing behind them): WP-E28.**

| WP | Defect | Change |
|---|---|---|
| WP-E28 | **A stage needed nothing.** The stage button (`POST /v1/deals/{id}/stage`) moved a website-chat deal with no product, no contact and no quote NEW → QUALIFIED → QUOTATION → NEGOTIATION, every move 200. `check_transition` checked only the stage map, LOST's reason, WON's payment and (since #104) READY_TO_CLOSE's Approval 2; the unit test `test_happy_path_is_allowed` even asserted every move passes with no facts. Harm: the AI stopped asking for the missing fields, told the buyer "your quote is pending" with no quote and could no longer draft one (its tool needs QUALIFIED); no Requirement Summary, no qualification level; PAYMENT without the advance; WON through the button without the order. The same kind of hole elsewhere (audit of every CRM state change): a payment recorded in any stage; quotes revised after Approval 2, even on WON deals (re-sent a final quote); a sent final quote, reopened, revised as "final" (Approval 2 and READY_TO_CLOSE without the buyer agreeing); a change request "resolved" with the quote it asked to change; the manager's special price on closed deals or above the offer; Shipped without tracking, statuses dated in the future; a special price rejected on the approval screen left the buyer's request open for ever | `kx/crm/rules.py`: `StageFacts` (all False: fail closed) and `STAGE_GATES`, one fact per stage (QUALIFIED basic level §8 #103; QUOTATION a quote waiting for Approval 1; NEGOTIATION a quote approved and sent; READY_TO_CLOSE the latest version is the approved final; PAYMENT / WON the advance), `next_stages`, `missing_for_basic`. `deals/service.py` `move_stage` reads the facts from the database (`stage_facts`), never from the caller; `DealDetail.next_stages`. `deals/router.py`: QUALIFIED by hand through `try_qualify(accept_basic=True)` (level, `deal.qualified`, summary); PAYMENT / WON `422 own_action`. `orders/service.py`: payment only in READY_TO_CLOSE / PAYMENT, written before the stage move; Shipped needs `tracking_ref`; no future dates. `quotes/service.py`: revise only in QUOTATION / NEGOTIATION; a final stays final only while it waits for Approval 2. `change_requests/service.py`: resolve with a version newer than the request's. `negotiation/service.py` `manager_offer`: QUOTATION / NEGOTIATION, not above the current offer. `approvals/service.py`: a rejected special price closes the request and gives the salesperson the "tell the buyer" task (#101). Guard against a repeat: a test fails if a stage is added to `TRANSITIONS` without a gate, and a hypothesis property checks every (stage, stage, facts). Tests: `test_rules.py`, `test_stage_gates_api_db.py`. Left for Hamthan: #155, #156 |

**Built 4 Dec (Hamthan's answer to #156): WP-E29.**

| WP | Decision | Change |
|---|---|---|
| WP-E29 | The manager's (or MD's) special price goes to the buyer straight away, no salesperson approval (#156) | `kx.core.events.SPECIAL_PRICE_SET` + `SpecialPriceSet`; `negotiation.manager_offer` emits it when the chat is handed back to the AI (`resume_ai`, the default); `kx.agents.handlers._special_price` has the AI (deal-closer role) tell the buyer once on their WhatsApp / email / Telegram chat, through the price guard (the price is an approved one); not on a taken-over channel; a website-only visitor gets it at their next message. Tests: `test_special_price_to_buyer.py`, `test_stage_gates_api_db.py` |

**Built 4 Dec (full SRS-vs-backend review, every finding re-read in the code before the fix): WP-E30 onwards.**

| WP | Finding (SRS) | Change |
|---|---|---|
| WP-E30 | §8.1 consent. (1) "delete my information, don't contact me again" matched the "don't contact me" rule and stopped only the channel it was written on; the deletion rule (every channel stops, the manager is alerted, #124) never ran. (2) Step 7 "the buyer writes again later → a normal conversation restarts": every message to a stopped address stayed blocked for ever, so the buyer who wrote after STOP heard nothing (the confirmation says "To restart, message us any time"). (3) "send it by email as well" / "contact me by email or WhatsApp" unsubscribed WhatsApp | `kx.core.optout.match`: a deletion request is left to the conversation's deletion rule; "send it by email" / "contact me by email" removed from the rule phrases, and a message that adds a channel ("as well", "also", "or" …) is read by the AI. `outbound.service`: after a stop, the conversation's own messages (reply, quote, final quote, counter-offer, summary, staff reply) go to a buyer who wrote on that thread after the stop; follow-ups, re-order, order updates and notifications stay blocked (step 5, step 7). `repo.suppress` keeps the stop's time and moves it forward on a repeated STOP. Tests: `tests/spec/test_spec_optout.py`, `test_auto_optout_db.py` |
| WP-E31 | §10–§14 pricing. (1) §12.3 / §14.2: the AI confirmed the buyer's or the quote's quantity while the CRM drafted the final with another ("Deal at 0.2367" after trading up to 70,000 was confirmed as 50,000 pcs; "OK, 70,000 at 0.2433" was drafted at 50,000). (2) §5 / §7A.1: after the final quote (READY_TO_CLOSE, PAYMENT) the AI still offered ladder steps and could draft a second final quote, superseding the approved one. (3) §12.2 rule 5: a quantity revised into another tier kept the old price (10,000 × 0.28 → 50,000 × 0.28 instead of 0.25) | `CounterVerdict.quantity` (the final quote's quantity; an accepted larger quantity in the same tier counts, `load_ladder`); the deal graph confirms that quantity and total. After the final quote a price counter is a change request for the salesperson (`graphs/deal.py`), and the CRM refuses `evaluate_counter` / `mark_agreed` outside QUOTATION / NEGOTIATION (`reason: stage`). `revise_quote`: a quantity in another tier gets that tier's list price unless one is typed, and its list price is the ceiling. Tests: `test_deal_after_final.py`, `test_stage_gates_api_db.py` |
| WP-E32 | §16 / §22 follow-ups and buyer data. (1) Follow-ups went only to WhatsApp or email: a Telegram buyer got none (#127 Telegram first). (2) The AI's `schedule_follow_up` went through at READY_TO_CLOSE, PAYMENT, WON, on opted-out or paused deals. (3) A reply in the website chat or on a call did not cancel pending follow-ups (D63). (4) A dismissed LOST proposal came back every morning; a closing reminder marked done was made again (and the manager told again, #128 says once). (5) A deletion request (#132) left the buyer's words in change requests, task payloads, other timeline lines and the LOST note | `deals.followup_channel` (preference, else Telegram → WhatsApp → email, like the quote); `DealNextActionSet.preferred_channel` takes `telegram`. `gateway.schedule_follow_up` refuses after the final quote / closed / opted out / paused, and the AI tool says so. `gateway.record_message` (website chat, voice) runs `followups.on_buyer_message`. `lost_proposals._dismissed` (one proposal per silence), `closing._task_for` (one reminder per READY_TO_CLOSE period). `retention._erase_buyer_text`: buyer-text timeline kinds, change-request words and AI notes, task-payload keys, LOST note. The audit log is write-once (trigger): #157. Tests: `test_srs_review_4dec_db.py` |
| WP-E33 | The 2 Dec Postman run's bug tickets (ARIFA-001 … 013; answers per ticket in `docs/handoff/ARIFA_TICKETS_STATUS.md`) | ARIFA-001 the CMS search text and product id are hashed into the `ETag` (Latin-1 header: Arabic / emoji answered 500); 002 an overlapping tier is refused up front naming the tier (`tier_overlap`); 004 `PaymentIn` refuses unknown fields; 006 lead days min > max is a 422; 007 any looping graph hands over with the safe reply (`GraphRecursionError` in `_answer`); 008 the staff sign-in code mail gets 8 s per vendor (503 fast); 009 a dashboard period ending before it starts is a 422; 010 tiers / history of an unknown product 404; 011 the admin unlock also refills the account's sign-in rate bucket (`AuthThrottle.reset`). Not bugs: 003 (§15.3 / §3), 012 (#105, #34), 013 (D-5). Tests: `test_arifa_tickets_api_db.py`, `test_cms_db.py`, `test_auth_db.py`, `test_step_limit_handover.py` |

**Found by the 4 Dec SRS review, not fixed yet (each re-read in the code; to do, in this order of harm):**
§8 a returning buyer's message joins the open deal but its salesperson is not alerted; §17 / #113 no 12-hour background check on taken-over channels (holding line + re-alert); §5 a final quote blocked by the outbound gate (suppressed / bounced) leaves the deal at READY_TO_CLOSE with nobody told, and a bounced e-mail Requirement Summary is not reported (§8.2 step 4); §11.2 / #129 every PDF prints "Prices are valid for 7 days" although list-price quotes have no end date; §16 follow-up timing ignores the buyer country's weekend after the contact-hours shift; §11.3 "return to AI with a note": the note never reaches the AI; §12.1 / #115 only the first line of a multi-line quote is negotiated and "OK, go ahead" on two lines drafts no final quote; §12.2 the currency of the buyer's counter is ignored; §13.2 the change-request card gets no translation and no AI notes; §9.3 an assignment rule that narrows to an away salesperson sends the deal to the manager; §8 "not a buyer" (job seekers, spam) still creates a deal; §21 "quotes sent" counts only versions still `sent` now; §17 / #2 the CRM bell misses final-quote, WON, takeover and reassignment rows; §20.4 no read of the payment for the deal page; §6 consent wording over 500 characters loses a website enquiry; §7 / #93 not every saved CMS draft is kept; low: notes route on the deal (§7A.1), stage-move reason optional, change request does not move QUOTATION → NEGOTIATION, staff opt-out defaults to every channel (vs #147), assignment rule order, §8.2 "got it" on the website, free-samples setting unused, FINAL not printed on the PDF header, buyer block / delivery place on the PDF, line-total rounding on multi-line quotes.

---

## 1 Dec decisions plan

### Why

On 1 Dec Hamthan answered every open question (OPEN_QUESTIONS #2–#116) and the SRS was updated with his one-time
permission (every line marked *(updated 1 Dec)*, waiting for Arifa's written approval, #119). Many answers change
what the code does. The live check of the same day (`live-test/TEST_REPORT.md` §17) confirmed the follow-up
defect (#97) on live data and found two more (#117, #118). Each OPEN_QUESTIONS row names the exact code. *(Built
2 Dec: WP-D1 … WP-D16, see `V1_PROGRESS.md`. 3 Dec: #118's "every channel" was replaced by "a stop counts only where
it is said", #147, WP-E19; the quote expiry of WP-D3 by rule A, #129-#131, WP-E18.)*

### Decisions

| # | Decision (OPEN_QUESTIONS rows) |
|---|---|
| D62 | Follow-ups on days 2, 5, 10, 17, 24, each with its own job key; the days, the 2-in-7-days cap and the LOST delay (14 days after day 24) are constants in code, not settings (#32, #97, #99). |
| D63 | Follow-ups stop on a manual pause (salesperson, manager, MD), an open request, a taken-over channel, READY\_TO\_CLOSE, PAYMENT, WON, LOST and opt-out (an unclear stop pauses them until the buyer answers); a buyer reply cancels them, then either the new quote's sequence or, when the buyer stays with the current quote and goes quiet again, one fresh 2/5/10/17/24 sequence from the buyer's last message; after that only the salesperson restarts them (#98). |
| D64 | Quote expiry: reminder 2 days before; on expiry a catalogue price check (changed → a re-quote for the salesperson with the approval reminders, the old follow-ups cancelled; unchanged → the same quote and its follow-ups go on); after a price-list change the manager re-prices the open quotes with one click; quotes kept as AI context; a per-deal "keep refreshing" switch for the manager / MD (#100, 2 Dec). |
| D65 | The AI is never silent: open requests (deal-wide) with a holding line + follow-up question; channel takeover (READY\_TO\_CLOSE included) with a 12-hour fallback setting; resume by the salesperson, manager or MD; pausing the AI is a takeover (one channel or all, never the website chat; the 12 hours count working hours, 2 Dec); cross-channel context after confirmation; a guard block never pauses a deal (#113, #117, #7). |
| D66 | Below the minimum: alerts at 0 (salesperson + manager), 30 (salesperson, preferred channel), 60 (call), 120 (manager), in working hours (to confirm with Arifa, #122); the salesperson's preferred alert channel on the profile; only the manager or MD declines a special price, and a decline is told to the buyer by the salesperson while the AI keeps the buyer engaged (the AI handling it is v2); the 60-minute buyer clock in working hours (#101, #102, #18). |
| D67 | Inside the fixed list / minimum prices the AI decides how to negotiate; steps 2–3 no longer require more quantity, but never a jump to the minimum, and how fast deals reach it is monitored (#9, 2 Dec). |
| D68 | Qualification in two levels (basic → manual quote, full → automatic quote); a verified channel is enough (the name asked, not required, 2 Dec), country, city, company optional; every requirement line checked; READY\_TO\_CLOSE only through Approval 2; one deal per product (a container and its lid may share a deal), separate lines, several deals per contact (#103, #104, #115). |
| D69 | No payment or advance in quotes, messages or the AI; READY\_TO\_CLOSE takes over the buyer's channel; recording the advance optional in v1 (required in v2); bank details stay on the quote (2 Dec); the "open to discuss" line only hints (#7, #27, #22). |
| D70 | The MD is the master user; special prices alert the manager and the MD; Away reassigns deals to the backup for good; stock changes are audited (#14, #23, #105). |
| D71 | Staff notifications: in-app + browser (Web Push, VAPID) + WhatsApp by default, email optional, every channel the person has is used (#2). |
| D72 | Quote money: the country's currency with an AED reference line, line total = unit × quantity, quantities in pieces rounded up to cartons with the carton price; the quote states its date, prices valid on that date and the team's mobile number (#6, #8, #114, #125). |
| D73 | Stop words English + Arabic only, an AI stop rule for other languages, stop rules on website chat, read by meaning (all channels or one channel; no nudges after an opt-out; an anonymous visitor's stop ends the nudges for the visit when meant); silent email check; unclear contacts hold the quote and alert the salesperson; a buyer's request to delete their data opts them out and the manager deletes it (#42, #46, #118, #124). |
| D74 | ERP: PartNo + Brand + Unit, every brand for sale (ARF first, then other brands automatically), no stock words, cost for manager / MD, interim links with warnings (#80, #91, #92, #109, #110, #112). |
| D75 | A spec guard against the CMS's approved specifications; model numbers and product refs from the catalogue are never read as a capacity claim (#87, #117). |
| D76 | Website: each nudge kind once a visit, 90 s quiet time, none during voice; product pages on; the AI keeps qualifying after the enquiry form (#85, #86, #90). |
| D77 | Keep everything for now: nothing deleted or anonymised (no plumbing / run-log deletion, the §22 business rules switched off, no audio kept, voice notes transcribed); Telegram as a v1 buyer channel (server plan v2 §2 updated 1 Dec); remove the Payload leftovers (#73, #79, #106, #108, #116); a declined change request is told by the AI with the salesperson's reason while it keeps the buyer interested (2 Dec). |

### Work packages

Suggested order: WP-D1 (a defect) first, then WP-D4 (the biggest behaviour change) with WP-D2, then the rest.

| WP | What (OPEN_QUESTIONS rows) | Main code | State |
|---|---|---|---|
| WP-D1 | Follow-up keys per reason, cadence 2/5/10/17/24 as constants, remove the follow-up settings, LOST at day 38, templates `followup_4` / `_5` (#97, #99, #32) | `kx/automation/jobs.py`, `kx/crm/quotes/grants.py`, `kx/crm/rules.py`, `kx/crm/deals/lost_proposals.py`, settings + a CRM revision | **done 2 Dec** (crm_0019; `kx/core/followups.py`) |
| WP-D2 | Follow-up stops and pause / resume action; buyer-reply handling: new quote's sequence or one fresh one from the reply, then only the salesperson restarts them (#98) | `kx/automation/handlers.py`, `kx/crm/jobs.py`, `kx/crm/deals/router.py` | **done 2 Dec** (crm_0020; `kx/crm/deals/followups.py`; routes `/deals/{id}/followups/pause` and `/resume`) |
| WP-D3 | Quote expiry workflow with the catalogue price check, re-quote with the approval reminders, the outdated-quotes list and one-click re-price after a price-list change, per-deal refresh switch (#100) | `kx/crm/quotes/service.py`, `kx/crm/jobs.py`, `kx/automation/handlers.py`, a CRM revision | **done 2 Dec** (crm_0021; `kx/crm/quotes/expiry.py`; routes `/quotes/outdated`, `/quotes/outdated/reprice`, `/deals/{id}/quote-refresh`; #129–#131 interim as proposed) |
| WP-D4 | Never silent: open requests, channel takeover + 12 h fallback, resume roles, cross-channel memory, below-minimum ladder with the preferred alert channel and the salesperson telling a decline, READY\_TO\_CLOSE takeover of the buyer's channel, working-hours clock, guard blocks without pause (#113, #101, #102, #7, #117 part 2) | `kx/agents/router/service.py`, `kx/agents/runtime/service.py`, `kx/agents/memory/service.py`, `kx/crm/negotiation/service.py`, `kx/automation/alerts/service.py`, a CRM revision | **done 2 Dec** (crm_0022; `kx/crm/deals/takeover.py`; routes `/deals/{id}/channels/takeover`, `/channels/release`, `/offer/decline`; the declined change request told by the AI, #123) |
| WP-D5 | Negotiation: the AI judges steps 2–3, never a jump to the minimum, a report of how fast deals reach it (#9) | `kx/crm/pricing/engine.py`, negotiator prompt | **done 2 Dec** (`engine.CONCESSION_BASES`; the AI's `basis`; `ManagerBoard.minimum_reach`) |
| WP-D6 | Deal flow: qualification levels, manual-deal endpoint, Approval 2 before READY\_TO\_CLOSE, several requirement lines and several deals per contact (#103, #104, #115) | `kx/crm/deals/service.py`, `kx/crm/negotiation/service.py`, `kx/crm/approvals/service.py`, `kx/crm/gateway.py`, `kx/agents/tools/service.py` | **done 2 Dec**, the separate deal per product (D6b) too (crm_0023; `qualification_level`; `POST /deals`; #115 A fixed) |
| WP-D7 | Buyer texts: no payment / advance, payment holding line, indirect discuss lines (EN/AR) (#7, #27) | `kx/core/texts.py`, `kx/crm/quotes/service.py`, settings, `kx/agents/graphs/deal.py` | **done 2 Dec** (crm_0024; no payment wording; `ai.payment_to_salesperson`; #27 lines) |
| WP-D8 | Roles: MD master user, special-price alerts to the MD, Away → reassign to the backup, stock audit + history (#14, #23, #105) | `kx/crm/_shared/access.py`, `kx/crm/approvals/service.py`, `kx/crm/_shared/staff.py`, `kx/crm/orders/service.py` | **done 2 Dec** (MD = master user in `Principal.has` and `access`; MD alerted on special prices; Away reassigns; ERP stock audited) |
| WP-D9 | Staff notifications: notifications table + API, Web Push, alert channels used per person (#2) | `kx/crm/` (new `notifications/` slice), `kx/automation/alerts/service.py`, a CRM revision | **done 2 Dec** (crm_0025; `notifications/` slice; payload-less Web Push, `KX_APP_VAPID_PRIVATE_KEY`; email alerts; the CRM screens' service worker is the frontend's) |
| WP-D10 | Quote money: currency list, AED reference line, line totals, pieces + cartons (#6, #8, #114) | `kx/crm/pricing/price_list.py`, `kx/crm/quotes/`, `quote.html.j2` | **done 2 Dec** (`kx.core.currencies`; #8 line totals + AED reference; #114 cartons; #125 valid-on line + `team_mobile`) |
| WP-D11 | Opt-out and contact checks: EN + AR words, AI stop rule, website STOP, email domain check, unclear → hold + alert, deletion requests (#42, #46, #118, #124) | `kx/core/optout.py`, `kx/core/identity.py`, `kx/agents/website/service.py`, `kx/crm/quotes/issuing.py` | **done 2 Dec** except the email domain (MX) check, which needs a DNS library (a dependency decision); the one-channel stop still needs Arifa's approval (#119) |
| WP-D12 | ERP import on the real layout, brands, stock check without "limited", links + warnings, cost table (#80, #91, #92, #109, #110, #112) | `kx/crm/catalogue/erp_import.py`, `variants.py`, `kx/core/contracts.py`, a CRM revision | **done 2 Dec** (crm_0026; AppSoft layout, PartNo + Brand + Unit, the brand chosen when the quote is built, link rules + warnings, `erp_costs`; interim: a pack of 20 pieces or fewer is a retail pack, the ERP brand printed as written) |
| WP-D13 | Spec guard; claims guard ignores model numbers (#87, #117 part 1) | `kx/agents/guard/`, `kx/agents/tools/site.py`, `kx/core/contracts.py` | **done 2 Dec** (`kx.agents.guard.specs`; `ManifestProduct.specs` from the CMS; model numbers are never a capacity; no guard block pauses) |
| WP-D14 | Website: nudge rules, product pages, conversation after the enquiry form (#85, #86, #90) | `kx/agents/website/service.py`, `kx/agents/tools/site.py`, `kx/agents/site/resolver.py`, `cms_seed.json` | **done 2 Dec** (agents_0007; once per kind, 90 s quiet, no nudge during voice; the view from the switch; the enquiry answer's `reply`) |
| WP-D15 | Retention: keep values, switch off the CRM's §22 business rules (`run_retention`), remove `retention.audio_days`, transcribe WhatsApp voice notes, `cms` outbox / inbox rules with keep values (#73, #106, #108) | `kx/core/settings.py`, `kx/crm/_shared/settings.py`, `kx/automation/jobs.py` | **done 2 Dec** (0 = keep in every rule; crm_0027 switches §22 off and drops `retention.audio_days`; voice notes transcribed through the stt field, audio kept only when every vendor fails) |
| WP-D16 | Telegram channel (with a `telegram` suppression scope); remove the Payload webhook and compose service (#116, #79) | `kx/automation/telegram/` (new), `kx/core/contracts.py`, `kx/core/platform.py`, `infra/server/stacks/` | in progress: the Payload webhook, service and env example removed 2 Dec (#79); Telegram (#116) to do |

Each WP: tests first where the rule is pure (spec / unit), DB tests for state, `make lint`, `make handoff` when a
route or a schema changes, `uv run kx map --write docs/FEATURE_MAP.md` after wiring changes, one commit per WP with
its OPEN_QUESTIONS rows and SRS §.

---

## 19 Nov website AI + CMS plan

### Why

The Arifa Pack website (design doc v4 and the site / user / data-flow doc, Rizwan, 18 Nov) needs one assistant
that moves the site to what a visitor asks for, by text or voice, and qualifies the visitor into a deal. The client
team must edit the site's content, and the frontend developer needs real content endpoints. Before this plan the
site's assistant called Claude directly (no price guard, no CRM), the backend's Website API could not move a page,
and the planned Payload CMS did not exist.

### Decisions

| # | Decision |
|---|---|
| D54 | The CMS is a platform package, `packages/kx-cms` (own database `cms`), not Payload (ADR-0003; SRS §4 change awaits Arifa's approval, OPEN_QUESTIONS #79). Draft → preview → publish, every version kept, no prices. A publish re-renders the website (`/api/revalidate`), re-indexes the AI's knowledge and updates the CRM. |
| D55 | The AI drives the website only through validated intent actions (`show_family`, `show_product`, `navigate`, `scroll_to`, `factory_tour`, `add_to_enquiry`, `fill_enquiry`, `ask_contact`), resolved against the site manifest built from published CMS content. It never reads the site's code and never sends selectors. |
| D56 | One front agent per website turn; the product and manufacturing specialists are read-only tools it may call in parallel. The price graphs stay behind the deterministic router. |
| D57 | Speed in three layers: the website's own instant resolver (from the manifest), the server's instant resolver (< 50 ms, first streamed event), then the agent. Replies stream sentence by sentence, each sentence price-guarded. While voice is on, typed text uses the same data channel. |
| D58 | Chat and voice share one conversation thread (`web:{session_id}`). |
| D59 | WhatsApp and email opt-ins are recorded with their wording and time (SRS §8, §22); opt-out still wins. |
| D60 | One generated hand-off folder `docs/handoff/` (CRM / CMS / website API documents, OpenAPI, one Postman collection per package, the tester and frontend guides); `make handoff`; CI fails when stale. |
| D61 | A website product (`ac-8325`) is the marketing record; its sellable **variants** are the CRM products (the ERP items: packings, roll weights, retail packs), linked by the product's id. ERP items have no codes: the CRM code is generated from description + unit. The AI explains variants with availability words only ("in stock", "limited", "made to order") and quantity breaks without prices. Container + lid quote as two lines. |

### Work packages

| WP | What | State |
|---|---|---|
| WP-C0 | Merge `docs/frontend` + `docs/testing` into `docs/handoff`, one generator, per-package Postman collections | done (19 Nov) |
| WP-C1 | `kx.cms` package: content model, drafts / publish / versions / restore, media (R2 presigned), preview, manifest, public + admin APIs, outbox, content editor role | done (19 Nov) |
| WP-C2 | `kx content import-site`: the website's catalogue, clients, page layouts (section ids), chapters, stations, synonyms, Arabic | done (19 Nov) |
| WP-C3 | Website API v2: `SiteContext` in, actions out, SSE streaming, `/events`, `/contact`, `/v1/public/enquiries` | done (20 Nov); the whole reply passes the price guard, then streams as sentence `delta`s (token-by-token streaming with a guard per sentence, D57, is still to do) |
| WP-C4 | Agents drive the site: manifest resolver, `show_on_site`, `find_products`, product variants, specialists, router keywords from config, prompts | done (20 Nov) |
| WP-C5 | Voice = chat: actions and captions on the LiveKit data channel, rejoin after a page load | done (20 Nov) |
| WP-C6 | Opt-in consent (D59) | done: CRM part with WP-C9, the API paths (`/contact`, `/enquiries`) with WP-C3 |
| WP-C7 | Hand-off content: WEBSITE_API head, FRONTEND_GUIDE (.md + .docx), TESTER_HELPER scenarios | done (20 Nov) |
| WP-C8 | Docs and map | done (20 Nov) |
| WP-C9 | ERP import into the CRM (all categories kept, non-sellable flagged, unit / measure, closing stock) and product variants (D61) | done (20 Nov) |

---

## 16 Nov v2 platform plan

### Why

The *Accounts & Server Plan v2* (16 Nov) replaces the AWS stack with **one Namecheap dedicated server** (Intel Xeon E-2236, 6 cores / 12 threads, 64 GB RAM, 2 × 960 GB SSD RAID 1, Ubuntu 24.04, managed with Coolify) plus a few online services on Arifa's accounts. Every paid platform that has an open-source alternative gets that alternative on our server, and each field can run in the **paid version** (§3, ≈ US$232 / 819 / 2,459 a month at Light / Normal / Heavy) or the **free version** (§4, ≈ US$171 / 575 / 1,739). The resource-usage bench (14 Nov, `resource-usage-bench/`) also found go-live bugs that are fixed here.

### What changed (11 Nov → 16 Nov)

| Field | 11 Nov | 16 Nov v2 (main → free alternative) |
|---|---|---|
| Server | ECS Fargate, 2 zones, AWS me-central-1 | **Namecheap dedicated server + Coolify** (Phoenix, AZ, USA: Arifa must approve the location, OPEN #69) |
| Database | RDS Multi-AZ | **PostgreSQL 18 + pgvector** on the server, PgBouncer, WAL-G backups to R2, three tiers (D48) |
| Cache + broker | ElastiCache Redis, 2 nodes | **Redis** on the server (`noeviction`, AOF) |
| AI | Claude Sonnet 5.5 / Haiku 5.5; Gemini backups off | same; **Gemini 3.8 Flash standby** (paid, only when used). No free model |
| Speech-to-text | Deepgram → Soniox | **Deepgram Nova-3 → faster-whisper Small** (free, CPU) |
| Text-to-speech | ElevenLabs → Google Chirp | **ElevenLabs Flash → Piper** (free; en, ar, hi, zh) |
| Live voice | LiveKit Cloud | **LiveKit self-hosted** |
| Staff alert calls | Telnyx (not built) → Twilio | **Telnyx** (TeXML); later Asterisk + UAE SIP line |
| WhatsApp | Meta Cloud API | same |
| Email | SES → Postmark → Gmail API | **Stalwart mail server** (send + buyer replies) relaying through **Amazon SES**; SES API as app backup |
| Website + CRM hosting | Vercel Pro | **Vercel Pro → self-hosted** on the server |
| Knowledge search | Qwen3-Embedding-0.6B | **BGE-M3 → Qwen3-Embedding-0.6B**, both on TEI `cpu-1.8` |
| AI audit trail | Phoenix | **Phoenix → Langfuse** |
| Monitoring | Better Stack (Sentry SDK) + CloudWatch | **SigNoz (OpenTelemetry) + UptimeRobot** → Grafana stack |
| Firewall + bots | AWS WAF + Turnstile | **SafeLine WAF + CrowdSec + Turnstile** |
| DNS + files | client DNS, S3 + KMS | **Cloudflare DNS + R2** |
| Secrets / vendor order | Secrets Manager, Parameter Store | Coolify encrypted env vars; **vendor order from `KX_PLATFORM_*` env vars** |
| Staff login | in-house + TOTP | same |

### Decisions (16 Nov)

D1–D40 still hold unless a row here replaces them. D29, D30 (order source), D31, D33, D36, D39 and D40 are replaced.

| # | Decision | Source |
|---|---|---|
| D41 | **Free / paid switch per field = environment variables.** `KX_PLATFORM_PLAN=paid\|free` sets every field; `KX_PLATFORM__<FIELD>=paid\|free` overrides one field (a change = redeploy). **Paid** runs the paid platform first and the free alternative as the automatic fallback, then the last resort; **free** runs only the free platform. Fields with no free platform (`llm`, `calls`, `whatsapp`) refuse `free` at start-up. The resolved matrix is logged at start and shown by `kx platform show`; every switch is logged, counted (`VendorSwitch`) and alerted. Table: `docs/PLATFORM_MODES.md`. Replaces the Parameter Store part of D30 (breaker, triggers and safety gates of D30 stay) | Server plan v2 §2–§4; Hamthan 16 Nov |
| D42 | **Only the v2 §2 platforms stay in the code.** Removed: Twilio, Postmark, Gmail API, Soniox, Google Chirp, Gemini 3.5 Flash-Lite, Better Stack, Sentry SDK, Parameter Store, SNS, LocalStack, S3 KMS, CloudWatch metrics, all Terraform | Server plan v2 §2; Hamthan 16 Nov |
| D43 | **Staff alert calls and buyer call-backs: Telnyx TeXML** (TwiML-compatible). Each attempt stores its script; Telnyx fetches the TeXML from a signed per-attempt URL; status callbacks are form posts checked by the signed token and, when configured, the Ed25519 signature. Last resort: WhatsApp alert + next person on the ladder. An Asterisk + UAE operator SIP adapter can join later behind the same `Caller` protocol (`KX_PLATFORM__CALLS=free`). *(As built 16 Nov: the TeXML goes inline in the call request, so no stored script and no fetch route; the signed per-attempt URLs are the gather and status callbacks.)* | Server plan v2 §2; replaces D31 |
| D44 | **Email: Stalwart (JMAP) → SES v2 API.** The app sends through Stalwart's JMAP API; Stalwart relays outbound mail through SES SMTP (inbox reputation). Buyer replies and SES bounce/complaint reports land in Stalwart mailboxes and are read by a Beat job every 30 s (as built: `Email/query` for messages without the `$kxdone` keyword, which marks each one done). If Stalwart is down the app sends through the SES API directly. Last resort: WhatsApp → salesperson told | Server plan v2 §2; replaces D33 |
| D45 | **Files on Cloudflare R2** (S3 API, `endpoint_url`): quote PDFs, inbound media, raw inbound mail, archives, database backups. No KMS parameters (R2 encrypts at rest) | Server plan v2 §2 |
| D46 | **Monitoring: OpenTelemetry → SigNoz** (metrics, traces, logs) on the server + **UptimeRobot** from outside (`/healthz`, `/healthz/beat`). The Beat heartbeat is a Redis timestamp. AI traces go to Phoenix (or Langfuse) over OTLP. PII stays masked in logs | Server plan v2 §2; replaces D29 |
| D47 | **Knowledge search: BGE-M3** on TEI `cpu-1.8` (1,024 dimensions, no query instruction); Qwen3-Embedding-0.6B is the alternative (`KX_PLATFORM__EMBEDDINGS`). A model change means `kx reindex`; search only reads chunks of the configured model. Query timeout 2 s → full-text; indexing timeout 120 s | Server plan v2 §2; Options by field §13; updates D28 |
| D48 | **Database in three tiers by growth** (`docs/DATABASE.md`): *Business* (`crm`, `cms`) kept forever; *Interactions* (`agents`, `automation`) with monthly partitions on append-only logs, nightly batched pruning of plumbing tables and archives to R2; *Telemetry* (Phoenix, SigNoz) on their own stores with 30–90 day retention. Each logical database keeps its own DSN, so any one can move to its own server by changing one setting. PgBouncer (transaction mode) in front; pools 5 + 5, worker concurrency 3, `max_connections` 200 | Server plan v2 §2, Options by field §10; Hamthan 16 Nov |
| D49 | **Hosting: one dedicated server with Coolify.** Compose stacks in `infra/server/`; image `linux/amd64`; Cloudflare → SafeLine → Coolify proxy → services; WAL-G + R2 off-site backups and a monthly restore test. Terraform and the AWS workflows are deleted | Server plan v2 §2, §5; Hamthan 16 Nov |
| D50 | **Eight similar projects later: design only now** (`docs/MULTI_PROJECT.md`): shared heavy services (speech, embeddings, LiveKit, Postgres, monitoring) once per server, one app stack per project, versioned `kx-*` packages. Built now: one project, but database names already carry the company prefix (`pack_crm` …) | Hamthan 16 Nov |
| D51 | **Claude request parameters:** no `temperature` / `top_p` / `top_k` (Sonnet 5.5 and Haiku 5.5 reject non-default values with HTTP 400); effort and token limits set per tier. A refusal (`stop_reason=refusal`) gives the safe reply + hand-over; server-side refusal fallbacks stay off (a fallback model has not passed the negotiation suite, D27) | Claude API docs; bench R1 |
| D52 | **Voice by mode:** paid = Deepgram → faster-whisper and ElevenLabs → Piper inside one call (LiveKit fallback adapters); free = faster-whisper + Piper. Tamil uses ElevenLabs (also in free mode, when its key is set), else text chat; Sinhala is always text chat. Free-mode calls at once are capped (default 3), above the cap the visitor gets chat. The speech server is its own image (`services/speech/`) | Server plan v2 §2; Options by field §2–§3; Hamthan 16 Nov; replaces D36 |
| D53 | **Firewall and bots:** Cloudflare (DNS, proxy) → SafeLine WAF → app; CrowdSec bans from logs (Cloudflare bouncer for proxied traffic, firewall bouncer for direct ports); Turnstile on website chat; webhook paths (Meta, Telnyx) are allow-listed but rate limited and signature-checked; the client IP comes from `CF-Connecting-IP` only when configured | Server plan v2 §2; Options by field §17; replaces D39 |

### Work packages (16 Nov)

Docs first, then code. One commit series per WP, with the § / D reference. All done 16 Nov (`docs/V1_PROGRESS.md`);
the main files are given at their current place (feature folders since 19 Nov).

| WP | What | Main files |
|---|---|---|
| WP-V2-01 | Decision documents (this section, OPEN_QUESTIONS, platform masters, SRS §4/§22 hosting lines, CLAUDE.md, CONTRACTS.md) | `docs/`, `CLAUDE.md`, `CONTRACTS.md` |
| WP-V2-02 | Reference documents: `ARCHITECTURE.md`, `DATABASE.md`, `PLATFORM_MODES.md`, `MULTI_PROJECT.md`, `LOCAL_DEV.md`, `infra/server/README.md`; README, DEPLOYMENT, REUSE_CATALOGUE, HANDOFF_CONTEXT, DELIVERY | `docs/` |
| WP-V2-03 | Go-live fixes from the bench: Claude parameters (D51), WhatsApp 500 on a bad number, BGE-M3 + model filter + timeouts (D47), pool sizes | `kx/agents/llm/service.py`, `kx/automation/whatsapp/channel.py`, `arifaa_pack/adapters.py`, `kx/agents/knowledge/service.py` |
| WP-V2-04 | Platform modes core (D41), ops alerts on switches, `kx platform show`; Parameter Store removed | `kx/core/platform.py`, `kx/core/settings.py`, `arifaa_pack/container.py` |
| WP-V2-05 | R2 storage (D45) | `kx/automation/_shared/media.py`, `kx/crm/quotes/pdf.py` |
| WP-V2-06 | Email: Stalwart JMAP + SES backup + bounce reports (D44); Postmark, SNS removed | `kx/automation/email/stalwart.py`, `email/feedback.py`, `kx/automation/jobs.py` |
| WP-V2-07 | Calls: Telnyx TeXML (D43); Twilio removed | `kx/automation/calls/channel.py`, `alerts/service.py`, `webhooks/router.py` |
| WP-V2-08 | Voice: platform-mode plugins, free speech server, voice-worker fixes (D52) | `services/speech/`, `arifaa_pack/voice_worker.py`, `kx/agents/voice/service.py` |
| WP-V2-09 | Monitoring: OpenTelemetry metrics, SigNoz, heartbeat (D46); Sentry / Better Stack / CloudWatch removed | `kx/core/metrics.py`, `arifaa_pack/telemetry.py`, `arifaa_pack/api.py` |
| WP-V2-10 | Database tiers (D48): PgBouncer mode, prefixes, partitions, pruning, archive | `kx/core/db.py`, `kx/core/retention.py`, migrations |
| WP-V2-11 | Server stacks and runbooks (D49, D53) | `infra/server/` |
| WP-V2-12 | Local development compose with profiles (7 GB laptop) | `docker-compose.yml`, `docs/LOCAL_DEV.md` |
| WP-V2-13 | Remove AWS Terraform and workflows; amd64 image | `infra/`, `.github/workflows/`, `Dockerfile` |
| WP-V2-14 | `.env.example`, frontend docs, removed-vendor guard test, full lint + test | `.env.example`, `tests/` |

---

## 11 Nov plan

### What changed since 5 Nov

**In the SRS:**

| § | Change |
|---|---|
| §7 | SEO, AEO and GEO fields are editable in the CMS. Product and production information is public in the CMS and **mirrored to the CRM by product code when published**. CMS is the master for descriptive content; the CRM for prices, MOQ and the default delivery time. Prices never reach the CMS, the website, the AI's knowledge or structured data |
| §7A | New section: the CRM flow per stage and per role (salesperson, manager, MD, admin). New items: an AI summary at the top of the deal page; the manager can **reopen** a LOST deal; a team board; a kill switch in the admin flow |
| §8.1 | New: the final STOP (opt-out) flow, after a 3-agent review |
| §8.2 | New: confirming the buyer's phone number silently (Verified / Likely / Reachable / Not reached), no OTP; quotes only to Reachable or better |
| §11.1 | New: the backend builds every quote with fixed rules; the AI never calculates or types a price |
| §14 | New: after handover the salesperson continues on the same company number from the CRM inbox; click-to-call through the company number; record when a personal contact is shared |
| §15 | Payment: confirming the advance is required, recording its details is optional. WON/LOST is mandatory; the expected re-order date is optional |
| §16 | New table: which channel is used when (call or text) |
| §19 | New: international channels summary (v1 WhatsApp, email, web; v1.5 SMS fallback; v2 WeChat, LINE, Telegram, Viber) |

**In the platform docs (11 Nov):**

| Field | Before | Now |
|---|---|---|
| Background jobs | Procrastinate (PostgreSQL queue) | **Celery 5.7 + Celery Beat**, Redis broker, long waits in a PostgreSQL schedule table |
| Staff login + MFA | Amazon Cognito | **In-house** (FastAPI): Argon2 passwords, RS256 tokens, TOTP authenticator code, email code fallback |
| Monitoring | Sentry + UptimeRobot + CloudWatch Container Insights | **Better Stack** (uptime, status page, errors via the Sentry SDK, logs, on-call) |
| AI tracing | Langfuse | **Arize Phoenix** self-hosted in the UAE |
| AI route | Bedrock primary, Anthropic API fallback | **Claude API direct**: Sonnet 5.5 on money turns, Haiku 5.5 on the rest |
| Knowledge search | Titan Text Embeddings v2 (not offered in me-central-1) | **Qwen3-Embedding-0.6B** in a UAE container, PostgreSQL full-text fallback |
| Cache + broker | ElastiCache Valkey | **ElastiCache Redis OSS**, 2 nodes, `noeviction` |
| Staff alert calls | Twilio | **Telnyx**, Twilio as backup |
| Email | SES send, SES Mail Manager inbound | **SES Essentials** send, **Postmark** for buyer replies and as send backup, Gmail API as last email route |
| Voice | ElevenLabs / Sarvam / Azure by language | **Deepgram Nova-3** STT (backup Soniox), **ElevenLabs Flash** TTS (backup Google Chirp 3 HD), LiveKit Cloud; Sinhala stays text-only |
| Quote PDF | WeasyPrint | **Headless Chromium** for Arabic, WeasyPrint backup |
| Every field | one vendor | **primary → backup → last resort**, automatic switch, circuit breaker, on-call alert |

### Decisions (11 Nov)

D1–D16 (5 Nov, below) still hold unless a row here replaces them.

| # | Decision | Source |
|---|---|---|
| D17 | The backend builds every quote (tier, list price, FX, VAT, specs, delivery time, terms, version, PDF). The AI collects inputs and writes only the covering message. A line the system can't price is left empty and marked Pricing needed for the salesperson | §11.1 |
| D18 | STOP: rules match first (whole-message keywords, clear phrases); stop at once on every channel through one suppression list; cancel queued follow-ups, reminders and templates; one plain confirmation within 5 minutes in the buyer's language (no apology, button, question, offer or promotion); reasons only when the buyer volunteers them; `optout.ask_reason` = off; channel-specific stops ("use email instead" stops WhatsApp only, "don't call me" stops calls only); the AI may add a stop, never remove one; unclear message pauses follow-ups and either asks one question (buyer replied in the last 10 minutes; no answer in 24 h = opt-out) or goes to the salesperson; CRM shows an Opted out badge, notifies the salesperson and manager, proposes LOST (reason *Opted out* or the buyer's own); a permanent log; one-click email unsubscribe with an optional reason; on voice "stop" means "wait" | §8.1 |
| D19 | Phone confirmation is silent: format check, then the Requirement Summary PDF is the "useful thing" that proves the number. Status from WhatsApp signals: Delivered = Reachable, Read = Likely, buyer reply = Verified, failed = Not reached. No OTP, no "verify your identity", no test call. Quotes go only to Reachable or better; for Not reached the salesperson decides | §8.2, §6.5 |
| D20 | The salesperson confirms the advance; amount, currency, method, reference, date and proof are optional. Marking WON or LOST is mandatory; the expected re-order date is optional | §15, §5 steps 12–13 |
| D21 | After handover the salesperson replies from the CRM inbox on the same regional company number and in the same chat, signed with their name; email from the company address with the salesperson's name; click-to-call from the CRM through the company number; the CRM records when a personal contact was shared | §14 |
| D22 | CMS is the master for descriptive content; the CRM for prices, MOQ and default delivery time. Publishing in the CMS mirrors the product record to the CRM by product code and re-indexes the AI's knowledge. Prices never appear in the CMS, the website, the AI's knowledge or structured data | §7 |
| D23 | The deal page shows a short AI summary of the conversation at the top | §7A.2 |
| D24 | The manager can reopen a LOST deal | §7A.1 |
| D25 | Background jobs: Celery 5.7 + Celery Beat with Redis as broker. Exactly one Beat. Long waits (day 2/5/10 follow-ups, the 30/60/120-minute ladder) live in a PostgreSQL schedule table that Beat sweeps every 30 s, never as long Celery ETAs. Tasks are idempotent with `acks_late`; one event loop per worker process; Redis `noeviction` | Recommendation, Platform contest R4 |
| D26 | Staff login is in-house: Argon2 passwords, short-lived RS256 tokens, TOTP authenticator code as the main second step, email code only as fallback and recovery, rate limits, lockout, audit log; a break-glass admin account with no MFA bypass whose every use is alerted | Recommendation, Fallback plan |
| D27 | AI: Claude Sonnet 5.5 on money turns, Haiku 5.5 on the rest, called directly through the Claude API (Bedrock dropped). Backups (Gemini 3.8 Flash / 3.5 Flash-Lite) only after they pass the 50-scenario suite in all five languages **and** Arifa agrees: off until then. Last resort: a safe reply ("Let me check with our sales team") and hand-over. Switch when there is no first word in 8 s, on 5xx/429, or when the price guard rejects twice | Recommendation, Fallback plan |
| D28 | Knowledge search: Qwen3-Embedding-0.6B (1,024 dimensions, so `vector(1024)` stays) in our UAE container, plus PostgreSQL full-text; full-text only when the embedding call fails or takes > 2 s. A model change means re-indexing. Retrieval test in en/ar/hi/ta/zh/si before go-live; bge-m3 is the runner-up | Recommendation, Platform contest R4 |
| D29 | Monitoring: Better Stack for uptime, status page, errors (Sentry SDK), logs and on-call; logs are PII-masked before they leave AWS; Phoenix in the UAE for AI traces; CloudWatch Database Insights for SQL; AWS Budgets for bills | Recommendation |
| D30 | Every field has primary → backup → last resort. One adapter per field; the vendor order comes from Parameter Store (changes without a deploy); a circuit breaker skips a vendor for 5 minutes after 3 failures in 60 seconds, then one test call decides; every switch writes a metric and pages on-call; the admin can force a vendor on or off. The price guard, approval gate, consent and quiet hours run after every switch | Fallback plan |
| D31 | Staff alert calls and buyer call-backs: Telnyx → Twilio → WhatsApp + push → next person on the ladder; switch if not connected in 30 s | Fallback plan |
| D32 | A WhatsApp quote not delivered in 10 minutes goes by email with the same approved quote (its own single-use grant for the email channel) → SMS (v1.5) → the salesperson is told to call | Fallback plan |
| D33 | Email: SES → Postmark → Gmail API from the salesperson's Workspace mailbox → WhatsApp → the salesperson is told. Buyer replies: Postmark inbound → Gmail API | Fallback plan, Options by field §8 |
| D34 | Spend caps per company per day (AI, voice minutes, WhatsApp templates): alert at 80 %, degrade to text-only or hand-over at 100 % | Recommendation, Fallback plan |
| D35 | Kill-switch ladder: stop marketing sends → stop outbound calls → text only → hold and hand everything to staff | Fallback plan |
| D36 | Voice: Deepgram Nova-3 → Soniox → website text chat; ElevenLabs Flash → Google Chirp 3 HD → text on screen; LiveKit Cloud → text chat → WhatsApp click-to-chat. Sinhala is text-only | Fallback plan, Platform contest R1 |
| D37 | Quote PDFs: headless Chromium on the worker, WeasyPrint as backup | Recommendation |
| D38 | FX: CBUAE daily rates; the manager can override | Recommendation, §10 |
| D39 | Public website endpoints: AWS WAF + Cloudflare Turnstile + app rate limits + the daily AI spend cap | Recommendation |
| D40 | Cache, rate limits, kill switches and the Celery broker: ElastiCache Redis OSS, 2 nodes in 2 zones, `noeviction` | Recommendation, Options by field §11 |

### Work packages

Work in this order. Each WP is one commit with its § / D references. Run the narrowest tests first, then `make lint && make test`.

#### WP13. Documents
All `.md` files point at the SRS and the platform docs; CLAUDE.md, CONTRACTS.md, REUSE_CATALOGUE.md, HANDOFF_CONTEXT.md, DEPLOYMENT.md, DELIVERY.md, README.md, `infra/README.md` and `db/README.md` describe the 11 Nov stack. New questions go to `docs/OPEN_QUESTIONS.md` (#40 on).

#### WP14. STOP flow (§8.1, D18)
- **Pure matcher** `kx.automation.optout`: whole-message keywords (EN, AR, HI) and clear phrases → `opt_out`; a keyword inside a sentence → `context` (the AI reads it); phrases that stop one channel ("use email instead" → WhatsApp, "don't call me" → calls). Returns the scope, the matched rule id and the language of the matched word.
- **Suppression by scope** (`all`, `whatsapp`, `email`, `phone`): `OutboundService` checks it before every message and the voice caller before every call.
- **Stop at once:** cancel queued outbound messages and scheduled follow-ups, reminders and templates for that recipient.
- **One plain confirmation** within 5 minutes, free-form inside the 24-hour window, in the buyer's language; the text says only that the stop is done, what stops and how to restart.
- **Event** `consent.opted_out.v1` (`OptedOut`: contact/deal/thread refs, address hash, scope, source rule | ai | unsubscribe_link | salesperson | no_answer, exact words, volunteered reason, decided_by). Raised by automation (rules, unsubscribe link) or the CRM (AI tool, salesperson).
- **Permanent log** `automation.opt_out_log`: exact words, time (UTC), channel, rule or AI version, what stopped, confirmation text and when it was sent.
- **CRM:** Opted out badge (`deals.opted_out_at`, `ai_paused_reason='opt_out'`), salesperson + manager notified, LOST proposed as a task with reason `opted_out` (new LOST reason) or the buyer's own words; consent row; dashboard counts.
- **AI:** tools `record_opt_out(scope, words)` (add only) and `flag_unclear_stop`; prompt rules for §8.1 step 6; unclear → follow-ups paused, one question if the buyer replied in the last 10 minutes (no answer in 24 h → opt-out job), otherwise a review task for the salesperson.
- **Email:** `List-Unsubscribe` + `List-Unsubscribe-Post: List-Unsubscribe=One-Click` on every buyer email; `GET/POST /v1/public/unsubscribe` with an optional reason.
- **Voice:** "stop" makes the AI stop talking and listen; the call ends only on a clear request; calls suppressed only after a clear "don't call me".
- **Settings:** `optout.ask_reason=false`, `optout.live_minutes=10`, `optout.unclear_answer_hours=24`.

**Done when:** the matcher spec covers every example sentence in §8.1; a DB test shows STOP suppresses all channels, cancels the queued follow-up, sends exactly one confirmation and proposes LOST; "use email instead" stops WhatsApp only.

#### WP15. Phone confirmation and Requirement Summary (§8.2, §6.5, §17 row 1, D19)
- `contacts.phone_status` (`unknown`, `not_reached`, `reachable`, `likely`, `verified`), `phone_status_at`, `whatsapp_profile_name`.
- Format check on entry (`normalise_phone` + mobile/landline from `phonenumbers`); a landline or invalid number makes the AI ask the §8.2 question.
- On QUALIFIED the CRM renders the Requirement Summary PDF (no prices; EN/AR) and raises `deal.requirement_summary.v1`; automation sends it as an approved WhatsApp template with a document header (the buyer has not written to WhatsApp yet), else by email.
- Automation's `MESSAGE_STATUS` carries `contact_ref`, `deal_ref`, `channel`; the CRM moves the phone status forward only (delivered → reachable, read → likely, inbound reply → verified, failed → not_reached).
- Not reached: the AI says the §8.2 line if the buyer is still on the website; otherwise email, else a task for the salesperson.
- Issuing a WhatsApp quote to a `not_reached` or `unknown` number opens a task for the salesperson instead of sending.

**Done when:** status transitions are unit-tested, and a DB test shows a failed summary blocks the WhatsApp quote and raises the task.

#### WP16. Payment, WON, LOST reopen, visibility (§15, §7A.1, §3, D20, D24)
- `PaymentIn`: only the confirmation is required; every detail optional. `WonIn.expected_reorder_date` optional.
- `POST /v1/deals/{id}/reopen` (manager, MFA, reason required): LOST → the stage it was lost from (stage history).
- §3 visibility on every list: a salesperson sees their own deals (and the ones they cover) in `/deals`, timeline, quotes, approvals, change requests and orders.
- `POST /v1/deals/{id}/personal-contact-shared` records that a salesperson shared a personal number (§14 practical notes).

#### WP17. Salesperson inbox reply, click-to-call, AI summary (§14, §7A.2, D21, D23)
- `POST /v1/deals/{id}/messages` (salesperson/manager/MD on takeover): a text reply to the buyer on the same channel and number, signed "— Name, Arifa Pack". Goes out through `OutboundService` (consent, opt-out and the 24-hour rule apply; after 24 h only the approved re-open template). Never a price outside an approved quote: the price guard runs on staff text too and blocks unapproved amounts.
- `POST /v1/deals/{id}/call`: click-to-call through the company number (Telnyx → Twilio bridge to the salesperson's phone), logged on the deal.
- Agents publish `conversation.summary_updated.v1`; the CRM stores `deals.ai_summary` and returns it on the deal page.

#### WP18. CMS publish → AI knowledge + CRM product mirror (§7, D22)
- `POST /webhooks/cms` (HMAC-signed by Payload): on publish of a product, page, FAQ, certificate or tour hotspot, raise `kb.content_published.v1` (re-index) and, for products, `catalogue.product_published.v1`.
- The CRM upserts the product by **code** (`products.sku`): name, category, specification, `cms_product_id`, published flag. Prices, tiers, MOQ for quoting and the default delivery time are never overwritten from the CMS.
- Unpublish removes the KB document and marks the CRM product not published (still quotable only if the manager says so).

#### WP19. Website API (§6)
- `POST /v1/public/sessions`: start a website conversation (Turnstile token, language, consent for voice). Returns a short-lived session token.
- `POST /v1/public/sessions/{id}/messages`: one chat turn through the same `AgentService` (same router, graphs and price guard).
- `POST /v1/public/sessions/{id}/voice`: a LiveKit room token whose participant metadata carries `deal_ref` and `language` (what the voice worker expects).
- `POST /v1/public/sessions/{id}/identify`: phone or email the buyer typed; returning buyers are recognised only after they identify themselves (§6.7).
- Rate-limited per IP and session; refused when the daily AI spend cap is reached (D34, D39).

#### WP20. Background jobs on Celery (D25)
- `kx.core.jobs`: the PostgreSQL schedule store (`automation.scheduled_jobs`): enqueue with a de-duplication key, replace, pull forward, cancel by key prefix, claim (one at a time per lock key, oldest first), finish, retry with back-off, recover stuck rows.
- `kx.automation.jobs.JobScheduler` implements `TaskScheduler` over that store; the procrastinate scheduler, blueprints and dependency are removed from the packages.
- `arifaa_pack.celery_app`: one Celery app; task `kx.run_job(job_id)`; Beat entries: sweep due rows (30 s), relay the three outboxes (5 s), approval sweep (5 min), requeue lost outbound (5 min), lost proposals, price staleness/quote expiry, retention, FX update (daily), daily summary (daily), Beat heartbeat to Better Stack (30 s). Scraper only with `features.scraping`.
- `kx worker` → `celery worker` (one event loop per process via `worker_process_init`); new `kx beat`.
- `acks_late=True`, `task_reject_on_worker_lost=True`, prefetch 1, visibility timeout above the longest task. Every task body checks its idempotency key before sending or calling.

**Done when:** a DB test shows two claims of one job run it once, lock keys run in order, a stuck row is recovered, and the ladder / follow-up / delivery paths run through the store.

#### WP21. In-house staff login + MFA (D26)
- `crm.staff_credentials` (Argon2id hash, encrypted TOTP secret, failed attempts, lock-out), `crm.auth_sessions` (hashed refresh tokens), `crm.auth_challenges` (hashed one-time codes).
- `POST /v1/auth/login` → challenge; `POST /v1/auth/mfa/totp` or `/mfa/email/send` + `/mfa/email/verify` → RS256 access token (15 min, `amr` records the factor) + refresh cookie; `/auth/refresh`, `/auth/logout`, `/auth/me`; TOTP enrolment; password change; recovery by email code.
- `GET /.well-known/jwks.json`; `kx.core.auth` verifies with the local public key (no Cognito).
- Admin: create user (temporary password), reset MFA, unlock, deactivate.
- 5 failed attempts → 15-minute lock; every login, failure, lock and MFA change is audited; a break-glass login raises `staff.notice_requested.v1` to the MD and the manager (the generic staff notice).
- Remove the Cognito Terraform module and `users.cognito_sub` use.

#### WP22. AI route, fallbacks and spend caps (D27, D30, D34)
- Drop `BedrockProvider`. `ModelRouter` tiers: FAST = Haiku 5.5, SMART = Sonnet 5.5 (money turns: negotiation, quotation, deal closer, commercial check).
- `kx.core.fallback`: `CircuitBreaker` (3 failures / 60 s → open 5 min → one trial call) and `FallbackChain` (ordered vendors, trigger time, alert hook).
- Gemini backups: wiring only, off until the suite passes and Arifa agrees (`KX_APP_GEMINI_FALLBACK_ENABLED=false`).
- Safe reply + hand-over when every model fails or the price guard rejects twice.
- Per-model price table (official prices in `Official sources.md`) fills `agent_runs.cost_usd`.
- Daily spend caps in Redis per company: AI USD, voice minutes, WhatsApp templates; 80 % alert, 100 % degrade (AI: hand-over; voice: text chat; templates: hold for staff).

#### WP23. Knowledge search on Qwen3 (D28)
- `HttpEmbedder` (OpenAI-compatible `/v1/embeddings`) for the Qwen3-Embedding-0.6B container; query instruction prefix per the model card; 1,024 dims; normalised.
- `KnowledgeBase.search` falls back to full-text + trigram when embedding fails or takes > 2 s.
- Remove the Titan embedder.

#### WP24. Observability (D29)
- Sentry SDK pointed at Better Stack (`KX_APP_SENTRY_DSN`), PII scrubbed in `before_send`.
- Beat heartbeat URL (`KX_APP_BETTERSTACK_HEARTBEAT_URL`), pinged every 30 s.
- Phoenix tracing over OpenTelemetry (OTLP HTTP), PII-masked; replaces Langfuse.
- CloudWatch metrics via Embedded Metric Format log lines: `Kairox/VendorSwitch`, `Kairox/QueueLagSeconds`, `Kairox/SpendCap`.

#### WP25. Channel fallbacks and kill-switch ladder (D30–D33, D35)
- Calls: `TelnyxCaller` (TeXML, same IVR) → `TwilioCaller`; webhooks for both; switch when not connected in 30 s.
- Email: `PostmarkSender` as send backup; `POST /webhooks/postmark/inbound` for buyer replies (Basic auth); Gmail API adapter slot (off until Workspace mailboxes are confirmed).
- WhatsApp quote not delivered in 10 minutes → the CRM issues an email grant for the same approved version → sent by email; else a task "call the buyer".
- Vendor order per field from Parameter Store (`/kx/<env>/<company>/vendors/<field>`), cached 60 s; admin override API.
- Kill-switch levels: `marketing` → `calls` → `text_only` → `hold`; admin API `PUT /v1/admin/kill-switch`.

#### WP26. Voice, PDF renderer, FX (D36–D38)
- Voice routing: Deepgram Nova-3 STT and ElevenLabs Flash TTS for en/ar/hi/ta/zh with LiveKit fallback adapters to Soniox and Google Chirp 3 HD; Sinhala text-only.
- PDF: headless Chromium (`--print-to-pdf`) with WeasyPrint fallback.
- FX: daily CBUAE rate job writing `crm.fx_rates`; a manager override always wins.

#### WP27. Infra, CI, compose, Dockerfile
- ECS services: `api` ×2, `worker` (Celery), `beat` (exactly 1), `voice`, `cms`, `embeddings` (Qwen3), `otel-collector`, `phoenix`; one-off `kx migrate`.
- ElastiCache Redis OSS with `maxmemory-policy noeviction`; remove the Cognito module; Secrets Manager shells for every vendor in the Recommendation; Parameter Store vendor order.
- Compose: Redis instead of Valkey; CI unchanged (pgvector Postgres).

#### WP28. CRM screens API completion (§20, §21)
Contacts and companies, product catalogue, orders, users and roles, team board, dashboards per role (§21, incl. opt-out counts and reasons), exports (XLSX/CSV/PDF from any list), WhatsApp numbers per region and message templates (admin).

#### WP29. Hand-offs
- `.env.example` with every key the code reads.
- Frontend hand-off docs (from the code's OpenAPI): `docs/frontend/CRM_API.md`, `docs/frontend/CMS.md`, `docs/frontend/WEBSITE_API.md`.

---

## 5 Nov plan (done 6 Nov)

**Status:** the code implemented the 4 Nov rules (309 tests green). On 5 Nov the business flow changed:
- the salesperson approves quotes, not the manager/MD;
- pricing comes from a manual price list, not cost + markup;
- change requests go to the salesperson;
- delivery calculation and scraping move to v2.

This was the work list to update the code. Source of truth then: the 5 Nov SRS (now the SRS above; § numbers are unchanged).

Work in the order below. Each work package (WP) ends with **Done when** checks. Keep the rules in `CONTRACTS.md`:
- packages never import each other;
- shared helpers come from `kx.core`;
- money is Decimal only;
- every state change writes audit + timeline + outbox in one transaction (`kx.crm.services.journal.record`).

### 0. Decisions already made (Hamthan, 5 Nov)

| # | Decision |
|---|---|
| D1 | The assigned **salesperson** approves the 1st quote, every revised quote and the final quote. There is no second check. The manager can approve any deal. The MD approves only deals it has taken over |
| D2 | There is no "sales manager" role, only a **manager**. CRM roles: `md`, `manager`, `admin`, `sales` (= salesperson) |
| D3 | When a buyer pushes below the minimum, the **salesperson is alerted and the manager notified**. A special price below the minimum needs the **manager's** approval (proposed in §26; confirm) |
| D4 | Reminders: WhatsApp at 30 min, alert call at 60 min, escalate to the manager at 120 min, counted in alert hours 08:00–22:00 Asia/Dubai. Each staff user's preferred alert channels are a per-user setting (to confirm with the client) |
| D5 | Assignment: round-robin by default. Optional rules match the buyer's language, country and product category. Away status and a backup person are respected. The manager or MD can reassign. The MD can take over and hand back; during a takeover the salesperson is read-only |
| D6 | Price list: per product and quantity tier, a **list price** (top) and a **minimum** (floor). Optional minimum % per category, which a per-product value overrides. Prices are in AED with daily FX conversion (manager override). VAT 5% for the UAE, 0% for export. Validity 7 days; Incoterm EXW by default |
| D7 | Concessions: at most 3 equal steps from list to minimum. Step 1 can be goodwill; steps 2–3 need a bigger quantity. A first ask below the minimum gets the next step; an insisted ask below the minimum pauses the AI (§12.2) |
| D8 | Custom, printed or unpriced products: the AI collects the requirements, and the salesperson prices them by hand. The AI never negotiates them |
| D9 | The "open to discuss" line goes in the **message only** (not the PDF). It must sound natural and vary |
| D10 | Delivery time on the quote = the product's default ("X–Y working days after advance payment"), editable by the salesperson. No calculation in v1 |
| D11 | Email is sent from one company address. **WhatsApp uses one number per region**. Messages are signed with the assigned salesperson's name |
| D12 | Change requests (product, spec, print, quantity outside the tiers or below MOQ, delivery, samples, other) go to the salesperson. The AI tells the buyer the update comes "within 4 working hours" (setting). A quantity change *inside* the tiers is repriced by the AI, but the revised quote still needs the salesperson's approval |
| D13 | Payment is **never** handled by the AI. After the final quote is approved: alert the salesperson, notify the manager, and the AI stops replying on that deal |
| D14 | v2, switched off in v1: price scraping, cost build-up pricing, the 3/7-day staleness block, delivery-time calculation, the news digest, the ERP link, re-order follow-up and the repeat-sales agent. **Keep that code**, behind flags |
| D15 | v1 stores `expected_reorder_date` at WON (for v2). LOST is proposed 14 days after the last follow-up (setting); the salesperson confirms. *(11 Nov: the re-order date is now optional, D20)* |
| D16 | Effort owner: Hamthan (approvals, change requests, pricing tiers) |

### WP1. Database migration 0002 (Alembic, one revision per DB)

Add `apps/arifaa-pack/src/arifaa_pack/migrations/<db>/versions/0002_v1_flow.py`. **Do not edit the 0001 DDL files.** The baseline is already applied.

**crm**

- **approvals:**
  - `required_role` CHECK becomes `IN ('sales','manager','md')`;
  - **drop** the CHECK `kind <> 'final' OR required_role = 'md'`;
  - add the `kind` value `'special_price'` (manager only);
  - add the column `approver_user_id uuid` (the deal owner at submit time).
- **users:** add
  - `languages text[]`, `countries text[]`, `category_codes text[]`;
  - `is_away bool default false`, `backup_user_id uuid`;
  - `alert_channels text[] default '{whatsapp}'`;
  - `round_robin_seq bigint`.
- **deals:** add
  - `owner_user_id` (if missing);
  - `taken_over_by uuid`, `taken_over_at`;
  - `ai_paused_reason` allows `'handover'` and `'concessions_exhausted'`;
  - `low_ask_count int default 0` per open negotiation.
- **New `product_price_tiers`:**
  - columns: `id`, `product_id`, `min_qty`, `max_qty` (null = no upper limit), `list_price numeric(14,6)`, `min_price numeric(14,6)`, `currency text default 'AED'`, `valid_from timestamptz`, `created_by`;
  - CHECK `min_price <= list_price`;
  - exclusion constraint so a product's tiers never overlap.
- **product_categories:** add `min_discount_pct numeric(5,2)` (the shortcut).
- **products:** add `moq`, `default_lead_days_min`, `default_lead_days_max`, `custom_printing bool`, `is_quotable bool`.
- **New `change_requests`:**
  - columns: `id`, `deal_id`, `quote_version_id`, `type` (CHECK in product/spec/printing/quantity/delivery/samples/payment/other), `buyer_text`, `buyer_text_en`, `fields jsonb` (`[{field, current, requested}]`), `status` (open/in_progress/resolved/declined), `assigned_to`, `sla_due_at`, `resolved_version_id`, `decline_reason`, timestamps.
- **quote_versions:** add `delivery_time_text`, `incoterm`, `delivery_place`, `payment_terms_text`, `fx_rate`, `fx_rate_date`, `signed_by_user_id`.
- **orders:** add `expected_reorder_date date`.
- **contacts:** add a generated `recipient_hash` column plus an index (from the DDL v1.1 list); `source` allows `'phone'`.
- **Settings seed:**
  - `pricing.mode = 'price_list'`;
  - `quote.vat_pct_domestic = 5`, `quote.validity_days = 7`, `quote.default_incoterm = 'EXW'`;
  - `negotiation.max_steps = 3`;
  - `change_request.sla_working_hours = 4`;
  - `approval.reminder_minutes = [30,60,120]`;
  - `approval.md_value_limit_aed = null` (off);
  - `followup.lost_after_days = 14`;
  - `assignment.rules = []`;
  - `features.scraping = false`, `features.delivery_calc = false`, `features.news_digest = false`.

**automation**

- **channel_accounts:** add `region text` and `countries text[]` (WhatsApp number per region).
- **outbound_messages:** add `template_params jsonb`, `contact_ref`, `recipient_hash`; statuses `bounced`, `complained`.
- **call_attempts:** `UNIQUE (approval_ref, attempt_no)`.

**agents**

- **turns:** add `run_id`.
- **conversations:** add `summary_upto_turn`.

**Done when:**
- `kx migrate` runs twice on fresh DBs and on the 0001 state;
- the ORM models in each package match (`kx.crm` / `kx.automation` / `kx.agents` have column-vs-`information_schema` tests; extend them).

### WP2. Pricing: price-list mode (`kx.crm.pricing`)

- **New pure module `pricing/price_list.py`:**
  - `resolve_tier(tiers, qty) -> TierPrice(list_price, min_price, tier_id)`. Raises `LookupError` if no tier fits, which the caller turns into a change request (below MOQ / outside the tiers).
  - `min_price_for(tier, category_min_pct)`: the per-product value wins.
- **Add to `pricing/engine.py`:**
  - `ladder_between(top, floor, steps) -> tuple[Decimal, ...]`: equal steps, 4 dp;
  - an `evaluate_counter` variant that takes that ladder and `low_ask_count`, applying §12.2 rules 1–5.
  - Keep the cost-based functions untouched (they are for v2).
- **`services/pricing.py`:** when `pricing.mode='price_list'`:
  - build the lines from tiers;
  - apply FX (`fx_rates`, manager override) and VAT;
  - skip the staleness block.
- **New spec file `tests/spec/test_spec_price_list.py`, using §11–12 and scenario numbers:**
  - 50,000 pcs at AED 0.25: line 12,500.00, VAT 625.00, total 13,125.00; USD at 3.6725 = 3,403.68;
  - ladder 0.2500 / 0.2433 / 0.2367 / 0.2300;
  - scenario 2: 70,000 × 0.2367 = 16,569.00;
  - first ask below the minimum gets the next step; an insisted ask below the minimum gives NEEDS_MANAGER;
  - moving to a higher tier gives the new list price plus `requires_approval=True`;
  - a property test that no offer ever goes below the minimum.

**Done when:** the new spec file passes, the old pricing specs still pass, and `NegotiationState` is no longer built from cost when in price-list mode.

### WP3. Approvals: salesperson approves (`services/approvals.py`, `quotes.py`, `issuing.py`)

- **Approver:**
  - the approver is the deal owner (role `sales`), for every quote: `initial`, `revision`, `counter` and `final`;
  - `manager` may approve any deal;
  - `md` only when `deals.taken_over_by` is set.
- **Takeover:** while a takeover is active, the owner is read-only (403).
- **MFA:** keep `require_human_mfa`.
- **Special price:** a `special_price` approval (manager) is created when the salesperson proposes below the minimum. Once approved, it unlocks that price for that quote version only.
- **Events:** the `QuoteSubmitted` payload's `approver` = the salesperson and `escalate_to` = the manager. Due time = `Window.add_open_minutes` with the 120-minute escalation.
- **Remove** the MD value-limit routing, unless `approval.md_value_limit_aed` is set.
- **Grants:** still issue a single-use grant for every buyer-facing version (unchanged).

**Done when:** the DB tests prove each of these:
- the salesperson can approve their own deal, but not another salesperson's;
- the manager can approve any deal;
- the MD can approve only after a takeover;
- the owner can't edit during a takeover;
- a final quote approved by the salesperson issues a grant.

### WP4. Change requests (CRM + contracts + agents)

- **kx.core:**
  - add event `CHANGE_REQUESTED = "change_request.raised.v1"` with an `event_payloads.ChangeRequested` payload (deal_ref, change_request_ref, type, assigned_to as StaffContact, sla_due_at);
  - add `CrmGateway.raise_change_request(deal_id, type, buyer_text, fields, actor) -> UUID`.
- **kx.crm:** `services/change_requests.py`:
  - raise (with SLA due = now + 4 working hours, using `Window`), start, resolve (link the new version), decline;
  - API routes for the inbox and the card;
  - `GatewayImpl` implements the new method.
- **kx.agents:**
  - new tool `raise_change_request`;
  - in `graphs/deal.py`, any non-price intent, or a quantity outside the tiers, raises a change request;
  - the reply uses the fixed phrase "within 4 working hours" (a PromptStore phrase).
- **kx.automation:** a handler for `CHANGE_REQUESTED` sends an immediate alert and starts the reminder ladder (reuse `ApprovalLadder` with a different script).

**Done when:**
- a deal-graph test shows "Can you deliver in 5 days?" creates a change request, with no promise in the reply;
- a CRM DB test covers the full lifecycle;
- an automation test shows the alert and the reminders.

### WP5. Assignment, away/backup, reassign, takeover (`services/assignment.py`, new)

- Round-robin over active `sales` users, with an atomic `round_robin_seq` update.
- Optional rules from `assignment.rules`, checked in order: language → country → category.
- An away user is replaced by their backup, or by the manager if there is no backup.
- A returning customer goes to their last owner, if that person is active.
- APIs: reassign (manager/MD), take over and hand back (MD). Both users are notified, and the timeline records it.

**Done when:** unit tests cover the rule order and away/backup, and DB tests cover concurrent assignment with no duplicates.

### WP6. Sending the quote (automation + CRM PDF)

- Pick the WhatsApp `channel_account` by the buyer's country (`countries[]`), with a fallback to the default region. Email always uses the company address.
- Messages are signed with the owner's name.
- The "open to discuss" line is written by the AI communication agent **in the message**, in natural, varied wording. It is not in the PDF.
- The PDF template shows `delivery_time_text`, Incoterm and place, payment terms, and the FX rate line, with Arabic laid out right-to-left.

**Done when:** a regional routing test passes, the PDF renders the new fields, and the guard still passes on the generated message.

### WP7. Final quote and handover

- On final approval:
  - emit `QUOTE_APPROVED` (kind final, as today);
  - the automation handler also alerts the salesperson and notifies the manager;
  - the CRM sets `ai_enabled=false` with `ai_paused_reason='handover'`.
- After handover the orchestrator routes buyer messages to the salesperson inbox. Outside working hours it sends the automatic acknowledgement only.

**Done when:** an orchestrator test shows a handed-over deal gets no AI reply, and an automation test covers the alert plus the manager notice.

### WP8. Payment, WON, LOST, order

- **WON:** requires a recorded advance and `expected_reorder_date`. *(11 Nov: the re-order date is optional, D20.)*
- **LOST:** reasons per §15.
- **Job:** proposes LOST `followup.lost_after_days` after the last follow-up (a task for the salesperson; never automatic).

### WP9. Switch v2 features off (flags; keep the code)

| Feature | What changes in v1 |
|---|---|
| `features.scraping=false` | Do not register the scraper periodic job |
| Staleness check | Skipped in price-list mode |
| `features.delivery_calc=false` | The agents' `delivery_estimate` tool returns the product's default lead-time text |
| `features.news_digest=false` | Off |
| Repeat-sales agent | Disabled in the registry |

**Done when:** the app boots with the flags off, and the smoke test asserts the scraper job is not registered.

### WP10. AI behaviour updates (`kx.agents`)

- **Negotiator prompt and policy:** §12.2 rules. Never payment, never longer delivery, never reveal the minimum. Custom items always go to the salesperson.
- **Fixed phrases:**
  - below the minimum: "within 60 minutes in working hours";
  - change requests: "within 4 working hours";
  - after handover: an outside-hours acknowledgement.
- **Evals:** replace the YAML scenarios with the 10 scenarios in §23, plus the trick-prompt cases.

### WP11. CRM API for the screens (§20)

Endpoints:
- inbox (approvals, change requests, below-minimum, handed-over messages, with SLA timers);
- change-request card actions;
- price list CRUD;
- **Excel import/export** (`openpyxl`; validate min ≤ list, no overlaps, codes exist; return row errors);
- stock table;
- reassign, takeover and hand-back;
- settings for the new keys.

Keep the routers thin; the services do the work.

### WP12. Notifications matrix (§17)

Map every row of §17 to an event plus a handler in `kx.automation.handlers`, and add a table-driven test: event → expected recipients and channels.

### Final check (same as CI)

`make lint && make test`:
- ruff, format, mypy strict and import-linter clean;
- all tests green on Postgres;
- then update `docs/DELIVERY.md` with the new test counts.
