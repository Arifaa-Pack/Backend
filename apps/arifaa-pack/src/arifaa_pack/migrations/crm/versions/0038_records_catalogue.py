"""16 Dec (Hamthan, step 12 of the plan, WP-H12c): records, catalogue and CMS.

Revision ID: crm_0038
Revises: crm_0037
Create Date: 2026-12-16

* #264: the four feature switches no code reads are deleted (price_scraping, news_digest,
  indicative_price_range, ai_outbound_calls_uae; #142 had hidden them); only `ai_enabled` stays.
* #287: `products.erp_raw`, the ERP row as the file wrote it (Part No, Item Description, Brand, Unit,
  Quantity, Category: the file's own headers and cells; never the cost), for the ERP items screen.

Idempotent. The downgrade drops the column and puts the four switches back, off.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0038"
down_revision = "crm_0037"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
DELETE FROM feature_flags
 WHERE key IN ('price_scraping', 'news_digest', 'indicative_price_range', 'ai_outbound_calls_uae');
ALTER TABLE products ADD COLUMN IF NOT EXISTS erp_raw jsonb;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE products DROP COLUMN IF EXISTS erp_raw;
INSERT INTO feature_flags (key, enabled) VALUES
 ('price_scraping', false), ('news_digest', false), ('indicative_price_range', false),
 ('ai_outbound_calls_uae', false)
ON CONFLICT (key) DO NOTHING;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
