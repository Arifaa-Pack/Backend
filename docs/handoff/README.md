# Hand-off pack (frontend developer + QA tester)

Everything the website / CRM-screens developer and the QA tester need, in one place (D60). Almost everything here
is **generated from the code** by `make handoff` (`scripts/gen_handoff.py`), so it always matches the server.
**16 Dec:** Hamthan's decisions of 15–16 Dec change what the three frontends show (no contact card, the buyer-first
pipeline, no PAYMENT stage, and more). The backend for them is being built now (branch `Debug_Logs`, plan:
`docs/V1_CHANGE_PLAN.md`, "16 Dec build plan"); `FRONTEND_CHANGES_16DEC.md` lists every frontend change, marked
*planned* until its backend step is built. Where it differs from an older page here, it wins.
Owners: the website, **Rizwan**; the CRM and CMS screens, **Nishath** (who is also the QA tester).
Do not edit generated files by hand: change the code or the hand-written heads in `scripts/handoff_heads/`.

## Who reads what

| You are | Start with | Then |
|---|---|---|
| **Website developer** (Rizwan; Arifa Pack site, Next.js) | `FRONTEND_GUIDE.md` (or `.docx`), then `FRONTEND_CHANGES_16DEC.md` §1 | `CMS_API.md` (content), `WEBSITE_API.md` (the AI assistant, enquiries), `postman/Kairox-CMS` and `postman/Kairox-Website` |
| **CRM and CMS screens developer** (Nishath) | `CRM_API.md` and `CMS_API.md`, then `FRONTEND_CHANGES_16DEC.md` §2–§3 | `postman/Kairox-CRM` (or the hand-made `Kairox-CRM-quickstart`) |
| **QA tester** | `TESTER_HELPER.docx`, then `ARIFA_TICKETS_STATUS.md` (every ticket and every item of the 5 Dec lists with its decision and state) | `postman/Kairox.postman_collection.json` (end-to-end, in test order) or one collection per package |
| **A frontend developer, before building a screen** | `PRODUCT_FLOW_DIAGRAMS.md`: the product from the first website visit to the delivered order, one small diagram per feature (sign-in, authorization, website, CRM, CMS), each step with its endpoint; its appendix maps every route to its diagram | the API document it points to for the request and the answers |
| **Any of the above, after 28 Dec** | `FRONTEND_CHANGES_28DEC.md`: the quotation forms, who approves and who approved, one request card with the server's own buttons, "Same buyer", what to test; the CRM part is on `Hamthan_Fix`, the website needs no change | `CRM_API.md` |
| **Any of the above, after 26 Dec** | `FRONTEND_CHANGES_27DEC.md`: the phone's country picker (website, CRM), units everywhere, the price list's start date, the buyer's delivery date, the "Answer" on a buyer's question, the reminder task; all of it is already on the `Hamthan_Fix` branches | `UNITS_STANDARD_26DEC.md`, then the API document it points to |
| **Any of the above, after 16 Dec** | `FRONTEND_CHANGES_16DEC.md`: what each frontend must change for the 15–16 Dec decisions (website: Rizwan; CRM and CMS: Nishath), with endpoints and the backend step each waits for | the API document it points to |
| **Any of the above, after 4 Dec** | `BUGFIX1_FRONTEND_CHANGES.md`: what each frontend must change for the 4 Dec fixes (branch `Bug_Fix_1`): deal lines, item picker, one MD, soft delete and the deleted-items page, CMS delete / restore, website sessions, Telegram links | the API document it points to |
| **Any of the above** | `E2E_TEST_REPORT.md`: the live test of 2 Dec of the three frontends against the backend, with the findings for each frontend | Its section for your frontend, then the API document it points to |

## What is in the pack

