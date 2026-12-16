"""16 Dec (Hamthan, #303): a buyer's confirmed data-deletion request hides their data at once and erases it after
30 days; the manager is reminded the day before and can restore it until then.

Revision ID: crm_0036
Revises: crm_0035
Create Date: 2026-12-16

* `contacts.erase_after`: when the nightly CRM job erases (anonymises) the buyer for good; empty again when the
  manager restores the buyer from Deleted items.
* `contacts.erase_reminded_at`: when the manager was told "erased tomorrow".

Idempotent. The downgrade drops the columns.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0036"
down_revision = "crm_0035"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS erase_after timestamptz;
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS erase_reminded_at timestamptz;
CREATE INDEX IF NOT EXISTS contacts_erase_after_idx ON contacts (erase_after) WHERE erase_after IS NOT NULL;
"""

DOWN = """
SET search_path = crm, public;
DROP INDEX IF EXISTS contacts_erase_after_idx;
ALTER TABLE contacts DROP COLUMN IF EXISTS erase_reminded_at;
ALTER TABLE contacts DROP COLUMN IF EXISTS erase_after;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
