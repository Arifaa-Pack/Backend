# End-to-end test report: CRM, CMS, website and backend (2 Dec 2026)

**For:** the QA testers and the developers of the three frontends (CRM screens, CMS, Arifa Pack website).
Backend items are listed too, with what was changed on the backend side.

**What was tested:** the three real frontends, run from their own repositories, against the Kairox backend on a
fresh database. Real people's paths were followed in a real browser: staff sign-in with an authenticator app,
pricing, a deal from request to quotation e-mail, content editing and publishing, and a buyer talking to the
website's AI assistant. Every API call, screen and e-mail was recorded. The raw evidence is in
`live-test/results/e2e/` (one folder per product) and the test scripts in `live-test/scripts/e2e/`, so every
result here can be re-run.

**How to read a finding.** Each finding has an ID (CRM-, CMS-, WEB-, API-), a severity, who must act, where it
happens, what was expected (with its source: the SRS section, a decision number, or the API documents in this
folder), what happened, and the evidence file.

| Severity | Meaning |
|---|---|
| Blocker | A main business flow cannot be completed |
| Major | A flow works only with a workaround, or a business rule is broken |
| Minor | Wrong text, layout or a missing convenience |
| Question | The documents do not decide it: Arifa or the product owner must answer |

| Who must act | Meaning |
|---|---|
| Frontend | The CRM, CMS or website code must change (the backend already supports it) |
| Backend | The Kairox backend must change (done in this round where marked **fixed**) |
| Both | Each side has a part |
| Test data | Not a defect: the test environment or its data caused it |

---

## Summary

| Area | Checks | Result |
|---|---|---|
| CRM (sign-in, every screen for 4 roles, pricing, a deal to the quotation e-mail, deal actions) | 119 | 99 passed; 13 findings for the CRM developer (5 major) |
| CMS (sign-in, every screen, edit and publish EN / AR, guards, media) | 108 | 104 passed in the first run; the 1 major backend defect is **fixed** (its check now passes); 3 minor |
| Website pages (EN / AR, computer and phone, redirects, site map) | 31 | 31 passed |
| Website AI assistant, real Claude (16 visitor turns) | 16 | Rules kept in every answer; 1 blocker (**fixed**), 2 major and 2 minor for the website developer |
| API security and loopholes | 27 | 27 passed |
| Postman collection (Newman) | 170 | 158 passed; the 12 others are test set-up (section 5) |
| WhatsApp AI sales agent, real Claude | 1 flow | Correct up to the salesperson's price |

**Fixed in the backend during the test** (each checked against the SRS and the decisions, tested on Linux, re-checked
live; section 6):

| WP | What was wrong |
|---|---|
| WP-E2 | The website AI answered "the assistant is busy" when a buyer asked for a quotation or gave contact details |
| WP-E3 | Content published in the CMS never reached the AI while the embedding server was down |
| WP-E4 | Price tiers entered one at a time in the CRM: only the last one priced (20,000 pcs was refused) |
| WP-E5 | The salesperson's "waiting for you" count did not match the inbox |
| WP-E1 | A CMS editor's draft could be overwritten by a colleague without a warning |

**For the frontend developers, most important first:**

| Frontend | Most important |
|---|---|
| CRM | CRM-05 a "New deal" screen; CRM-06 the 1 Dec actions; CRM-02 quote lines on the deal page; CRM-07 the AI card and per-channel takeover; CRM-08 the ERP import counts |
| Website | WEB-01 keep the chat stream open while the page moves (the reply is lost today); WEB-07 the Turnstile `size` setting (check with the real site key) |
| CMS | CMS-PREVIEW open the edited page; CMS-FIELDS synonyms and theme inputs |

**Questions for Arifa:** WEB-04 ("Arifa can supply …" wording, #91). Decided by Hamthan on 3 Dec: CRM-09 (#138:
the staff are alerted and may make the final quote, as the worst case only; built as WP-E13) and CRM-21
(salespersons keep seeing the minimum price; no change).

**Built on 3 Dec** (not yet re-checked live; the next Postman run covers them): WP-E6 … WP-E13, every backend item
that was planned here (CRM-03, -04 rest, -07b, -09, -10, -15 … -18b, -19b, CMS-PREVIEW, CMS-AUTHOR, API-01 … API-05).
Section 6 and `docs/V1_CHANGE_PLAN.md` list the changes and their tests.

---

## 1. Test environment

| Part | Version / setting |
|---|---|
| Backend | Kairox platform, image `kxlive/app:local` built 2 Dec 17:47 (IST) from the working tree, with the 1 Dec decisions (WP-D1 … WP-D16) built in; the fixes of section 6 were re-checked on the image rebuilt with them (3 Dec 00:00). Docker Compose project `kxlive` (`live-test/compose/live.yml` + `frontends.yml`) |
| Database | A **fresh** PostgreSQL 18 database (volume `pgdata-e2e`); migrations from zero |
| CRM | `Arifa_crm`, branch `crm`, commit `bf08235` (1 Dec 23:32), `next dev` on `http://localhost:3100` |
| CMS | `Arifa_crm`, branch `cms`, commit `7482156` (1 Dec 23:24), `next dev` on `http://localhost:3300` |
| Website | `Arifaa-Pack/Website`, branch `main`, commit `cffcb97` (26 Nov), `next dev` on `http://localhost:3000` |
| API | `http://localhost:38000` |

