# Arifaa Platform — database design (v1 baseline 4 Nov 2026, migrations since)

**16 Nov:** the database design (tiers, prefixes `pack_crm` …, PgBouncer, partitions, pruning, archive, how to move a
database to its own server) is in `docs/DATABASE.md`. The server is PostgreSQL 18 + pgvector on the dedicated server
(`infra/server/stacks/compose.data.yml`); roles and databases come from `infra/server/postgres/db_bootstrap.sh`.

One PostgreSQL cluster, five logical databases (Phoenix on its own container since 16 Nov), one login per application.

| File | Database | Owner login |
|---|---|---|
| `ddl/00_roles.sql` | (server) | creates `cms_app`, `crm_app`, `automation_app`, `agents_app`, `reporting_ro` |
| `ddl/01_crm.sql` | `crm` | `crm_app` — 45 tables, quote-freeze triggers, `consume_send_grant()`, append-only audit, default settings |
| `ddl/02_automation.sql` | `automation` | `automation_app` — 12 tables; since 11 Nov also the job schedule table (`scheduled_jobs`) and the opt-out log |
| `ddl/03_agents.sql` | `agents` | `agents_app` — 14 tables (+ LangGraph checkpoint/store), pgvector HNSW (`vector(1024)`, BGE-M3 since 16 Nov; Qwen3-Embedding-0.6B alternative) |
| (Alembic `cms_0001`) | `cms` | `cms_app` — the `kx.cms` package's schema `cms` (documents, versions, media, audit, outbox; D54, 19 Nov, replaces Payload). No DDL baseline: it starts at `cms_0001` |
| (Phoenix) | `phoenix` | AI-trace store of the self-hosted Arize Phoenix (own Postgres container since 16 Nov, Telemetry tier) |
| `tests/test_rules.sql` | crm, automation, agents | 21 business-rule tests |

**The DDL files are the 0001 baseline and are never edited.** Every change since is an Alembic revision in
`apps/arifaa-pack/src/arifaa_pack/migrations/<db>/versions/` (`crm_0002`…, `automation_0002`…, `agents_0002`…;
the `cms` database from `cms_0001`), applied by `kx migrate` (idempotent; tests build their databases the same way).

## Run locally

```bash
make up            # pgvector Postgres 18 + Redis (docker compose)
make migrate       # 0001 baseline from these files, then every later revision
```

Or by hand on PostgreSQL 16+ with pgvector (baseline only):

```bash
for d in crm automation agents; do createdb $d; done
psql -f ddl/00_roles.sql
psql -d crm        -v ON_ERROR_STOP=1 -f ddl/01_crm.sql
psql -d automation -v ON_ERROR_STOP=1 -f ddl/02_automation.sql
psql -d agents     -v ON_ERROR_STOP=1 -f ddl/03_agents.sql
psql -d crm        -f tests/test_rules.sql | grep -E 'PASS|FAIL'   # expect 21 PASS
```

No cross-database foreign keys: references across databases are plain `uuid` columns named `*_ref`.
The background-job queue is no longer a library schema (Procrastinate was replaced by Celery on 11 Nov): due
work and long timers are rows in `automation.scheduled_jobs`, swept by Celery Beat every 30 seconds.
