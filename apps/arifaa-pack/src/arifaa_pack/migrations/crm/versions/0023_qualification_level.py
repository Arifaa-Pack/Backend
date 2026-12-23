"""D68 / WP-D6: the qualification level (OPEN_QUESTIONS #103, decided 1 Dec; name rule 2 Dec).

Revision ID: crm_0023
Revises: crm_0022
Create Date: 2026-12-02

`deals.qualification`: `basic` (a product description and a channel: a manual quotation) or `full` (every line
a catalogue item with its quantity: the automatic quotation); NULL before qualification. Deals qualified before
today had the old full requirements, so they are `full`. Additive; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0023"
down_revision = "crm_0022"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS qualification text;
ALTER TABLE deals DROP CONSTRAINT IF EXISTS deals_qualification_check;
ALTER TABLE deals ADD CONSTRAINT deals_qualification_check CHECK (qualification IN ('basic','full'));
UPDATE deals SET qualification = 'full' WHERE qualification IS NULL AND stage <> 'NEW';
COMMENT ON COLUMN deals.qualification IS 'D68: basic (manual quotation) or full (automatic quotation)';
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
