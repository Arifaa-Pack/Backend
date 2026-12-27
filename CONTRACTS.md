# Kairox Platform — package contracts

Read this before writing code in any package. It answers three questions: **who owns what**, **what each package may import**, and **which shared helper already does what you are about to write**.

Business rules come from the SRS (`docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`); platforms, the paid / free version and fallbacks from the server plan v2 and the files next to it in `docs/Arifaa Platform — Platforms, Pricing & Fallbacks/` (`docs/PLATFORM_MODES.md` maps them to code).

## 1. Packages and ownership

| Package (dist name → import) | Owns | May import | Must never |
|---|---|---|---|
| `kx-core-db` → `kx.core` | settings, DB engines/sessions, money, ids, time windows, events/outbox/inbox, **job store**, errors, **auth (token issue + verify)**, logging, metrics, **fallback/circuit breaker**, spend caps, **contracts** (DTOs + Protocols), price guard, **platform modes** (paid / free order per field), **retention helpers** (prune, partitions, archive), **contact-text rules** (emails, phones, names, yes / no read by rules; 15 Dec) | stdlib, pydantic, sqlalchemy, fastapi, structlog, orjson, phonenumbers, pyjwt, cryptography, redis, opentelemetry-api | import any other `kx.*` package |
| `kx-core-crm` → `kx.crm` | `crm` DB: deals, quotes, approvals, send grants, pricing engine, settings, price proposals, orders, stock, retention, **staff users + login**, catalogue mirror, Requirement Summary | `kx.core` | import `kx.automation` / `kx.agents` |
| `kx-core-automation` → `kx.automation` | `automation` DB: channels (WhatsApp Meta; email Stalwart JMAP → SES API; calls Telnyx TeXML), OutboundService, **opt-out**, webhooks, job bodies + the schedule table, scrapers | `kx.core` | import `kx.crm` / `kx.agents` |
| `kx-agent-framework` → `kx.agents` | `agents` DB: AgentSpec registry, orchestrator, graphs, tools, guard middleware, memory, KB search, voice routing, **website sessions**, **site map resolver and site actions** | `kx.core` | import `kx.crm` / `kx.automation` / `kx.cms` |
| `kx-cms` → `kx.cms` (D54) | `cms` DB: website content (drafts, versions, publish), media, **the site map** (`SiteManifestSource`), preview, revalidation, site import | `kx.core` | import `kx.crm` / `kx.automation` / `kx.agents` |
| `arifaa-pack` → `arifaa_pack` | client wiring: api / worker / beat / voice entrypoints, **the Celery app**, vendor adapters (LiveKit plug-ins, embeddings, the S3 file store: MinIO in v1, R2 later), telemetry (OpenTelemetry → SigNoz), `company.yaml`, prompts, migrations | everything | be imported by platform packages |
| `services/speech` (own image, not a Python package of the workspace) | the free speech server: faster-whisper Small + Piper behind an OpenAI-compatible HTTP API | its own `requirements.txt` | be imported by anything; it is reached over HTTP only |

Enforced by import-linter (`uv run lint-imports`). Packages talk to each other only through:
1. **Protocols in `kx.core.contracts`** (`CrmGateway`, `GrantConsumer`, `MessageSender`, `StaffMailer`, …): implemented by one package, injected by the app.
2. **Events** (`kx.core.events` catalogue) written to the owning DB's outbox in the same transaction as the state change.

No cross-database foreign keys: reference other DBs with `*_ref uuid` columns. **Celery is imported only by `arifaa_pack`**: packages never see it.

