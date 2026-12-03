"""WP-D12: the ERP import on Arifa's real stock list (OPEN_QUESTIONS #80, #91, #92, #109, #110, #112).

Revision ID: crm_0026
Revises: crm_0025
Create Date: 2026-12-02

#80: an ERP item is PartNo + Brand + Unit (unique together); a manager's for-sale switch survives imports.
#92: a link (or "no link") a person set is never changed by the matcher (`link_manual`).
#110: `erp_link_rules`, the client's own links for part numbers the matcher cannot place, with a warning shown
until a person confirms the link; Arifa's three cases are seeded. #112: `erp_costs`, the ERP cost per ERP unit,
manager / MD only (never granted to the reporting role: DENY in crm_0013). #91: `stock.limited_below` goes
(the buyer never hears a stock level; stock is checked against the buyer's quantity). Additive; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0026"
down_revision = "crm_0025"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;

ALTER TABLE products ADD COLUMN IF NOT EXISTS erp_part_no text;
ALTER TABLE products ADD COLUMN IF NOT EXISTS for_sale_override boolean;   -- NULL: the import's rule decides
ALTER TABLE products ADD COLUMN IF NOT EXISTS link_warning text;
ALTER TABLE products ADD COLUMN IF NOT EXISTS link_manual boolean NOT NULL DEFAULT false;  -- a person's link
CREATE UNIQUE INDEX IF NOT EXISTS products_erp_item_uq
    ON products (erp_part_no, coalesce(brand, ''), erp_packing) WHERE erp_part_no IS NOT NULL;

CREATE TABLE IF NOT EXISTS erp_costs (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id     uuid NOT NULL REFERENCES products(id),
    cost_per_unit  numeric(18,6) NOT NULL CHECK (cost_per_unit >= 0),   -- CostPrice, per ERP unit (AED)
    erp_unit       text NOT NULL,                                       -- 1*1000 PCS, 1*1.500 KG ...
    imported_at    timestamptz NOT NULL,
    imported_by    text NOT NULL
);
CREATE INDEX IF NOT EXISTS erp_costs_product_idx ON erp_costs (product_id, imported_at DESC);

CREATE TABLE IF NOT EXISTS erp_link_rules (
    part_no         text PRIMARY KEY,            -- as the import normalises it: upper case, single spaces
    cms_product_id  text NOT NULL,               -- the website product, e.g. ac-8389-r
    warning         text,                        -- shown until a person confirms the link
    created_at      timestamptz NOT NULL DEFAULT now()
);
INSERT INTO erp_link_rules (part_no, cms_product_id, warning) VALUES
 ('8389', 'ac-8389-r',
  'Plain 8389 is read as the 8389 R: link to confirm with Arifa (OPEN_QUESTIONS #110 a)'),
 ('83120 L - ALU CONTAINER', 'ac-831120',
  '83120 L is read as the 831120 (AC-24): link to confirm with Arifa (OPEN_QUESTIONS #110 c)'),
 ('83120 L - LID', 'ac-831120',
  '83120 L is read as the 831120 (AC-24): link to confirm with Arifa (OPEN_QUESTIONS #110 c)'),
 ('2', 'ac-8389-r',
  'The 8389 LID is linked to the 8389 R only: link to confirm with Arifa (OPEN_QUESTIONS #110 d)')
ON CONFLICT (part_no) DO NOTHING;

DELETE FROM settings WHERE key = 'stock.limited_below';

-- D5: the read-only reporting role may read the link rules (ALLOW in crm_0013); never the ERP costs (DENY)
DO $$
DECLARE
  prefix text := regexp_replace(current_database(), 'crm$', '');
  r text;
BEGIN
  FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN (prefix || 'reporting_ro', 'reporting_ro') LOOP
    EXECUTE format('GRANT SELECT ON crm.erp_link_rules TO %I', r);
  END LOOP;
END
$$;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
