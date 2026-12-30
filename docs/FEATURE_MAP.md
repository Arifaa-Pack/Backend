# Feature map

Where each business feature lives, who implements each contract, and who reacts to each event.

- The tables below the line are **generated** by `kx map --format md` from the real container (ADR-0001); CI
  fails when they are stale. Refresh: `uv run kx map --write docs/FEATURE_MAP.md`. Narrow a question with
  `uv run kx map --feature quotes` (or `--format json` for a diff-friendly dump).
- The SRS table is **hand-maintained**: update it when a feature moves (slices: `docs/arch/CRM_SLICES.md`,
  `docs/arch/AUTOMATION_AGENTS_SLICES.md`). Business rules: the SRS (`docs/Arifaa Pack — Detailed Business Flow v1 (SRS basis) (2).md`).

## SRS sections → code (hand-maintained)

Paths are relative to each package's `src/` folder (`kx/crm/...` is `packages/kx-core-crm/src/kx/crm/...`).

| SRS | Feature | Main code | Events | Slice (ADR-0001) |
| --- | --- | --- | --- | --- |
| §8 | Lead capture and qualification; §8.1 opt-out; §8.2 phone status; Requirement Summary | `kx/crm/deals/service.py`, `kx/crm/rules.py`, `kx/crm/contacts/consent.py`, `kx/crm/contacts/phone.py`, `kx/crm/deals/summary.py`, `kx/crm/gateway.py` (`try_qualify`, `record_opt_out`); `kx/core/optout.py`, `kx/automation/optout/service.py`, `kx/automation/optout/router.py`; `kx/agents/graphs/conversation.py` | `deal.qualified.v1`, `consent.opted_out.v1`, `consent.stop_unclear.v1`, `deal.requirement_summary.v1` | crm `deals/`, `contacts/`; automation `optout/`; agents `graphs/` |
| §9 | Deal assignment (round robin, rules, backup, takeover, hand-back) | `kx/crm/assignment/service.py`, `kx/crm/_shared/staff.py`, `kx/crm/assignment/router.py`, `kx/crm/admin/router.py` (availability) | `deal.assigned.v1` | crm `assignment/` |
| §10–11 | Price list and quotation (build, approve, issue, send) | `kx/crm/pricing/price_list.py`, `kx/crm/pricing/engine.py`, `kx/crm/pricing/service.py`, `kx/crm/pricing/price_list_service.py`, `kx/crm/quotes/service.py`, `kx/crm/approvals/service.py`, `kx/crm/quotes/issuing.py`, `kx/crm/quotes/grants.py`, `kx/crm/quotes/pdf.py`, `kx/crm/quotes/router.py`, `kx/crm/deals/router.py`, `kx/crm/screens/router.py`; `kx/automation/outbound/service.py`; `kx/agents/graphs/quotation.py` | `quote.submitted.v1`, `quote.approved.v1`, `quote.rejected.v1`, `quote.correction_requested.v1`, `quote.not_delivered.v1`, `quote.resend_requested.v1` | crm `pricing/`, `quotes/`, `approvals/`; automation `outbound/`; agents `graphs/` |
| §12 | Negotiation inside the range (AI) | `kx/crm/pricing/engine.py` (`ladder_between`, `evaluate_ladder_counter`), `kx/crm/negotiation/service.py`, `kx/crm/gateway.py` (`evaluate_counter`); `kx/agents/graphs/deal.py`, `kx/agents/guard/service.py`; `kx/core/price_guard.py` | `negotiation.paused.v1` | crm `negotiation/`; agents `graphs/`, `guard/` |
| §13 | Change requests (to the salesperson) | `kx/crm/change_requests/service.py`, `kx/crm/change_requests/router.py`, `kx/crm/gateway.py` (`raise_change_request`); `kx/agents/tools/service.py`; `kx/automation/handlers.py` + `kx/automation/alerts/service.py` (`ApprovalLadder`) | `change_request.raised.v1`, `change_request.closed.v1` | crm `change_requests/`; agents `tools/`; automation `alerts/` |
| §14 | Final quotation and handover (AI off, staff reply, click-to-call) | `kx/crm/deals/service.py` (`hand_over`), `kx/crm/handover/service.py`, `kx/crm/deals/actions_router.py`; `kx/automation/alerts/service.py` (`CallBridge`); `kx/agents/router/service.py` | `quote.approved.v1` (final) | crm `handover/`, `deals/`; automation `alerts/`; agents `router/` |
| §15 | Payment, WON, orders and stock; LOST proposals | `kx/crm/orders/service.py`, `kx/crm/deals/lost_proposals.py`, `kx/crm/deals/actions_router.py`, `kx/crm/screens/router.py` (stock) | `deal.won.v1`, `order.status_changed.v1` | crm `orders/`, `deals/` |
| §16 | Follow-ups and reminders (day 2/5/10; 30/60/120-minute ladder) | `kx/automation/followups/service.py` (`FollowUps`; wired in `kx/automation/handlers.py`), `kx/automation/jobs.py`, `kx/automation/alerts/service.py`, `kx/automation/outbound/contact_hours.py`; `kx/crm/rules.py`, `kx/crm/approvals/service.py` (`sweep_overdue`) | `deal.next_action_set.v1`, `deal.stage_changed.v1` | automation `followups/`, `alerts/`, `outbound/` |
| §17 | Notifications matrix (event → recipients) | `kx/automation/handlers.py` (`EventHandlers.registry()`), `kx/automation/alerts/service.py` (`notify_staff`); table test `packages/kx-core-automation/tests/test_notifications_matrix_db.py` | every event in "Events: who reacts" below | automation `alerts/` |

The slice column names the feature folders (ADR-0001 Phases 1, 2 and 2b; maps in `docs/arch/CRM_SLICES.md` and
`docs/arch/AUTOMATION_AGENTS_SLICES.md`); this table is updated with each move.

---

<!-- BEGIN GENERATED: kx map --format md (do not edit by hand) -->

## Contracts (`kx.core.contracts`)

| Protocol | Implemented by | File |
| --- | --- | --- |
| `kx.core.contracts:BlobStore` | `kx.automation._shared.media:S3MediaStore` | `packages/kx-core-automation/src/kx/automation/_shared/media.py` |
| `kx.core.contracts:BuyerAddresses` | `kx.crm.gateway:CrmGatewayImpl` | `packages/kx-core-crm/src/kx/crm/gateway.py` |
| `kx.core.contracts:ClickToCall` | `kx.automation.alerts.service:CallBridge` | `packages/kx-core-automation/src/kx/automation/alerts/service.py` |
| `kx.core.contracts:CrmGateway` | `kx.crm.gateway:CrmGatewayImpl` | `packages/kx-core-crm/src/kx/crm/gateway.py` |
| `kx.core.contracts:FollowUpWriter` | `kx.agents.runtime.service:AgentService` | `packages/kx-agent-framework/src/kx/agents/runtime/service.py` |
| `kx.core.contracts:GrantConsumer` | `kx.crm.gateway:GrantConsumerImpl` | `packages/kx-core-crm/src/kx/crm/gateway.py` |
| `kx.core.contracts:HoldsReplies` | `kx.automation.outbound.service:OutboundService` | `packages/kx-core-automation/src/kx/automation/outbound/service.py` |
| `kx.core.contracts:MessageSender` | `kx.automation.outbound.service:OutboundService` | `packages/kx-core-automation/src/kx/automation/outbound/service.py` |
| `kx.core.contracts:PushSender` | `arifaa_pack.adapters:WebPushSender` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.core.contracts:SiteManifestSource` | `kx.cms.manifest.service:ManifestCache` | `packages/kx-cms/src/kx/cms/manifest/service.py` |
| `kx.core.contracts:SpeechToText` | `arifaa_pack.adapters:VoiceNoteTranscriber` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.core.contracts:StaffMailer` | `arifaa_pack.adapters:StaffCodeMailer` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |

## Other ports (Protocols inside a package)

