"""16 Dec (Hamthan, #322): how the order reaches the buyer, asked once and optional by the AI: collect from the
Ajman factory, or delivered / shipped. Quotes stay EXW Ajman; when the buyer wants delivery the salesperson adds
the freight as a separate quotation line (the AI never prices freight).

Revision ID: crm_0032
Revises: crm_0031
Create Date: 2026-12-16

* `deal_requirements.delivery_terms`: 'collect' or 'deliver', empty until the buyer answers.

Idempotent. The downgrade drops the column.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0032"
down_revision = "crm_0031"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE deal_requirements ADD COLUMN IF NOT EXISTS delivery_terms text;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'deal_requirements_delivery_terms_check') THEN
    ALTER TABLE deal_requirements ADD CONSTRAINT deal_requirements_delivery_terms_check
      CHECK (delivery_terms IN ('collect', 'deliver'));
  END IF;
END
$$;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE deal_requirements DROP CONSTRAINT IF EXISTS deal_requirements_delivery_terms_check;
ALTER TABLE deal_requirements DROP COLUMN IF EXISTS delivery_terms;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
