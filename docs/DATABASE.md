# Database design (D48)

PostgreSQL 18 + pgvector on the dedicated server, PgBouncer in front, WAL-G backups to the file store (#360: the server's own MinIO in v1, Cloudflare R2 before v2). The design has one aim: **the data can grow for years on one server, and any part can move to its own server later by changing one setting.**

## 1. Logical databases

One PostgreSQL cluster holds one **logical database per area**. Each has its own owner role, its own DSN in the app's settings and its own Alembic history. Packages never join across databases; they reference each other's rows with `*_ref uuid` columns and talk through events.

| Logical DB (name on the server) | Owner role | Used by | Tier | Grows by |
| --- | --- | --- | --- | --- |
| `pack_crm` | `pack_crm_app` (+ `pack_reporting_ro`) | `kx.crm` | Business | slowly: deals, quotes, audit (≈ 1 row per state change) |
| `pack_cms` | `pack_cms_app` | `kx.cms` (D54): documents, versions, media, outbox, audit | Business | slowly: one version per save or publish |
| `pack_automation` | `pack_automation_app` | `kx.automation` | Interactions | every message in or out, every job |
| `pack_agents` | `pack_agents_app` | `kx.agents` | Interactions | every buyer turn, every AI run and tool call, website sessions |
| `pack_phoenix` (separate container) | `pack_phoenix_app` | Arize Phoenix | Telemetry | every model call (≈ 4 KB) |
| SigNoz ClickHouse (own store) | — | SigNoz | Telemetry | logs, metrics, traces |

The `pack_` prefix is the company code (`KX_COMPANY_CODE`). A second project on the same server gets `auto_crm`, `auto_agents` … in the same cluster without any clash (`docs/MULTI_PROJECT.md`).

**Website visitor data** (sessions, chats, voice turns) lives in `pack_agents`; channel messages (WhatsApp, email) in `pack_automation`. Together they are the **Interactions tier**, the part that grows with buyer traffic and can move first to its own server. The CRM (the business record) stays small and safe in the **Business tier**.

## 2. Tiers and what happens to old rows

| Tier | Databases | Kept | How it stays small |
| --- | --- | --- | --- |
| **Business** | `crm`, `cms` | forever, except the §22 retention rules (lost leads anonymised after 12 months, won customers 5 years, consent log life + 5 years). **Decided 1 Dec (#73, #106): those rules are switched off for now and the consent log is kept permanently** | §22 jobs; `crm.audit_events` is append-only by trigger and never partitioned |
| **Interactions** | `agents`, `automation` | conversation data per §22 (open leads 24 months, call audio 90 days); plumbing 30 days. **Decided 1 Dec (#73, #106): nothing is deleted or anonymised for now and no audio is stored; see below** | monthly partitions on append-only logs, nightly batched prune, archive to the file store before delete |
| **Telemetry** | Phoenix, SigNoz | 30–90 days (Phoenix), 15–30 days (SigNoz) | set in each tool; never mixed with business data |

### Partitioned by month

Only append-only logs with no uniqueness across rows (a primary key or unique index on a partitioned table must contain the partition key):

| Table | Partition key | Primary key | Kept hot | Then |
| --- | --- | --- | --- | --- |
| `agents.tool_calls` | `at` | `(id, at)` | 6 months (`KX_RETENTION__PARTITION_HOT_MONTHS`) | archived to the file store, partition dropped (decided 1 Dec, #73: kept instead, WP-D15) |
| `agents.guard_events` | `at` | `(id, at)` | 6 months | archived, dropped (decided 1 Dec, #73: kept instead) |

Partitions are created two months ahead plus a `default` partition, by the nightly `retention` job (Python; no pg_partman needed).

### Pruned nightly (batched, 5,000 rows a batch)

| Table | Deleted when | Why not partitioned |
| --- | --- | --- |
| `automation.scheduled_jobs` | done / cancelled > 30 days; failed > 90 days | pending `dedup_key` must stay unique |
| `crm/automation/agents.outbox_events` | published > 30 days | identity sequence + relay index |
| `crm/automation/agents.inbox_events` | handled > 30 days | PK `(event_id, handler)` dedupes redeliveries |
| `automation.webhook_receipts` | > 30 days (Meta retries ≈ 7 days) | PK `(provider, external_id)` dedupes |
| `crm.idempotency_keys` | > 30 days | PK on the key |
| `agents.agent_runs` | > 13 months (`KX_RETENTION__AGENT_RUNS_MONTHS`), archived first | unique `(trigger_event_id, graph)` is the run's idempotency key |

Not pruned by this job: `automation.inbound_messages` / `outbound_messages` (their unique keys enforce exactly-once sending; they follow the §22 anonymise rules, switched off for now: #73, WP-D15), and everything in the Business tier.

Values in the code (WP-D15, 2 Dec, #73): `KX_RETENTION__PLUMBING_DAYS=0`, `KX_RETENTION__FAILED_JOB_DAYS=0`, `KX_RETENTION__AGENT_RUNS_MONTHS=0`, `KX_RETENTION__PARTITION_HOT_MONTHS=0`, `KX_RETENTION__ARCHIVE=false`: 0 = keep for ever (a day value is 0 or at least 7). The rules in the tables above are what each value would do once switched on.

**Decided 1 Dec (Hamthan, OPEN #73, #106): delete nothing for now.** The plumbing rows, failed jobs, AI run logs and
conversations above are kept: the defaults are "keep" (WP-D15, 2 Dec; the rules stay, ready to switch on later,
e.g. 5 years), and the `cms` outbox / inbox have their rules too (#108). No audio is kept: voice is stored as text
(`agents.turns`), and a buyer's WhatsApp voice note is transcribed through the stt field (Deepgram, then our
faster-whisper server) and arrives as a text message marked as a voice note; only when every speech vendor fails is
the audio stored as before, for a person to listen to. The CRM setting `retention.audio_days` is gone (crm_0027).
Every `cms.versions` row is kept (#93). **Confirmed 1 Dec: nothing is deleted or anonymised at all for now**, so
the §22 business rules (open-lead conversations 24 months, won customers 5 years, lost leads anonymised after 12
months, run nightly by `kx/crm/retention/service.py` `run_retention`) are switched off too: crm_0027 sets them to
0 (= never), and a buyer's own deletion request (#124) is the one thing that still deletes. The AI-run partitions
are kept, not archived and dropped.

**Built 16 Dec (decided 16 Dec, #303, step 10; crm_0036):** a deletion request, confirmed once by the buyer, hides
the buyer's data at once (the manager can restore it for 30 days, in case of a mistake) and a job erases it for good
after 30 days; invoice numbers and amounts stay (VAT law), and `crm.audit_events` stays write-once with its full
before / after values (#157).

### Archive

Before a partition is dropped or old runs are deleted, the rows are written to the file store (MinIO in v1, R2 later) as gzipped CSV (`COPY … TO STDOUT`) with a JSON manifest (row count, columns, sha256):

```
archive/<company>/<db>/<table>/<yyyy-mm>.csv.gz
archive/<company>/<db>/<table>/<yyyy-mm>.json
```

Restore: create the table shape, `COPY … FROM STDIN` the file. This keeps the hot database small without losing history; the files can also be loaded into an analytics store later.

## 3. Connections: PgBouncer

| Setting | Value | Why |
| --- | --- | --- |
| PgBouncer mode | `transaction` | many short transactions from api / workers / voice |
| `default_pool_size` / `max_db_connections` | 20 / 40 per database | 4 app DBs (crm, automation, agents, cms) × 40 + admin < 200 |
| Postgres `max_connections` | 200 | the bench measured 106 at the old defaults |
| App pools (`KX_DB_POOL_SIZE` / `KX_DB_MAX_OVERFLOW`) | 5 / 5 | per process, per database |
| Celery worker concurrency (`KX_APP_WORKER_CONCURRENCY`) | 3 (`worker`, queue `kx`); 10 threads (`worker-ai`, queue `kx.ai`, `KX_AI_WORKER_THREADS`) | same reply times as 10, 1.7 GB less RAM (bench); model turns wait on the API, so threads |
| LangGraph checkpointer pool | max 3 | it opens its own psycopg pool |

With `KX_DB_PGBOUNCER=true` the app turns off server-side prepared statement caches (asyncpg `statement_cache_size=0`, psycopg `prepare_threshold=None`) and does not send `search_path` / `statement_timeout` at connect time; those are set per role (`ALTER ROLE … SET`) by `db_bootstrap.sh`. Migrations (`kx migrate`) connect **directly** to Postgres (port 5432) through `KX_MIGRATE_<DB>_DSN`. Advisory locks in the code are transaction-level, so they work through PgBouncer.

## 4. Backups and restore

- **WAL-G** ships every WAL segment to the backup bucket (#360: MinIO on the same server in v1, so not off-site; R2 before v2) continuously and takes a full base backup nightly; 7 full backups kept. Point-in-time restore to any second in that window.
- **Monthly restore test** on a scratch container (runbook `infra/server/runbooks/restore.md`).
- RAID 1 protects against one disk failing; it is **not** a backup.
- Phoenix and SigNoz are not backed up (telemetry; re-creatable).

## 5. Growth and when to split

Measured growth (bench R1 × planned usage, + 30 % indexes / WAL): ≈ 0.3 / 1.4 / 4.7 GB a month at Light / Normal / Heavy for app databases + traces; Heavy first year ≈ 56 GB. With pruning and partitions the hot app data would stay well under that; since #73 (1 Dec) nothing is pruned for now, so the figures above are the growth to plan for.

Move a database to its own server when **any** of these holds for a month: the Interactions tier passes 200 GB, p95 query time on `/v1/public/*` passes 300 ms, or CPU on the server passes 60 % at peak. Steps (no code change):

1. Start Postgres on the new server, restore that database from WAL-G (or `pg_dump`/`pg_restore` for one DB), let it catch up with logical replication.
2. Stop the writers (Coolify), switch `KX_<DB>_DSN` and `KX_MIGRATE_<DB>_DSN` to the new host, redeploy.
3. Drop the old copy after a week.

Order to move: `agents` + `automation` (Interactions) first, then Phoenix, then `crm` only if ever needed. Reporting load can later go to a read replica of `crm` (`pack_reporting_ro`).

## 6. Rules for new tables

- A new append-only log table: add it to the partition list or the prune list in the owning package's retention job, in the same change.
- Unique keys that enforce exactly-once behaviour (send grants, idempotency keys, dedup keys) must not be partitioned by time.
- A new `crm` table is **not** readable by the reporting role until a migration grants it (D5, `crm_0013`). In the
  same change: add the table to one of the ALLOW / LIMITED / DENY lists in `crm_0013` (the test reads them) and, if
  allowed, `GRANT SELECT` (or a column list) to `<prefix>reporting_ro` in your new migration. Never grant
  credentials, cost, markup, minimum prices or ladder steps. `tests/db/test_reporting_grants.py` fails while a
  table is unclassified.
- Every foreign key column gets an index (the missing `tool_calls(run_id)` index is added by `agents_0004`).
- Vectors: `agents.kb_chunks.embedding vector(1024)` with HNSW cosine; every chunk stores its `embedding_model`, and search only reads chunks of the configured model.

## 7. Indexes added after the v1 baseline (19 Nov, maintainability review I2–I7)

All built or dropped `CONCURRENTLY`, outside the migration transaction (Alembic `autocommit_block()`), so writes
never wait; forward-only; `tests/db/test_migrations_v1.py` re-runs each statement to prove it is idempotent.

| Revision | Index | Serves |
| --- | --- | --- |
| `crm_0016` | `audit_events (action, at DESC)` | price-list history and the dashboard's action counts (audit is append-only, never partitioned) |
| `crm_0016` | two partial expression indexes on `audit_events` (price-tier rows, `product_id` after / before) | a product's price history |
| `crm_0016` | `approvals (assigned_user_id)` for open approvals | the salesperson's inbox, on every load |
| `crm_0016` | `deals (updated_at DESC, id DESC)` | the unfiltered deals board (keyset pages) |
| `crm_0016` | `timeline_events (deal_id, id DESC)` | the deal page timeline (keyset by id) |
| `automation_0010` | `outbound_messages (provider_message_id)` where not null | every WhatsApp / e-mail status webhook finds its message |
| `agents_0005` | **dropped** `agent_runs_started_idx` | duplicated the baseline `agent_runs_day_idx`: every AI run wrote two identical indexes |

Under load the AI worker's thread pool holds its own connection pool per thread: the live load test saw up to 89
PostgreSQL connections at 50 users (34 before). Size PgBouncer's `max_db_connections` for it (§3).

## Website AI, CMS and ERP tables (19–20 Nov)

| Table | Database | What | Growth and retention |
| --- | --- | --- | --- |
| `cms.documents`, `cms.versions` | cms | one document per page, product, family …; every saved draft and publish is a version (`data` per locale) | slow; versions are kept so an editor can restore any; every version is kept for now (decided 1 Dec, #93) |
| `cms.media_assets` | cms | object keys in the file store (content-addressed), alt text EN / AR | slow |
| `cms.outbox_events`, `cms.inbox_events`, `cms.audit_log` | cms | publish events (relayed by `relay.cms`), who changed what | audit kept; the nightly job does not prune the cms outbox / inbox yet (only crm, automation, agents) |
| `cms.state` | cms | one row; its `revision` grows on every publish (the site map's cache key) | one row |
| `crm.website_products` (crm_0018) | crm | the website products the CMS published (id, ref, family, range, `match_words`): what ERP items are linked to | 78 rows today |
| `crm.products` ERP columns (crm_0018) | crm | `sellable`, `erp_category`, `erp_description`, `erp_packing`, `brand`; `cms_product_id` links a variant to its website product | one row per ERP item (every category kept) |
| `agents.visitors` (agents_0006, 0007, 0010) | agents | `site_context`, `engaged_at`, `proactive_count`, `last_proactive_at`, `recording_notice_at`, `nudge_kinds`, `last_turn_at`, `voice_until`, `pending_contact` (WP-H7: the email / number the assistant asked the visitor to confirm, and the values already asked about this visit) | one row per website visit; `expires_at` 90 days (existing rule) |

**Added by the 1 Dec decisions (built 2 Dec, WP-D1 … WP-D16; one CRM / automation revision per WP, `docs/V1_CHANGE_PLAN.md`; corrected 16 Dec: this said "not built yet"):**

| Change | Database | What | WP |
| --- | --- | --- | --- |
| ERP cost table | crm | the ERP cost per item, readable by the manager and the MD only; never in AI or buyer payloads (#112) | WP-D12 |
| `products.erp_part_no`, `products.link_warning` | crm | the ERP PartNo (#80); a warning on an interim website link to confirm with Arifa (#110) | WP-D12 |
| `crm.notifications`, push subscriptions | crm | in-app staff notifications and Web Push (VAPID) subscriptions (#2) | WP-D9 |
| `deals.auto_refresh_quote`, `deals.qualification` | crm | the per-deal "keep refreshing this quote" switch (#100); the qualification level `basic` / `full` (#103) | WP-D3, WP-D6 |
| open requests and taken-over channels | crm | replace the single `ai_enabled` flag: a deal-wide open request and the channels taken over, with the time the buyer last wrote (#113) | WP-D4 |
| the contact's Telegram chat id; a `telegram` suppression scope | crm | Telegram as a buyer channel; a stop limited to one channel (#116, #118) | WP-D16, WP-D11 |
| the salesperson's preferred alert channel | crm | WhatsApp or email, for the 30-minute below-minimum reminder (#101) | WP-D4 |
| retention settings | crm, automation, agents, cms | "keep" values; the §22 rules switched off (#73, #106, #108) | done 2 Dec (WP-D15, crm_0027) |

**Planned by the 15–16 Dec decisions (one revision per database per WP, `docs/V1_CHANGE_PLAN.md` "16 Dec build
plan", OPEN_QUESTIONS part 3; a row says when it is built).** Built on 15 Dec: `agents.visitors.pending_contact`
(agents_0010, above).

| Change | Database | What | WP |
| --- | --- | --- | --- |
| the stage list without PAYMENT | crm | `deals.stage` check constraint and the stage history lose `PAYMENT`; deals in PAYMENT move back to READY_TO_CLOSE (#321); payments are recorded on READY_TO_CLOSE and WON deals, dated `paid_on` (#193) | WP-H9, built 16 Dec (crm_0033) |
| delivery terms, freight line | crm | a delivery-terms field on the requirement (collect or delivery); a freight line type on the quotation, added by the salesperson (#322) | WP-H9: `deal_requirements.delivery_terms` built 16 Dec (crm_0032); the freight line with the quotes step (WP-H12) |
| the contact's confirmation time | crm | `contacts.confirmed_at` (when the buyer confirmed their details in the chat, ✓✓, #179) and `contacts.contact_check` (short hashes of the details shown and confirmed, never the values) | WP-H8, built 16 Dec (crm_0034) |
| expired contact details | crm | `contact_expired_details`: a phone, email or Telegram id taken off a buyer by staff (a correction, or "these details now belong to a new buyer"), with the note and who did it (#216, #297); denied to the reporting role; values cleared when the buyer is anonymised | WP-H8, built 16 Dec (crm_0034); grows only with staff corrections |
| the visitor's browser key | agents | only the hash of the website widget's 90-day key, on the visit (`agents.visitors.visitor_key_hash`, agents_0011); a new visit from that browser is a returning visitor, and its first message sends the earlier visits' deals to the CRM for the "probably <buyer>" note (#182) | WP-H8 / WP-H9, built 16 Dec (agents_0011; the note needs no table) |
| consent in the buyer's words | crm | the buyer's own words, the channel and the time as the opt-in proof instead of a tick (#177; `crm.consents` already has `wording`, `captured_via`, `at`) | WP-H8, built 16 Dec (no revision needed) |
| units per carton | crm | `units_per_carton` on the product (workbook and product screen); carton fields on a deal line (#284) | WP-H12 |
| the ERP Category column | crm | the ERP file's optional Category column on each item, with a warning listing the rows without one (#283); `products.erp_category` exists since crm_0018 but the import does not fill it today | WP-H12 |
| one-time password expiry | crm | a one-time password works 24 hours and can be re-issued (#280) | WP-H12 |
| sign-in lock-out settings | crm | the lock-out numbers move from `KX_AUTH__*` to `crm.settings`, changeable by the manager, MD or admin (#274, #277) | WP-H12 |
| the four retired feature flags | crm | a revision deletes the rows `price_scraping`, `news_digest`, `indicative_price_range`, `ai_outbound_calls_uae` (#142, #264) | WP-H12 |
| English translations | agents | one English translation per non-English buyer message and AI reply, stored once (#323) | WP-H12 |

**Added 26–27 Dec (OPEN_QUESTIONS #362–#383):**

| Change | Database | What | Revision |
| --- | --- | --- | --- |
| `pieces_per_unit` on price tiers, quote lines and deal lines | crm | what the row's quantity and price count: units of this many pieces, 1 = pieces or kg (#362). A quote issued before keeps 1 | crm_0047 |
| `contact_telegram_chats` | crm | the buyer's other phones on Telegram (chat id, its address hash, the contact): every phone that opened the link (#365). `contacts.telegram_chat_id` stays the one that wrote last. Erased with the buyer; grows by one row per phone | crm_0048 |
| `quote_versions.delivery_requested_date`, `delivery_from_buyer` | crm | the date the buyer asked for, printed on the quotation, and whether it is theirs (the warning on the approval, #368) | crm_0049 |
| `deals.pending_change` (json) | crm | a change to the quotation that waits for the buyer's yes: `version_id` (another version voids it), `quantities` by quotation line in the line's own units, `needed_by`, `text` (what was read back). Empty once applied (#368) | crm_0049 |
| `change_requests.answer`, type `question` | crm | the salesperson's answer to a buyer's question; the AI passes it on (#376) | crm_0050 |
| `products.website_warned_at` | crm | when the staff were told that a priced item is not on the website; empty again once it is (#381) | crm_0051 |
| `threads.deal_ref` of staff chats cleared | automation | a notice to our own staff leaves no deal on their chat (#382); the update only takes the deal off threads that got a staff notice | automation_0012 |

**Added 28–29 Dec (`fix.md`; decisions in its section "Your decisions"):**

| Change | Database | What | Revision |
| --- | --- | --- | --- |
| `contacts.same_as_id`, `same_as_why` | crm | the saved buyer a website visitor may be or is: `typed` (they typed that buyer's phone or email: it proves nothing), `asked` (their link was opened from that buyer's Telegram account, the question is open), `joined` (it is that buyer). A phone or email is unique among the records that are not `typed` or `joined` | crm_0053 |
| `deal_visits` | crm | the enquiries a website visit may see beside those of its own record; `own_link`: the visit came from the link in our own message. Erased with the buyer; grows by one row per enquiry of a joined visit | crm_0053 |
| `contacts.contact_check` | crm | also the times a detail was typed or asked and a channel chosen, `refused` (typed on the website, the buyer said it is wrong) and, on a joined record, `theirs` (the address hashes that are proven to be the buyer's) and `given` (what the join filled on the buyer's record, so "Not the same buyer" can take it back). Emptied with the buyer | no new column |
| `change_requests`: type `price`, status `withdrawn`, `waits_for`, `waits_since`, `ask`, `chat_before`, `ai_answer`, `asked_again`, `asked_again_at` | crm | one record for everything the buyer asks, and who acts next (`team`, `buyer`, `approval`); a price below the minimum is a request of the manager's, no task any more | crm_0054 |
| `deals.order_check` (json) | crm | the order summary the buyer was shown last, how often it was asked and their yes. `deals.pending_change` and `deals.terms_read_back_version_id` are not read any more (dropped one release later) | crm_0054 |
| `deal_requirements.product_changed_at`, `negotiation_rounds.offered_quantity` and `product_id`, `quote_versions.buyer_confirmed_at`, `notifications.request_id` | crm | when the buyer took another product; the quantity and product an offer was made for; the buyer's yes behind a version; the request a notification opens | crm_0054 |
| `approvals.reason` | crm | why the manager approves first: `below_minimum` or `no_catalogue_price` | crm_0055 |
| `agent_runs.unsent` (json) | agents | a finished reply whose sending failed: the job's next try sends the same words; empty again once it went out, and when the buyer's data is erased | agents_0012 |
| `inbound_messages.processed_at` | automation | when the AI's turn read this message, so a message written during an answer is answered once (the column is in the baseline; used since 29 Dec) | no new column |