| Protocol | Implemented by | File |
| --- | --- | --- |
| `kx.agents.handlers:MessageBurst` | `arifaa_pack.adapters:ThreadBurst` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.handlers:ReplyAddressBook` | `arifaa_pack.adapters:ThreadAddressBook` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.knowledge.service:ContentSource` | `arifaa_pack.adapters:CmsContentSource` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.knowledge.service:Embedder` | `arifaa_pack.adapters:HttpEmbedder` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.knowledge.service:KnowledgeSearch` | `kx.agents.knowledge.service:KnowledgeBase` | `packages/kx-agent-framework/src/kx/agents/knowledge/service.py` |
| `kx.agents.llm.service:ModelProvider` | `kx.agents.llm.service:AnthropicApiProvider`<br>`kx.agents.llm.service:GeminiApiProvider` | `packages/kx-agent-framework/src/kx/agents/llm/service.py`<br>`packages/kx-agent-framework/src/kx/agents/llm/service.py` |
| `kx.agents.roles.registry:PromptStore` | `kx.agents.roles.registry:DefaultPromptStore` | `packages/kx-agent-framework/src/kx/agents/roles/registry.py` |
| `kx.agents.voice.bridge:TurnOutcome` | - | - |
| `kx.agents.voice.bridge:VisitHooks` | - | - |
| `kx.agents.voice.service:VoicePlugins` | `arifaa_pack.adapters:PlatformVoicePlugins` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.website.router:HumanCheck` | `arifaa_pack.adapters:TurnstileVerifier` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.agents.website.router:PublicLimits` | `arifaa_pack.adapters:PublicLimiter` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.automation._shared.channels:EmailTransport` | `kx.automation.email.chain:EmailChain`<br>`kx.automation.email.channel:EmailSender`<br>`kx.automation.email.stalwart:StalwartSender` | `packages/kx-core-automation/src/kx/automation/email/chain.py`<br>`packages/kx-core-automation/src/kx/automation/email/channel.py`<br>`packages/kx-core-automation/src/kx/automation/email/stalwart.py` |
| `kx.automation._shared.media:S3Client` | - | - |
| `kx.automation._shared.ports:ApprovalStatusReader` | `kx.crm.gateway:ApprovalStatusReaderImpl` | `packages/kx-core-crm/src/kx/crm/gateway.py` |
| `kx.automation._shared.ports:MediaStore` | `kx.automation._shared.media:S3MediaStore` | `packages/kx-core-automation/src/kx/automation/_shared/media.py` |
| `kx.automation._shared.ports:TaskScheduler` | `kx.automation.jobs:JobScheduler` | `packages/kx-core-automation/src/kx/automation/jobs.py` |
| `kx.automation.alerts.service:Caller` | `kx.automation.calls.channel:TelnyxCaller` | `packages/kx-core-automation/src/kx/automation/calls/channel.py` |
| `kx.automation.alerts.service:KillSwitchReader` | `kx.core.killswitch:KillSwitchLadder` | `packages/kx-core-db/src/kx/core/killswitch.py` |
| `kx.automation.email.channel:SesV2Client` | - | - |
| `kx.automation.email.mx:DomainCheck` | `kx.automation.email.mx:DnsDomainCheck` | `packages/kx-core-automation/src/kx/automation/email/mx.py` |
| `kx.automation.jobs:MediaDownloader` | `kx.automation.telegram.channel:TelegramClient`<br>`kx.automation.whatsapp.channel:WhatsAppClient` | `packages/kx-core-automation/src/kx/automation/telegram/channel.py`<br>`packages/kx-core-automation/src/kx/automation/whatsapp/channel.py` |
| `kx.automation.outbound.service:KillSwitchReader` | `kx.core.killswitch:KillSwitchLadder` | `packages/kx-core-db/src/kx/core/killswitch.py` |
| `kx.automation.outbound.service:RateLimiter` | `kx.automation.outbound.ratelimit:TokenBucketLimiter` | `packages/kx-core-automation/src/kx/automation/outbound/ratelimit.py` |
| `kx.automation.outbound.service:TelegramTransport` | `kx.automation.telegram.channel:TelegramClient` | `packages/kx-core-automation/src/kx/automation/telegram/channel.py` |
| `kx.automation.outbound.service:TemplateSpend` | `kx.core.spend:SpendMeter` | `packages/kx-core-db/src/kx/core/spend.py` |
| `kx.automation.outbound.service:WhatsAppTransport` | `kx.automation.whatsapp.channel:WhatsAppClient` | `packages/kx-core-automation/src/kx/automation/whatsapp/channel.py` |
| `kx.cms.media.service:MediaStorage` | `arifaa_pack.adapters:S3UploadStorage` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.core.jobs:Kicker` | `arifaa_pack.jobqueue:CeleryKicker` | `apps/arifaa-pack/src/arifaa_pack/jobqueue.py` |
| `kx.crm.auth.throttle:AuthThrottle` | `arifaa_pack.adapters:RedisAuthThrottle`<br>`kx.crm.auth.throttle:MemoryThrottle` | `apps/arifaa-pack/src/arifaa_pack/adapters.py`<br>`packages/kx-core-crm/src/kx/crm/auth/throttle.py` |
| `kx.crm.pricing.fx:FxSource` | `arifaa_pack.adapters:OpenRatesFx` | `apps/arifaa-pack/src/arifaa_pack/adapters.py` |
| `kx.crm.quotes.pdf:FileRemover` | `kx.crm.quotes.pdf:S3PdfUploader` | `packages/kx-core-crm/src/kx/crm/quotes/pdf.py` |
| `kx.crm.quotes.pdf:PdfEngine` | `kx.crm.quotes.pdf:ChromiumEngine`<br>`kx.crm.quotes.pdf:WeasyPrintEngine` | `packages/kx-core-crm/src/kx/crm/quotes/pdf.py`<br>`packages/kx-core-crm/src/kx/crm/quotes/pdf.py` |
| `kx.crm.quotes.pdf:PdfReader` | `arifaa_pack.adapters:CmsContentSource`<br>`kx.crm.quotes.pdf:S3PdfUploader` | `apps/arifaa-pack/src/arifaa_pack/adapters.py`<br>`packages/kx-core-crm/src/kx/crm/quotes/pdf.py` |
| `kx.crm.quotes.pdf:PdfUploader` | `kx.crm.quotes.pdf:S3PdfUploader` | `packages/kx-core-crm/src/kx/crm/quotes/pdf.py` |

## Events: who reacts