**Inside a package (ADR-0001, `docs/adr/0001-modular-monolith-with-feature-slices.md`).** One business feature per
folder (`kx/crm/quotes/`, `kx/automation/outbound/`, `kx/agents/guard/` …; maps in `docs/arch/CRM_SLICES.md` and
`docs/arch/AUTOMATION_AGENTS_SLICES.md`); code several slices use lives in `kx/crm/_shared/` and
`kx/automation/_shared/`; the ORM (`kx/crm/models/`, `kx/automation/models.py`, `kx/agents/orm.py`) is the shared
data layer under every slice. Also enforced by import-linter:
- the app imports a package's public surface (`from kx.crm import …`, `from kx.automation import …`,
  `from kx.agents import …`, `from kx.cms import …`), never a slice module (checked for automation, agents and
  the CMS) or an ORM / query module (`kx.crm.models`, `kx.automation.models`, `kx.automation.repo`,
  `kx.agents.orm`); one old CRM import (`arifaa_pack.cli -> kx.crm.models`) is the baseline;
- `kx.automation` is layered: `jobs` > `handlers` > entry points (`webhooks`, `admin`, `cms`, `scraping`) > features
  (`inbound`, `outbound`, `alerts`, `followups`) > `optout` > channels (`whatsapp`, `email`, `calls`) > `_shared` >
  `repo` > `models` (no baseline: `_shared` imports no slice);
- `kx.agents` is layered: `handlers`, `evals` > `website` > `voice` > `runtime.service` > `graphs` > `tools`, `guard`,
  `router` > `runtime.runs`, `runtime.middleware`, `memory` > `runtime.context` > `knowledge`, `llm`, `tracing` >
  `roles`, `site`; slices on the same level never import each other;
- `kx.cms` is layered (ADR-0003): routers (`content.public_router`, `content.admin_router`, `media.router`) >
  `deps` > `site_import`, `content.drafts` > `manifest` > `content.reader` > `content.service`, `media.service`,
  `preview`, `publish` > `content.schemas` > `_shared` > `models`;
- inside a slice, routers sit above the service code; only `kx.crm.api.build_router` imports a router;
- the ORM imports nothing above it; `_shared` imports no slice (no baseline);
- CRM slices are independent: a slice (or `kx.crm.deps`) reaches another slice only through that slice's `api.py`,
  the declared list of what other slices may use (lazy, typed). There is no baseline. A new cross-slice call means
  adding a name to the target's `api.py`, a reviewed change; it often belongs in `_shared/` or behind an event;
- the pricing maths (`kx.crm.pricing.engine`, `.price_list`, `.types`) stays pure: no database, ORM, HTTP or Redis.

`docs/FEATURE_MAP.md` (generated by `kx map`, checked in CI) says where each Protocol, event handler, route and job
is implemented.

## 2. Shared helpers — use these, never re-implement

