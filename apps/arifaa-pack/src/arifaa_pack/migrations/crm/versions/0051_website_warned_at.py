"""26 Dec (Hamthan, #381): a priced item the website does not show is reported once.

Revision ID: crm_0051
Revises: crm_0050
Create Date: 2026-12-26

`products.website_warned_at`: when the manager and the admin were told that this item has a price but is not on
the website, so the AI cannot offer it. Cleared when the item is on the website again.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0051"
down_revision = "crm_0050"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

ALTER TABLE products ADD COLUMN IF NOT EXISTS website_warned_at timestamptz;
"""

DOWN = """
SET search_path = crm, public;

ALTER TABLE products DROP COLUMN IF EXISTS website_warned_at;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