| Event | Payload | Handlers |
| --- | --- | --- |
| `agent.run_completed.v1` | `kx.core.event_payloads:AgentRunCompleted` | `none, on purpose: AI audit record (D46): the run row and its trace are the record; nothing reacts` |
| `approval.overdue.v1` | `kx.core.event_payloads:ApprovalOverdue` | `none, on purpose: audit: the escalation itself (SRS 16) runs from automation's quote.submitted ladder` |
| `catalogue.erp_packings_changed.v1` | `kx.core.event_payloads:ErpPackingsChanged` | `app: arifaa_pack.container:cms_erp_packings` |
| `catalogue.price_list_changed.v1` | `kx.core.event_payloads:PriceListChanged` | `crm: kx.crm.jobs:on_price_list_changed` |
| `catalogue.product_content_changed.v1` | `kx.core.event_payloads:ProductContentChanged` | `app: arifaa_pack.container:cms_product_draft` |
| `catalogue.product_published.v1` | `kx.core.event_payloads:ProductPublished` | `crm: kx.crm.jobs:on_product_published` |
| `change_request.closed.v1` | `kx.core.event_payloads:ChangeRequestClosed` | `agents: kx.agents.handlers:AgentHandlers._change_closed` |
| `change_request.raised.v1` | `kx.core.event_payloads:ChangeRequested` | `automation: kx.automation.handlers:EventHandlers._change_requested`<br>`crm: kx.crm.jobs:on_staff_alert` |
| `consent.opted_out.v1` | `kx.core.event_payloads:OptedOut` | `automation: kx.automation.handlers:EventHandlers._opted_out`<br>`crm: kx.crm.jobs:on_opted_out` |
| `consent.stop_unclear.v1` | `kx.core.event_payloads:StopUnclear` | `automation: kx.automation.handlers:EventHandlers._stop_unclear` |
| `contact.anonymised.v1` | `kx.core.event_payloads:ContactAnonymised` | `agents: kx.agents.handlers:AgentHandlers._anonymise`<br>`automation: kx.automation.handlers:EventHandlers._contact_anonymised` |
| `content.published.v1` | `kx.core.event_payloads:ContentPublished` | `app: arifaa_pack.container:cms_revalidate` |
| `conversation.summary_updated.v1` | `kx.core.event_payloads:ConversationSummaryUpdated` | `crm: kx.crm.jobs:on_summary_updated` |
| `deal.assigned.v1` | `kx.core.event_payloads:DealAssigned` | `automation: kx.automation.handlers:EventHandlers._deal_assigned`<br>`crm: kx.crm.jobs:on_staff_alert` |
| `deal.followups_stopped.v1` | `kx.core.event_payloads:FollowUpsStopped` | `automation: kx.automation.handlers:EventHandlers._followups_stopped` |
| `deal.next_action_set.v1` | `kx.core.event_payloads:DealNextActionSet` | `automation: kx.automation.handlers:EventHandlers._next_action_set` |
| `deal.qualified.v1` | `kx.core.event_payloads:DealQualified` | `crm: kx.crm.jobs:on_deal_qualified` |
| `deal.requirement_summary.v1` | `kx.core.event_payloads:RequirementSummary` | `automation: kx.automation.handlers:EventHandlers._requirement_summary` |
| `deal.staff_replied.v1` | `kx.core.event_payloads:StaffReplied` | `agents: kx.agents.handlers:AgentHandlers._staff_line` |
| `deal.stage_changed.v1` | `kx.core.event_payloads:DealStageChanged` | `automation: kx.automation.handlers:EventHandlers._stage_changed` |
| `deal.winback_due.v1` | `kx.core.event_payloads:WinbackDue` | `agents: kx.agents.handlers:AgentHandlers._winback` |
| `deal.won.v1` | `kx.core.event_payloads:DealWon` | `automation: kx.automation.handlers:EventHandlers._deal_won` |
| `kb.content_published.v1` | `kx.core.event_payloads:KbContentPublished` | `agents: kx.agents.handlers:AgentHandlers._kb` |
| `lane.risk_assessed.v1` | `kx.core.event_payloads:LaneRiskAssessed` | `none, on purpose: v2 (D14): payload only, nothing publishes it yet (freight-lane risk)` |
| `message.received.v1` | `kx.core.event_payloads:MessageReceived` | `agents: kx.agents.handlers:AgentHandlers._message`<br>`crm: kx.crm.jobs:on_message_received` |
| `message.status.v1` | `kx.core.event_payloads:MessageStatus` | `crm: kx.crm.jobs:on_message_status` |
| `negotiation.paused.v1` | `kx.core.event_payloads:NegotiationPaused` | `automation: kx.automation.handlers:EventHandlers._negotiation_paused`<br>`crm: kx.crm.jobs:on_staff_alert` |
| `negotiation.special_price_set.v1` | `kx.core.event_payloads:SpecialPriceSet` | `agents: kx.agents.handlers:AgentHandlers._special_price` |
| `order.status_changed.v1` | `kx.core.event_payloads:OrderStatusChanged` | `automation: kx.automation.handlers:EventHandlers._order_status_changed` |
| `price.proposed.v1` | `kx.core.event_payloads:PriceProposed` | `crm: kx.crm.jobs:on_price_proposed` |
| `price.stale.v1` | `kx.core.event_payloads:PriceStale` | `none, on purpose: v2 (D14, cost mode only, off in v1): the manager alert is not built (OPEN_QUESTIONS #78)` |
| `quote.approved.v1` | `kx.core.event_payloads:QuoteApproved` | `agents: kx.agents.handlers:AgentHandlers._quote`<br>`automation: kx.automation.handlers:EventHandlers._quote_approved` |
| `quote.correction_requested.v1` | `kx.core.event_payloads:QuoteCorrectionRequested` | `agents: kx.agents.handlers:AgentHandlers._quote` |
| `quote.not_delivered.v1` | `kx.core.event_payloads:QuoteNotDelivered` | `crm: kx.crm.jobs:on_quote_not_delivered` |
| `quote.rejected.v1` | `kx.core.event_payloads:QuoteRejected` | `agents: kx.agents.handlers:AgentHandlers._quote` |
| `quote.resend_requested.v1` | `kx.core.event_payloads:QuoteResendRequested` | `automation: kx.automation.handlers:EventHandlers._quote_resend` |
| `quote.submitted.v1` | `kx.core.event_payloads:QuoteSubmitted` | `agents: kx.agents.handlers:AgentHandlers._cover_note`<br>`automation: kx.automation.handlers:EventHandlers._quote_submitted`<br>`crm: kx.crm.jobs:on_staff_alert` |
| `settings.changed.v1` | `kx.core.event_payloads:SettingsChanged` | `none, on purpose: audit: CRM processes re-read settings within 30 s; other packages keep no copy` |
| `staff.notice_requested.v1` | `kx.core.event_payloads:StaffNotice` | `automation: kx.automation.handlers:EventHandlers._staff_notice`<br>`crm: kx.crm.jobs:on_staff_alert` |
| `staff.telegram_linked.v1` | `kx.core.event_payloads:StaffTelegramLinked` | `crm: kx.crm.jobs:on_staff_telegram_linked` |
| `texts.text_changed.v1` | `kx.core.event_payloads:MessageTextChanged` | `app: arifaa_pack.texts_sync:translate_text` |
| `timeline.message_recorded.v1` | `kx.core.event_payloads:MessageRecorded` | `agents: kx.agents.handlers:AgentHandlers._english` |

## HTTP routes

