# Reuse catalogue — what to import, never rewrite

One place per capability. If you need something in this list, import it. If it's missing, add it to the
owning package (and this file), not to your app. Enforced by import-linter (packages never import each other).

## kx.core — shared by every package and every client
| Capability | Import | Notes |
|---|---|---|
| Deploy settings, DSNs | `kx.core.settings`: `get_settings`, `CoreSettings`, `LogicalDb` | env prefix `KX_` |
| DB engines / transactions | `kx.core.db`: `Databases.transaction(LogicalDb.X)`, `.dependency()`, `make_base(schema)` | one engine per logical DB |
| Money (never float) | `kx.core.money`: `d`, `q`, `pct`, `display`, `to_currency`, `MONEY_PLACES`, `UNIT_PRICE_PLACES` | ROUND_HALF_UP |
| Quantities and prices in words (#362, #363, 27 Dec) | `kx.core.units`: `quantity_words`, `per_words` (`short=True` for staff cards), `measure_word` | the CRM's `units_label` uses it; one wording for the AI and the CRM |
| Hidden characters (#380, 26 Dec) | `kx.core.visible_text` | cleaned before anything reads a buyer's message |
| IDs, hashing | `kx.core.identity`: `new_id` (UUIDv7), `sha256_hex`, `hmac_sha256_hex`, `constant_time_equals` | |
| Contacts | `normalise_phone` (E.164), `normalise_email`, `normalise_address`, `recipient_hash` | grant check depends on these |
| Priced-content hash | `kx.core.identity.priced_content_sha256(body, pdf_sha)` | CRM issues, automation verifies — one function |
| Business hours / paused timers | `kx.core.timewindow.Window`: `contains`, `next_open`, `add_open_minutes` | 2 h approval timer pauses overnight |
| Events | `kx.core.events`: `Event`, `Outbox.add`, `relay_once`, `inbox_once`, `InMemoryBus`, event names, `NO_SUBSCRIBER` (events nothing subscribes to, and why) | outbox in same transaction |
| Typed event payloads | `kx.core.event_payloads`: `make_event`, `parse_payload`, 34 payload models (incl. `ChangeRequested`, `ChangeRequestClosed`, `DealAssigned`, `DealWon`) | |
| HTTP errors | `kx.core.errors`: `NotFound`, `Conflict`, `Forbidden`, `Unauthorized`, `RuleViolation`, `install_problem_handlers` | RFC 9457 |
| Why a refusal or error happened (10 Dec; hand-overs and model outages since 15 Dec, WP-H5) | `kx.core.causes`: `FIXES`, `fix_for`, `explain`, `with_why` | `cause=` / `fix=` go to the log only, never into the answer |
| Auth | `kx.core.auth`: `current_principal`, `require_role`, `require_human_mfa`, `Role` | approvals need MFA |
| Logging | `kx.core.logging`: `get_logger`, `configure_logging`, `mask_pii` | PII masked automatically; Python warnings as one `python.warning` line (WP-H5) |
| Price safety | `kx.core.price_guard`: `check_prices`, `extract_prices` | contest winner C, fails closed; digits inside an email address are not an amount (WP-H7) |
| Contact details in a message (WP-H7, 15 Dec) | `kx.core.contact_text`: `read_contact`, `check_email`, `answer_to_check` | pure rules: emails (plain, spaced, spelled out), phones (`phonenumbers`), a name said outright, yes / no; a doubt is asked, never corrected silently |
| Cross-package contracts | `kx.core.contracts`: `CrmGateway`, `GrantConsumer`, `MessageSender`, `ClickToCall`, `StaffMailer`, DTOs | no cost/markup fields, ever |
| Staff login (D26) | `kx.core.passwords` (Argon2id, TOTP, `SeedBox`), `kx.core.auth.TokenIssuer` (RS256, JWKS) | in-house, no Cognito |
| Background jobs (D25) | `kx.core.jobs`: `JobStore`, `JobRunner`, `JobSpec` (PostgreSQL schedule table; Celery only in the app) | |
| Paid / free order per field (D41) | `kx.core.platform`: `Field`, `Plan`, `order`, `resolved`, `summary` | env `KX_PLATFORM_PLAN`, `KX_PLATFORM__<FIELD>`; `docs/PLATFORM_MODES.md` |
| Vendor fallback (D30) | `kx.core.fallback`: `CircuitBreaker`, `FallbackChain`, `AllVendorsFailed` | switch metric `VendorSwitch`; `alert` hook = app `OpsNotifier` |
| Retention, partitions, archive (D48) | `kx.core.retention`: `prune_batches`, `ensure_month_partitions`, `drop_old_partitions`, `archive_query`; `kx.core.contracts.BlobStore` | `docs/DATABASE.md` |
| Spend caps (D34) | `kx.core.spend`: `SpendMeter`, `SpendCaps` | integers in Redis, 80 % / 100 % alerts |
| Kill-switch ladder (D35); one channel on its own (#278, 16 Dec) | `kx.core.killswitch`: `KillSwitchLadder`, `KillLevel`, `engaged_at`; `CHANNELS`, `KillChannel`, `channels`, `set_channel` | API: `PUT /v1/admin/kill-switch/channels/{channel}` |
| STOP rules (§8.1) | `kx.core.optout`: `match` (only an exact STOP / UNSUBSCRIBE, #302), `match_voice`, `confirmation_text`, `where_said` | the confirm step is the AI's: `kx.agents.runtime.service` `_stop_flow` (one question, only a yes stops; #302 / #303, 16 Dec) |
| Signed public tokens | `kx.core.signed`: `sign`, `verify` | website sessions |
| Metrics (D46) | `kx.core.metrics`: `emit_metric` (OpenTelemetry API; no-op until the app installs a provider) | exported to SigNoz |
| No prices in content (D54) | `kx.core.no_prices`: `is_price_key`, `drop_price_keys`, `find_price` | CMS saves, product mirror |
| Phone parsing without exceptions | `kx.core.identity.try_normalise_phone` | webhooks must never 500 on a bad number |
| A country by name in the buyer's language (#179, 16 Dec) | `kx.core.contact_text.country_name` | "AE" -> "United Arab Emirates" (Arabic in an Arabic chat), from `phonenumbers`' names; the code when unknown |
| The contact check and ✓✓ (#179, 16 Dec) | `CrmGateway.contact_check` / `confirm_contact` (CRM: `kx.crm.deals.identity`); `kx.agents.runtime.contact_check` (`check_message`, `history_line`, `shown_in`, `CheckAnswer`) | the values go only to the buyer's message, never into the AI's history |
| Who a buyer is, for staff (#180, #216, #297, #182, 16 Dec) | `kx.crm.deals.identity`: `buyers_of`, `buyer_fields`, `is_confirmed`, `identified`, `edit_identity`, `claim_details`, `expired_details`, `note_probable_buyer` | another buyer's phone or email is refused or moved with a note, never merged silently (D-4) |

## Planned in docs/V1_CHANGE_PLAN.md (do not build twice; add them here when done)

| Capability | Will live in |
|---|---|
| Thinking-step lines on the website stream (#313); one greeting before a new visitor writes (#233, #308) | `kx.agents.website` (a `status` event, a greeting nudge), texts in `kx.core.texts` (WP-H9) |
| Contact details read on every channel (#176; a name from an email address is built, 16 Dec: `kx.core.contact_text.name_from_email_address`) | `kx.core.contact_text` and the inbound paths (WP-H8) |
| A "continue the chat" link (30 days) and a wa.me short code (#299, #165) | `kx.core.signed` (WP-H8) |
| Import history (#288); deleted items with details and history (#199) | `GET /v1/catalogue/imports` in `kx.crm.catalogue`; `GET /v1/deleted` in `kx.crm.trash` (WP-H12) |
| English translation of each non-English message for the salesperson (#323) | `kx.agents.memory` (WP-H12) |
| MX check of a new email domain (#144; `dnspython` 2.9.2 added 16 Dec) | `kx.automation.email` (WP-H12) |

## kx.crm — sales CRM (any manufacturer)
| Capability | Import |
|---|---|
| Price list (pure, v1) | `kx.crm.pricing.price_list`: `PriceTier`, `TierPrice`, `resolve_tier`, `min_price_for`, `convert_tier`, `list_line`, `discount_from_list_pct` |
| Negotiation ladder (pure, v1) | `kx.crm.pricing.engine`: `ladder_between`, `evaluate_ladder_counter` (§12.2 rules 1-5) over `kx.crm.pricing.types.LadderState` |
| Price-list I/O | `kx.crm.pricing.service`: `list_pricing_inputs`, `current_tiers`, `tiers_of_version`, `lead_time_text`, `fx_with_date`, `PricingNeeded`, `QuantityOutsideTiers` |
| Pricing maths (pure; cost-based = **v2**) | `kx.crm.pricing.engine`: `unit_cost_per_1000`, `freight_per_1000`, `resolve_band`, `price_line`, `quote_totals`, `concession_ladder`, `evaluate_counter`, `estimate_delivery` |
| Business rules (pure) | `kx.crm.rules` (stage machine, §15 LOST reasons, `lost_proposal_due`, staleness 3/7 days = v2, qualification fields) |
| Quote screens read once per page (#218, #214, 16 Dec) | `kx.crm.quotes.api`: `versions_out` (lines, newest approval with names, `sent_at`, `sent_channels`), `approvals_out` (names beside the ids) |
| The quotation's terms (#219, 16 Dec) | `kx.crm.quotes.terms`: `clauses_for` (the validity line only with an end date; the manager's texts `buyer.quote_terms_*`; the extra terms setting), `terms_language` |
| Price-list preview (#212, #210, 16 Dec) | `kx.crm.pricing.api`: `prepare_import` (nothing saved), `tier_move`, `refuse_bad_rows`, `refuse_unconfirmed`, `save_import`; the quotes it would expire: `kx.crm.quotes.api.outdated_quotes` |
| A catalogue gap that stopped a quote, told to the manager and the MD (#126, #206, 16 Dec) | `kx.crm.quotes.api.warn_catalogue_gap` |
| A refusal that keeps what the route wrote first (#206, 16 Dec) | `kx.core.errors.problem_response`: return it instead of raising, so the transaction commits |
| The plain words of a requirement on the buyer's summary (#286, 16 Dec) | `kx.crm.quotes.api.plain_spec` (internal keys left out) |
| Add one product with the workbook's checks (#205, 16 Dec) | `kx.crm.catalogue.api.add_product` (the workbook's `plan` and write) |
| The import history (#288, 16 Dec) | `kx.crm.catalogue.imports.import_history` (ERP, workbook and price-list uploads from the audit log) |
| A deleted record in full with its history (#199, 16 Dec) | `kx.crm.trash.service`: `deleted_item`, `history` |
| The website id proposed for an item with no website product (#173, #205, 16 Dec) | `kx.crm.catalogue.items.website_key` (the CMS makes the draft; `mirror_product` links it on publish) |
| Shipping cartons counted in units (#284, 16 Dec) | `kx.crm.deals.service.plan_cartons` (units per carton; `CrmGateway.plan_cartons`, the AI's `shipping_cartons`) |
| One win-back message after LOST, approved by the salesperson (#232, 16 Dec) | `kx.crm.deals.winback`: `propose` (daily job `crm.winback`), `save_draft` (`CrmGateway.save_winback`), `send` / `skip`, `reach` and `stopped_channels` (the first channel the buyer did not stop) |
| The English of a message line for the salesperson (#323, 16 Dec) | `kx.crm._shared.english`: `ask` (written by `journal.record` for every message line), `save` (`CrmGateway.save_english`); the agents' `AgentService.write_english` |
| Advance → PAYMENT, WON with the re-order date + order, order statuses | `kx.crm.orders.service`: `record_payment`, `mark_won`, `update_order_status` |
| LOST proposal after silence (task, never automatic) | `kx.crm.deals.lost_proposals.propose_lost` (daily job `lost_proposals`) |
| Audit + timeline + outbox in one call | `kx.crm._shared.journal.record()` |
| Handover after the final quote (AI off, reason `handover`) | `kx.crm.deals.service.hand_over` |
| Who may act on a deal (approve, edit, view; MD takeover read-only) | `kx.crm._shared.access`: `ensure_can_approve`, `ensure_can_edit`, `ensure_can_view` |
| Approvals (salesperson, manager any deal, MD on takeover; special price; 120-min escalation) | `kx.crm.approvals.service`: `open_approval`, `decide`, `sweep_overdue`, `initial_role` |
| Edit then approve / revise a quote (special price below the minimum) | `kx.crm.quotes.service.revise_quote` (`QuoteEdits`, `LineEdit` in `kx.crm._shared.quote_edits`) |
| One revision for what the buyer confirmed in the chat (#368, 27 Dec) | `kx.crm.quotes.service.revise_for_buyer` (it starts from the quotation itself); `kx.crm.quotes.offers` (`newest_offer`, `quantity_traded`: an offer goes only with the quantity it was made for); `kx.crm.quotes.order_lines.save_on_deal` → `deals.api.take_quoted_quantity` (a quantity set on a quotation goes back to the deal) |
| A reminder the buyer asked for (#378, #383, 27 Dec) | `kx.crm.deals.reminders.buyer_asked`; the salesperson's task `kx.crm.deals.reminder_task` (`open_reminder`, `reminder_by_hand`); told apart from our own follow-ups by its key: `kx.core.followups` (`message_key`, `buyer_asked`), `kx.automation._shared.outbox.status_kind` |
| How a buyer is reached, and a message that never arrived (#382, 27 Dec) | `kx.crm.deals.reach` (`buyer_reach`, `stopped_channels`); `kx.crm.contacts.delivery.tell_not_delivered` (the salesperson's task, with the reason in plain words) |
| The amounts a buyer may be told (§11.1; AI context and staff replies) | `kx.crm.quotes.allowed`: `allowed_prices`, `issued_offer`, `allowed_prices_for` |
| What one CRM slice offers the others (rule 5) | `kx/crm/<slice>/api.py`; lazy lookup `kx.crm._shared.surface.resolve` |
| Change requests (raise, start, revise link, resolve, decline, 120-min sweep) | `kx.crm.change_requests.service`; HTTP `kx.crm.change_requests.router`; contract `CrmGateway.raise_change_request`, `ChangeField`, `ChangeType` |
| Who is alerted | `kx.crm._shared.staff`: `approver_for` (owner, MD on takeover, backup when away, else manager), `covering_user`, `backup_of`, `manager_user`, `owner_of`, `staff_contact` |
| Deal assignment (round-robin, rules, away/backup, returning customer), reassign, takeover, hand-back, availability | `kx.crm.assignment.service` (pure: `choose`, `rule_pool`, `available`, `next_in_turn`); HTTP `kx.crm.assignment.router`; `PUT /users/{id}/availability` in `kx.crm.admin.router` |
| Staff login, users | `kx.crm.auth.service`; HTTP `kx.crm.auth.router`, `kx.crm.auth.users_router` |
| §14 hand-over: staff reply, click-to-call | `kx.crm.handover.service` (`reply`, `call_buyer`) |
| §8.2 phone status, Requirement Summary | `kx.crm.contacts.phone`, `kx.crm.deals.summary` |
| §7 CMS product mirror (D61: updates the website product's variants, never creates products) | `kx.crm.catalogue.service.mirror_product` |
| ERP stock list import (D61; every row kept, generated codes, measure, closing stock) | `kx.crm.catalogue.erp_import`: `parse`, `item_code`, `measure`, `is_sellable`, `import_erp`, `summary`; CLI `kx catalogue import-erp` |
| Website product ↔ ERP items (D61) | `kx.crm.catalogue.variants`: `best_match`, `link_unlinked`, `remember_website_product`, `variants_of`, `availability` |
| Website enquiry desk (CT-01) | `CrmGateway.website_enquiry` → `kx.crm.deals.service.open_web_enquiry` (+ patch contact / requirement, note, assignment) |
| Consent opt-ins (D59) | `kx.crm.deals.service.patch_contact` → `_record_opt_ins` |
| D32 WhatsApp quote -> email | `kx.crm.quotes.issuing.resend_by_email` |
| §20/§21 records, dashboards, exports | `kx.crm.records.router`, `kx.crm.reports.router`, kill switch `kx.crm.operations.router` |
| Feature slices (ADR-0001) | one folder per feature under `kx/crm/`: `deals/`, `quotes/` (service, issuing, grants, pdf), `approvals/`, `pricing/` (pure maths + service, price-list service, fx, proposals), `negotiation/`, `orders/`, `change_requests/`, `assignment/`, `handover/`, `contacts/`, `catalogue/`, `auth/`, `company/`, `texts/`, `reports/`, `retention/`, `inbox/`, routers in `admin/`, `operations/`, `records/`, `screens/`; shared code in `_shared/` (journal, access, staff, settings, API plumbing). Map: `docs/arch/CRM_SLICES.md`. Public surface for apps: `kx.crm` |
| Gateways for other packages | `kx.crm.gateway`: `CrmGatewayImpl`, `GrantConsumerImpl`, `ApprovalStatusReaderImpl` |
| HTTP API | `kx.crm.build_router(databases, deps)` (assembles each slice's `router.py`): deals, assignment (reassign/takeover/hand-back), quotes + approvals, change requests, screens (inbox, price list, Excel, stock), admin (settings, availability) |
| Price list maintenance (CRUD with audit, Excel validate-then-import as a new version, export) | `kx.crm.pricing.price_list_service` (pure `parse_rows`, `overlap_errors`; `add_tier`, `update_tier`, `delete_tier`, `import_xlsx`, `export_xlsx`) |
| My inbox (§20.2) | `kx.crm.inbox.service.inbox_for` |
| Stock table (§15.5) | `kx.crm.orders.service.set_stock`, `move_stock` |
| Pricing needed (D8) | `kx.crm.quotes.service.pricing_needed` (the gateway calls it when the AI may not price) |
| Jobs + handlers | `kx.crm.jobs`: `CrmRuntime`, `HANDLERS`, `dispatch`, `periodic_jobs` |
| Quote PDF (EN/AR, RTL; delivery time, Incoterm + place, payment terms, FX line, salesperson) and the §11.4 message (signed by the salesperson, "open to discuss" line in the message only) | `kx.crm.quotes.pdf`: `QuoteRenderer`, `QuoteDocument`, `SalesContact`, `quote_message`, `open_to_discuss`, `Letterhead`, `S3PdfUploader` |
| AI cover line for the quote message (D9) | `CrmGateway.set_cover_note` → `kx.crm.quotes.service.set_cover_note`; written in `kx.agents.graphs.quotation` (`COVER_NOTE`) |

## kx.automation — channels and jobs
| Capability | Import |
|---|---|
| The only way out | `kx.automation.outbound.service.OutboundService` (grant, kill switch, suppression, rate limit, 2/week cap, buyer hours) |
| Which number sends (buyer's thread → regional `countries` → default; email = company address) | `kx.automation.repo.channel_account(..., address=, country=)` |
| WhatsApp Cloud API | `kx.automation.whatsapp.channel.WhatsAppClient` (+ signature verify, webhook parsing, media download) |
| Email (D44): Stalwart JMAP send + mailbox poll; SES v2 API backup; inbound MIME | `kx.automation.email.stalwart` (`JmapClient`, `StalwartSender`, `MailboxPoller`), `kx.automation.email.channel.EmailSender` (SES), parsing helpers |
| Bounce / complaint reports (DSN, ARF) | `kx.automation.email.feedback.parse_feedback` |
| Staff alert calls (Telnyx TeXML, D43) | `kx.automation.calls.channel` (`TelnyxCaller`, TeXML builders, signature check), `kx.automation.alerts.service.VoiceAlerts`, `PauseAlerts` |
| §16 reminder ladder (approvals and change requests) | `kx.automation.alerts.service.ApprovalLadder` over `LadderTicket.for_approval` / `.for_change` (`kx.automation._shared.ladder`) |
| Staff notices (§17 "notified", alert hours) | `kx.automation.alerts.service.notify_staff` |
| §17 notifications matrix (event → recipients) | `kx.automation.handlers.EventHandlers.registry()`; table test `kx-core-automation/tests/test_notifications_matrix_db.py` |
| Webhooks router | `kx.automation.webhooks.router.build_router(WebhookDeps)` |
| Jobs | `kx.automation.jobs`: `register_jobs`, `periodic_jobs`, `JobScheduler`, `AutomationRuntime` (scraper only with `features.scraping`, D14) |
| Kill switch / rate limits | `kx.automation.outbound.killswitch.KillSwitch` (= `kx.core.killswitch.KillSwitchLadder`), `kx.automation.outbound.ratelimit.TokenBucketLimiter` |
| Email chain Stalwart -> SES (D44) | `kx.automation.email.chain.EmailChain` (order from `kx.core.platform`) |
| Click-to-call (§14) | `kx.automation.alerts.service.CallBridge` |
| CMS publish webhook (§7; the old Payload contract, deprecated by D54: `kx.cms` raises the same events itself) | `kx.automation.cms.service.build_router` |
| STOP flow, unsubscribe link | `kx.automation.optout`, `kx.automation.optout.router` |
| Admin: regional numbers, templates | `kx.automation.admin.router.build_router` |
| Price scraping → proposals | `kx.automation.scraping.service.PriceScraper` |
| §16 follow-ups (day 2 / 5 / 10, re-order; days 2/5/10/17/24 from WP-D1, #32) | `kx.automation.followups.service.FollowUps` (scheduled by `EventHandlers`); #330 (16 Dec): the day-10 reason line from a `FollowUpWriter` (the agents), else `buyer.followup_reason` |
| Template values Meta accepts (#330, 16 Dec) | `kx.automation.outbound.service.template_values` (as many as the approved text has placeholders, one line each) |
| Does a mail domain take email (#144, 16 Dec) | `kx.automation.DnsDomainCheck` (MX, else A/AAAA; a DNS failure never blocks; one day's cache); `OutboundService(mail_domains=...)` |
| Feature slices (ADR-0001) | one folder per feature under `kx/automation/`: `outbound/`, `inbound/`, `optout/`, `webhooks/`, `whatsapp/`, `email/`, `calls/`, `alerts/`, `followups/`, `scraping/`, `cms/`, `admin/`; shared code in `_shared/` (outbox, ports, settings, media, channel errors, the send helper); map `docs/arch/AUTOMATION_AGENTS_SLICES.md` |
| What an app imports | `from kx.automation import ...`: the 33 names of `kx/automation/__init__.py` (`__all__`); import-linter enforces it |

## kx.agents — AI agent framework
| Capability | Import |
|---|---|
| 12 roles, prompts (`AgentSpec.enabled`; repeat sales off in v1) | `kx.agents.roles.registry`: `AgentRegistry` (`disabled()`), `AgentSpec`, `PromptStore`, `DefaultPromptStore`, `ModelTier` |
| Models + fallback | `kx.agents.llm.service`: `ModelRouter`, `AnthropicApiProvider` (Claude API direct, D27; no sampling parameters, effort per tier, D51), `GeminiApiProvider` (the standby, or first with `KX_PLATFORM__LLM_PRIMARY=gemini` since 16 Dec; model per tier `KX_APP_GEMINI_MODEL_*`); safe reply + breaker in `AgentService` |
| Routing from the deal's state alone (no LLM and, since 16 Dec, no word lists, #301): opt-out silent, a taken-over channel quiet then the holding line, every message after a quote → the deal graph, before it → the conversation agent (never silent, #113) | `kx.agents.router.service` (`route`, `quote_issued`) |
| The next question when no model can write one; nothing promised on the website before the visitor chose a channel (WP-H2, WP-H3, 15 Dec) | `kx.agents.runtime.next_step`: `next_question`, `with_next_question`, `channel_chosen`, `said_channels`, `only_what_was_said`, `stored` (texts `ai.next_*`) |
| The website visitor's contact details read before the AI answers, one confirm question when in doubt (WP-H7, 15 Dec) | `kx.agents.website.contact_reader`: `ContactReader`, `confirm_text`, `set_pending` (`agents.visitors.pending_contact`, agents_0010) |
| Reply guard | `kx.agents.guard` (prices, cost wording, injection, length) |
| Graphs | `kx.agents.graphs.conversation` / `quotation` (interrupt/resume) / `deal` |
| Memory, checkpointer | `kx.agents.memory`: `open_checkpointer`, turn store |
| Hybrid KB search | `kx.agents.knowledge`: `KnowledgeBase`, `KnowledgeIndexer`, `Embedder`, `ContentSource` |
| Voice (D52) | `kx.agents.voice`: `VoiceRouter`, `voice_routes`, `make_livekit_entrypoint`; worker entry `arifaa_pack.voice_worker` |
| AI audit trail | `kx.agents.tracing.service.Tracer` (Phoenix or Langfuse over OTLP, PII-masked, D46) |
| Website conversation API (§6; D55 / D57: context in, actions out, SSE, events, contact, enquiries) | `kx.agents.website.router.build_router(WebsiteDeps)`; the turn logic `kx.agents.website.service.WebsiteTurns`; the enquiry mapping `kx.agents.website.enquiry` |
| Site map resolver and site actions (D55) | `kx.agents.site`: `resolver.instant_actions`, `actions.resolve_action`, `models` (`SiteContext`, the actions, `visit_thread`) |
| Site, catalogue and specialist tools (D55, D56, D61) | `kx.agents.tools.site`: `show_family` … `add_to_enquiry_list`, `find_products` / `find_in_manifest`, `product_variants` / `describe_variants`, `ask_product_specialist`, `ask_manufacturing_specialist` (`ask_for_contact` and `fill_enquiry_desk` are offered to no role since WP-H8, #176) |
| What a buyer orders, by chat (#370-#373, 26 Dec) | `kx.agents.tools.enquiries` (`save_line`, `save_all`, the CRM's exact figures in words), `tools.order_change` (a change after the quotation), `tools.choice` (did the buyer choose this item?) |
| The buyer's figures in the line's own unit (#362, #363, #368, 27 Dec) | `kx.agents.tools.order_change`: `in_line_units`, `in_line_price`, `rolls_of` (pieces, units, kg, rolls, cartons), `read_back_heard`; the fixed read-back sentence: `kx.agents.runtime.context.read_back_line` |
| A reply's last question (#375, 26 Dec) | `kx.agents.runtime.questions`, `next_step`: a question of the last three replies is replaced or dropped |
| Checks on what the AI promises (#368, #376) | `kx.agents.guard.delivery` (no delivery day of its own), `guard.promises` (no "our team will answer" without a card) |
| Claims and language guards (live test 20 Nov) | `kx.agents.guard.claims.ClaimsGuardMiddleware` (`unsupported`, `without_claims`), `kx.agents.guard.language.LanguageGuardMiddleware`; plain text `kx.agents.guard.service.plain_text` |
| Voice = chat over LiveKit data (WP-C5) | `kx.agents.voice.bridge.VoiceBridge` (topics `kx.site.actions`, `kx.captions`, `kx.chat.in`, `kx.site.context`) |
| What the buyer means after a quote (#301, 16 Dec): ONE reading on the SMART tier with the history (intent, numbers, payment part, about the open request), replies on the FAST tier (#326) | `kx.agents.graphs.deal` (`BuyerAsk`); the fixed lines with the AI's question after them: `kx.agents.graphs.hold` (`holding_line`, `with_question`) |
| Site navigation eval | `kx/agents/evals/site_nav/cases.json` (also `docs/handoff/vectors/site-nav.json`), test `tests/integration/test_site_nav_eval.py` |
| Run cost table | `kx.agents.runtime.runs.PRICES`, `call_cost` |
| A short message written outside a buyer turn from the buyer's own conversation, price-guarded (#232, #330, 16 Dec) | `AgentService._written_line` (`write_winback`, `followup_line`); the English for staff: `kx.agents.runtime.staff_english` |
| Entry point | `kx.agents.runtime.service.AgentService`, `kx.agents.handlers.AgentHandlers` |
| Test kit | `kx.agents.testing` (fake model, `FakeCrmGateway`, fake embedder), `kx.agents.evals` (§23 scenarios s01-s10 + trick prompts t01-t07) |
| Change requests from the AI | tool `kx.agents.tools.service.raise_change_request`; deal graph `intent=change` and the reading's `payment` part (#249); phrases `Phrase.CHANGE_REQUEST`, `Phrase.PAYMENT_TO_SALESPERSON`, `team_member` |
| Feature slices (ADR-0001) | one folder per feature under `kx/agents/`: `runtime/` (AgentService, runs, context, middleware), `router/`, `graphs/`, `tools/`, `guard/`, `llm/`, `roles/` (registry, languages), `knowledge/`, `memory/`, `voice/`, `website/`, `site/`, `tracing/`, `evals/`; map `docs/arch/AUTOMATION_AGENTS_SLICES.md` |
| What an app imports | `from kx.agents import ...`: the 27 names of `kx/agents/__init__.py` (`__all__`); import-linter enforces it |

## kx.cms — website content (D54, `packages/kx-cms`)
| Capability | Import |
|---|---|
| Drafts, publish, versions, restore, links between documents | `kx.cms.content.service.ContentService` |
| Content model (site, pages with section ids, families, products, chapters, stations, FAQs, certificates, clients, industries, stories, people) | `kx.cms.content.schemas` |
| Public reads (ETag, CDN headers, preview) / admin API | `kx.cms.content.public_router`, `kx.cms.content.admin_router` |
| Media (S3 presigned uploads: MinIO in v1, R2 later; content-addressed keys) | `kx.cms.media.service`, `kx.cms.media.router` |
| The site map for the AI and the website | `kx.cms.manifest.service`: `build_manifest`, `ManifestCache` |
| Preview tokens, website revalidation (HMAC) | `kx.cms.preview.service`, `kx.cms.publish.revalidate.WebsiteRevalidator` |
| Import the current website | `kx.cms.site_import.service.import_site`; CLI `kx content import-site` |
| What an app imports | `from kx.cms import ...`: the 17 names of `kx/cms/__init__.py` (`__all__`); import-linter enforces it |

## Client app (copy per client) — `apps/arifaa-pack`
`company.yaml` (identity), `config.py` (`KX_APP_*`), `adapters.py` (address book, `HttpEmbedder` = BGE-M3 / Qwen3 on TEI (D47), CMS content
source (`CmsContentSource`, `S3UploadStorage`), `PlatformVoicePlugins`, `OpsNotifier`), `container.py` (composition root + `EventBus`; the file store's
archive store for retention is `kx.automation.S3MediaStore`), `celery_app.py`, `telemetry.py` (OpenTelemetry → SigNoz),
`voice_worker.py` (LiveKit entry + prewarm), `seed/` (website content for
`kx content import-site`), `api.py`, `cli.py`
(`kx api | worker | beat | voice | migrate | reindex | platform show | first-run | evals | create-user |
catalogue import-erp | content import-site | map`), `migrations/` (Alembic, one script dir per DB).
Free speech server: `services/speech/` (own image).

**New client (e.g. Arifaa Auto):** copy `apps/arifaa-pack` → `apps/arifaa-auto`, edit `company.yaml`, prompts
and `crm.settings` seed; a new app stack in `infra/server/stacks/` with its own company code and database prefix
(`docs/MULTI_PROJECT.md`). No platform code changes.
