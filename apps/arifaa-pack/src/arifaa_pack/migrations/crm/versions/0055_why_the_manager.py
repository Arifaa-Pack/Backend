"""28 Dec (Hamthan, fix.md 38, 44): why the manager approves a quotation before the salesperson.

Revision ID: crm_0055
Revises: crm_0054
Create Date: 2026-12-29

A price typed by hand for an item without a catalogue price went to the manager as a "special price", the name of a
discount below the minimum. `approvals.reason` keeps the two apart, for the alert, the box on the deal page and the
history: `below_minimum` or `no_catalogue_price`; NULL on every step that is not the manager's (`special_price`).

Data: the manager's steps from before get their reason from the quotation itself: a product line typed by hand for
which no price list had a price then had no catalogue price; every other one was below the minimum.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0055"
down_revision = "crm_0054"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

ALTER TABLE approvals ADD COLUMN IF NOT EXISTS reason text;
ALTER TABLE approvals DROP CONSTRAINT IF EXISTS approvals_reason_check;
ALTER TABLE approvals ADD CONSTRAINT approvals_reason_check
    CHECK (reason IN ('below_minimum','no_catalogue_price'));
COMMENT ON COLUMN approvals.reason IS
    'Why the manager approves first (kind special_price): below_minimum or no_catalogue_price; NULL on other steps';

UPDATE approvals a
   SET reason = CASE WHEN EXISTS (
           SELECT 1 FROM quote_lines l JOIN quote_versions v ON v.id = l.quote_version_id
            WHERE l.quote_version_id = a.quote_version_id AND l.line_type = 'product'
              AND NOT EXISTS (SELECT 1 FROM quote_line_tiers t WHERE t.quote_line_id = l.id)
              AND NOT EXISTS (SELECT 1 FROM quote_line_costs c WHERE c.quote_line_id = l.id)
              AND NOT EXISTS (SELECT 1 FROM product_price_tiers p
                               WHERE p.product_id = l.product_id AND p.valid_from <= v.created_at
                                 AND l.quantity * l.pieces_per_unit >= p.min_qty * p.pieces_per_unit
                                 AND (p.max_qty IS NULL
                                      OR l.quantity * l.pieces_per_unit <= p.max_qty * p.pieces_per_unit)))
       THEN 'no_catalogue_price' ELSE 'below_minimum' END
 WHERE a.kind = 'special_price' AND a.reason IS NULL;
"""

DOWN = """
SET search_path = crm, public;

ALTER TABLE approvals DROP CONSTRAINT IF EXISTS approvals_reason_check;
ALTER TABLE approvals DROP COLUMN IF EXISTS reason;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