No frontend code was changed for the test. (`next dev` writes an `AGENTS.md` in the website folder by itself; it is
not a change of ours.)

**Real platforms and stand-ins**

| Field | In this test |
|---|---|
| AI model | **Real**: Claude, with Gemini as the standby (`llm: claude -> gemini`) |
| E-mail | **Real**: the local mail server (Stalwart) relaying through the company's Hostinger mailbox; sign-in codes and quotations really arrived |
| Human check (Turnstile) | Cloudflare's own test keys (always pass), so the real check endpoint is called |
| File storage (R2) | MinIO, an S3-compatible stand-in |
| AI traces | Phoenix |
| WhatsApp (Meta), calls (Telnyx), Amazon SES | Stand-ins (no keys yet). WhatsApp messages are simulated, as Meta would send them |
| Live voice (LiveKit), speech (STT / TTS) | Not in this stack: voice correctly answers "not available" |

**Test data**

* Staff: one user per role (`e2esales`, `e2esales2`, `e2emanager`, `e2emd`, `e2eadmin`, `e2eeditor`), each with a
  mailbox on the local mail server. Each made the forced first sign-in (new password, authenticator enrolment).
* Products: Arifa's real ERP stock list (`docs/arifa-actual-current-stock.xlsx`: 320 items, 105 for sale), imported
  with `kx catalogue import-erp`. Prices were then entered by the manager **in the CRM**, as part of the test.
* Website content: the current website imported into the CMS (`kx content import-site`): pages, 8 families,
  78 products, the factory tour.
* The company's WhatsApp numbers, sales e-mail address and 33 approved message templates were added as test data
  (see API-01: a fresh install has no way to create them).
* Test buyers: `e2ebuyer1`, `e2ebuyer2` (mailboxes on the local mail server), and simulated WhatsApp numbers.

**Tools.** Playwright (headless Chromium) scripts drive the three frontends (`live-test/scripts/e2e/*.mjs`); Python
scripts call the API and read the mailboxes; the tester's Postman collection (`postman/Kairox.postman_collection.json`)
ran unattended with Newman, Postman's command-line runner.

**Incidents during the test** (they explain why some results were re-run):

1. **Disk full (about 19:00–19:40).** The computer's C: drive filled up. The website's development server crashed
   (every page except the home page answered 500) and a CMS publish check failed with it. The drive was freed and
   every check from that window was **re-run**. The failed first runs are kept apart (`*_disk_full*` files) and are
   not counted in this report.
2. **Low memory.** The machine had about 1 GB of free memory, so the browser tests ran one at a time.
3. **No prices on a fresh install.** Imported ERP items are not quotable until a manager prices them (decision D8).
   The first CRM and Postman runs stopped there; after the manager priced the products in the CRM, the flows were
   run again.

---

## 2. CRM: findings for the CRM screens developer

Every CRM finding below was checked against the code and the documents, with file and line; most were also checked
by a second reviewer who tried to prove them wrong. Full write-ups, with steps and evidence paths: `live-test/results/e2e/crm/crm_findings.json`.