| Method | Path | Endpoint | Calls |
| --- | --- | --- | --- |
| GET | `/.well-known/jwks.json` | `arifaa_pack.api:create_app.<locals>.jwks` | - |
| GET | `/healthz` | `arifaa_pack.api:create_app.<locals>.healthz` | - |
| GET | `/healthz/beat` | `arifaa_pack.api:create_app.<locals>.healthz_beat` | `arifaa_pack.telemetry:beat_health` |
| GET | `/v1/admin/channel-accounts` | `kx.automation.admin.router:build_router.<locals>.accounts` | `kx.automation.admin.service:list_channel_accounts` |
| POST | `/v1/admin/channel-accounts` | `kx.automation.admin.router:build_router.<locals>.add_account` | `kx.automation.admin.service:create_channel_account` |
| PATCH | `/v1/admin/channel-accounts/{account_id}` | `kx.automation.admin.router:build_router.<locals>.edit_account` | `kx.automation.admin.service:flush_or_conflict` |
| GET | `/v1/admin/kill-switch` | `kx.crm.operations.router:router.<locals>.get_level` | - |
| PUT | `/v1/admin/kill-switch` | `kx.crm.operations.router:router.<locals>.set_level` | `kx.crm._shared.journal:record` |
| PUT | `/v1/admin/kill-switch/channels/{channel}` | `kx.crm.operations.router:router.<locals>.set_channel` | `kx.crm._shared.journal:record` |
| DELETE | `/v1/admin/logging/debug` | `arifaa_pack.logswitch_api:build_router.<locals>.close_debug` | `arifaa_pack.debugstory:find_deal`<br>`arifaa_pack.logswitch:aread`<br>`arifaa_pack.logswitch:awrite`<br>`arifaa_pack.logswitch:closed` |
| GET | `/v1/admin/logging/debug` | `arifaa_pack.logswitch_api:build_router.<locals>.status` | `arifaa_pack.logswitch:aread` |
| POST | `/v1/admin/logging/debug` | `arifaa_pack.logswitch_api:build_router.<locals>.open_debug` | `arifaa_pack.debugstory:find_deal`<br>`arifaa_pack.logswitch:aread`<br>`arifaa_pack.logswitch:awrite`<br>`arifaa_pack.logswitch:opened` |
| GET | `/v1/admin/message-templates` | `kx.automation.admin.router:build_router.<locals>.templates` | - |
| PUT | `/v1/admin/message-templates` | `kx.automation.admin.router:build_router.<locals>.upsert_template` | `kx.automation.admin.service:default_status`<br>`kx.automation.admin.service:latest_template`<br>`kx.automation.admin.service:save_template` |
| POST | `/v1/admin/message-templates/{template_id}/status` | `kx.automation.admin.router:build_router.<locals>.template_status` | `kx.automation.admin.service:supersede_live` |
| GET | `/v1/approvals` | `kx.crm.quotes.router:router.<locals>.list_approvals` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.quotes.views:approvals_out` |
| POST | `/v1/approvals/{approval_id}/decision` | `kx.crm.quotes.router:router.<locals>.decide` | `kx.crm.approvals.service:decide`<br>`kx.crm.quotes.views:approvals_out` |
| POST | `/v1/auth/login` | `kx.crm.auth.router:router.<locals>.login` | `kx.crm.auth.service:login` |
| POST | `/v1/auth/logout` | `kx.crm.auth.router:router.<locals>.logout` | `kx.crm.auth.service:logout`<br>`kx.crm.auth.session_guard:signing_out` |
| GET | `/v1/auth/me` | `kx.crm.auth.router:router.<locals>.me` | - |
| GET | `/v1/auth/me/telegram-link` | `kx.crm.auth.router:router.<locals>.telegram_link` | - |
| POST | `/v1/auth/mfa/email/send` | `kx.crm.auth.router:router.<locals>.mfa_email_send` | `kx.crm.auth.service:send_email_code` |
| POST | `/v1/auth/mfa/email/verify` | `kx.crm.auth.router:router.<locals>.mfa_email_verify` | `kx.crm.auth.service:verify_second_step` |
| POST | `/v1/auth/mfa/totp` | `kx.crm.auth.router:router.<locals>.mfa_totp` | `kx.crm.auth.service:verify_second_step` |
| POST | `/v1/auth/password` | `kx.crm.auth.router:router.<locals>.password_change` | `kx.crm.auth.service:change_password` |
| POST | `/v1/auth/password/reset/finish` | `kx.crm.auth.router:router.<locals>.reset_finish` | `kx.crm.auth.service:finish_reset` |
| POST | `/v1/auth/password/reset/start` | `kx.crm.auth.router:router.<locals>.reset_start` | `kx.crm.auth.service:start_reset` |
| POST | `/v1/auth/refresh` | `kx.crm.auth.router:router.<locals>.refresh` | `kx.crm.auth.service:refresh` |
| POST | `/v1/auth/totp/confirm` | `kx.crm.auth.router:router.<locals>.totp_confirm` | `kx.crm.auth.service:confirm_totp` |
| POST | `/v1/auth/totp/enrol` | `kx.crm.auth.router:router.<locals>.totp_enrol` | `kx.crm.auth.service:begin_totp` |
| GET | `/v1/catalogue/erp-costs` | `kx.crm.catalogue.router:router.<locals>.erp_costs` | `kx.crm.catalogue.costs:item_costs` |
| POST | `/v1/catalogue/erp-import` | `kx.crm.catalogue.router:router.<locals>.import_erp` | `kx.crm.catalogue.erp_import:import_erp`<br>`kx.crm.catalogue.erp_import:summary` |
| GET | `/v1/catalogue/erp-items` | `kx.crm.catalogue.router:router.<locals>.list_erp_items` | `kx.crm.catalogue.erp_items:list_items` |
| GET | `/v1/catalogue/imports` | `kx.crm.catalogue.router:router.<locals>.import_history` | `kx.crm.catalogue.imports:import_history` |
| PUT | `/v1/catalogue/products/{sku}/for-sale` | `kx.crm.catalogue.router:router.<locals>.set_for_sale` | `kx.crm.catalogue.erp_items:list_items`<br>`kx.crm.catalogue.erp_items:set_for_sale` |
| PUT | `/v1/catalogue/products/{sku}/website-link` | `kx.crm.catalogue.router:router.<locals>.set_website_link` | `kx.crm.catalogue.erp_items:set_link` |
| GET | `/v1/catalogue/website-products/{cms_product_id}/variants` | `kx.crm.catalogue.router:router.<locals>.website_variants` | `kx.crm.catalogue.variants:variants_of` |
| GET | `/v1/catalogue/workbook` | `kx.crm.catalogue.router:router.<locals>.download` | `kx.crm.catalogue.workbook:download` |
| POST | `/v1/catalogue/workbook/apply` | `kx.crm.catalogue.router:router.<locals>.apply` | `kx.crm.catalogue.workbook:apply` |
| POST | `/v1/catalogue/workbook/preview` | `kx.crm.catalogue.router:router.<locals>.preview` | `kx.crm.catalogue.workbook:preview` |
| GET | `/v1/change-requests` | `kx.crm.change_requests.router:router.<locals>.inbox` | `kx.crm.change_requests.views:cards_out` |
| GET | `/v1/change-requests/counts` | `kx.crm.change_requests.router:router.<locals>.counts` | - |
| GET | `/v1/change-requests/{cr_id}` | `kx.crm.change_requests.router:router.<locals>.card` | `kx.crm._shared.access:check_view`<br>`kx.crm.change_requests.views:cards_out`<br>`kx.crm.deals.service:get_deal` |
| POST | `/v1/change-requests/{cr_id}/answer` | `kx.crm.change_requests.router:router.<locals>.answer` | `kx.crm.change_requests.service:answer`<br>`kx.crm.change_requests.views:cards_out` |
| POST | `/v1/change-requests/{cr_id}/ask-manager` | `kx.crm.change_requests.router:router.<locals>.ask_manager` | `kx.crm.change_requests.service:ask_manager`<br>`kx.crm.change_requests.views:cards_out` |
| POST | `/v1/change-requests/{cr_id}/confirm` | `kx.crm.change_requests.router:router.<locals>.confirm` | `kx.crm.change_requests.service:confirm_answer`<br>`kx.crm.change_requests.views:cards_out` |
| POST | `/v1/change-requests/{cr_id}/decline` | `kx.crm.change_requests.router:router.<locals>.decline` | `kx.crm.change_requests.service:decline`<br>`kx.crm.change_requests.views:cards_out` |
| POST | `/v1/change-requests/{cr_id}/price` | `kx.crm.change_requests.router:router.<locals>.answer_price` | `kx.crm._shared.access:check_edit`<br>`kx.crm.change_requests.prices:ensure_answerable`<br>`kx.crm.change_requests.views:cards_out`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.negotiation.service:manager_offer` |
| POST | `/v1/change-requests/{cr_id}/price/decline` | `kx.crm.change_requests.router:router.<locals>.decline_price` | `kx.crm._shared.access:check_edit`<br>`kx.crm.change_requests.prices:ensure_answerable`<br>`kx.crm.change_requests.views:cards_out`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.negotiation.service:decline_special_price` |
| POST | `/v1/change-requests/{cr_id}/resolve` | `kx.crm.change_requests.router:router.<locals>.resolve` | `kx.crm.change_requests.service:resolve`<br>`kx.crm.change_requests.views:cards_out` |
| POST | `/v1/change-requests/{cr_id}/revise` | `kx.crm.change_requests.router:router.<locals>.revise` | `kx.crm._shared.access:check_edit`<br>`kx.crm.change_requests.service:link_revision`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.repeats:newest_version`<br>`kx.crm.quotes.service:revise_quote`<br>`kx.crm.quotes.views:version_made` |
| POST | `/v1/change-requests/{cr_id}/start` | `kx.crm.change_requests.router:router.<locals>.start` | `kx.crm.change_requests.service:start`<br>`kx.crm.change_requests.views:cards_out` |
| GET | `/v1/cms/collections` | `kx.cms.content.admin_router:build_admin_router.<locals>.collections` | - |
| GET | `/v1/cms/collections/{collection}` | `kx.cms.content.admin_router:build_admin_router.<locals>.list_documents` | `kx.cms.content.reader:thumbnails` |
| POST | `/v1/cms/collections/{collection}/bulk` | `kx.cms.content.admin_router:build_admin_router.<locals>.bulk` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of`<br>`kx.cms.content.reader:site_settings` |
| DELETE | `/v1/cms/collections/{collection}/{key}` | `kx.cms.content.admin_router:build_admin_router.<locals>.delete_document` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of`<br>`kx.cms.content.reader:site_settings` |
| GET | `/v1/cms/collections/{collection}/{key}` | `kx.cms.content.admin_router:build_admin_router.<locals>.get_document` | - |
| PUT | `/v1/cms/collections/{collection}/{key}` | `kx.cms.content.admin_router:build_admin_router.<locals>.save_draft` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of` |
| DELETE | `/v1/cms/collections/{collection}/{key}/draft` | `kx.cms.content.admin_router:build_admin_router.<locals>.discard_draft` | `kx.cms._shared.access:actor_of` |
| POST | `/v1/cms/collections/{collection}/{key}/publish` | `kx.cms.content.admin_router:build_admin_router.<locals>.publish` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of`<br>`kx.cms.content.reader:site_settings` |
| POST | `/v1/cms/collections/{collection}/{key}/unpublish` | `kx.cms.content.admin_router:build_admin_router.<locals>.unpublish` | `kx.cms._shared.access:actor_of`<br>`kx.cms.content.reader:site_settings` |
| GET | `/v1/cms/collections/{collection}/{key}/versions` | `kx.cms.content.admin_router:build_admin_router.<locals>.versions` | - |
| GET | `/v1/cms/collections/{collection}/{key}/versions/{number}` | `kx.cms.content.admin_router:build_admin_router.<locals>.version` | - |
| POST | `/v1/cms/collections/{collection}/{key}/versions/{number}/restore` | `kx.cms.content.admin_router:build_admin_router.<locals>.restore` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of` |
| GET | `/v1/cms/deleted` | `kx.cms.content.admin_router:build_admin_router.<locals>.deleted` | - |
| GET | `/v1/cms/deleted/{collection}/{key}` | `kx.cms.content.admin_router:build_admin_router.<locals>.deleted_document` | - |
| POST | `/v1/cms/deleted/{collection}/{key}/restore` | `kx.cms.content.admin_router:build_admin_router.<locals>.undelete` | `kx.cms._shared.access:actor_of` |
| GET | `/v1/cms/media` | `kx.cms.media.router:build_media_router.<locals>.list_media` | `kx.cms.media.service:list_assets` |
| GET | `/v1/cms/media/deleted` | `kx.cms.media.router:build_media_router.<locals>.deleted_media` | `kx.cms.media.service:deleted_assets` |
| POST | `/v1/cms/media/uploads` | `kx.cms.media.router:build_media_router.<locals>.start_upload` | `kx.cms._shared.access:actor_of`<br>`kx.cms.media.service:start_upload` |
| DELETE | `/v1/cms/media/{asset_id}` | `kx.cms.media.router:build_media_router.<locals>.delete_media` | `kx.cms._shared.access:actor_name_of`<br>`kx.cms._shared.access:actor_of`<br>`kx.cms.media.service:soft_delete` |
| PATCH | `/v1/cms/media/{asset_id}` | `kx.cms.media.router:build_media_router.<locals>.update_alt` | `kx.cms._shared.access:actor_of`<br>`kx.cms.media.service:update_alt` |
| POST | `/v1/cms/media/{asset_id}/confirm` | `kx.cms.media.router:build_media_router.<locals>.confirm` | `kx.cms._shared.access:actor_of`<br>`kx.cms.media.service:confirm` |
| POST | `/v1/cms/media/{asset_id}/restore` | `kx.cms.media.router:build_media_router.<locals>.restore_media` | `kx.cms._shared.access:actor_of`<br>`kx.cms.media.service:restore` |
| GET | `/v1/cms/media/{asset_id}/usage` | `kx.cms.media.router:build_media_router.<locals>.media_usage` | `kx.cms.media.service:usage` |
| PUT | `/v1/cms/order/{collection}` | `kx.cms.content.admin_router:build_admin_router.<locals>.reorder` | `kx.cms._shared.access:actor_of`<br>`kx.cms.content.reader:site_settings` |
| POST | `/v1/cms/preview-token` | `kx.cms.content.admin_router:build_admin_router.<locals>.preview_token` | `kx.cms._shared.access:actor_of`<br>`kx.cms._shared.paths:preview_path`<br>`kx.cms.content.reader:site_settings`<br>`kx.cms.preview.service:issue`<br>`kx.cms.preview.service:preview_url` |
| GET | `/v1/cms/search` | `kx.cms.content.admin_router:build_admin_router.<locals>.search` | - |
| GET | `/v1/companies` | `kx.crm.records.router:router.<locals>.companies` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats` |
| POST | `/v1/companies` | `kx.crm.records.router:router.<locals>.create_company` | `kx.crm._shared.journal:record` |
| DELETE | `/v1/companies/{company_id}` | `kx.crm.trash.router:router.<locals>.delete_company` | `kx.crm.trash.service:delete` |
| GET | `/v1/companies/{company_id}` | `kx.crm.records.router:router.<locals>.company` | `kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats` |
| PATCH | `/v1/companies/{company_id}` | `kx.crm.records.router:router.<locals>.edit_company` | `kx.crm._shared.journal:record`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats` |
| GET | `/v1/company` | `kx.crm.company.router:router.<locals>.show` | `kx.crm.company.service:letterhead` |
| PATCH | `/v1/company` | `kx.crm.company.router:router.<locals>.edit` | `kx.crm.company.service:letterhead`<br>`kx.crm.company.service:update` |
| DELETE | `/v1/company/logo` | `kx.crm.company.router:router.<locals>.remove_logo` | `kx.crm.company.service:letterhead`<br>`kx.crm.company.service:update` |
| PUT | `/v1/company/logo` | `kx.crm.company.router:router.<locals>.upload_logo` | `kx.crm.company.service:letterhead`<br>`kx.crm.company.service:logo_data_uri`<br>`kx.crm.company.service:update` |
| GET | `/v1/contacts` | `kx.crm.records.router:router.<locals>.contacts` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats` |
| DELETE | `/v1/contacts/{contact_id}` | `kx.crm.trash.router:router.<locals>.delete_contact` | `kx.crm.trash.service:delete` |
| GET | `/v1/contacts/{contact_id}` | `kx.crm.records.router:router.<locals>.contact` | `kx.crm.deals.identity:expired_details`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.identity:saved_buyer_ref`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats`<br>`kx.crm.deals.visitors:shown_with` |
| PATCH | `/v1/contacts/{contact_id}` | `kx.crm.records.router:router.<locals>.edit_contact` | `kx.crm._shared.journal:record`<br>`kx.crm.deals.contact_via:choose_channel`<br>`kx.crm.deals.identity:edit_identity`<br>`kx.crm.deals.identity:expired_details`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.identity:saved_buyer_ref`<br>`kx.crm.deals.qualify:after_save`<br>`kx.crm.deals.service:lock_waiting`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats`<br>`kx.crm.deals.visitors:shown_with` |
| POST | `/v1/contacts/{contact_id}/claim-details` | `kx.crm.records.router:router.<locals>.claim_details` | `kx.crm._shared.journal:record`<br>`kx.crm.deals.identity:claim_details`<br>`kx.crm.deals.identity:expired_details`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.identity:saved_buyer_ref`<br>`kx.crm.deals.qualify:after_save`<br>`kx.crm.deals.service:lock_waiting`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats`<br>`kx.crm.deals.visitors:shown_with` |
| POST | `/v1/contacts/{contact_id}/not-same-buyer` | `kx.crm.records.router:router.<locals>.not_same_buyer` | `kx.crm.deals.identity:expired_details`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.identity:saved_buyer_ref`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:not_the_same`<br>`kx.crm.deals.visitors:only_repeats`<br>`kx.crm.deals.visitors:shown_with` |
| POST | `/v1/contacts/{contact_id}/same-buyer` | `kx.crm.records.router:router.<locals>.same_buyer` | `kx.crm.deals.identity:expired_details`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.identity:saved_buyer_ref`<br>`kx.crm.deals.qualify:after_save`<br>`kx.crm.deals.service:lock_waiting`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats`<br>`kx.crm.deals.visitors:same_buyer`<br>`kx.crm.deals.visitors:shown_with` |
| GET | `/v1/content/collections/{collection}` | `kx.cms.content.public_router:build_public_router.<locals>.collection` | `kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/families` | `kx.cms.content.public_router:build_public_router.<locals>.families` | `kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/manifest` | `kx.cms.content.public_router:build_public_router.<locals>.site_manifest` | - |
| GET | `/v1/content/pages/{slug}` | `kx.cms.content.public_router:build_public_router.<locals>.page` | `kx.cms.content.reader:published`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/products` | `kx.cms.content.public_router:build_public_router.<locals>.products` | `kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/products/{product_id}` | `kx.cms.content.public_router:build_public_router.<locals>.product` | `kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/redirects` | `kx.cms.content.public_router:build_public_router.<locals>.redirects` | `kx.cms._shared.paths:product_path`<br>`kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.content.reader:site_settings` |
| GET | `/v1/content/site` | `kx.cms.content.public_router:build_public_router.<locals>.site` | `kx.cms.content.reader:published`<br>`kx.cms.preview.service:valid` |
| GET | `/v1/content/sitemap` | `kx.cms.content.public_router:build_public_router.<locals>.sitemap` | `kx.cms._shared.paths:ar`<br>`kx.cms._shared.paths:family_path`<br>`kx.cms._shared.paths:page_path`<br>`kx.cms._shared.paths:product_path`<br>`kx.cms.content.reader:published_list`<br>`kx.cms.content.reader:revision`<br>`kx.cms.content.reader:site_settings` |
| GET | `/v1/dashboard/summary` | `kx.crm.admin.router:router.<locals>.summary` | `kx.crm.deals.service:only_a_visit`<br>`kx.crm.pricing.proposals:material_freshness` |
| GET | `/v1/dashboards/manager` | `kx.crm.reports.router:router.<locals>.manager` | `kx.crm.reports.dashboards:manager_board` |
| GET | `/v1/dashboards/md` | `kx.crm.reports.router:router.<locals>.md` | `kx.crm.deals.service:only_a_visit`<br>`kx.crm.reports.dashboards:counts` |
| GET | `/v1/dashboards/salesperson` | `kx.crm.reports.router:router.<locals>.salesperson` | `kx.crm.reports.dashboards:salesperson_board` |
| GET | `/v1/deals` | `kx.crm.deals.router:router.<locals>.list_deals` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.identity:buyers_by_deal`<br>`kx.crm.deals.service:last_words`<br>`kx.crm.deals.service:manager_approvals`<br>`kx.crm.deals.service:only_a_visit`<br>`kx.crm.deals.service:products_of`<br>`kx.crm.deals.service:quotation_in_progress`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:deals_of` |
| POST | `/v1/deals` | `kx.crm.deals.router:router.<locals>.create_deal` | `kx.crm.assignment.service:assign`<br>`kx.crm.deals.qualify:after_save`<br>`kx.crm.deals.service:create_manual_deal`<br>`kx.crm.deals.service:lock_waiting`<br>`kx.crm.deals.views:deal_detail` |
| GET | `/v1/deals/buyers` | `kx.crm.deals.router:router.<locals>.buyers_board` | `kx.crm._shared.pagination:decode_cursor`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.identity:buyers_by_deal`<br>`kx.crm.deals.identity:buyers_of`<br>`kx.crm.deals.identity:identified`<br>`kx.crm.deals.identity:is_confirmed`<br>`kx.crm.deals.service:last_words`<br>`kx.crm.deals.service:manager_approvals`<br>`kx.crm.deals.service:only_a_visit`<br>`kx.crm.deals.service:products_of`<br>`kx.crm.deals.service:quotation_in_progress`<br>`kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:deals_of` |
| PATCH | `/v1/deals/orders/{order_id}` | `kx.crm.deals.actions_router:router.<locals>.order_status` | `kx.crm._shared.access:check_edit`<br>`kx.crm.orders.service:deal_of_order`<br>`kx.crm.orders.service:update_order_status` |
| DELETE | `/v1/deals/{deal_id}` | `kx.crm.trash.router:router.<locals>.delete_deal` | `kx.crm.trash.service:delete` |
| GET | `/v1/deals/{deal_id}` | `kx.crm.deals.router:router.<locals>.get_deal` | `kx.crm._shared.access:check_view`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/ai` | `kx.crm.deals.router:router.<locals>.toggle_ai` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.takeover:take_over`<br>`kx.crm.deals.views:deal_detail`<br>`kx.crm.negotiation.reviews:resume_ai` |
| POST | `/v1/deals/{deal_id}/buyer/erase` | `kx.crm.deals.actions_router:router.<locals>.erase_buyer` | `kx.crm.contacts.consent:record_opt_out`<br>`kx.crm.deals.service:contact_of`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail`<br>`kx.crm.retention.service:anonymise_contact`<br>`kx.crm.retention.service:erase_files` |
| POST | `/v1/deals/{deal_id}/call` | `kx.crm.deals.actions_router:router.<locals>.call` | `kx.crm.deals.service:get_deal`<br>`kx.crm.handover.service:call_buyer` |
| POST | `/v1/deals/{deal_id}/channels/release` | `kx.crm.deals.router:router.<locals>.release_channels` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.takeover:release`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/channels/takeover` | `kx.crm.deals.router:router.<locals>.take_over_channels` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.takeover:take_over`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/final-quote` | `kx.crm.deals.router:router.<locals>.staff_final_quote` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.negotiation.final_quote:staff_final_quote` |
| POST | `/v1/deals/{deal_id}/followups/pause` | `kx.crm.deals.router:router.<locals>.pause_followups` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.followups:pause`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/followups/resume` | `kx.crm.deals.router:router.<locals>.resume_followups` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.followups:resume`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/handback` | `kx.crm.assignment.router:router.<locals>.hand_back` | `kx.crm.assignment.service:hand_back`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/messages` | `kx.crm.deals.actions_router:router.<locals>.staff_message` | `kx.crm.deals.service:get_deal`<br>`kx.crm.handover.service:reply` |
| POST | `/v1/deals/{deal_id}/notes` | `kx.crm.deals.router:router.<locals>.add_note` | `kx.crm._shared.access:check_edit`<br>`kx.crm._shared.journal:record`<br>`kx.crm.deals.service:get_deal` |
| POST | `/v1/deals/{deal_id}/offer` | `kx.crm.deals.router:router.<locals>.manager_offer` | `kx.crm.negotiation.service:manager_offer` |
| POST | `/v1/deals/{deal_id}/offer/decline` | `kx.crm.deals.router:router.<locals>.decline_offer` | `kx.crm.negotiation.service:decline_special_price` |
| POST | `/v1/deals/{deal_id}/opt-out` | `kx.crm.deals.actions_router:router.<locals>.opt_out` | `kx.crm._shared.access:check_edit`<br>`kx.crm.contacts.consent:record_opt_out`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/payments` | `kx.crm.deals.actions_router:router.<locals>.payment` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.orders.service:record_payment` |
| POST | `/v1/deals/{deal_id}/personal-contact-shared` | `kx.crm.deals.actions_router:router.<locals>.personal_contact_shared` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.service:personal_contact_shared`<br>`kx.crm.deals.views:deal_detail` |
| PUT | `/v1/deals/{deal_id}/quote-refresh` | `kx.crm.deals.router:router.<locals>.quote_refresh` | `kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail`<br>`kx.crm.quotes.expiry:set_auto_refresh` |
| GET | `/v1/deals/{deal_id}/quotes` | `kx.crm.deals.router:router.<locals>.deal_quotes` | `kx.crm._shared.access:check_view`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.views:versions_out` |
| POST | `/v1/deals/{deal_id}/quotes` | `kx.crm.deals.router:router.<locals>.request_quote` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.service:request_quote`<br>`kx.crm.quotes.service:warn_catalogue_gap` |
| GET | `/v1/deals/{deal_id}/quotes/form` | `kx.crm.deals.router:router.<locals>.quote_form` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.form:form_for` |
| POST | `/v1/deals/{deal_id}/quotes/manual` | `kx.crm.assignment.router:router.<locals>.manual_quote` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.repeats:newest_version`<br>`kx.crm.quotes.service:manual_quote`<br>`kx.crm.quotes.views:version_made` |
| POST | `/v1/deals/{deal_id}/quotes/manual/check` | `kx.crm.assignment.router:router.<locals>.check_manual_quote` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.form:check_manual` |
| POST | `/v1/deals/{deal_id}/quotes/revise` | `kx.crm.deals.router:router.<locals>.revise_quote` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.repeats:newest_version`<br>`kx.crm.quotes.service:revise_quote`<br>`kx.crm.quotes.views:version_made` |
| POST | `/v1/deals/{deal_id}/quotes/revise/check` | `kx.crm.deals.router:router.<locals>.check_revision` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.form:check_revision`<br>`kx.crm.quotes.form:seen_version` |
| POST | `/v1/deals/{deal_id}/reassign` | `kx.crm.assignment.router:router.<locals>.reassign` | `kx.crm.assignment.service:reassign`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/reopen` | `kx.crm.deals.actions_router:router.<locals>.reopen` | `kx.crm.deals.service:get_deal`<br>`kx.crm.deals.service:reopen`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/requirements` | `kx.crm.deals.router:router.<locals>.add_line` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.qualify:order_saved`<br>`kx.crm.deals.service:add_line`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.views:deal_detail`<br>`kx.crm.quotes.buyer_changes:order_facts` |
| DELETE | `/v1/deals/{deal_id}/requirements/{requirement_id}` | `kx.crm.trash.router:router.<locals>.delete_line` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.trash.service:delete`<br>`kx.crm.trash.service:order_followed` |
| PATCH | `/v1/deals/{deal_id}/requirements/{requirement_id}` | `kx.crm.deals.router:router.<locals>.edit_line` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.qualify:order_saved`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.service:patch_requirement`<br>`kx.crm.deals.service:plan_cartons`<br>`kx.crm.deals.views:deal_detail`<br>`kx.crm.quotes.buyer_changes:order_facts` |
| POST | `/v1/deals/{deal_id}/stage` | `kx.crm.deals.router:router.<locals>.move` | `kx.crm._shared.access:check_edit`<br>`kx.crm.assignment.service:settle_at_qualification`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.service:missing_for_basic`<br>`kx.crm.deals.service:move_stage`<br>`kx.crm.deals.service:try_qualify`<br>`kx.crm.deals.views:deal_detail` |
| POST | `/v1/deals/{deal_id}/takeover` | `kx.crm.assignment.router:router.<locals>.take_over` | `kx.crm.assignment.service:take_over`<br>`kx.crm.deals.views:deal_detail` |
| GET | `/v1/deals/{deal_id}/timeline` | `kx.crm.deals.router:router.<locals>.timeline` | `kx.crm._shared.access:check_view`<br>`kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.service:get_deal` |
| GET | `/v1/deals/{deal_id}/winback` | `kx.crm.deals.actions_router:router.<locals>.winback_message` | `kx.crm._shared.access:check_view`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.deals.winback:open_task`<br>`kx.crm.deals.winback:status_of` |
| POST | `/v1/deals/{deal_id}/winback` | `kx.crm.deals.actions_router:router.<locals>.winback_decide` | `kx.crm.deals.service:get_deal`<br>`kx.crm.deals.winback:send`<br>`kx.crm.deals.winback:skip`<br>`kx.crm.deals.winback:status_of` |
| POST | `/v1/deals/{deal_id}/won` | `kx.crm.deals.actions_router:router.<locals>.won` | `kx.crm._shared.access:check_edit`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.orders.service:mark_won`<br>`kx.crm.orders.service:record_payment` |
| GET | `/v1/deleted` | `kx.crm.trash.router:router.<locals>.list_deleted` | `kx.crm.trash.service:deleted_items` |
| GET | `/v1/deleted/{kind}/{row_id}` | `kx.crm.trash.router:router.<locals>.deleted_detail` | `kx.crm.trash.service:deleted_item`<br>`kx.crm.trash.service:history` |
| GET | `/v1/deleted/{kind}/{row_id}/history` | `kx.crm.trash.router:router.<locals>.deleted_history` | `kx.crm.trash.service:history` |
| POST | `/v1/deleted/{kind}/{row_id}/restore` | `kx.crm.trash.router:router.<locals>.restore` | `kx.crm.trash.service:restore_item` |
| GET | `/v1/exports/{entity}` | `kx.crm.reports.router:router.<locals>.export` | `kx.crm.deals.views:visible_to`<br>`kx.crm.deals.visitors:buyer_of_deal`<br>`kx.crm.deals.visitors:only_repeats` |
| GET | `/v1/feature-flags` | `kx.crm.admin.router:router.<locals>.list_flags` | - |
| PUT | `/v1/feature-flags/{key}` | `kx.crm.admin.router:router.<locals>.put_flag` | - |
| GET | `/v1/fx-rates` | `kx.crm.records.router:router.<locals>.fx_rates` | - |
| POST | `/v1/fx-rates` | `kx.crm.records.router:router.<locals>.fx_override` | `kx.crm._shared.journal:record` |
| GET | `/v1/inbox` | `kx.crm.screens.router:router.<locals>.my_inbox` | `kx.crm.deals.identity:buyers_by_deal`<br>`kx.crm.inbox.service:inbox_for` |
| GET | `/v1/materials/freshness` | `kx.crm.admin.router:router.<locals>.freshness` | `kx.crm.pricing.proposals:material_freshness` |
| GET | `/v1/notifications` | `kx.crm.notifications.router:router.<locals>.notifications` | `kx.crm.notifications.service:list_for` |
| POST | `/v1/notifications/read` | `kx.crm.notifications.router:router.<locals>.read` | `kx.crm.notifications.service:mark_read` |
| GET | `/v1/orders` | `kx.crm.records.router:router.<locals>.orders` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of`<br>`kx.crm.deals.views:visible_to` |
| GET | `/v1/price-list/export` | `kx.crm.screens.router:router.<locals>.export_price_list` | `kx.crm.pricing.price_list_service:export_xlsx` |
| GET | `/v1/price-list/history` | `kx.crm.screens.router:router.<locals>.price_list_history` | - |
| POST | `/v1/price-list/import` | `kx.crm.screens.router:router.<locals>.import_price_list` | `kx.crm.pricing.price_list_service:import_xlsx`<br>`kx.crm.pricing.price_list_service:prepare_import`<br>`kx.crm.pricing.price_list_service:save_import`<br>`kx.crm.quotes.expiry:outdated_quotes` |
| GET | `/v1/price-proposals` | `kx.crm.admin.router:router.<locals>.proposals` | `kx.crm._shared.pagination:keyset`<br>`kx.crm._shared.pagination:page_of` |
| POST | `/v1/price-proposals/{rate_id}/approve` | `kx.crm.admin.router:router.<locals>.approve` | `kx.crm.pricing.proposals:approve_rate` |
| POST | `/v1/price-proposals/{rate_id}/reject` | `kx.crm.admin.router:router.<locals>.reject` | `kx.crm.pricing.proposals:reject_rate` |
| DELETE | `/v1/price-tiers/{tier_id}` | `kx.crm.screens.router:router.<locals>.remove_tier` | `kx.crm.pricing.price_list_service:delete_tier` |
| PATCH | `/v1/price-tiers/{tier_id}` | `kx.crm.screens.router:router.<locals>.edit_tier` | `kx.crm.pricing.price_list_service:update_tier`<br>`kx.crm.pricing.price_list_service:warnings_for` |
| GET | `/v1/products` | `kx.crm.records.router:router.<locals>.products` | `kx.crm.catalogue.website_gaps:website_gaps`<br>`kx.crm.pricing.service:current_tiers_many` |
| POST | `/v1/products` | `kx.crm.records.router:router.<locals>.add_product` | `kx.crm.catalogue.workbook:add_product` |
| GET | `/v1/products/unpriced` | `kx.crm.records.router:router.<locals>.unpriced` | `kx.crm.pricing.service:current_tiers_many` |
| DELETE | `/v1/products/{product_id}` | `kx.crm.trash.router:router.<locals>.delete_product` | `kx.crm.trash.service:delete` |
| GET | `/v1/products/{product_id}` | `kx.crm.records.router:router.<locals>.product` | `kx.crm.catalogue.website_gaps:website_gaps`<br>`kx.crm.pricing.service:current_tiers_many` |
| PATCH | `/v1/products/{product_id}` | `kx.crm.records.router:router.<locals>.edit_product` | `kx.crm._shared.journal:record` |
| GET | `/v1/products/{product_id}/history` | `kx.crm.screens.router:router.<locals>.product_history` | - |
| GET | `/v1/products/{product_id}/price-tiers` | `kx.crm.screens.router:router.<locals>.tiers` | `kx.crm.pricing.price_list_service:tiers_for`<br>`kx.crm.pricing.price_list_service:warnings_for` |
| POST | `/v1/products/{product_id}/price-tiers` | `kx.crm.screens.router:router.<locals>.add_tier` | `kx.crm.pricing.price_list_service:add_tier`<br>`kx.crm.pricing.price_list_service:warnings_for` |
| POST | `/v1/public/enquiries` | `kx.agents.website.router:build_router.<locals>.enquiry` | `kx.agents.website.enquiry:to_enquiry` |
| POST | `/v1/public/sessions` | `kx.agents.website.router:build_router.<locals>.start` | `kx.agents.roles.language:normalise_language` |
| POST | `/v1/public/sessions/{session_id}/contact` | `kx.agents.website.router:build_router.<locals>.contact` | - |
| POST | `/v1/public/sessions/{session_id}/events` | `kx.agents.website.router:build_router.<locals>.event` | - |
| POST | `/v1/public/sessions/{session_id}/identify` | `kx.agents.website.router:build_router.<locals>.identify` | - |
| POST | `/v1/public/sessions/{session_id}/messages` | `kx.agents.website.router:build_router.<locals>.message` | - |
| POST | `/v1/public/sessions/{session_id}/renew` | `kx.agents.website.router:build_router.<locals>.renew` | - |
| POST | `/v1/public/sessions/{session_id}/voice` | `kx.agents.website.router:build_router.<locals>.voice` | - |
| GET | `/v1/public/unsubscribe` | `kx.automation.optout.router:build_router.<locals>.unsubscribe_page` | - |
| POST | `/v1/public/unsubscribe` | `kx.automation.optout.router:build_router.<locals>.unsubscribe` | `kx.automation.optout.service:apply_stop` |
| GET | `/v1/push/public-key` | `kx.crm.notifications.router:router.<locals>.public_key` | - |
| POST | `/v1/push/subscriptions` | `kx.crm.notifications.router:router.<locals>.subscribe` | `kx.crm.notifications.service:subscribe` |
| POST | `/v1/push/subscriptions/remove` | `kx.crm.notifications.router:router.<locals>.unsubscribe` | `kx.crm.notifications.service:unsubscribe` |
| GET | `/v1/quote-versions/{version_id}` | `kx.crm.quotes.router:router.<locals>.get_version` | `kx.crm._shared.access:check_view`<br>`kx.crm.deals.service:get_deal`<br>`kx.crm.quotes.views:versions_out` |
| GET | `/v1/quote-versions/{version_id}/costs` | `kx.crm.quotes.router:router.<locals>.get_costs` | `kx.crm.quotes.service:costs_of` |
| GET | `/v1/quote-versions/{version_id}/pdf` | `kx.crm.quotes.router:router.<locals>.get_pdf` | `kx.crm._shared.access:check_view`<br>`kx.crm.deals.service:get_deal` |
| GET | `/v1/quotes/outdated` | `kx.crm.quotes.router:router.<locals>.outdated` | `kx.crm.quotes.expiry:outdated_quotes` |
| POST | `/v1/quotes/outdated/reprice` | `kx.crm.quotes.router:router.<locals>.reprice` | `kx.crm.quotes.expiry:reprice_outdated` |
| GET | `/v1/settings` | `kx.crm.admin.router:router.<locals>.list_settings` | - |
| PUT | `/v1/settings/{key}` | `kx.crm.admin.router:router.<locals>.put_setting` | - |
| GET | `/v1/stock` | `kx.crm.screens.router:router.<locals>.stock` | - |
| PUT | `/v1/stock` | `kx.crm.screens.router:router.<locals>.set_stock` | `kx.crm.orders.service:set_stock` |
| GET | `/v1/stock/{stock_id}/history` | `kx.crm.screens.router:router.<locals>.stock_history` | - |
| POST | `/v1/tasks/done` | `kx.crm.screens.router:router.<locals>.tasks_done` | `kx.crm.inbox.tasks:mark_done` |
| DELETE | `/v1/tasks/{task_id}` | `kx.crm.trash.router:router.<locals>.delete_task` | `kx.crm.trash.service:delete` |
| POST | `/v1/tasks/{task_id}/done` | `kx.crm.screens.router:router.<locals>.task_done` | `kx.crm.inbox.tasks:mark_done` |
| GET | `/v1/texts` | `kx.crm.texts.router:router.<locals>.list_texts` | `kx.crm.texts.service:as_dict`<br>`kx.crm.texts.service:list_texts`<br>`kx.crm.texts.titles:title` |
| POST | `/v1/texts/translate-missing` | `kx.crm.texts.router:router.<locals>.translate_missing` | `kx.crm.texts.service:request_missing_translations` |
| PUT | `/v1/texts/{key}` | `kx.crm.texts.router:router.<locals>.edit` | `kx.crm.texts.service:as_dict`<br>`kx.crm.texts.service:update_english`<br>`kx.crm.texts.titles:title` |
| GET | `/v1/texts/{key}/history` | `kx.crm.texts.router:router.<locals>.history` | `kx.crm.texts.service:history` |
| POST | `/v1/texts/{key}/reset` | `kx.crm.texts.router:router.<locals>.reset` | `kx.crm.texts.service:as_dict`<br>`kx.crm.texts.service:reset`<br>`kx.crm.texts.titles:title` |
| GET | `/v1/users` | `kx.crm.auth.users_router:router.<locals>.list_users` | - |
| POST | `/v1/users` | `kx.crm.auth.users_router:router.<locals>.create` | `kx.crm._shared.contact_details:normalised`<br>`kx.crm.auth.service:create_user` |
| GET | `/v1/users/backups` | `kx.crm.auth.users_router:router.<locals>.backups` | - |
| DELETE | `/v1/users/{user_id}` | `kx.crm.trash.router:router.<locals>.delete_user` | `kx.crm.trash.service:delete` |
| PATCH | `/v1/users/{user_id}` | `kx.crm.auth.users_router:router.<locals>.patch` | `kx.crm._shared.contact_details:normalised`<br>`kx.crm._shared.journal:record` |
| PUT | `/v1/users/{user_id}/availability` | `kx.crm.admin.router:router.<locals>.availability` | `kx.crm.assignment.service:set_availability` |
| GET | `/v1/users/{user_id}/lockouts` | `kx.crm.auth.users_router:router.<locals>.lockouts` | `kx.crm.auth.service:pc_lockouts` |
| POST | `/v1/users/{user_id}/one-time-password` | `kx.crm.auth.users_router:router.<locals>.reissue_password` | `kx.crm.auth.service:reissue_password` |
| POST | `/v1/users/{user_id}/reset-mfa` | `kx.crm.auth.users_router:router.<locals>.reset_mfa` | `kx.crm.auth.service:reset_mfa` |
| POST | `/v1/users/{user_id}/unlock` | `kx.crm.auth.users_router:router.<locals>.unlock` | `kx.crm.auth.service:unlock` |
| POST | `/webhooks/telegram` | `kx.automation.webhooks.router:_telegram_routes.<locals>.telegram_events` | `kx.automation.inbound.service:record_telegram`<br>`kx.automation.telegram.channel:parse_update`<br>`kx.automation.telegram.channel:verify_secret` |
| POST | `/webhooks/telnyx/gather/{attempt_id}` | `kx.automation.webhooks.router:_telnyx_routes.<locals>.telnyx_gather` | `kx.automation.calls.channel:gather_reply_texml`<br>`kx.automation.calls.channel:verify_signature` |
| POST | `/webhooks/telnyx/status/{attempt_id}` | `kx.automation.webhooks.router:_telnyx_routes.<locals>.telnyx_status` | `kx.automation.calls.channel:verify_signature` |
| GET | `/webhooks/whatsapp` | `kx.automation.webhooks.router:_whatsapp_routes.<locals>.whatsapp_verify` | `kx.automation.whatsapp.channel:verify_challenge` |
| POST | `/webhooks/whatsapp` | `kx.automation.webhooks.router:_whatsapp_routes.<locals>.whatsapp_events` | `kx.automation.inbound.service:record_whatsapp`<br>`kx.automation.whatsapp.channel:parse_webhook`<br>`kx.automation.whatsapp.channel:verify_signature` |

