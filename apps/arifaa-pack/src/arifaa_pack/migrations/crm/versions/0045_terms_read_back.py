"""19 Dec (Hamthan): the AI confirms the agreed terms twice before the final quote goes for approval.

Revision ID: crm_0045
Revises: crm_0044
Create Date: 2026-12-19

* `deals.terms_read_back_version_id`: the issued quote version whose agreed terms the AI read back to the buyer
  and asked them to confirm. Only the buyer's yes after that drafts the final quote (Approval 2); a new
  negotiation round, a new quote version or the final quote itself clears it. NULL = nothing to confirm.

Idempotent.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0045"
down_revision = "crm_0044"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS terms_read_back_version_id uuid
    REFERENCES quote_versions(id) ON DELETE SET NULL;
COMMENT ON COLUMN deals.terms_read_back_version_id IS
    'The issued version whose agreed terms the AI read back; the buyer''s yes drafts the final quote (19 Dec)';
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE deals DROP COLUMN IF EXISTS terms_read_back_version_id;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
