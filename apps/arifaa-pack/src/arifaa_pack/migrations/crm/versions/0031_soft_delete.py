"""4 Dec (the owner): every delete is a soft delete; the manager and the MD see what was deleted, by whom, when and
why, and can restore it. Exactly one MD.

Revision ID: crm_0031
Revises: crm_0030
Create Date: 2026-12-05

* `deleted_at`, `deleted_by` (who: the user id or the job), `delete_reason` on deals, deal_requirements,
  contacts, companies, products, tasks and users. A deleted row is hidden from every list and from the AI; it
  stays in the database (and in the audit trail) until a manager or the MD restores it.
* Partial indexes on the live rows of the big lists.
* `users_one_md`: at most one MD. Created only when the database holds at most one MD today (a test database
  may have more); the service refuses a second MD in every case (`md_exists`).

Idempotent. The downgrade drops the columns (a deleted row comes back as a live row).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0031"
down_revision = "crm_0030"
branch_labels = None
depends_on = None

TABLES = ("deals", "deal_requirements", "contacts", "companies", "products", "tasks", "users")

SQL = (
    "SET search_path = crm, public;\n"  # noqa: S608 - the table names are the constant TABLES
    + "".join(
        f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS deleted_at timestamptz, "
        f"ADD COLUMN IF NOT EXISTS deleted_by text, ADD COLUMN IF NOT EXISTS delete_reason text;\n"
        for t in TABLES
    )
    + r"""
CREATE INDEX IF NOT EXISTS deals_live_idx ON deals (updated_at DESC) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS contacts_live_idx ON contacts (created_at) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS products_live_idx ON products (sku) WHERE deleted_at IS NULL;

DO $$
BEGIN
  IF (SELECT count(*) FROM users WHERE role = 'md') <= 1 THEN
    CREATE UNIQUE INDEX IF NOT EXISTS users_one_md ON users ((true)) WHERE role = 'md';
  ELSE
    RAISE NOTICE 'crm_0031: more than one MD exists; users_one_md not created (the service still refuses a new one)';
  END IF;
END
$$;
"""
)

DOWN = (
    "SET search_path = crm, public;\n"
    "DROP INDEX IF EXISTS users_one_md;\n"
    "DROP INDEX IF EXISTS deals_live_idx;\nDROP INDEX IF EXISTS contacts_live_idx;\n"
    "DROP INDEX IF EXISTS products_live_idx;\n"
    + "".join(
        f"ALTER TABLE {t} DROP COLUMN IF EXISTS deleted_at, DROP COLUMN IF EXISTS deleted_by, "
        f"DROP COLUMN IF EXISTS delete_reason;\n"
        for t in TABLES
    )
)


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
