"""16 Dec (Hamthan, step 12 of the plan, WP-H12c part 2): units everywhere, cartons only for shipping.

Revision ID: crm_0039
Revises: crm_0038
Create Date: 2026-12-16

* #284: `products.units_per_carton`, how many of the item's units fit in one shipping carton (20 units a
  carton: 500 units = 25 cartons), set in the product workbook or on the product screen; the AI suggests that
  carton plan and the buyer or the salesperson may change it on a deal line.

Idempotent. The downgrade drops the column.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0039"
down_revision = "crm_0038"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE products ADD COLUMN IF NOT EXISTS units_per_carton integer;
DO $$ BEGIN
  ALTER TABLE products ADD CONSTRAINT products_units_per_carton_check CHECK (units_per_carton > 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE products DROP CONSTRAINT IF EXISTS products_units_per_carton_check;
ALTER TABLE products DROP COLUMN IF EXISTS units_per_carton;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