## Background jobs (task table)

| Task | Handler | Calls |
| --- | --- | --- |
| `agents.handle_event` | `arifaa_pack.container:_wire_events.<locals>.agents_event` | `kx.agents.handlers:AgentHandlers.last_resort` |
| `app.cms_erp_packings` | `arifaa_pack.container:cms_erp_packings` | `kx.cms.content.drafts:save_erp_packings` |
| `app.cms_product_draft` | `arifaa_pack.container:cms_product_draft` | `kx.cms.content.drafts:save_product_draft` |
| `app.cms_revalidate` | `arifaa_pack.container:cms_revalidate` | - |
| `app.translate_text` | `arifaa_pack.texts_sync:translate_text` | `kx.crm.texts.service:load_edits`<br>`kx.crm.texts.service:save_translation` |
| `automation.alert_negotiation_paused` | `kx.automation.jobs:register_jobs.<locals>.pause_alert` | - |
| `automation.deliver_outbound` | `kx.automation.jobs:register_jobs.<locals>.deliver` | - |
| `automation.handle_event` | `kx.automation.jobs:register_jobs.<locals>.event` | - |
| `automation.ingest_inbound_email` | `kx.automation.jobs:register_jobs.<locals>.email` | `kx.automation.email.channel:parse_inbound`<br>`kx.automation.email.feedback:parse_feedback`<br>`kx.automation.inbound.service:record_email`<br>`kx.automation.inbound.service:record_mail_event` |
| `automation.ingest_whatsapp_media` | `kx.automation.jobs:register_jobs.<locals>.media` | `kx.automation.inbound.service:attach_media`<br>`kx.automation.inbound.service:attach_transcript`<br>`kx.automation.inbound.service:media_id_of` |
| `automation.optout_no_answer` | `kx.automation.jobs:register_jobs.<locals>.optout_check` | `kx.automation.handlers:stop_after_no_answer` |
| `automation.quote_delivery_check` | `kx.automation.jobs:register_jobs.<locals>.quote_check` | - |
| `automation.run_approval_ladder` | `kx.automation.jobs:register_jobs.<locals>.ladder` | - |
| `automation.send_followup` | `kx.automation.jobs:register_jobs.<locals>.followup` | - |
| `crm.handle_event` | `arifaa_pack.container:_wire_events.<locals>.crm_event` | `kx.crm.jobs:dispatch` |

