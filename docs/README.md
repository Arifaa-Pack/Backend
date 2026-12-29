# The `docs/` folder: what each document is for

Every document in this folder, grouped by the question it answers, with who reads it and when. Superseded documents
are in `archive/` (kept for history, not for review). Updated 21 Nov 2026; plans, decisions and the test stack 16 Dec.

## The two documents people confuse: the SRS and the architecture guide

| | **SRS** (`Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`) | **Architecture and system design** (`Architecture-and-System-Design.docx`, short form `ARCHITECTURE.md`) |
|---|---|---|
| Answers | **What** the system must do for Arifa, and the business rules | **How** the system is built to do it |
| Written in | Business language: visitors, deals, quotes, approvals, salespeople, timers | Technical language: packages, databases, APIs, events, AI graphs, guards, servers |
| Owner | Arifa (the client) with Kairox; Arifa signs it off | Kairox (the engineering team) |
| Changes when | The business changes its mind (and Arifa approves) | The code changes |
| Example | "A price below the minimum needs the manager's approval" (§11) | "`require_human_mfa` + a `special_price` approval in `kx.crm.approvals`; the price guard fails closed" |
| In this repo | **Read-only**: changed only with the owner's explicit permission, each change dated and flagged "⚠ Arifa must approve" (16 Nov to 16 Dec, listed at its top) | Updated with every work package |
| Use it to | Check that a feature does what was agreed; write test scenarios | Understand, review or change the code; onboard a developer |

When the two disagree, the SRS wins on *what* and the architecture document says *how*. A change of *what* (for
example D54, the CMS package instead of Payload) is built and flagged in `OPEN_QUESTIONS.md`. Where the owner has
allowed it, the SRS line is updated as well, marked *(updated …)* and **⚠ Arifa must approve**; the list "Changes
since 5 Nov" at the top of the SRS names every such line (16 Dec: Hamthan's decisions of 15–16 Dec, marked
*(updated 15 Dec)* or *(updated 16 Dec)*, decided and mostly not built yet: the 16 Dec plan in `V1_CHANGE_PLAN.md`;
1 Dec: Hamthan's answers to every open question, in §2–§26; 20 Nov: §2 ERP stock list, §4 CMS, §5 / §9 website
enquiries, §6 the AI's first messages, the contact card and the enquiry form, §7 product variants).

## Reading order for a review (before the code review)

1. `Architecture guide - pages changed since 18 Nov.pdf`: the 2-page summary of the latest changes.
2. `Architecture-and-System-Design.docx`: the full guide (each dated update chapter lists the sections it changed).
3. `ARCHITECTURE.md`: the same design in short, with the current diagrams.
4. `V1_CHANGE_PLAN.md` (the decisions, D-numbers) and `OPEN_QUESTIONS.md` (what is still to decide).
5. `REUSE_CATALOGUE.md` and `FEATURE_MAP.md`: where each feature lives in the code (open the code from here).

## 1. What the client wants (business, read-only)

| Document | Purpose | Read it when |
|---|---|---|
| `Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md` | **The SRS.** The master business flow of v1: users and roles, website, CMS, CRM, lead capture, quotes, negotiation, approvals, follow-ups, notifications, AI agents, consent, retention, the §23 scenarios. Every rule is quoted by § in commits | You need to know what a feature must do, or why |
| `Arifaa Platform — Platforms, Pricing & Fallbacks/` | **The platform choice** agreed with Arifa IT. `… Accounts & Server Plan (for Arifa IT) v2.docx` wins (§2 platforms, §3 paid, §4 free, §5 server); `Recommendation.md` and `Fallback plan.md` follow it; `Options by field` (.md / .docx) and `Platform contest.md` are the comparison behind it; `Official sources.md` the price sources; the plan without "v2" is the earlier edition | You need to know which vendor or server is agreed, and its cost |
| `ARIFAA_AUTO_NOTES.md` | The one note kept for the second client project (Arifaa Auto), parked | Arifaa Auto restarts |
| `translations/Translation review 18 Nov.xlsx` | The message texts in each language for Arifa's reviewer (rows for the texts of 15 Dec added 16 Dec) | Before go-live (GO_LIVE_CHECKLIST E4) |
| `arifa-actual-current-stock.xlsx` (**not in git since 17 Dec**) | Arifa's real ERP stock list (AppSoft "Stock Status – Location", 27 Nov, 320 rows) with its CostPrice / CostValue columns (manager and MD only, #112): kept on the PC and ignored by git; the committed copy without the costs is `data/crm/erp-stock.xlsx` (#259), which the data loader of `RUN_FROM_SCRATCH.md` uses; `Arifa ERP stock list 27 Nov 2026.xlsx` is an earlier partial export of another report (superseded) | Working on the ERP import or the catalogue |

