"""29 Dec (review of the 28 Dec list): a finished reply whose sending failed waits for the job's next try.

Revision ID: agents_0012
Revises: agents_0011
Create Date: 2026-12-29

Before, the next try read the buyer's message again: a change was "already" on the order, so the summary never
reached them, and a price they asked once was judged as asked twice. `agent_runs.unsent` holds the reply (its
text, what the AI's history keeps, the role, the language, the deal it moved to) until it went out; then it is
empty again. Erasing a buyer's data empties it too.

Idempotent; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0012"
down_revision = "agents_0011"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS unsent jsonb;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
