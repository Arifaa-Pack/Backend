"""26 Dec (Hamthan, #362; SRS §10 "Units everywhere", #282, #151): price tiers, quotes and deals in units.

Revision ID: crm_0047
Revises: crm_0046
Create Date: 2026-12-26

Before, the CRM screens and the product workbook said "per unit" (#282) but the price list, the quote and the
deal kept pieces underneath: a manager who typed a tier as the labels asked ("5 to 9 units at AED 320.00")
would have priced 5 to 9 PIECES at AED 320 a piece. From now on an item sold in packs of N pieces (the ERP's
`1*1000 PCS`, `products.carton_qty` = "Pieces per unit") is counted in units and priced per unit everywhere;
the pieces are only shown beside ("6 units (6,000 pcs)"). An item sold by the piece, kg, roll or carton has
one piece per unit and does not change.

* `pieces_per_unit` on `product_price_tiers`, `quote_lines` and `deal_requirements`: how many pieces one
  counted unit of the row holds (1 = the row counts pieces, kg ... as before). Every row says its own unit, so
  a quote issued before today keeps exactly what it said (its lines stay in pieces: the DB freezes them), and a
  manager who later changes an item's pieces per unit cannot silently change the meaning of a stored price.
* The current price tiers of items sold in packs are converted to units: the lowest quantity rounds UP to
  whole units and the highest DOWN (5,000 - 9,999 pcs of 1,000 = 5 - 9 units), the list price is multiplied
  out and rounded to fils, the minimum is rounded UP to fils (never below the true minimum). A tier that held
  no whole unit (e.g. 1,500 - 1,999 pcs of 1,000) was never reachable, because quotes always rounded up to
  whole units: it is removed (a quote snapshot pointing at it loses only that link).
* The deal requirements of items sold in packs are converted to units (rounded UP to whole units, #362 Q4).

Idempotent: a row already in units (`pieces_per_unit` > 1) is never converted twice. The downgrade drops the
columns and does NOT convert back (the units stay; restore a backup to go back).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0047"
down_revision = "crm_0046"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

ALTER TABLE product_price_tiers ADD COLUMN IF NOT EXISTS pieces_per_unit integer NOT NULL DEFAULT 1;
ALTER TABLE quote_lines ADD COLUMN IF NOT EXISTS pieces_per_unit integer NOT NULL DEFAULT 1;
ALTER TABLE deal_requirements ADD COLUMN IF NOT EXISTS pieces_per_unit integer NOT NULL DEFAULT 1;
DO $$ BEGIN
  ALTER TABLE product_price_tiers ADD CONSTRAINT product_price_tiers_pieces_per_unit_check
      CHECK (pieces_per_unit > 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
DO $$ BEGIN
  ALTER TABLE quote_lines ADD CONSTRAINT quote_lines_pieces_per_unit_check CHECK (pieces_per_unit > 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
DO $$ BEGIN
  ALTER TABLE deal_requirements ADD CONSTRAINT deal_requirements_pieces_per_unit_check
      CHECK (pieces_per_unit > 0);
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- the tiers still in pieces of items sold in packs, with their bounds in whole units
CREATE TEMP TABLE kx_tiers_to_units ON COMMIT DROP AS
SELECT t.id,
       p.carton_qty AS k,
       ceil(t.min_qty / p.carton_qty) AS lo,
       CASE WHEN t.max_qty IS NULL THEN NULL ELSE floor(t.max_qty / p.carton_qty) END AS hi
  FROM product_price_tiers t
  JOIN products p ON p.id = t.product_id
 WHERE p.carton_qty > 1 AND t.pieces_per_unit = 1;

-- a tier that holds no whole unit was never reachable (quotes rounded up to whole units): removed
UPDATE quote_line_tiers SET price_tier_id = NULL
 WHERE price_tier_id IN (SELECT id FROM kx_tiers_to_units WHERE hi IS NOT NULL AND hi < lo);
DELETE FROM product_price_tiers
 WHERE id IN (SELECT id FROM kx_tiers_to_units WHERE hi IS NOT NULL AND hi < lo);

-- the bounds shrink while rows change one by one: the overlap check is put back once every row is in units
ALTER TABLE product_price_tiers DROP CONSTRAINT IF EXISTS product_price_tiers_no_overlap;
UPDATE product_price_tiers t
   SET min_qty = c.lo,
       max_qty = c.hi,
       list_price = round(t.list_price * c.k, 2),
       min_price = CASE WHEN t.min_price IS NULL THEN NULL
                        ELSE least(ceil(t.min_price * c.k * 100) / 100, round(t.list_price * c.k, 2)) END,
       pieces_per_unit = c.k
  FROM kx_tiers_to_units c
 WHERE c.id = t.id AND (c.hi IS NULL OR c.hi >= c.lo);
ALTER TABLE product_price_tiers ADD CONSTRAINT product_price_tiers_no_overlap EXCLUDE USING gist
    (product_id WITH =, valid_from WITH =, numrange(min_qty, max_qty, '[]') WITH &&);

-- the deals' quantities of items sold in packs: whole units (#362 Q4: part units round up)
UPDATE deal_requirements r
   SET quantity = ceil(r.quantity / p.carton_qty),
       pieces_per_unit = p.carton_qty
  FROM products p
 WHERE p.id = r.product_id AND p.carton_qty > 1 AND r.pieces_per_unit = 1
   AND r.quantity IS NOT NULL AND r.unit IN ('pcs', 'pc', 'piece', 'pieces');
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE deal_requirements DROP CONSTRAINT IF EXISTS deal_requirements_pieces_per_unit_check;
ALTER TABLE quote_lines DROP CONSTRAINT IF EXISTS quote_lines_pieces_per_unit_check;
ALTER TABLE product_price_tiers DROP CONSTRAINT IF EXISTS product_price_tiers_pieces_per_unit_check;
ALTER TABLE deal_requirements DROP COLUMN IF EXISTS pieces_per_unit;
ALTER TABLE quote_lines DROP COLUMN IF EXISTS pieces_per_unit;
ALTER TABLE product_price_tiers DROP COLUMN IF EXISTS pieces_per_unit;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
