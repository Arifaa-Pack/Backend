"""D64 / WP-D3: quote expiry with the catalogue price check (OPEN_QUESTIONS #100, 2 Dec).

Revision ID: crm_0021
Revises: crm_0020
Create Date: 2026-12-02

`expiry_requoted_at`: the one re-quote on expiry per deal was drafted (a second expiry with changed prices
only expires the quote). `auto_refresh_quote`: the manager or MD switched "keep refreshing this quote" on, so
every expiry with changed prices drafts a re-quote again. Additive; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0021"
down_revision = "crm_0020"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS auto_refresh_quote boolean NOT NULL DEFAULT false;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS expiry_requoted_at timestamptz;
COMMENT ON COLUMN deals.auto_refresh_quote IS 'D64: manager / MD "keep refreshing this quote" on expiry';
COMMENT ON COLUMN deals.expiry_requoted_at IS 'D64: the one re-quote on expiry per deal was drafted';
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
