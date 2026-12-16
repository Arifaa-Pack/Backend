"""16 Dec (Hamthan, #182, #299, #233, #308): knowing a returning website visitor, and the one greeting for new ones.

Revision ID: agents_0011
Revises: agents_0010
Create Date: 2026-12-16

* `visitor_key_hash`: the SHA-256 of the key the website keeps in the browser for 90 days (#182); a key seen
  before means a returning visitor (no greeting, #308). The key itself is never stored.
* `via_link`: the visit started from a "continue the chat" link (#299): the chat opens on the buyer's deal.
* `greeting`, `greeted_at`: the one AI-written greeting before a new visitor writes (#233, #308); the text waits
  here until the visitor writes (then it joins the conversation), so a greeting never creates a deal.

Idempotent; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0011"
down_revision = "agents_0010"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE visitors ADD COLUMN IF NOT EXISTS visitor_key_hash text;
ALTER TABLE visitors ADD COLUMN IF NOT EXISTS via_link boolean NOT NULL DEFAULT false;
ALTER TABLE visitors ADD COLUMN IF NOT EXISTS greeting text;
ALTER TABLE visitors ADD COLUMN IF NOT EXISTS greeted_at timestamptz;
CREATE INDEX IF NOT EXISTS visitors_key_idx ON visitors (visitor_key_hash, first_seen_at)
  WHERE visitor_key_hash IS NOT NULL;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