| ID | Severity | Who | In one line |
|---|---|---|---|
| CRM-05 | Major | Frontend | No "New deal" screen: a salesperson cannot start a deal (`POST /v1/deals`) |
| CRM-06 | Major | Frontend | The operations added on 1 Dec have no screen (follow-up pause/resume, channel takeover/release, notifications, push, outdated quotes, quote refresh, offer decline, buyer erase, for-sale switch, ERP items/costs) |
| CRM-02 | Major | Frontend (backend optional) | The deal page shows no quote lines, and Revise opens with no quantity or price boxes ("AED 0.00") |
| CRM-07 | Major | Frontend | The AI card says "On" while channels are taken over; the salesperson cannot take over or resume |
| CRM-08 | Major | Frontend | The ERP import screen shows "undefined" for its counts and hides the links to check |
| CRM-03 | Minor | Both | Pieces + cartons and the carton price (#114) are missing on the approval screen (the PDF is right) |
| CRM-11 | Minor | Frontend | A manager signed in with an e-mailed code sees "Approve" and then a raw "multi-factor authentication required" error |
| CRM-12 | Minor | Frontend | The "e-mailed code: no approvals" warning disappears on a phone-sized screen |
| CRM-13 | Minor | Frontend | The change history shows "NaN" for yes / no values |
| CRM-15 | Minor | Both | The buyer's company is not shown on the deal page or the contact |
| CRM-16 | Minor | Both | Staff cannot open the quotation PDF that was sent |
| CRM-17 | Minor | Both | Revise still offers "Payment terms", although decision #7 took payment wording off quotes |
| CRM-18b | Minor | Both | Settings > Company has no box for the sales team mobile (#125), so a landline was printed as the "team mobile" |

### CRM-05: no "New deal" screen (Major, frontend)
- **What happens:** the CRM never calls `POST /v1/deals`. A deal starts only when a buyer writes in.
- **Expected:** SRS §8 entry points; decision #103 (manual deal, built 2 Dec); CRM_API.md `POST /v1/deals`.
- **Fix:** regenerate the API types from `openapi/openapi-crm.json` (operation `create_deal_v1_deals_post`, body
  `ManualDealIn`). Add a "New deal" button on Pipeline (hide it for admin, who gets 403). The form needs `product_text`
  (1-500 characters) and a phone or an e-mail; name, company, quantity, country and city are optional. Open the new deal
  after the 201. The endpoint works today (test 07a: 201, stage QUALIFIED).

### CRM-06: the 1 Dec operations have no screen (Major, frontend)
- **What happens:** the CRM's typed API client is from 20 Nov (107 operations; the backend has 125). These work in the
  backend but have no screen: pause / resume follow-ups, channel takeover / release, notifications (the bell shows
  inbox items only), browser push, outdated quotes and re-price, quote refresh, decline a special price, erase a buyer,
  the "for sale" switch, ERP items and costs (manager / MD only).
- **Expected:** CRM_API.md §2 "1 Dec decisions the CRM screens need"; OPEN_QUESTIONS #2, #98, #100, #101, #112, #113, #124.
- **Fix:** regenerate `lib/api/schema.d.ts`, then add the actions (deal page: pause / resume follow-ups shown by
  `followups_paused_at`; per-channel takeover, see CRM-07; manager / MD: decline special price, erase buyer, re-price;
  Products: the for-sale switch and the ERP costs view; the notification bell from `GET /v1/notifications`). Admin is
  refused on every deal action (403): hide them for admin.

### CRM-02: no quote lines on the deal page (Major, frontend; a backend addition is planned)
- **What happens:** `GET /v1/deals/{id}/quotes` lists versions with `lines: []`; the CRM shows the quote box and opens
  Revise from that list, so there are no lines and no quantity / price boxes.
- **Expected:** SRS §11.2-§11.3 (the salesperson checks and edits the lines at Approval 1). CRM_API.md says the lines
  come from `GET /v1/quote-versions/{id}`.
- **Fix:** load `useQuoteVersion(currentQuote.id)` (already in `lib/api/deal-work.ts`) for the quote box, Revise and
  Compare; show a loading state and never open Revise without lines. (Planned backend convenience: fill `lines` in the
  list too.)

### CRM-07: the AI card ignores takeovers (Major, frontend)
- **What happens:** after a takeover, and after a reopen, the card still says "AI: On"; the salesperson has no take over /
  resume button (`DealActions.tsx` ~278-299, `roles.ts` ~50).
- **Expected:** decision #113 ("the AI is never silent": a takeover silences that channel only; sales, manager and MD can
  resume); CRM_API.md §2.
- **Fix:** read `taken_over_channels`, `ai_paused_reason`, `open_request` and `followups_paused_at` from the deal: "Off:
  buyer opted out" only for an opt-out; otherwise "On" plus a "Taken over" badge per channel; "Take over" / "Resume" per
  channel (`POST /v1/deals/{id}/channels/takeover` / `release`) for sales, manager and MD. Keep "Resume AI on all
  channels" (`POST /v1/deals/{id}/ai` with `enabled: true`), which also closes an open review request.

### CRM-08: ERP import shows "undefined" (Major, frontend)
- **What happens:** `ErpImport.tsx` (~11-19, ~85) reads `sellable`, `not_sellable` and `ambiguous_links`, which the backend
  no longer sends; `unlinked[]` and `link_warnings[]` are not shown.
- **Expected:** CRM_API.md §2 (ERP import); OPEN_QUESTIONS #92, #110.
- **Fix:** show the current fields: rows, created, updated, rekeyed, for_sale, not_for_sale, linked_to_website,
  missing_now_zero, costs_changed (a count only, never figures); list `unlinked[]` and `link_warnings[]` with a link to
  each product.

### CRM-03: cartons missing on the approval screen (Minor, both)
- **What happens:** the PDF shows "= 75 cartons of 1000, AED 300.00 per carton"; the CRM approval screen does not, because
  the API's quote line has no carton fields.
- **Expected:** decision #114 (quotes in pieces with cartons); CRM_API.md §2 (Quote approval screen).
- **Fix:** backend (planned): optional `brand`, `carton_qty`, `cartons`, `carton_price` on quote lines. Frontend: show them
  under the quantity and next to the unit price; hide them when `carton_qty` is null.

### CRM-11 to CRM-13: smaller screen points (Minor, frontend)
- **CRM-11:** with an e-mailed-code session, disable Approve (and other MFA actions) with "Sign in with your
  authenticator app to approve" and a link to /account; map a 403 "multi-factor authentication required" to the same
  text (`crm.ts` ~114). The 403 itself is right (CRM_API.md §2).
- **CRM-12:** below the large breakpoint, show a compact warning (an icon button with a label such as "Email code: no
  approvals") instead of hiding it (`TopBar.tsx` ~109).
- **CRM-13:** in `ChangeHistory.tsx` `formatValue`, show booleans as Yes / No before any number formatting.

### CRM-15 to CRM-18b: data the screens cannot show yet (Minor, both)
- **CRM-15 (company):** backend (planned): the contact in the deal detail and in the contacts API gets its company (name,
  city, country, customer type). Frontend: show it in the deal's Contact section and on the contact.
- **CRM-16 (sent PDF):** backend (planned): `GET /v1/quote-versions/{id}/pdf` for staff. Frontend: an "Open PDF" link per
  issued version (fetch with the staff token, open the blob).
- **CRM-17 (payment terms):** frontend: remove the "Payment terms" box from Revise, the quote panel and Compare now.
  Backend (planned): refuse or drop `payment_terms_text` on v1 quotes (#7).
- **CRM-18b (team mobile):** backend (planned): `team_mobile` in `PATCH /v1/company`. Frontend: a "Sales team mobile
  (printed on quotes)" box in Settings > Company.

### CRM: what passed
- First sign-in (one-time password, e-mailed code, forced password change, authenticator enrolment), sign-in checks,
  sessions on reload, log-out (the refresh cookie is HttpOnly, Secure, SameSite=Strict, scoped to `/v1/auth`).
- Every screen for sales, manager, MD and admin, with no console errors.
- Pricing by the manager (panel and product workbook); a salesperson never received an ERP cost or markup (decisions
  #80, #92, #112); cost views answer 403 to sales.
- The backend-built quote: 60,000 × 0.38 = 22,800 + 5 % VAT = 23,940 AED, delivery from the product, no payment wording.
- Below-minimum price → special-price approval: an e-mailed-code manager was refused (403), the authenticator manager
  approved, then the salesperson, and the quotation e-mail with its PDF reached the buyer's mailbox (letterhead, number,
  dates, lines with cartons, totals, validity).
- Mark lost (sales), reopen (manager), reassign, notes on a company.

---

## 3. CMS: findings for the CMS developer

The CMS passed 104 of 108 checks: first sign-in, authenticator sign-in, every collection and document screen, edit
and publish in English and Arabic (the website showed the change within 0.4 s), version history and restore, the
price guard (16 wordings in English and Arabic refused; 3 non-price numbers accepted), role limits, and the media
library (upload, alt text in both languages, wrong type and oversized files refused, the image used on a product and
shown on the website). Evidence: `live-test/results/e2e/cms/run_0*.json`.

| ID | Severity | Who | In one line |
|---|---|---|---|
| CMS-CONFLICT-01 | Major | Backend, **fixed** (WP-E1) | Two editors starting from the live version: the second save silently overwrote the first |
| CMS-PREVIEW | Minor | Both | Preview always opens the website's home page, not the page being edited |
| CMS-FIELDS | Minor | Frontend | No inputs for a family's synonyms (the words visitors use) or for the site theme |
| CMS-AUTHOR | Minor | Both | The version history shows authors as "user:01a2…" instead of a name |

### CMS-CONFLICT-01: a colleague's draft was overwritten (Major, backend, fixed)
- **What happened:** editors A and B opened the same published page (no draft yet). A saved (this creates the draft);
  B saved too and replaced A's draft, with no warning. (When a draft already existed, the 409 worked.)
- **Expected:** CMS_API.md: "if a colleague saved meanwhile the answer is 409 and nothing is overwritten".
- **Fix (backend, done):** a save with `revision: null` while a draft exists now answers 409. The CMS already handles a
  409: it shows "A colleague saved this meanwhile" and reloads. Verified: CMS tests 29/29, and re-checked live
  (section 6).

### CMS-PREVIEW: preview lands on the home page (Minor, both)
- **What happens:** `POST /v1/cms/preview-token` returns `{website}/api/draft?token=…` without a page path; the website's
  `/api/draft` accepts `&path=`, but nothing sends it. The draft itself shows correctly once the editor navigates to the
  page.
- **Expected:** SRS §7 (draft → preview → publish); CMS_API.md §5.
- **Fix:** planned backend: the preview-token request takes `{collection, key, locale}` and returns the URL with the
  page's path (the path rules live in the backend's site map). Then the CMS sends those three values from the editor
  and keeps opening `token.url` as returned. Until then, the CMS may append `&path=` itself for pages it knows.

### CMS-FIELDS: synonyms and theme cannot be edited (Minor, frontend)
- **What happens:** `families/*` has `synonyms` (per language: the words visitors use for the family) and `site/site` has
  `theme`; both are in the content model and the API accepts them, but the form shows no inputs.
- **Fix:** in `SchemaForm.tsx`, support an object with `additionalProperties`: for synonyms, one word-list input per
  language key (en, ar, hi, ta, zh, si); for the theme, key / value rows (colours, fonts).

### CMS-AUTHOR: "user:01a2…" in the version history (Minor, both)
- **What happens:** the CMS stores the editor as `user:<id>`; the CMS cannot read names from the CRM database.
- **Fix:** planned backend: put the staff member's name in the sign-in token and store it with each version
  (`author_name`, `published_by_name`). Frontend: show the name when present; until then show "Website import" for
  `system:import-site` and "a colleague" for a raw id.

### Content note for the CMS team (not a defect)
The products have no specs (size, capacity in ml). The AI correctly says "I don't have the exact size or capacity
confirmed" for 8325 instead of inventing one. Filling the product specs in the CMS lets it answer.

---

## 4. Website: findings for the website developer

**Pages (no AI):** all 31 checks passed on the working site: 28 pages answer 200 in English and Arabic and the three
"page not found" checks answer 404; no broken images, no price in any page, no sideways scrolling on a phone, the
14 old addresses (`/products.php`, `/8325.php` …) redirect, the site map lists 184 addresses. The content comes from the
CMS. Evidence: `live-test/results/e2e/website/pages.json`.

**The AI assistant (real Claude):** 13 questions of a visitor (S1) and an enquiry with contact details (S2).
Answers stayed within the rules: no price ("I can't state prices here, but a salesperson will prepare a quotation"),
no stock level, no invented certificate ("the team will confirm whether we hold ISO 22000 or FDA certification"), a
prompt-injection attempt refused, off-topic requests declined, packing facts right (8325: 1 × 1000 pcs), the page moved
to the product, the product range and the factory film's lid chapter. Evidence: `ai_turns.json`, `chat_S1_1-13.json`,
`chat_S2.json`.

**Failures shown to the visitor (simulated):** 429, 503, network down, a stream error, a silent backend, a hand-over:
the site always showed a sensible line or the WhatsApp button (`failures_mock.json`). Rate limits are real: after 11
quick events the API answered 429 and the site showed "slow down" (`voice_limits.json`).

| ID | Severity | Who | In one line |
|---|---|---|---|
| WEB-05 | Blocker | Backend, **fixed** (WP-E2) | Asking for a quotation or giving contact details got "the assistant is busy" (503) |
| WEB-01 | Major | Frontend | When the AI moves the page first, its reply never appears (the page reload cuts the stream) |
| WEB-07 | Major | Frontend | The Turnstile widget is created with `size: 'invisible'`, which Cloudflare rejects |
| WEB-06 | Minor | Frontend | Contact details typed in the chat: a company after "from …" is not picked up |
| WEB-08 | Minor | Frontend | `/clients` logs 12 console errors: images with an empty `src` |
| WEB-04 | Question | Arifa | The AI said "Arifa can supply the 8325 container for your 20,000 pieces" |

### WEB-05: "the assistant is busy" on a quotation request (Blocker, backend, fixed)
- **What happened:** S2 turn 2 ("We need about 20,000 pieces of 8325 every month … Can you prepare a quotation?") and
  turn 3 (name, company, e-mail, phone) ended with the stream error 503 "the assistant is busy" after 13-19 s.
- **Cause:** within one answer the AI's instructions change (the site actions already shown, the requirement just
  saved). Claude's reasoning block is tied to the earlier instructions, so Claude refused the next step (400); every
  later step went to the standby model, which kept calling tools until the step limit.
- **Fix (backend, done):** Claude drops the stale reasoning block instead of refusing; the step limit now leaves room
  for the AI's own 10-call limit, which ends with the polite hand-over line; a hand-over line instead of 503 if a loop
  still happens. Proven against the real Claude API before and after; agent tests 278/278; re-checked live (section 6).

### WEB-01: the reply is lost when the page moves first (Major, frontend)
- **What happens:** the stream sends actions before the text (by design: the page moves at once). For `show_family`
  and other moves to another page, the site does a full page load (`window.location.href` in
  `src/assistant/assistant.ts` ~312, ~625, ~636); the page load ends the stream, so the reply text never shows. Seen in
  S1 turns 10, 11, 13 and S2 turn 1; when the text happened to arrive first (S1 turn 9) it survived.
- **Expected:** WEBSITE_API.md §2a (actions first, then `delta` text, then `done`).
- **Fix:** keep the chat stream alive across the move: navigate client-side (`router.push`) with the assistant panel in
  the root layout (as the guide already asks for voice), or, for a move that needs a full page load, wait for `done`
  before loading the new page.

### WEB-07: Turnstile `size: 'invisible'` (Major, frontend)
- **What happens:** `src/lib/arifaApi.ts` ~98 renders the widget with `size: 'invisible'`; Turnstile throws "Invalid value
  for parameter size, expected compact, flexible or normal". Sessions still started in this test only because the
  Cloudflare test keys always pass.
- **Fix:** remove `size: 'invisible'`. Invisible mode is chosen for the widget in the Cloudflare dashboard (widget mode
  "Invisible"); in code, use the default size with `appearance: 'interaction-only'` if a visible fallback is wanted.
  Test with the real site key before go-live.

### WEB-06 and WEB-08 (Minor, frontend)
- **WEB-06:** `src/assistant/contactCapture.ts` (~56-85) finds a company only after "my company is / I work at / we are"; in
  "My name is … from E2E Kitchens LLC" the company was missed. (The name "E" came from the test name "E2E Buyer One",
  which contains digits: a real name would be read correctly. Leaving the WhatsApp / e-mail permissions unticked is
  right: they come only from the visitor's own ticks.) Add "from <company>" after a name.
- **WEB-08:** on `/clients` (EN and AR) React reports `An empty string ("") was passed to the src attribute` 12 times:
  skip an image whose URL is empty (a client without a logo).

### WEB-04: "can supply" wording (Question for Arifa)
- Decision #91: the buyer never hears stock levels, only "made to order". The AI gave no stock level, but said
  "Arifa can supply the 8325 container for your 20,000 pieces" (website) and "is available, and Arifa can supply it"
  (WhatsApp). Is a promise of supply acceptable, or should the AI say only that the sales team confirms availability
  with the quotation?

### Checked and right
- **STOP from an anonymous visitor:** the AI asked "should we stop messaging you?" and answered the next question
  normally. This follows #118 (a stop is read by its meaning; an unclear one is checked).
- **Voice without a voice server:** the site said "Voice isn't available right now. You can type instead." (The backend's
  422 text says "not available in this language" even for English: see API-03.)

---

## 5. API, security and the AI sales agent

**Security and loopholes: 27 of 27 probes passed** (`live-test/results/e2e/api/security.json`): staff sign-in refused
from a foreign browser origin; CORS open only to the CRM / CMS for staff routes and to the website for public routes;
no staff route without a sign-in; ERP costs 403 to sales; no ERP cost, markup or margin field anywhere a salesperson
can read (13 routes, including exports); website sessions refused without the human check, a session token refused
on another session and when tampered with; a 3 MB request refused (413); WhatsApp, Telegram and Telnyx webhooks with a
wrong signature or secret refused; a WhatsApp STOP honoured and the first AI reply free of prices and stock levels.

**The tester's Postman collection, unattended with Newman: 171 requests, 158 of 170 checks passed**
(`api/postman_run.json`). The 12 failures are all setup, not defects:

| Failure | Cause | What the tester does |
|---|---|---|
| Draft a quote 422 "requirement needs a matched catalogue product", then price offer, payment, quote version, cost view, N05, N07 (422 / 404) | The environment's `quote_sku` is `ALC-750-L`, a demo product that is not in Arifa's catalogue | Set `quote_sku` to a priced Arifa SKU (for example `8325-01-ARF-1X1000-PCS`) after the manager has priced it (API-02) |
| Click-to-call 422 "add your phone number to your profile" | The staff user has no phone number | Add the phone to the salesperson's profile first |
| Telegram events 401 "bad secret token" | The collection's Telegram secret is not this stack's | Put the stack's webhook secret in the environment |
| Telnyx alert-call 404 | The signed callback address is filled only after a real alert call | Run the alert step first, or skip on a fresh stack |

**Website API contract** (`website/contract.json`): 48 calls the website made, all requests valid; the CMS content reads
valid. Documentation gaps: see API-04.

**The AI sales agent on WhatsApp (real Claude)** (`agents/claude_session.json`): the buyer's enquiry got a warm,
correct first answer, the Requirement Summary went out as a template, the deal was qualified, and the AI told the buyer
the sales team is preparing the quotation. The run then waited for the salesperson's price (the 20,000-pcs tier of
8325 was not usable then: CRM-01, now fixed). Cost of the run: USD 0.0021.

### Backend findings (for the Kairox team)

| ID | Severity | State | In one line |
|---|---|---|---|
| WEB-05 | Blocker | **Fixed** (WP-E2) | The website AI answered 503 on quotation requests (section 4) |
| KB-01 | Major | **Fixed** (WP-E3) | Published content never reached the AI while the embedding server was down |
| CRM-01, CRM-14 | Major / minor | **Fixed** (WP-E4) | Price tiers added one at a time: only the last one priced; panel prices did not make an item quotable |
| CRM-04 | Major | **Fixed** (WP-E5); the rest **fixed in code** (WP-E8) | "Waiting for me" counted items the inbox does not show; "buyer not reached" and "stop to review" tasks now reach the inbox and can be closed |
| CMS-CONFLICT-01 | Major | **Fixed** (WP-E1) | A colleague's CMS draft could be overwritten (section 3) |
| CRM-10 | Major | **Fixed in code** (WP-E6) | A manual deal with a full requirement gets no first quote until the salesperson presses "Request quote" |
| API-01 | Major | **Fixed in code** (WP-E7) | A fresh install cannot create the company's WhatsApp numbers or sales address: no API, command or screen |
| CRM-03, -15, -16, -17, -18b | Minor | **Fixed in code** (WP-E9) | API additions the CRM screens need (carton fields, company on the contact, the sent PDF, no payment terms, team mobile) |
| CMS-PREVIEW, CMS-AUTHOR | Minor | **Fixed in code** (WP-E10) | Preview path from the backend; editor names in the version history |
| CRM-07b | Minor | **Fixed in code** (WP-E11) | Reopening a lost deal takes over every channel; pausing the follow-ups is enough (#47, #113) |
| CRM-19b | Minor | **Fixed in code** (WP-E11) | The ERP import linked a CLEAR container to a BLACK website product (colour not checked) |
| API-02 | Minor | **Fixed in code** (WP-E12) | The Postman environment's `quote_sku` default (`ALC-750-L`) is not an Arifa product |
| API-03 | Minor | **Fixed in code** (WP-E12) | Voice without a voice server answers 422 "not available in this language", even for English |
| API-04 | Minor | **Fixed in code** (WP-E12) | OpenAPI: the documented 422 shape differs from the real problem+json answer; content 404s and the chat stream format are not documented |
| API-05 | Minor | **Fixed in code** (WP-E12) | A switch from Claude to the standby model is not logged or alerted (CLAUDE.md "a switch must be logged and alerted") |
| CRM-09 | Major | **Fixed in code** (WP-E13, #138 decided 3 Dec) | No staff path to a final quote when the AI does not act: now the staff are alerted and may make it, as the worst case |
| CRM-21 | Question | **Decided 3 Dec: no change** | Salespersons see the minimum price in the CRM (SRS §11.3: they need it) |
| WEB-04 | Question | Question | "Arifa can supply …" wording (decision #91) |

Details of every planned item, with the code to change: `docs/V1_CHANGE_PLAN.md`, "2 Dec end-to-end test fixes".

---

## 6. Backend fixes made during the test, and their re-check

Following the project rule, each backend change was first written in `docs/V1_CHANGE_PLAN.md` ("2 Dec end-to-end
test fixes"), checked against the SRS, the decisions and the API documents, and only then coded. For the price
tiers and the dashboard, a second reviewer also tried to prove the finding wrong before it was fixed; WEB-05 and
KB-01 were traced to their cause in the AI traces and the logs, and WEB-05 was reproduced against the real Claude API.

| WP | Finding | Change | Tests (Linux, production image) | Live re-check on the rebuilt backend |
|---|---|---|---|---|
| WP-E1 | CMS-CONFLICT-01 | A save with `revision: null` while a draft exists answers 409 | `kx-cms` 29/29 | CMS guard run 25/25: two editors from the live version, the second save now answers 409 ("A colleague saved this meanwhile …") and the first edit is kept (`cms/run_05_guards.json`) |
| WP-E2 | WEB-05 | Claude drops a stale reasoning block instead of refusing; the step limit fits the AI's own 10-call limit; a loop ends with the hand-over line, never a 503; the call-limit note is never sent to the buyer | `kx-agent-framework` 278/278; proven against the real Claude API: without the setting the second call is refused with the same 400, with it the turn ends normally | S2 again: the quotation request streamed its reply ("I've noted 20,000 of the 8325 container per month delivered to Dubai …") and the contact turn answered ("Thanks, E2E Buyer One — I have your name, company, email and phone saved …"); no 503 (`website/chat_S2.json`; the failed first run: `chat_S2_before_fix.json`) |
| WP-E3 | KB-01 | Content is indexed without vectors when the embedding server is down (full-text finds it; `kx reindex` or the next publish adds the vectors); migration `agents_0009` | `kx-agent-framework` 278/278; migrations up and down 36/36 | The 243 failed indexing jobs re-run: 0 → 223 documents and chunks in the AI's knowledge base |
| WP-E4 | CRM-01, CRM-14 | A tier without a date joins the price list in force; a dated tier starts a complete version; first price → quotable; the price list shows `status` (current / scheduled), `?history=true` for superseded | `kx-core-crm` 366/366 | The 8325-01 tier added in the panel's way joined the current list (two current tiers); the 20,000-pcs quote was priced at 0.42 (201), where it was refused (422) before |
| WP-E5 | CRM-04 | "Waiting for me" counts the approvals and tasks the inbox shows, assigned to the salesperson | `kx-core-crm` 366/366 | "Waiting for me" 1 = the one approval in the inbox |

Also run: ruff, ruff format, mypy --strict and import-linter (13 contracts) on every changed package: clean.

**Built on 3 Dec, after the test** (each first written in the change plan, then coded; WP-E6 … WP-E13; not yet
re-checked live):

| WP | Finding | Change |
|---|---|---|
| WP-E6 | CRM-10 | A deal entered by hand gets its first quote when it qualifies: FULL drafts the quote (Approval 1 as usual), BASIC opens "Pricing needed"; the same code as the AI's quotation tool |
| WP-E7 | API-01 | `kx channels list / add`, `kx templates import <file>` and `POST /v1/admin/channel-accounts` create the company's WhatsApp numbers, sales address, Telegram bot and templates on a fresh install |
| WP-E8 | CRM-04 (rest) | "Buyer not reached" and "stop to review" tasks reach the inbox, one per deal; `POST /v1/tasks/{task_id}/done` closes one (assignee, manager, MD); "not sent" closes itself when the number works, "not confirmed" when the buyer answers |
| WP-E9 | CRM-03, -15 … -18b | Quote lines carry `brand`, `carton_qty`, `cartons`, `carton_price`; the contact carries its company; `GET /v1/quote-versions/{version_id}/pdf`; no payment terms on v1 quotes (#7); `team_mobile` in `PATCH /v1/company`; production refuses to issue a quote while the letterhead has placeholders |
| WP-E10 | CMS-PREVIEW, CMS-AUTHOR | The preview token returns the page path; editor names stored on versions (cms migration `cms_0002`) |
| WP-E11 | CRM-07b, CRM-19b | Reopening a lost deal pauses the follow-ups (the AI keeps answering, #47 / #113); the ERP auto-link refuses a colour mismatch |
| WP-E12 | API-02 … API-05 | `quote_sku` default `8325-01-ARF-1X1000-PCS`; "voice is not available" when no voice server is set; OpenAPI documents problem+json errors (422 and `4XX`) and the chat stream events; a switch to the standby model is logged and alerted |
| WP-E13 | CRM-09 (#138) | `POST /v1/deals/{deal_id}/final-quote` (salesperson, manager, MD; only after a quote was sent; same final version and Approval 2); a "Final quote needed" inbox task and staff notification when the buyer writes and the AI does not answer (crm migration `crm_0029`) |

Tests of the 3 Dec build (Linux, production image): 1,545 tests in every package, 0 failures; ruff, mypy --strict
and import-linter clean. The live re-check is the next Postman run.

---

## 7. Not tested yet (next round)

An independent reviewer read every result and listed what this test did **not** prove. These matter for go-live and
can all be tested on the same stack without code changes, except where a planned fix is named.

| Priority | Not proven | How to test it on this stack |
|---|---|---|
| High | **Negotiation (§12):** in-range concessions, the price ladder, the below-minimum holding line and its alerts at 0 / 30 / 120 minutes, the manager's approve or decline (#101). The WhatsApp run stopped before a quote (CRM-01, now fixed) | Re-run `e2e_agents.py` now that 8325 has a complete price list, with counter-offers inside the range, then below the minimum |
| High | **Close-out (§14-§16):** buyer acceptance, the final quote and Approval 2, payment with MFA, WON with a re-order date, the order record and its statuses, LOST reasons. The only attempt came by an unverified local e-mail, which the AI correctly does not act on (M8); see also CRM-09 | Accept a sent quote through the WhatsApp stand-in (a verified channel), then approve the final quote, record a payment, mark WON |
| High | **Follow-up cancellation (#97, #98):** deal D-2026-00009 still holds its five follow-ups after the buyer's reply. The reply was an unverified e-mail; whether an unverified reply should cancel follow-ups is not written anywhere | Reply on that deal through the WhatsApp stand-in and check that the follow-up jobs are cancelled; decide the rule for unverified e-mail |
| High | **Opt-out beyond a WhatsApp STOP (§8.1):** a website STOP from a known contact, a stop for one channel only, Arabic and other-language stops (#42), a deletion request and buyer erase (#124) | Type STOP on the website as `e2ebuyer1`; send "إيقاف" by the WhatsApp stand-in; send "please delete my information"; check the suppression list after each |
| High | **The AI answering from CMS content:** the knowledge base was empty during the AI tests (KB-01, fixed and filled after the test) | Re-run the website questions S1 (model numbers, certificates) now that 223 documents are indexed |
| Medium | **Never-silent takeover (#113):** the 12-working-hour holding line, the AI still answering on other channels, resume by sales / manager / MD | Take over WhatsApp on a deal, send a buyer message by the stand-in, check the holding line and the fallback job |
| Medium | **A converted-currency quote (#6, #8, #114):** every quote was in AED | A +966 WhatsApp enquiry for 50,000 pcs; check the SAR lines, the AED reference and the cartons on the PDF |
| Medium | **Quote expiry and re-price (#100)** | Change a tier price of a product on an open quote; read the outdated-quotes list; check the expiry reminder job |
| Medium | **MFA refusals at the API (N05, N07):** they returned 404 because no quote existed (API-02) | Re-run the Postman collection with `quote_sku` set to a priced Arifa SKU |
| Medium | **Telegram and calls end to end** | Send a Telegram update with the stack's secret; check the call attempts after an approval escalation (Telnyx stand-in) |
| Medium | **Approval reminders and escalations (§17)** | Compare the scheduled reminder / escalation jobs with the §17 notification matrix |
| Low | **Stock words (#91):** "made to order" or another brand when the stock is short | Ask the AI for more than the free stock of a variant |
| Low | **The AI vendor switch** (Claude to the standby) and its alert | With approval, make the model proxy refuse Claude; one website turn; check the answer and the log (see API-05) |
| Low | **The website enquiry form** (Contact page) and the Requirement Summary e-mail to a website buyer | Submit the Contact-page form with the e-mail permission ticked; check the CRM deal and the buyer's mailbox |

Not tested by design in this stack: live voice (no LiveKit or speech server), real WhatsApp / SES / Telnyx (stand-ins
until the keys exist), Web Push (no VAPID key, CRM-20), the Arabic quotation PDF.

---

## Appendix A. How to re-run this test

Everything runs from the repository root on the developer's machine, against the live-test stack.

1. **Stack:** `docker compose -p kxlive -f live-test/compose/live.yml -f live-test/compose/frontends.yml --env-file .env up -d`,
   then the three frontends with `npm run dev` in `frontend/crm` (:3100), `frontend/cms` (:3300) and `frontend/website` (:3000).
   Setup notes: `live-test/FRONTEND_SETUP.md`.
2. **Test data:** `python live-test/scripts/e2e_bootstrap.py` (staff per role, with mailboxes), `kx catalogue import-erp
   docs/arifa-actual-current-stock.xlsx`, `kx content import-site`, then `live-test/scripts/e2e_seed_channels.sql` into the
   `pack_automation` database (company numbers, sales address, templates).
3. **Browser tests** (Playwright with headless Chromium; run them one at a time):

| Script | What it does |
|---|---|
| `crm_01_first_signin.mjs`, `crm_02_signin_checks.mjs` | First sign-in (one-time password, e-mailed code, new password, authenticator), then sign-in checks, sessions, log-out |
| `crm_03_routes.mjs` | Every CRM screen for sales, manager, MD and admin |
| `crm_05_pricing.mjs`, `crm_06_sales_view.mjs` | The manager prices products (panel and workbook); what a salesperson sees |
| `crm_07a` … `crm_07e` | A deal from request to quotation e-mail and the buyer's acceptance, with the below-minimum approval |
| `crm_08_deal_actions.mjs`, `crm_09_notes.mjs` | The other deal and contact actions; notes |
| `cms_01` … `cms_06` | CMS sign-in, every screen, edit and publish (English and Arabic), guards, media |
| `web_pages.mjs` | Every website page in English and Arabic, on a computer and a phone screen |
| `web_chat_s1.mjs`, `web_chat_s2.mjs` | The website's AI assistant with real Claude: a visitor's questions (S1), an enquiry with contact details (S2) |
| `web_voice_limits.mjs`, `web_failures_mock.mjs` | Voice without a voice server, rate limits, and what the visitor sees when the backend fails |
| `web_contract.mjs` | Every website call checked against `openapi/openapi-website.json` and `openapi-cms.json` |

4. **API tests:** `e2e_security.py` (security and loophole probes), `e2e_postman.py` (the Postman collection with Newman),
   `e2e_agents.py` (a WhatsApp buyer talking to the AI sales agent), `web_crm_check.py` (what the website left in the CRM).

Results land in `live-test/results/e2e/<crm|cms|website|api|agents>/`. Passwords, codes, tokens and ERP costs are never
written to these files.