## 2. How it is built (design)

| Document | Purpose | Read it when |
|---|---|---|
| `Architecture-and-System-Design.docx` | **The full architecture and system design guide** (brought up to date throughout on 21 Nov: the CMS package, the website AI, the ERP variants and the feature folders in every section and figure): components, code organisation, the end-to-end flows, the AI agent system, LangGraph, data and safety, technologies, assessment, glossary. Dated update chapters at the front, newest first: 15-17 Dec (everything decided 15-17 Dec built, and the live end-to-end test of 17 Dec), 1 Dec (built 2 Dec), 20 Nov, 16 Nov | Reviewing the system as a whole; explaining it to the client |
| `Architecture guide - pages changed since 18 Nov.pdf` | The 20 Nov update chapter of the guide, as a 2-page PDF | A quick read of what changed |
| `ARCHITECTURE.md` | The design in short (one picture, layout, processes, a buyer turn, voice, the website assistant §5a, safety, observability, deployment, limits) | Day-to-day engineering; the first file a developer reads |
| `DATABASE.md` | The four logical databases, tiers, retention, partitions, and the tables added 19–20 Nov | Schema or data questions |
| `PLATFORM_MODES.md` | The paid / free switch per field (`KX_PLATFORM_PLAN`, `KX_PLATFORM__<FIELD>`); since 16 Dec also which AI answers first (`KX_PLATFORM__LLM_PRIMARY`: `claude` in production, `gemini` on the local test stack, #315) | Changing a vendor or the free version |
| `MULTI_PROJECT.md` | How the next client reuses the platform (one app per project) | Starting another client |
| `adr/` | Architecture decision records: `0001` modular monolith with feature slices, `0002` split contracts and publish packages (later), `0003` the CMS package; `0000` the template; `README.md` the index | Why a structural decision was taken |
| `arch/CRM_SLICES.md`, `arch/AUTOMATION_AGENTS_SLICES.md` | Where each feature folder is inside `kx.crm`, `kx.automation`, `kx.agents` and `kx.cms`, and the import rules | Finding the code of a feature; reviewing one feature |
| `arch/REPORT.md` | The final report of the 19 Nov restructuring (ADR-0001): what moved and how it was proved unchanged | Reviewing the restructure |

## 3. What to use in the code

| Document | Purpose | Read it when |
|---|---|---|
| `REUSE_CATALOGUE.md` | Each capability and the module to import (never rewrite one) | Before writing new code |
| `FEATURE_MAP.md` | **Generated** (`kx map`): every contract, event, route and job and where it is implemented | Tracing a route or an event to its code |
| (repo root) `CONTRACTS.md`, `CLAUDE.md` | Package rules, shared helpers, hard safety rules; the guide for the AI coding assistant | Before any change |

## 4. Plans, decisions and progress

| Document | Purpose | Read it when |
|---|---|---|
| `V1_CHANGE_PLAN.md` | The work lists and the decisions: 5 Nov (WP1–12), 11 Nov (WP13–29, D17–D40), 16 Nov (WP-V2, D41–D53), 19 Nov (WP-C0–C9, D54–D61), 1 Dec (WP-D1–D16, D62–D77, built 2 Dec), 2-4 Dec (WP-E), 4 Dec (WP-F, branch `Bug_Fix_1`), 8-9 Dec (WP-G, logs), 15 Dec (WP-H1–H7, website chat quality, built), 16 Dec (**the build plan**: WP-H11 built, then WP-H9, WP-H8, WP-H10, the live end-to-end test, WP-H12; nothing closed until the end-to-end test passes, #316), 19 Dec (J1-J8 chat flow; FL1-FL6 the frontend list and the screen fixes), with each WP's state | What was decided and why; what is next |
| `CLAUDE_MEMORY.md` | Working notes for Claude Code sessions: decisions and context to carry between sessions (a copy of Claude Code's memory, refreshed 16 Dec) | Starting a new Claude Code session on this repo |
| `V1_PROGRESS.md` | The work log, newest at the end: what each work package changed and how it was tested | Checking that something is done and tested |
| `AI_TESTED_REPORT.md` | Step 14 (#336): the SRS's ten §23 scenarios run live on the authentic local stack, once per AI model (Gemini Pro, Claude Sonnet): every buyer message, each model's whole reply and what the AI did (route, tools, guards, time, tokens, cost), the checks, and what the runs found and fixed. Generated by `live-test/scripts/ai_report.py`; proof images in `live-test/results/live_10_scenarios/` | Choosing the AI model; checking a scenario end to end |
| `OPEN_QUESTIONS.md` | The open questions (part 1; part 1.10: the questions for Arifa, each with what is built meanwhile), go-live tasks (part 2), and every decision with the code it still needs (part 3; Hamthan answered every open question on 1 Dec, 3 Dec and 15-16 Dec, including the tester's 102 items), #1–#326 | Before a client meeting; before changing a default |

## 5. Running and shipping

| Document | Purpose | Read it when |
|---|---|---|
| `LOCAL_DEV.md` | Laptop setup, tests, the free version, the website against the local stack | Setting up a machine; running the live test |
| (repo) `live-test/FINAL_TEST_19DEC.md` | **The final live test of 19 Dec** (#344): the whole product three times on e-mail, Telegram and the website chat; every check, conversation and step; the four bugs it found and their fixes (summary: `AI_TESTED_REPORT.md` section 8a) |
| (repo) `live-test/RUN_FROM_SCRATCH.md` | **The authentic local test stack** (16 Dec, #315): the whole product on a Windows PC exactly as on the server (the root `docker-compose.yml`, the same image and processes, only `.env` differs; project `kxlocal`), every command explained; its settings are one block, `live-test/local-stack.env.example`; results in `live-test/TEST_REPORT.md` (§18: the 16 Dec test). The old test stack (AI proxy, fake vendors, mail bridge) and the dated scripts are in `live-test/archive/`, history only | Testing the product end to end; the tester's or a developer's own stack |
| `DEPLOYMENT.md` | Services, run order, settings, first deploy, the website / CMS settings | Deploying |
| `DEDICATED_SERVER_SETUP.md` | **The production server (#361):** Arifa's cPanel server step by step (Apache, Exim, rootless Podman as `kx`, deploys over SSH, backups, everyday commands, the security limits); its files are in `infra/cpanel/` | Setting up, deploying to or repairing the server |
| `GO_LIVE_CHECKLIST.md` | Accounts, DNS, server, templates, data, the live tests, go-live day (with the go-live tasks of the 16 Dec decisions) | The weeks before go-live |

## 6. For the other developers and the tester: `handoff/` (mostly generated by `make handoff`)

| Document | For | Purpose |
|---|---|---|
| `handoff/README.md` | everyone | Who reads what; how to regenerate |
| `handoff/FRONTEND_GUIDE.md` / `.docx` | the website developer | Eight steps to connect the website (each with a check) |
| `handoff/WEBSITE_API.md` | the website developer | The AI assistant API: site actions, streaming, voice topics, what the live test found on the site; then every endpoint |
| `handoff/CMS_API.md` | the website developer, CMS editors' screens | The content model, how a publish reaches the site, preview, media; every endpoint |
| `handoff/CRM_API.md` | the CRM screens developer | The staff API: sign-in, conventions, every endpoint |
| `handoff/TESTER_HELPER.docx` | the QA tester | Setup, roles, 28 end-to-end scenarios, every sign-in case with its expected answer, negative tests, the bug template (rules as of 19 Dec: the 18-19 Dec block lists J1-J8 and the final-test fixes) |
| `handoff/PRODUCT_FLOW_DIAGRAMS.md` | Rizwan (website), Nishath (CRM and CMS screens) | Hand-written: low-fidelity diagrams of the product from the first visit to the delivered order, one per feature (sign-in, authentication, authorization, website, CRM, CMS), each step with its endpoint; the appendix maps all 215 routes to a diagram |
| `handoff/FRONTEND_CHANGES_16DEC.md` | Rizwan (website), Nishath (CRM and CMS screens) | Hand-written: every frontend change of the 15–17 Dec decisions (no contact card, the buyer-first pipeline, no PAYMENT stage, ✓✓, the status event, CRUD, the import history, the kill switch, what the 17 Dec live test changed), each with the backend step that built it (all built 16-17 Dec); wins over the older pages where they differ |
| `handoff/FRONTEND_REQUESTS_19DEC.md` | Hamthan, Nishath, Rizwan | Hand-written: the frontend team's backend list of 19 Dec (BE-01 … BE-32, the CMS rows): each item built, answered or refused with its reason (usability only: no flow, AI, guard or restriction changes); state 19 Dec evening: all built except the CMS `publish_at` |
| `handoff/FRONTEND_CHANGES_28DEC.md` | Nishath (CRM screens), Rizwan (website), the tester | Hand-written: the screens of Hamthan's 28 Dec list (`fix.md`, #409-#424): the quotation forms and their `order_key`, who approves, one request card, "Same buyer", what to test |
| `handoff/FRONTEND_CHANGES_27DEC.md` | Rizwan (website), Nishath (CRM screens), the tester | Hand-written: the screens of Hamthan's 26 Dec decisions (#362-#381): the phone's country picker, units, the price list's start date, the buyer's delivery date, the "Answer" on a buyer's question, enquiries without a product, the website warning; what is on `Hamthan_Fix`, what to check |
| `handoff/UNITS_STANDARD_26DEC.md` | Nishath (CRM and CMS screens), the tester | Hand-written: units everywhere (#362): an item sold in packs is counted in units and priced per unit, the pieces only beside; each API field that changed (price tiers, deal lines, quote lines, hand-priced lines, the ERP cost) and what to check |
| `handoff/improvment_frontend.docx` | Nishath (CRM, CMS), Rizwan (website) | The 19 Dec screen walk-through of their current branches against the backend: each page's screenshot, what is wrong or could be easier, and the fix, field by field; section 0: what `Hamthan_Fix` already changed in each repo and how to compare (source: `improvment_frontend.md`) |
| `handoff/BUGFIX1_FRONTEND_CHANGES.md` | the CRM, CMS and website developers | Hand-written: what each frontend must change for the backend fixes since 4 Dec (deal lines, one MD, soft delete, Telegram links; 15 Dec: website contact details), with endpoints and `reason` codes; the 16 Dec plan's frontend work for Rizwan (website) and Nishath (CRM, CMS) is added to the hand-offs as each WP is built |
| `handoff/E2E_TEST_REPORT.md`, `handoff/ARIFA_TICKETS_STATUS.md` | the tester, the frontend developers | Hand-written: the 2 Dec end-to-end test of the three frontends against the backend; the status of the tester's 2 Dec Postman tickets (4 Dec) and of the 102 items of the 5 Dec lists (Hamthan's decisions of 16 Dec, their state on 17 Dec). History: the tester's later lists are answered in OPEN_QUESTIONS (#189-#290) |
| `handoff/postman/`, `handoff/openapi/` | tester, developers | Postman collections (one end-to-end, one per package, a short hand-made CRM quick start) and environments; OpenAPI files for mocks |
| `handoff/website-adapter/arifa-site-actions.patch` | the website developer | The change the live test ran on the website (`git apply`) |
| `handoff/vectors/site-nav.json` | the website developer | The 77 navigation cases (phrase → page action): at once for a product number, by the assistant for the rest (#379) |
| `handoff/endpoints.json`, `handoff/build/` | generators | Data and builders for the Word guides |

## 7. Word copies: `word-documents/` (not in git)

`make word-docs` writes a Word copy of every document above (and the other `.md` files of the repo) into
`docs/word-documents/`. The copies are grouped in numbered folders in reading order, the SRS diagrams are drawn
as pictures, and `00 Read me first.docx` lists them all. The folder is in `.gitignore`. The `.md` files stay the
originals: edit those, then run the command again.

The tools it needs live outside the repo: `npm install --prefix "$TEMP/kxword" docx@9.5.0 mermaid@11.4.1
playwright-core@1.52.0`, plus the Chromium that Playwright installs. The script is `scripts/word_docs/build.js`.

## 8. History: `archive/`

Superseded documents kept for reference only (`archive/README.md`): the 5–16 Nov delivery note and session
context, the competing-builds results, the restructure's recon and step log. Do not review them; the documents
above replace them. Anything deleted from `docs/` is still in git history.