## Beat entries

| Entry | Schedule | Body | Calls |
| --- | --- | --- | --- |
| `app.heartbeat` | 0:00:30 | `arifaa_pack.container:_periodic.<locals>.beat_heartbeat` | `arifaa_pack.telemetry:heartbeat` |
| `app.retention` | <crontab: 11 23 * * * (m/h/dM/MY/d)> | `arifaa_pack.container:_periodic.<locals>.retention_plumbing` | `kx.agents.retention:run_retention`<br>`kx.automation.retention:plumbing_rules`<br>`kx.cms.retention:plumbing_rules`<br>`kx.crm.retention.service:plumbing_rules` |
| `automation.mail_poll` | 0:00:10 | `kx.automation.jobs:periodic_jobs.<locals>.mail_poll` | `kx.automation.email.stalwart:raw_key` |
| `automation.price_scrapes` | <crontab: 0 2 * * * (m/h/dM/MY/d)> | `kx.automation.jobs:periodic_jobs.<locals>.scrapes` | - |
| `automation.requeue_outbound` | <crontab: */5 * * * * (m/h/dM/MY/d)> | `kx.automation.jobs:periodic_jobs.<locals>.requeue` | `kx.automation._shared.outbox:emit`<br>`kx.automation._shared.outbox:status_kind` |
| `crm.approval_sweep` | <crontab: */5 * * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.sweep` | `kx.crm.approvals.service:sweep_overdue`<br>`kx.crm.change_requests.service:sweep_escalations`<br>`kx.crm.deals.reminders:announce_due` |
| `crm.closing_reminders` | <crontab: 9 4 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.closing_` | `kx.crm.deals.closing:remind_closing` |
| `crm.fx_rates` | <crontab: 5 2 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.fx_rates` | `kx.crm.pricing.fx:update_rates`<br>`kx.crm.pricing.fx:wanted` |
| `crm.lost_proposals` | <crontab: 7 4 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.lost` | `kx.crm.deals.empty_deals:close_empty`<br>`kx.crm.deals.lost_proposals:propose_lost` |
| `crm.price_staleness` | <crontab: 23 5 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.staleness` | `kx.crm.pricing.proposals:emit_stale`<br>`kx.crm.quotes.expiry:expire_quotes` |
| `crm.retention` | <crontab: 41 23 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.retention_` | `kx.crm.retention.service:run_retention` |
| `crm.scheduled_reports` | <crontab: */15 * * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.reports` | `kx.crm.reports.scheduled:send_due` |
| `crm.website_gaps` | <crontab: 17 4 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.website_gaps_` | `kx.crm.catalogue.website_gaps:tell_new_gaps` |
| `crm.winback` | <crontab: 13 5 * * * (m/h/dM/MY/d)> | `kx.crm.jobs:periodic_jobs.<locals>.winback_` | `kx.crm.deals.winback:propose` |
| `jobs.dispatch_due` | 0:00:30 | `arifaa_pack.container:_periodic.<locals>.dispatch_due` | - |
| `relay.agents` | 0:00:02 | `arifaa_pack.container:_periodic.<locals>.relay_agents` | - |
| `relay.automation` | 0:00:02 | `kx.automation.jobs:periodic_jobs.<locals>.relay` | - |
| `relay.cms` | 0:00:02 | `arifaa_pack.container:_periodic.<locals>.relay_cms` | - |
| `relay.crm` | 0:00:02 | `kx.crm.jobs:periodic_jobs.<locals>.relay` | - |

<!-- END GENERATED -->
