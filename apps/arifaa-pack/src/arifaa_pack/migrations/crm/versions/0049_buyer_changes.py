"""26 Dec (Hamthan, #368): the buyer's date on the quotation, and one revision per confirmed change.

Revision ID: crm_0049
Revises: crm_0048
Create Date: 2026-12-26

* `quote_versions.delivery_requested_date`: the buyer's own date the version was drafted with, so a later
  version takes the date again only when the buyer names another one; between two dates the salesperson's
  wording stays. Versions made before today take the date their deal has now (the salesperson has seen it).
* `quote_versions.delivery_from_buyer`: the delivery time on this version is the buyer's date and nobody has
  approved it yet: the approval card warns "customer-requested timing: check it".
* `deals.pending_change`: the change to the sent quotation (quantity, delivery date) the AI read back to the
  buyer and that waits for their yes. Numbers only, never the buyer's words.

The downgrade drops the three columns.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0049"
down_revision = "crm_0048"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE quote_versions ADD COLUMN IF NOT EXISTS delivery_requested_date date;
ALTER TABLE quote_versions ADD COLUMN IF NOT EXISTS delivery_from_buyer boolean NOT NULL DEFAULT false;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS pending_change jsonb;
UPDATE quote_versions v
   SET delivery_requested_date = r.needed_by
  FROM quotes q
  JOIN (SELECT deal_id, min(needed_by) AS needed_by
          FROM deal_requirements
         WHERE deleted_at IS NULL AND needed_by IS NOT NULL
         GROUP BY deal_id) r ON r.deal_id = q.deal_id
 WHERE q.id = v.quote_id AND v.delivery_requested_date IS NULL;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE deals DROP COLUMN IF EXISTS pending_change;
ALTER TABLE quote_versions DROP COLUMN IF EXISTS delivery_from_buyer;
ALTER TABLE quote_versions DROP COLUMN IF EXISTS delivery_requested_date;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
