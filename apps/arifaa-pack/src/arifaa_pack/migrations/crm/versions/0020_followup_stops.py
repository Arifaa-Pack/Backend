"""D63 / WP-D2: follow-up pause / resume and the one fresh sequence per quote (OPEN_QUESTIONS #98).

Revision ID: crm_0020
Revises: crm_0019
Create Date: 2026-12-02

`followups_paused_at` / `_by`: the salesperson, manager or MD paused the AI's follow-ups on the deal ("Pause
follow-ups"); only a resume restarts them. `followup_fresh_at`: when the buyer replied to the current quote and
went quiet again, the one fresh 2/5/10/17/24 sequence runs from their last message; NULL = not used yet for
this quote (a newly sent quote clears it). Additive; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0020"
down_revision = "crm_0019"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS followups_paused_at timestamptz;
ALTER TABLE deals ADD COLUMN IF NOT EXISTS followups_paused_by uuid REFERENCES users(id);
ALTER TABLE deals ADD COLUMN IF NOT EXISTS followup_fresh_at timestamptz;
COMMENT ON COLUMN deals.followups_paused_at IS 'D63: follow-ups paused by the salesperson, manager or MD';
COMMENT ON COLUMN deals.followup_fresh_at IS 'D63: start of the one fresh sequence after a buyer reply (per quote)';
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
