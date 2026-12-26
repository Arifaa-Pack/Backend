# Arifaa tester tickets: the Postman run of 2 Dec and the lists of 5 Dec

Two parts: the API bug tickets of the Postman run of 2 Dec (status on 4 Dec, with the 16 Dec changes marked), and
the tester's two issue lists of 5 Dec with Hamthan's decisions of 16 Dec and their state on 17 Dec (at the end). **Nothing on this page is
closed until the whole application passes several end-to-end scenarios (#316).**

## The API bug tickets of the Postman run of 2 Dec: status on 4 Dec

Answers to "Arifaa API — Bug Tickets (Postman run 2 Dec 2026)" (Fathima Nishath). The business rules decide
(the SRS and the decisions in `docs/OPEN_QUESTIONS.md`); where a ticket expects something the rules do not ask
for, the test needs updating, not the code. Branch `Hamthan_Dev`; re-test after pulling and rebuilding.

| Ticket | Status | What changed / why | Test |
|---|---|---|---|
| ARIFA-001 Arabic / emoji search 500 | **Fixed** (WP-E33) | The search text (and a product id in the path) goes into the `ETag` header as a short hash; headers carry Latin-1 only | `kx-cms/tests/test_cms_db.py` |
| ARIFA-002 Overlapping price tiers accepted | **Fixed** | In the 2 Dec build each added tier became its own price-list version, so the database's no-overlap rule never saw two tiers together; fixed 3 Dec (WP-E4). Now also refused up front: **422 `reason: "tier_overlap"`** naming the tier it overlaps, nothing saved | `test_arifa_tickets_api_db.py` |
| ARIFA-003 Salesperson can change order status | **Not a bug** | SRS §15.3: "The salesperson updates them by hand"; §3: the salesperson "handles ... order updates". The deal's salesperson (or the colleague covering) may; another salesperson and Admin get 403; cancelling stays with the manager / MD. Update test 08 B40 / 92 to expect 200 for the deal's own salesperson | `test_order_status_api_db.py` |
| ARIFA-004 Payment on a WON deal | **Fixed** (WP-E28) | A payment is recorded only in READY_TO_CLOSE or PAYMENT (**422 `reason: "stage"`**); an unknown field such as `received_on` is now **422** (the date field is `paid_on`). **16 Dec:** the PAYMENT stage goes (#321): the payment is recorded when the deal is marked WON and a WON deal accepts later payments (#193); to build in WP-H9 | `test_stage_gates_api_db.py`, `test_arifa_tickets_api_db.py` |
| ARIFA-005 QUALIFIED without required fields | **Fixed** (WP-E28) | **422 `reason: "needs_qualified"`** with `fields`. The required fields are decision #103 (1–2 Dec): a product and one way to reach the buyer (the name only while no channel is verified); country, city and quantity are not required to qualify (quantity is needed for the automatic quotation). Update test 07 A10's expected list. **16 Dec (#319):** these basic details still give QUALIFIED; the deal moves on by itself only with the quantity in units and the delivery date too; to build in WP-H9 | `test_stage_gates_api_db.py` |
| ARIFA-006 Lead time min > max 500 | **Fixed** | **422 `reason: "lead_days"`** at once | `test_arifa_tickets_api_db.py` |
| ARIFA-007 Website chat AI loops / 500 | **Fixed** | The step limit was raised and the conversation agent hands over (3 Dec, WP-E2); now every graph that loops hands over with the safe reply, never a 500. Speed without a Claude key depends on the standby model: the 10 s target needs the real key | `test_step_limit_handover.py` |
| ARIFA-008 Email sign-in code hangs > 30 s | **Fixed** | Each mail vendor gets 8 s; an unreachable mail server answers **503** in seconds | — (needs a dead mail server; see the code) |
| ARIFA-009 Dashboard end before start | **Fixed** | **422 `reason: "period"`** on every dashboard / report that takes a period | `test_arifa_tickets_api_db.py` |
| ARIFA-010 Unknown product 200 [] | **Fixed** | `GET /v1/products/{id}/price-tiers` and `/history` answer **404** for an unknown product | `test_arifa_tickets_api_db.py` |
| ARIFA-011 Login 429 right after unlock | **Fixed** | The 429 was the per-account sign-in rate limit (10, then 2 a minute), which a test run that signs in many times uses up; the admin unlock now refills it too | `test_auth_db.py` |
| ARIFA-012 MD / manager pass "admin-only" checks | **Not a bug** | Decision #105 (1 Dec): the MD is the master user and may do every admin action; #34: the manager, MD and admin edit settings and message templates. The current `docs/handoff/CRM_API.md` already says "admin, md" (users) and "manager, md, admin" (templates); suite 92 used an older doc | — |
| ARIFA-013 In-range manual quote goes to the manager | **Not a bug** | Client decision D-5 (18 Nov): every price typed by hand goes to the manager first, then to the salesperson (after a live test where a hand price on a catalogue product skipped the minimum). The overlapping tier of ARIFA-002 is no longer possible either. **16 Dec, changed (#209):** a hand-typed price goes to the manager only when it is below the minimum (a product with no price tier still goes to the manager); ⚠ Arifa must approve; to build in WP-H12 | `test_hand_priced_db.py` |
| Lock-out test expects an account-wide lock | Not a bug (as the ticket says) | 5 wrong passwords lock that IP only; the account-wide lock comes later | — |

## The tester's 5 Dec lists: Hamthan's decisions of 16 Dec, state on 17 Dec

The two lists of 5 Dec (Fathima Nishath: "ARIFA – Fixed Issues", refs `F-…`, and "ARIFA – Not Fixed Issues",
refs `N-…` and `K-…`): all 102 items were checked against the code (15–16 Dec) and Hamthan answered every one
on 16 Dec. The full answer, the reason and the code files are in `docs/OPEN_QUESTIONS.md` part 3, row "#" below.

* **State on 17 Dec:** the backend of the 16 Dec build plan is done (`docs/V1_CHANGE_PLAN.md`, "Steps and
  hours", steps 2-14) and passed the live end-to-end scenarios of 17 Dec (`docs/AI_TESTED_REPORT.md`).
  "built (step N)" names the step; "no code change" means the rule is kept and the test changes;
  the screens are on a `Hamthan_Fix` branch in each frontend repo (steps 16-17: `FRONTEND_CHANGES_16DEC.md` §0).
* **Re-test** on the authentic local stack (`live-test/RUN_FROM_SCRATCH.md`) with the updated
  `TESTER_HELPER.docx` and Postman files (17 Dec), and the CRM, CMS and website of the `Hamthan_Fix` branches.
* **Nothing is closed** until the whole application passes several end-to-end scenarios (#316), even an item
  whose re-test passes.

Totals: built: 72; no code change: 19; fixed earlier: 3; re-test only: 3; test runs: 2; to check in the end-to-end test: 2; waits for the SES credentials: 1.

### "Fixed Issues" list (33 items)

| Ref | Item | Decision (16 Dec) | State on 17 Dec | # |
|---|---|---|---|---|
| F-25 | Website chat AI loop gives GraphRecursionError and 500 | Fixed in the code; stays open until the full end-to-end test passes (#316). No code change. | fixed earlier; re-test | 221 |
| F-R17 | Several deals with one email should sit on one client record | Answered by #175 and #180 (one buyer card holding all their deals | built (steps 6-7, WP-H8); re-test | 222 |
| F-36 | Deal moves to Negotiation with no quote sent | only a quote that really reached the buyer counts | built (step 4); re-test | 198 |
| F-23 | Deal qualification without product, quantity, country or name | Keep rule #103: a product and one channel to reach the buyer are enough for QUALIFIED; quantity, country, delivery date and the rest are gathered slowly in the conversation, or the … | no code change (rule kept); re-test | 194 |
| F-1 | Deal stage: Qualified with missing customer information | Keep the refusal; closed only after the full end-to-end test (#316). Hamthan added the automatic stage flow (#319): basic details (a product and one proper channel) are enough for … | no code change (rule kept); re-test | 189 |
| F-3 | Deal stage: anyone can mark a deal Won | Keep the rule (the deal's salesperson, or the manager / MD, with MFA, marks WON; Admin and other salespeople 403) | no code change (rule kept); re-test | 190 |
| F-9 | Moving to Quotation creates a new quotation during the AI chat | Keep: a stage move never creates a quote. The stage flow is #319 (QUALIFIED → 'Quotation in progress' (draft waiting for Approval 1) → QUOTATION once approved and sent → NEGOTIATION when … | no code change (rule kept); re-test | 191 |
| F-20 | Price tier: overlapping tier accepted with 201 | No overlapping tiers, and an overlapping edit also names the tier it collides with (clear errors, #312) | built (step 11); re-test | 192 |
| F-35 | Price tier 500-1500 overlap accepted with 201 | Same as F-20 (#192). Built 16 Dec (step 11 of the plan, WP-H12b): with #192. | built (step 11); re-test | 197 |
| F-22 | Payments accepted on a Won deal; received_on ignored | No PAYMENT stage (#321) | built (step 4); re-test | 193 |
| F-24 | Product lead days min > max gives 500 | Keep; closed only after the full end-to-end test (#316). No code change. | no code change (rule kept); re-test | 195 |
| F-28 | Product price history: unknown id returns 200 [] | Keep; closed only after the full end-to-end test (#316). No code change. | no code change (rule kept); re-test | 196 |
| F-38 | Product delete API missing | Soft delete only, plus a 'Deleted items' section for the manager and the MD only (CRM and CMS) | built (step 12); re-test | 199 |
| F-17 | Website pages do not load their content from the CMS | Rizwan checks it, with a visible warning | built (the website logs a missing CMS address and shows it in development, Hamthan_Fix); re-test | 254 |
| F-19 | CMS product search with Arabic or emoji answered 500 (ETag) | Keep; closed only after the full end-to-end test (#316). No code change. | no code change (rule kept); re-test | 255 |
| F-26 | Email sign-in code hangs over 30 s when SMTP is unreachable | Keep, and add an automated test with a mail server that never answers, so a slow send cannot come back unnoticed | built (step 13); re-test | 256 |
| F-27 | Manager dashboard accepted an end date before the start date | Also refuse unknown parameters | built (step 13); re-test | 257 |
| F-30 | MD gets 403 on the user list (GET /v1/users) | Name the MD in the code | built (step 13); re-test | 258 |
| F-55 | TOTP flow (setup, confirm, failures) not verified | Decided with N-12 (#270) | re-test (step 9 built the code hints) | 260 |
| F-57 | QR enrolment (generate, scan, authenticator login) not verified | Decided with N-12 (#270) | re-test (step 9 built the code hints) | 262 |
| F-56 | Login flow and its answers not verified | Keep, and add every sign-in case with its expected answer to the tester's helper document (TESTER_HELPER) so Nishath can test each | no code change; the cases are in TESTER_HELPER section 5.4 (17 Dec) | 261 |
| F-58 | Failure handling of the two sign-in methods not verified | Decided with F-56 (#261) | no code change; the cases are in TESTER_HELPER section 5.4 (17 Dec) | 263 |
| F-R9 | ERP import saved but not visible in the CMS | Keep the draft for the manager | no code change (rule kept); #173 built (step 12) | 267 |
| F-R16 | ERP data saved in the CRM is not shown in the CMS | Decided with F-R9 (#267) | no code change (rule kept); #173 built (step 12) | 268 |
| F-60 | Feature flags, their purpose and defaults not reviewed | Delete the four unused switches now and describe the rest | built (step 12); re-test | 264 |
| F-61 | Purpose of POST /v1/texts/translate-missing not confirmed | CRM and CMS screens in standard English | built (step 13, #323: English beside other languages); re-test | 265 |
| F-54 | Price tier list_price: purpose unclear (review) | Keep, and explain in the API docs | no code change; explained in CRM_API.md (17 Dec) | 200 |
| F-62 | Product endpoint vs price-list endpoints: overlap (review) | Keep both, and explain in the API docs | no code change; explained in CRM_API.md (17 Dec) | 201 |
| F-64 | Stock endpoint separate from products (review) | Keep stock apart from the product, and explain in the API docs | no code change; explained in CRM_API.md (17 Dec) | 202 |
| F-65 | Website link endpoint: purpose unconfirmed (review) | Keep, and explain in the API docs | no code change; explained in CRM_API.md (17 Dec) | 203 |
| F-66 | Price proposal endpoint: role unclear (review) | Hide in v1 with N-7 (#207) | built (step 12); re-test | 204 |
| F-R4 | Per-carton calculation or display is wrong (WhatsApp Image 1) | No image exists; checked during the end-to-end test. The carton message shows whole pieces and units ('2,000 pieces', never '2,000.00'); cartons are counted in units per carton (#284). Code … | check in the end-to-end test | 266 |
| F-50 | Frontend developers lack mock data | Commit a safe data loader | built (step 17); re-test | 259 |

### "Not Fixed Issues" list (69 items)

| Ref | Item | Decision (16 Dec) | State on 17 Dec | # |
|---|---|---|---|---|
| K-1 | Router: a QUALIFIED deal gets a quote only on exact price words | Draft the first quote at full qualification | built (step 2); re-test | 246 |
| K-2 | Router: negotiation needs exact counter words | No predefined words, at any stage (#301) | built (step 2); re-test | 247 |
| K-3 | Router: agreement needs exact words, no final quote | No predefined words (#301) | built (step 2); re-test | 248 |
| K-4 | Router: agreement that mentions payment is not agreement | No predefined words (#301) | built (step 2); re-test | 249 |
| N-R24 | Negotiation gets stuck on keywords like price and quote | Decided with K-2 (#247) | built (step 2); re-test | 244 |
| N-R26 | Deal closing relies on words like done, ok, agree | Decided with K-3 and K-4 (#248, #249) | built (step 2); re-test | 245 |
| K-7 | Opt-out: common words like cancel read as a stop | Decided by #302: only an exact 'STOP' / 'UNSUBSCRIBE' message is read by a fixed rule; 'cancel', 'end', 'quit' and the rest are read by the AI with the context, and the AI asks once to … | built (step 10, #302); re-test | 252 |
| K-8 | Opt-out: 'email only' stops WhatsApp | Decided by #302: 'email only', 'email me instead', 'don't call me' are a channel preference read by the AI, not a stop; a stop happens only after the AI's confirm question, and only on the … | built (step 10, #302); re-test | 253 |
| K-5 | Router: change words after a quote open a change request | The AI detects, the salesperson decides (SRS §13 unchanged) | built (step 2); re-test | 250 |
| K-6 | Router: an open change request holds every price message | Keep the hold, with a clearer line | built (step 2); re-test | 251 |
| N-2 | A new enquiry from a known buyer joins the old deal | Yes, a new deal when it is a separate order | built (step 4); re-test | 223 |
| N-R14 | AI should ask for the delivery date and save it | Ask once and save the right day | built (step 3); re-test | 238 |
| N-16 | First chat answer may not say it is an AI assistant | Always a short fixed line | built (step 3); re-test | 229 |
| N-R23 | AI chat sometimes freezes and stops answering | A 25-second limit per website turn | built (step 5); re-test | 243 |
| N-R21 | Client named Mufaiz is shown and called as Ismail | The saved buyer stays | built (step 6, 7); re-test | 241 |
| N-52 | Capture and talk to visitors who stay over 40 seconds | One greeting before the visitor writes | built (step 5); re-test | 233 |
| N-11 | Website offers only WhatsApp and email, not Telegram | Add Telegram to the website's Enquiry card (the paper-style card on the website page, not the chat | built (step 5); re-test | 226 |
| N-51 | Follow-up message after a deal is marked Lost | One win-back message on the third day after LOST. The AI writes one short message from the buyer's own conversation (why it was lost, what they wanted), for the buyer's first channel | built (step 13); re-test | 232 |
| N-63 | AI negotiation not tested end to end | A scripted buyer and the tester by hand, once #301 is built (the AI reads every message | scripted buyer done in step 14 (scenarios 2, 3, 6b); your own run next | 234 |
| N-14 | Voice STT fallback built without VAD, calls get no answers | Fix now: the speech-to-text backup gets the call's voice detector (Silero, already loaded), and one paid-mode call is tested end to end. Code to change (not done yet, WP-H10): … | built (step 9); re-test | 227 |
| N-15 | Voice ends the buyer's turn on every short pause | Test both in real calls and keep the better | built (step 9); re-test | 228 |
| N-18 | Voice worker uses about 400 MB per call; calls drop on ping timeout | Load test before go-live | test only: the load test before go-live | 230 |
| N-33 | Identify with invalid phone or email: 422 without reason invalid | Fix it, and every error must be clear (#312) | built (step 9); re-test | 231 |
| N-8 | Phone number without country code gives 'assistant unavailable' | Fixed in the code; stays open until the full end-to-end test passes (#316). The widget must show the real error, not 'I'm not available right now' (#312, frontend hand-off). Built 16 Dec … | built (step 5); re-test | 224 |
| N-R22 | AI context must stay separate per user | Fixed in the code; stays open until the full end-to-end test passes (#316). No code change. | fixed earlier; re-test | 242 |
| N-10 | AI reads a new email but not a buyer's existing email | Answered by #175 / #188 (an email already saved for another buyer | built (steps 6-7, WP-H8); re-test | 225 |
| N-R13 | Extraction fails when the same email is entered again | Answered by #175 / #188, same as N-10 (#225) | built (steps 6-7, WP-H8); re-test | 237 |
| N-R18 | AI keeps asking for email and phone after they were given | Answered by #176 and #183 (each detail asked at most once, never again once given | built (steps 3 and 6, WP-H8 / H9); re-test | 239 |
| N-R19 | Same email address not handled correctly | Answered by #175, #178 and #188, same as N-10 (#225) | built (steps 6-7, WP-H8); re-test | 240 |
| N-67 | AI should send the visitor to the Contact form and back | Replaced by #176: contact details only by chat text; the AI never sends a visitor to the Contact page or a form. WP-H8 removes the card and form tools; closed only after the full end-to-end … | built (step 3, #176: no card or form); re-test | 235 |
| N-R12 | +91 number in website chat gets 'I'm not available right now' | Re-test on the authentic stack (#315) | re-test on the authentic stack | 236 |
| N-48 | Staff cannot correct data the AI missed or got wrong | Build it in WP-H8: staff (the deal's salesperson, the manager, the MD) edit a buyer's phone, email or Telegram id; an address that belongs to another buyer is flagged and never merged … | built (step 7); re-test | 216 |
| N-53 | No edit for AI-collected contact information | Same as N-48 (#216): built with it in WP-H8. Built 16 Dec (step 7 of the plan, WP-H8b): with #216. | built (step 7); re-test | 217 |
| N-12 | MD's authenticator code is refused after scanning the QR | Clear hints and a full re-test | built (step 9); re-test | 270 |
| N-29 | Login still 429 after admin unlock (per-IP bucket not reset) | Unlock also refills those PCs | already fixed (unlock clears the PCs); re-test | 272 |
| N-39 | Locked account gets a 200 email-only challenge instead of 429 | Keep both lock-outs (5 wrong tries lock the account from that PC; 50 from all PCs lock the whole account) | built (step 9); re-test | 274 |
| N-45 | Lock-out after 5 failed logins has no 10-minute cooldown and retry hint | Decided with N-39 (#274) | built (step 9); re-test | 277 |
| N-5 | No endpoint to create one product | Build 'add product' now (part of #317) | built (step 12); re-test | 205 |
| N-41 | POST /v1/products missing | Same as N-5 (#205). Built 16 Dec (step 12 of the plan, WP-H12c, part 1): with #205. | built (step 12); re-test | 213 |
| N-32 | Price list import with invalid rows returns 200 | Answer 422 with every bad row | built (step 11); re-test | 210 |
| N-40 | Price list import saves at once, no preview | A preview and a big-change warning | built (step 11); re-test | 212 |
| N-37 | No API to get one company by id | Add it: `GET /v1/companies/{id}` with the same visibility as the company list (404 when unknown or not visible). Code to change (not done yet, WP-H12): `kx/crm/records/router.py`. Closed … | built (step 12); re-test | 211 |
| N-44 | Approvals show approver only as a user id | Add the names: every approval answer carries the names (decided by, assigned to, approver) beside the ids, so the screen says 'Approved by Zaabir'. Code to change (not done yet, WP-H12): … | built (step 11); re-test | 214 |
| N-7 | Material rate references still in the code | Hide the v2 material-rate routes in v1 | built (step 12); re-test | 207 |
| N-21 | Salesperson can update order status | Keep SRS §15.3: the deal's own salesperson (or the colleague covering), the manager and the MD update an order's status; other salespersons and Admin get 403; only the manager or the MD … | no code change (rule kept); re-test | 208 |
| N-31 | Every manual quote goes to the manager first | A hand-typed price goes to the manager only when it is below the minimum price | built (step 11); re-test | 209 |
| N-R10 | Deal quotes page review | Add the lines and the approval details | built (step 11); re-test | 218 |
| N-R15 | Final quotation disclaimer or special terms | Editable terms, and Arifa's bank details on the quotation | built (step 11); re-test | 219 |
| N-47 | One button for takeover and handover | Separate buttons in the CRM (the backend already has separate actions) | built (the CRM's separate buttons on Hamthan_Fix, steps 16-17); re-test | 215 |
| N-R25 | No Approve / Reject button for the final quotation | The CRM shows Approve / Correct / Reject for the final quotation (Approval 2, with MFA), the same approval screen as Approval 1, for the deal's salesperson, the manager and the MD (backend … | built (Approve / Correct / Reject on Approval 2 for the salesperson, manager and MD, CRM Hamthan_Fix); re-test | 220 |
| N-34 | WhatsApp webhook wrong verify token answers 401, test expects 403 | Change to 403: a wrong WhatsApp verify token answers 403 (Meta's documentation); the test report and the smoke test follow. Code to change (not done yet, WP-H12): … | built (step 13); re-test | 273 |
| N-46 | Kill switch cannot control each AI feature on its own | Per-channel switches: next to the five-level ladder, the MD can switch each channel on or off on its own (WhatsApp, email, Telegram, calls, website chat, website voice), as SRS §19 says … | built (step 10); re-test | 278 |
| N-6 | Quote creation fails although stock and catalogue exist | Without the details the AI can neither quote nor negotiate | built (step 11); re-test | 206 |
| N-42 | CMS Preview gives a backend error | A clear error, then a re-test | built (step 13); re-test | 275 |
| N-43 | CMS media upload gives a backend error | A clear error, then a re-test | built (step 13); re-test | 276 |
| N-49 | Request and response bodies are not in the logs or SigNoz | Request and response bodies always in the logs (SigNoz), with secrets always hidden (`[secret]`, app and collector), kept 30 days, administrators only (#174, ⚠ Arifa's approval of #174 … | built (step 13); re-test | 279 |
| N-R1 | Quantities should be in units, not cartons, everywhere | Units everywhere; cartons only for shipping. A unit is the ERP pack: a quantity of pieces (2 units of '1*1000 PCS' = 2,000 pieces); every quantity, price, tier, negotiation and screen is in … | built (step 12); re-test | 282 |
| N-R3 | Carton field should be editable | A carton size per product, customizable per deal, counted in units (not pieces) | built (step 12); re-test | 284 |
| N-R2 | Show category such as '8342 Outer Container' under the product | A Category column, plus the product's packing items | built (step 12); re-test | 283 |
| N-R7 | Show the Excel stock fields (Part No, Item, Brand) without renaming | The ERP items screen uses the Excel's own names and values | built (step 12); re-test | 287 |
| N-R8 | Timeline of product uploads (when, progress, status) | An import history list | built (step 12); re-test | 288 |
| N-R5 | Wrong sentence under 'Would you like that' (WhatsApp Image 2) | No image exists; checked during the end-to-end test. 'Would you like that' is not a fixed text (the AI wrote it); the reply rules of #292 (short, clear, one follow-up question) apply, and … | check in the end-to-end test | 285 |
| N-R6 | Two carton values in the Requirement Summary are wrong (WhatsApp Image 3) | The Requirement Summary PDF shows only the product details, the units and the cartons, in plain words (e.g | built (step 11); re-test | 286 |
| N-68 | Client question: company bank details on the website? | Bank details only on the quotation (#219) and from the salesperson, never on the public website (fraud copies) | no code change (Arifa to confirm) | 281 |
| N-59 | Temporary users and passwords: creation, use and expiry unclear | A one-time password works 24 hours and can be re-issued | built (step 9); re-test | 280 |
| N-13 | Texts API errors when {hours} or {name} placeholders are missing | Keep the rule, explained clearly | built (step 13); re-test | 271 |
| N-4 | Docker Compose has no SigNoz container | SigNoz stays separate, as on the server | no code change (docs only) | 269 |
| N-R20 | Emails from the kairoxaitech.com domain are not delivered | Fix it in the new stack and re-test | Stalwart mail in and out passed in step 14; the SES test waits for the credentials | 290 |
| N-R11 | Answer all client questions first, before other development | Every question for Arifa is collected in part 1.10 with the interim choice built meanwhile | no code change | 289 |

## The final live test of 19 Dec: what the tester re-tests

The whole product ran three times on 19 Dec on the local test stack (ten scenarios on e-mail, Telegram and the
website chat; `live-test/FINAL_TEST_19DEC.md`). All ten pass after four backend fixes on `Debug_Logs`. For the
tester, these are new behaviours to re-test (Postman or the screens):

| What | Expected | Commit | # |
|---|---|---|---|
| A quote line and the quotation PDF | `"<product> (<sku>) — <what the buyer asked for>"`; never `erp_units`, `cartons` or other CRM keys in the text (units and cartons have their own columns) | 3ea27c0 | 346 |
| Two products in one chat (website or Telegram) | Two deals, both QUALIFIED and quoted, the buyer told both references | 3ae500d | 347 |
| A salesperson opens a NEW deal that has no salesperson | `403`, `reason: "not_assigned"`, a text saying it is assigned when qualified; a colleague's deal: `reason: "other_salesperson"` | e6b5cde | 348 |
| A buyer with a quotation (also a locked order) asks to stop messages | The one question "Do you want us to stop messaging you here?"; on yes only that channel stops; no change request is raised | bb697e5 | 350 |

Re-test the 18 Dec items (J1-J8: one Telegram account per link (**replaced on 26 Dec by #365**: every phone that
opens the website's Telegram link gets the enquiries), no automatic takeover, the terms confirmed twice and
the order locked, one order per product with its reference, the channel asked) with
`docs/handoff/FRONTEND_CHANGES_16DEC.md` "19 Dec". **Nothing on this page is closed until the whole application passes
the end-to-end scenarios (#316)**; the final test is one of them.

## The frontend team's list, built 19 Dec evening: what the tester checks

Fields, filters and lists only (Hamthan's rule: no flow, AI, guard or restriction changes). Every endpoint is in the
regenerated `CRM_API.md` / `CMS_API.md` and the Postman collections; the whole list with reasons is
`FRONTEND_REQUESTS_19DEC.md`.

| What | Expected | Commit | # |
|---|---|---|---|
| Delete a product that is on an open deal | `409`, `reason: "product_in_use"`; after the deal closes, the delete works and the product is in Deleted items | afce451 | BE-03 |
| Start a new authenticator, don't finish | The old authenticator still signs in (the new one becomes live with its first right code); the sign-in still offers it | 020aa0a | BE-04 |
| Orders list | `buyer_name`, `company_name`, `product`, `more_lines`, `quantity` + `unit`, `value` + `currency`, `expected_reorder_date` | afce451 | BE-07 |
| Products list | `list_price_from` + `currency` (never the minimum or cost) | afce451 | BE-08 |
| Stock | `material_name`, `updated_at` / `updated_by`; `GET /v1/stock/{id}/history` | afce451 | BE-09 |
| Boards with `compare=previous` | a `previous` object with the same fields for the period before; the MD board's won deals, best sellers, sales by hour / day / month, escalations, website deals | c3e5f08 | BE-10, BE-25 |
| Requests | `offset` + `limit`; `GET /v1/change-requests/counts` → `{open, closed}` with the same filters | afce451 | BE-21 |
| Deleted items | `q`, `from`, `to`, `offset` | afce451 | BE-24 |
| Settings and texts | `label`, `unit` (and parts) on settings; `title` on texts | afce451 | BE-27 |
| A team note on a deal | `POST /v1/deals/{id}/notes {text}`: a timeline line `kind: "note"` with `actor_name`; never sent, never read by the AI | afce451 | BE-29 |
| CMS product packing | `specs.pieces_per_carton` / `units_per_carton`; no `qty` in the schema; a save with `qty` moves it; the public product keeps a read-only `qty` | d1ae7bf | 353 |
| CMS rich text | bold, italic, lists, `##` / `###`, links to `/…`, https, mailto, tel are saved; HTML, images, `javascript:` links and `#` / `####` headings are refused with `422 cms_invalid` | d1ae7bf | 354 |
| CMS lists and tools | bulk (`done` / `refused`), order, search, one version, media usage / rename / deleted list, list `thumbnail` / `created_by` / `updated_by` / `missing_arabic` | d1ae7bf | 355 |
