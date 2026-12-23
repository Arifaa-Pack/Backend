"""16 Dec (Hamthan, step 13 of the plan, WP-H12d): the English of a message for the salesperson.

Revision ID: crm_0041
Revises: crm_0040
Create Date: 2026-12-16

* #323: `timeline_events.summary_en`, the English translation of a buyer message, AI reply or staff message
  that was not written in English. The agents write it once (FAST model), beside the original line, which
  stays as written; null for an English line or while the translation is being written. Erasing a buyer
  (retention) clears it with the original.

Idempotent. The downgrade drops the column.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0041"
down_revision = "crm_0040"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE timeline_events ADD COLUMN IF NOT EXISTS summary_en text;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE timeline_events DROP COLUMN IF EXISTS summary_en;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