| File | What it is | Made by |
|---|---|---|
| `CRM_API.md` | CRM API: design, sign-in, conventions, then every endpoint with who may call it, request / response schema tables, JSON examples, and a data-shapes appendix | generated (head: `scripts/handoff_heads/crm_head.md`) |
| `CMS_API.md` | CMS (`kx.cms`): the content model, which site section reads which fields, how a publish reaches the website within a minute, preview, media, then every endpoint | generated (head: `cms_head.md`) |
| `WEBSITE_API.md` | Website API (`kx.agents`): the AI assistant session, `SiteContext` in, site actions out, streaming, events, contact and enquiry endpoints, voice data topics | generated (head: `web_head.md`) |
| `FRONTEND_GUIDE.md` / `.docx` | Step-by-step guide for the website developer (8 steps, each with a check; step 5, the contact card, is replaced by `FRONTEND_CHANGES_16DEC.md` §1) | hand-written; `.docx` by `build/md2docx.js` |
| `PRODUCT_FLOW_DIAGRAMS.md` | Low-fidelity flow diagrams (Mermaid), first visit to delivered order: the whole product, sign-in and authorization (B1–B10), the website (C1–C10), the CRM screens (D1–D26), the CMS screens (E1–E5); the appendix lists all 215 routes with their diagram. The API documents win where they differ. Its Word copy, with the diagrams drawn: `make word-docs` | hand-written from the code (24 Dec) |
| `FRONTEND_CHANGES_16DEC.md` | The frontend changes for the decisions of 15–16 Dec, one section per frontend and owner (website: Rizwan; CRM, CMS: Nishath); each item says which backend step it waits for | hand-written |
| `FRONTEND_CHANGES_28DEC.md` | The screens of Hamthan's 28 Dec list (`fix.md`), one section per owner, with the endpoints, the refusals and what to test | hand-written |
| `FRONTEND_CHANGES_27DEC.md` | The screens of Hamthan's 26 Dec decisions, one section per owner (website: Rizwan; CRM: Nishath): what is on `Hamthan_Fix`, the endpoints, what to check | hand-written |
| `UNITS_STANDARD_26DEC.md` | Units everywhere (#362): each API field that changed and what to check | hand-written |
| `BUGFIX1_FRONTEND_CHANGES.md` | The frontend changes for the 4 Dec fixes (CRM, CMS, website), with endpoints, bodies and `reason` codes; items the 16 Dec decisions replace are listed at its top | hand-written |
| `ARIFA_TICKETS_STATUS.md` | The tester's tickets: the Postman run of 2 Dec (ARIFA-001 … 013) and the 102 items of the two 5 Dec lists, each with Hamthan's decision, its state and the row in `docs/OPEN_QUESTIONS.md` | hand-written |
| `website-adapter/arifa-site-actions.patch` | **History only, do not apply.** The change the live test of 20 Nov ran on the website (Arifa-Pack `0e160eb`). The website's current code (Arifa-Pack `cffcb97`, 26 Nov) sends the context and does the site actions itself, and the patch no longer applies to it | hand-made |
| `TESTER_HELPER.docx` | The tester's guide: setup, roles, first sign-in, end-to-end scenarios, negative tests, bug template, endpoint list | `build/build_tester_guide.js` |
| `E2E_TEST_REPORT.md` | The end-to-end test of 2 Dec: CRM, CMS and website (real frontends, real Claude) against the backend on a fresh database; every finding with its source, evidence and fix; the backend fixes made; what is still to test. Raw evidence in `live-test/results/e2e/` | hand-written from the test results |
| `openapi/openapi-*.json` | OpenAPI 3.1 per API, for a mock server (Prism) or a client generator | generated |
| `postman/Kairox.postman_collection.json` | End-to-end collection: one request per route in test order + folder 14 (must be refused). The TESTER_HELPER scenarios use it | generated |
| `postman/Kairox-CRM`, `-CMS`, `-Website`, `-Automation` `.postman_collection.json` | The same requests, one self-contained collection per package (health, staff sign-in where needed, its own negative tests). Staff collections renew the 15-minute token by themselves | generated |
| `postman/Kairox-CRM-quickstart.postman_collection.json` | Hand-made short CRM collection for developers (sign in once, a few example calls) | hand-made |
| `postman/Kairox-local` / `Kairox-staging` `.postman_environment.json` | Settings for the developer's live-test stack (`http://localhost:38000`) and for staging (secrets blank) | generated |
| `vectors/site-nav.json` | Test vectors for the assistant's instant navigation resolver (the website's layer 0 uses the same); 77 cases checked against the real site: `expect` = moves at once (product numbers), `later` = the assistant moves it (#379) | copied by `make handoff` from `kx/agents/evals/site_nav/cases.json` |
| `endpoints.json` | Every route as data (method, path, package, who, MFA, purpose, expected status); read by `build/build_tester_guide.js` (TESTER_HELPER appendices) | generated |

**Postman: import, don't open the folder.** In Postman, use **Import** and pick the `.json` files (a collection
and `Kairox-local.postman_environment.json`); Postman keeps its own copy. Do not open `docs/handoff/postman/` as a
Postman **Local Mode** folder: Local Mode no longer reads JSON and rewrites the folder as hundreds of v3 YAML files
(one per request), which removes the `.json` files the guides and `make handoff` use. For Local Mode, copy the
collections to a folder outside the repo.

## Regenerate (after any API change)

```bash
# 1. API docs, OpenAPI, Postman files, endpoints.json: offline, no database or network
make handoff                                   # = uv run python scripts/gen_handoff.py
# 2. the Word guides (need the `docx` npm package; install it outside the repo once:
#    npm install --prefix "$TEMP/kxdocx" docx@9   and   export NODE_PATH="$TEMP/kxdocx/node_modules")
node docs/handoff/build/build_tester_guide.js
node docs/handoff/build/md2docx.js docs/handoff/FRONTEND_GUIDE.md docs/handoff/FRONTEND_GUIDE.docx "Frontend guide: the website and the Kairox backend"
```

The generator stops with an error when the number of OpenAPI operations and Postman requests differ, or when the
per-package split loses a request. CI (`.github/workflows/handoff.yml`) regenerates step 1 and fails when the
committed files are out of date.

Never put passwords, authenticator keys or real customer data into these files; staging and production secrets
go only into a tester's own Postman "Current value".