| Need | Use |
|---|---|
| Settings / DSNs | `kx.core.settings.get_settings()`, `CoreSettings`, `LogicalDb` |
| Engine, session, transaction | `kx.core.db.Databases` → `.transaction(LogicalDb.X)`, `.dependency(LogicalDb.X)`; ORM bases via `make_base("crm")` |
| Money | `kx.core.money`: `d`, `q`, `pct`, `display`, `to_currency`, `MONEY_PLACES` (4 dp), `UNIT_PRICE_PLACES` (6 dp). **Never float.** |
| Ids, hashes | `kx.core.identity`: `new_id` (UUIDv7), `sha256_hex`, `hmac_sha256_hex`, `constant_time_equals` |
| Quantities and prices in words | `kx.core.units`: `quantity_words` ("6 units (6,000 pcs)", "7.5 kg"), `per_words` ("per unit of 1,000 pcs", "per kg"), `measure_word`; never your own "per piece" (#362, #363) |
| Phone / email / recipient | `normalise_phone` (E.164, default AE), `phone_kind` (mobile / landline / invalid / unknown), `normalise_email`, `normalise_address`, `recipient_hash(channel, address)` |
| Business hours, approval timer | `kx.core.timewindow.Window` (`contains`, `next_open`, `add_open_minutes`) |
| Events | `Event`, `Outbox.add`, `relay_once`, `inbox_once`, `InMemoryBus`, event-name constants |
| Background work, timers | `kx.core.jobs`: `JobStore` (`enqueue`, `replace`, `pull_forward`, `cancel`, `claim`, `finish`, `fail`, `due`, `recover`), `JobSpec`, `Kicker` protocol (the app's Celery sender) |
| Vendor order, paid / free | `kx.core.platform`: `Field`, `Plan`, `resolve_modes`, `order(field, modes, configured, language=...)`, `resolved`, `summary`; settings `CoreSettings.platform` (`KX_PLATFORM_PLAN`, `KX_PLATFORM__<FIELD>`; the AI's first vendor `KX_PLATFORM__LLM_PRIMARY`, `claude` or `gemini`, 16 Dec) |
| Vendor fallback | `kx.core.fallback`: `CircuitBreaker`, `FallbackChain` (its `alert` hook is the app's `OpsNotifier`), the `VendorSwitch` metric |
| Retention, partitions, archive | `kx.core.retention`: `prune_batches`, `ensure_month_partitions`, `drop_old_partitions`, `archive_query`; `BlobStore` protocol in `kx.core.contracts` (the S3 file store) |
| Daily spend caps | `kx.core.spend.SpendMeter` (Redis counters; 80 % alert, 100 % degrade) |
| Metrics | `kx.core.metrics.emit_metric` (OpenTelemetry counters / gauges; a no-op until the app installs a meter provider; exported to SigNoz) |
| Errors → HTTP | `DomainError` subclasses (`NotFound`, `Conflict`, `Forbidden`, `Unauthorized`, `RuleViolation`, `TooManyRequests`) + `install_problem_handlers(app)`; why it happened: `cause` / `fix` in the log and, for signed-in staff, in the answer with `signed_in_as` (#400, 27 Dec; visitors and failed sign-ins get a simple message) (`kx.core.causes`: `FIXES`, `fix_for`, `explain`, `with_why`; a new cause gets a `FIXES` entry) |
| Auth | `current_principal`, `require_role(...)`, `require_human_mfa(...)` (approvals), `Role`, `Principal`, `TokenIssuer` (RS256 access tokens), `TokenIssuer.jwks()` (served at `/.well-known/jwks.json`) |
| Passwords, one-time codes | `kx.core.passwords`: `hash_password` / `verify_password` (Argon2id), `totp_now` / `verify_totp` (RFC 6238), `new_numeric_code` |
| Logging | `get_logger(__name__)`, `configure_logging`, `mask_pii`; PII is masked by a processor — don't hand-mask; Python warnings arrive as one `python.warning` line (15 Dec) |
| Price safety | `kx.core.price_guard.check_prices(text, allowed, default_currency=..., allowed_percentages=...)`; digits wholly inside an email address are not an amount (15 Dec) |
| Contact details in a message | `kx.core.contact_text`: `read_contact(text, region)` (emails written plainly, with spaces or spelled out; phones through `phonenumbers`; a name said outright), `check_email`, `answer_to_check` (yes / no to "is this your email?"). Pure rules; a doubt is asked once, never corrected silently (WP-H7, 15 Dec) |
| No prices in content | `kx.core.no_prices`: `is_price_key`, `drop_price_keys`, `find_price` (CMS content, product mirror) |
| The website's site map | `kx.core.contracts`: `SiteManifest` (+ `ManifestPage`, `ManifestSection`, `ManifestFamily`, `ManifestProduct`, `ManifestChapter`), `SiteManifestSource` (implemented by `kx.cms.ManifestCache`) |
| Pricing maths | v1: `kx.crm.pricing.price_list` (`resolve_tier`, `min_price_for`, `convert_tier`, `list_line`) and `kx.crm.pricing.engine` (`ladder_between`, `evaluate_ladder_counter`, `quote_totals`); v2 (off): `unit_cost_per_1000`, `freight_per_1000`, `resolve_band`, `price_line`, `concession_ladder`, `evaluate_counter`, `estimate_delivery` |
| HTTP client | one shared `httpx.AsyncClient` per process (created in app lifespan, injected) |
| Retries | `tenacity` (`AsyncRetrying`, exponential + jitter); never hand-rolled loops |
| JSON | `orjson` |

## 3. Hard rules (business safety)

**Status (20 Nov):** the 5 Nov rules (WP1–WP12), the 11 Nov rules (marked **[11 Nov]**, WP13–WP29), the 16 Nov rules (marked **[16 Nov]**, WP-V2-01 … 14) and the 20 Nov rules (marked **[20 Nov]**, WP-C0 … C9) are built (`docs/V1_CHANGE_PLAN.md`). The 4 Nov cost-based pricing remains as v2 behind `pricing.mode='cost'`. **15–17 Dec:** the website chat fixes (marked **[15 Dec]**, WP-H1 … H7), the authentic test stack (WP-H11) and the rest of Hamthan's 15–17 Dec answers (below) are built (16–17 Dec).

**[15–16 Dec] Built 16–17 Dec** (Hamthan's answers, `docs/OPEN_QUESTIONS.md` part 3; WP-H8, WP-H9, WP-H10,
WP-H12 in `docs/V1_CHANGE_PLAN.md` "16 Dec build plan", steps 2–13b; the SRS's ten scenarios passed live on 17 Dec).
Where they differ, these win over the older rules below. Nothing counts as closed until the whole application passes
several end-to-end scenarios (#316).

- **No word lists decide what a buyer means** (#301): the router's price, counter, agreement, payment, change
  and topic words are gone (built 16 Dec, WP-H9a: the router reads the deal's state, the deal graph makes one SMART
  reading of each message after a quote); the model reads each message with the conversation's history and context. Kept fixed: a
  message that is exactly STOP / UNSUBSCRIBE (and the Arabic words), answered with one confirm question before that
  channel stops (#302); the checks on the AI's own replies (#304, #311); the instant page moves on a product number (#305, #379); the voice
  pause words (#307); the Telegram link check (#310); reading contact details.
- **Opt-out and deletion** (WP-H9): every other wording ("cancel", "email only", "don't call me") is read by the AI;
  "email only" is a channel preference, not a stop (#302). A deletion request is read in any wording and confirmed
  once; every channel stops and the manager is notified; the data is hidden at once (restorable for 30 days) and
  erased after 30 days, invoice numbers and amounts kept (#303).
- **Contact details and consent** (WP-H8): by chat text only on every channel, no card, form or tick boxes; each
  detail asked at most once; the buyer's own typed words are the opt-in for that channel, kept with the channel and
  the time (#176, #177, #306, changes D59); one contact check in words, ✓✓ in the CRM (#179); a phone or email
  registered to another buyer is never used and never named (#175, #188).
- **Stages** (WP-H9): QUOTATION only once Approval 1 is given and the quote is sent; NEGOTIATION when the buyer
  replies; READY_TO_CLOSE after Approval 2 and the final quote sent; no PAYMENT stage: the salesperson marks WON
  straight from READY_TO_CLOSE (#319–#321).
- **Prices and quotes:** offered prices rounded to two decimals per unit (#151, WP-H9); freight is a separate line the
  salesperson adds, never priced by the AI (#322, WP-H9); a hand-typed price goes to the manager only below the
  minimum (#209, WP-H12); a quotation asked for "here and by email" also goes by email with its own grant (#148,
  WP-H12).
- **Rights** (WP-H12): the manager also gets the kill switch (every level and each channel, #278), the channel
  accounts and deal takeover / hand-back; quote costs and the MD dashboard stay MD-only (#168).
- **After LOST:** one win-back message on the third day, written by the AI and approved by the salesperson before it
  goes, never on a stopped channel (#232, WP-H9; changes §16).
- **Replies** (WP-H9): one to three sentences, then one follow-up question (#292); at most one emoji, none in emails,
  quotations or price messages (#295, WP-H8); a website turn stops waiting after 25 s (#243).

**[26–27 Dec] Built** (Hamthan's answers, `docs/OPEN_QUESTIONS.md` part 3, #362–#383). Where they differ, these win over
the older rules:

- **Units** (#362, #363): every price tier, deal line and quote line has its own `pieces_per_unit`; above 1 its quantity
  and price count units, 1 = pieces or kg. Never read one without the other.
- **After a quotation is out** (#368, #370): a change the buyer names goes through `CrmGateway.change_order`; it waits for
  their yes, then drafts ONE revision for Approval 1, priced from the list, our own offer or a manager's price, never
  from the buyer's figure.
- **A promise needs a record** (#376, #378): the AI may say that the team will answer only when the question card exists,
  and that a reminder is set only as the tool's result says. A new quotation never closes a question card.
- **A quantity says what it counts** (#362): every API call that sends `quantity` sends `unit` with it; alone it is read
  as the item's units.
- **What the AI starts by itself** (an answer, a special price, an outcome) is addressed by the app's address book from
  the CRM's record of the buyer, never from a staff member's thread; a message that never left is told to the
  salesperson (#382). `MessageSender` refusals in `TRANSIENT_REFUSALS` may be tried again, every other one is final.

**[1 Dec] Decided, built 2 Dec** (Hamthan's answers, `docs/OPEN_QUESTIONS.md` part 3; WP-D1 … WP-D16 in
`docs/V1_CHANGE_PLAN.md`, commit `7592d84`; corrected 16 Dec: this said "not built yet"). These rules apply:

- **Approvals:** the MD is the master user and may act on any deal (#105); only the manager or the MD sets, approves
  or declines a special price; a salesperson may propose one (#14, #101).
- **Pricing:** inside the list price and the minimum the AI negotiates alone, in one to six moves (#388, 27 Dec): it
  counters at least once, then agrees when the buyer holds firm. The minimum is still never crossed; below it, or
  above the largest quantity, the salesperson and the manager are alerted.
- **Payment:** the AI, the system's messages and the quotation never mention payment or the advance; a payment
  question gets a holding line (not a change request) and the salesperson is alerted; the advance amount is optional
  in v1, required in v2 (#7).
- **Opt-out:** stop words in English and Arabic only (Hindi removed; other languages read by the AI, #42). **A stop
  counts only on the channel it is said on** (3 Dec, #147, replacing #118's "all channels"): `kx.core.optout.where_said`
  scopes every rule and AI reading to that channel (`whatsapp`, `email`, `telegram`, `phone`); the website chat is
  never stopped; the one confirmation goes only to that channel (pending Arifa's approval). A buyer's request to delete
  their data opts them out on every channel and the manager deletes the data, files included (#124, #132).
- **Staff alerts:** below the minimum, 0 min salesperson and manager (CRM, browser, WhatsApp), 30 min the salesperson
  on their preferred channel, 60 min a call, 120 min the manager (alert and call), in working hours (to confirm with
  Arifa, #122); every user has in-app and browser notifications (#2).
- **Buyer follow-ups:** days 2, 5, 10, 17 and 24, fixed in code with the 2-in-7-days cap (#32, #99); they stop on a
  manual pause, an open request, a taken-over channel, READY_TO_CLOSE, WON, LOST or an opt-out (no PAYMENT stage since
  16 Dec, #321); a buyer reply
  cancels them, then the new quote's sequence or one fresh one from the reply, after which only the salesperson
  restarts them (#98).
- **Handover:** the AI is never silent (#113). A request it cannot decide becomes an open request with a holding line;
  READY_TO_CLOSE and a salesperson's pause are takeovers that quiet only the channels taken over, with a 12-hour
  fallback holding line counted in working hours; the website chat is never silent and cannot be taken over; an
  opt-out silences everything.
- **Databases:** nothing is deleted or anonymised for now: no plumbing pruning, no archive-and-drop, the §22 rules
  switched off; no audio is stored (#73, #106).
- **Guards:** a claims or spec guard block replaces the sentence with "Our team will confirm." and never pauses the
  deal; catalogue model numbers are never a capacity claim (#87, #117).

- **Nothing reaching the AI may contain cost, markup, the minimum price, the ladder steps or other customers' data.** `kx.core.contracts` DTOs are the only shapes agents see.
- **[11 Nov] The backend builds every quote** (§11.1, D17): tier, list price, FX, VAT, specs, delivery time, terms, version number and PDF come from fixed rules over the catalogue and price list. The AI collects the inputs and writes only the covering message. A line the system cannot price stays empty and becomes a Pricing-needed task.
- **Priced messages** (`PRICED_KINDS`) leave only via `MessageSender.send`, which must call `GrantConsumer.consume_grant(...)` first; `False` means do not send. The recipient comes from the contact record, never from the AI. **[11 Nov]** A fallback to another channel (D32) needs its own grant for that channel, issued by the CRM for the same approved version.
- **Approvals:**
  - the deal's assigned **salesperson** (role `sales`) approves the 1st quote, every revision and the final quote;
  - the **manager** may approve any deal;
  - the **MD** only deals it has taken over (the owner is read-only meanwhile);
  - all approvals need `require_human_mfa` — **[17 Dec, #333]** the two-step sign-in: the authenticator or the email code (before: the TOTP factor only, #49); the break-glass admin needs its authenticator, and replacing an active authenticator needs an authenticator sign-in (D4, `Principal.authenticator`);
  - a price **below the tier minimum** needs a manager-approved `special_price` approval.
- **Pricing v1 = price list:**
  - per product and quantity tier, a list price (the AI quotes it) and a minimum (the AI never goes below it);
  - one to six price moves inside that range, no person involved (#388, 27 Dec; before: 3 equal steps); prices in AED, or USD when the buyer asks for another currency (#385);
  - cost/markup pricing, scraping and the staleness block are v2 and off by flag.
- **The AI negotiates price only.** Product, spec, printing, quantity outside the tiers, delivery, samples and payment all become a **change request** to the salesperson. Payment is never discussed by the AI.
- **Every AI reply passes `check_prices`** against `DealContext.allowed_prices` (the approved quote plus the ladder steps for that deal) before it is sent or spoken — **[11 Nov]** whichever model answered (Claude, a tested backup, or the safe reply). A backup that fails the guard twice gives the safe reply and a hand-over. **[19 Nov, security review M7]** `kx.agents.guard.service.PriceGuard` also fails closed on money written in words or digits split by spaces (`kx.core.price_words`), and, when the reply talks about money or quantities, on a FAST-model second opinion (`KX_APP_PRICE_SECOND_OPINION`, default on); the prompts require digits.
- **[11 Nov] Opt-out (§8.1, D18):** rules match first; one suppression list (scopes `all`, `whatsapp`, `email`, `phone`) is checked before every message and every call; queued follow-ups, reminders and templates are cancelled; exactly one plain confirmation (no apology, button, question, offer or promotion) within 5 minutes; the AI may **add** a stop, never remove one; every decision is logged permanently.
- **[11 Nov] Phone confirmation (§8.2, D19):** never an OTP, never "verify your identity" or "for security", never a test call. WhatsApp quotes go only to numbers that are Reachable or better.
- **Advance payment is always required** (the salesperson confirms it; **[11 Nov]** its details are optional, D20). Longer delivery is never a concession (a DB CHECK enforces it).
- **Staff alerts:**
  - only 08:00–22:00 Asia/Dubai;
  - reminders at 30 min (WhatsApp), 60 min (call) and 120 min (escalate to the manager);
  - timers pause outside those hours (`Window.add_open_minutes`).
- **Buyer follow-ups:**
  - day 2/5/10, at most 2 per week;
  - 09:00–18:00 buyer local time, on the buyer country's working days;
  - stop on reply or opt-out;
  - text only: no calls to buyers unless they asked (§16); **no cold AI calls**, ever.
- **Handover:** after final approval, the salesperson is alerted and the manager notified, and the AI stops replying on that deal. **[11 Nov]** The salesperson continues on the same company number from the CRM inbox (D21).
- **[16 Nov] Platforms (D41, D42):** only the server plan v2 §2 platforms are in the code; the order per field comes from `kx.core.platform` (paid = paid → free alternative → last resort; free = free only). Every switch is logged, counted and alerted.
- **[16 Nov] Databases (D48):** each package uses only its own logical database and DSN (so any database can move to its own server); plumbing tables are pruned nightly, append-only logs are partitioned by month and archived to the file store; nothing in the Business tier (`crm`) is deleted except by the §22 retention rules.
- **[11 Nov] Fallbacks (D30):** call a field's adapter, never a vendor. The price guard, approval gate, consent and quiet hours run after every switch. A price turn falls back only to a model that passed the negotiation suite (none yet: D27). No job runs twice with effect: every task checks an idempotency key before sending a message or placing a call. Spend caps per company per day (D34). Kill-switch ladder (D35).

- **[20 Nov] Website (D55–D61):** the AI moves the website only with site actions checked against the CMS site map (`kx.agents.site.actions`); an action never carries a selector, a free URL or a price. A claim about certificates, standards or capacity stands only when a tool result of the turn contains it (`kx.agents.guard.claims`). Variants reach the AI as `VariantView` (availability words, quantity breaks, never an amount). Consent (`ContactPatch.whatsapp_opt_in` / `email_opt_in`) is recorded with its wording and never lifts a stop.
- **[15 Dec] Website contact details and channel (WP-H2, WP-H7):** on the website nothing is qualified, requested or promised before the visitor chose WhatsApp, email or Telegram; a channel or an opt-in comes only from what the visitor said (an address is not a choice, D59). The visitor's email, phone and name are read by rules (`kx.core.contact_text`) before the AI answers; a doubt goes to the SMART model and, if it remains, is asked once; the model may not save a doubtful email itself. Every reply ends with one follow-up question; the safe reply carries the next question from the deal (WP-H3).

**20 Nov contracts (WP-C1 … C9):** `SiteManifest`, `SiteManifestSource`; `ProductPublished.ref` / `range` / `match_words`; `content.published.v1` (`ContentPublished`); `VariantView`, `Availability`, `CrmGateway.product_variants`; `ContactPatch.whatsapp_opt_in` / `email_opt_in` / `consent_wording` / `consent_via`; `WebEnquiry`, `CrmGateway.website_enquiry`.

**15 Dec contracts (WP-H5, WP-H7):** `ContactView.email_ref` / `phone_ref` (the `recipient_hash` of the stored email and phone, so a caller can tell whether the value it sent was stored, D-4 may refuse one, without seeing the address; never shown to the AI: `get_deal_context` leaves them out); `RequirementPatch.delivery_country` says "two-letter ISO country code" in the tool schema the model reads.

**Counter-offer verdicts (WP2):** `CounterVerdictKind.REQUOTE` (§12.2 rule 5: the quantity moved into another tier; the CRM drafts a revised quote for the salesperson and the AI gets no price, `offer_unit_price=None`) and `CHANGE_REQUEST` (quantity below the MOQ or outside the tiers, or a hand-priced item: a human answers); `CounterVerdict.requires_approval`. `DealContext.allowed_prices` = the issued quote plus the ladder steps actually offered; steps not yet offered and the minimum never reach the AI.

**Approval events (WP3):** `QuoteSubmitted.required_role` adds `sales`; `kind` adds `special_price`; `approver` is the deal's salesperson (the MD on a takeover, the manager for a special price) and `escalate_to` is the manager; `due_at` is the 120-minute escalation counted in alert hours. `ApprovalOverdue.escalate_to` is the manager. Grant `policy` adds `sales`.

**Change requests (WP4):** events `change_request.raised.v1` (`ChangeRequested`: deal, card, type, `assigned_to`, `escalate_to`, `sla_due_at`, `remind_at`, `escalate_at`) and `change_request.closed.v1` (`ChangeRequestClosed`); `CrmGateway.raise_change_request(deal_id, type, buyer_text, fields, actor) -> UUID` with `ChangeType` and `ChangeField`; `DealContext.salesperson_name` and `change_request_hours`. `QuoteSubmitted.remind_at` carries the §16 reminder times; automation's `ApprovalStatusReader.is_pending` answers for approvals and change requests.

**Assignment (WP5):** event `deal.assigned.v1` (`DealAssigned`: `assigned_to`, `previous`, `notify`, `reason` round_robin | rule | returning_customer | backup | manager | reassigned | takeover | hand_back). `ChangeRequested.alert_ref` identifies the current reminder ladder; a reassignment issues a new one.

**Sending (WP6):** `OutboundRequest.buyer_country` and `QuoteApproved.buyer_country` / `language` pick the regional WhatsApp number; `CrmGateway.set_cover_note(deal_id, note, actor)` stores the AI's "open to discuss" line on the quote waiting for approval (message only, hashed into the grant with the rest of the body).

**Handover (WP7):** `QuoteApproved.salesperson` / `manager` are set for the final quote only (automation alerts the salesperson and notifies the manager); `DealContext.ai_paused_reason` and `team_available` let the orchestrator answer a handed-over deal with the fixed out-of-hours acknowledgement only (`Route.action = "acknowledge"`).

**v2 off (WP9):** `DeliveryEstimateView` dates are optional and `lead_time_text` carries the v1 answer (the product's default delivery time, D10) while `features.delivery_calc` is off.

**AI behaviour (WP10):** `QuoteView.delivery_time_text` / `incoterm` let the AI confirm the agreed terms back (§14.2); the agreed total (CRM price × agreed quantity) is the only new amount it may state.

**Notifications (WP12):** event `deal.won.v1` (`DealWon`); `NegotiationPaused.notify` (the manager; `alert` is the salesperson); `OrderStatusChanged.notify_buyer` + buyer address (setting `notifications.order_status_to_buyer`); `MessageReceived.opted_out` (automation sends the single confirmation the suppression lets through).

**11 Nov contracts (WP14–WP25)** are listed in `docs/REUSE_CATALOGUE.md` as they land: `consent.opted_out.v1` (`OptedOut`), `deal.requirement_summary.v1`, `MessageStatus.contact_ref/deal_ref/channel/kind`, `catalogue.product_published.v1`, `conversation.summary_updated.v1`, a break-glass login as `staff.notice_requested.v1` (`StaffNotice`), `CrmGateway.record_opt_out`, `StaffMailer`.

## 4. Code standards

- Python 3.14, `from __future__ import annotations` (not in FastAPI router modules), full type hints, `mypy --strict` clean, `ruff` clean (config in root `pyproject.toml`).
- Async everywhere on I/O paths (SQLAlchemy 2.1 async + asyncpg; psycopg 3 only for migrations and the LangGraph checkpointer). Celery tasks are sync shells that run one coroutine on the worker process's own event loop.
- Pure logic in plain functions over frozen dataclasses / pydantic models; I/O in services; FastAPI routers thin.
- Tests: `tests/` inside each package, `pytest` + `hypothesis`; DB tests marked `@pytest.mark.db` use the root `databases` fixture.
- Do not add dependencies without the lead: everything allowed is already in `uv.lock` (16 Nov approved additions: the LiveKit plug-ins and `opentelemetry-api` in `kx.core`; the speech image has its own pinned `requirements.txt`).
