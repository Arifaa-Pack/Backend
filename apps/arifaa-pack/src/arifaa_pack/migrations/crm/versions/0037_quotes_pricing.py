"""16 Dec (Hamthan, step 11 of the plan, WP-H12b): the freight line, the price-list preview's big-change
warning and Arifa's own extra quotation terms.

Revision ID: crm_0037
Revises: crm_0036
Create Date: 2026-12-16

* `quote_lines.line_type` ('product' / 'freight', #322): the salesperson adds the freight as a separate line
  of the same quotation, never inside a product price; the AI never prices it.
* `settings` row `pricing.big_change_pct` (30, #212): a price-list upload that moves a list price by more
  than this % needs an extra confirm.
* `settings` row `quote.extra_terms` (#219): Arifa's own extra terms or disclaimer, printed last under
  "Terms" on every quotation, in English and Arabic (empty: nothing printed).
* `deals.quote_also_email` (#148): the buyer asked for the quotation "here and by email": every approved
  version of the deal also goes by email, with its own single-use email grant.

Idempotent. The downgrade drops the columns and the setting rows.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0037"
down_revision = "crm_0036"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS line_type text NOT NULL DEFAULT 'product';
DO $$ BEGIN
  ALTER TABLE quote_lines ADD CONSTRAINT quote_lines_line_type_check CHECK (line_type IN ('product', 'freight'));
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
INSERT INTO settings (key, value, description) VALUES
 ('pricing.big_change_pct', '30',
  'A price-list upload that moves a list price by more than this % needs an extra confirm (#212)'),
 ('quote.extra_terms', '{"en": "", "ar": ""}',
  'Extra terms or disclaimer printed last on every quotation, English and Arabic; empty = none (#219)')
ON CONFLICT (key) DO NOTHING;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS quote_also_email boolean NOT NULL DEFAULT false;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE deals DROP COLUMN IF EXISTS quote_also_email;
DELETE FROM settings WHERE key IN ('pricing.big_change_pct', 'quote.extra_terms');
ALTER TABLE quote_lines DROP CONSTRAINT IF EXISTS quote_lines_line_type_check;
ALTER TABLE quote_lines DROP COLUMN IF EXISTS line_type;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
