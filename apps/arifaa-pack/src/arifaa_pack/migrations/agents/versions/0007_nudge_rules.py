"""WP-D14 (OPEN_QUESTIONS #86, decided 1 Dec): the assistant's nudges, once per kind a visit, after 90 quiet
seconds, never during a voice session.

Revision ID: agents_0007
Revises: agents_0006
Create Date: 2026-12-02

* `nudge_kinds`: the kinds already used in this visit (product, enquiry, contact): each at most once.
* `last_turn_at`: the latest visitor message or assistant reply of the visit (chat or voice, the service's clock);
  a nudge needs 90 seconds of quiet after it.
* `voice_until`: a voice session may be open until then (the expiry of the voice room token the site asked for);
  no nudge before it.

Idempotent; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0007"
down_revision = "agents_0006"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE visitors ADD COLUMN IF NOT EXISTS nudge_kinds text[] NOT NULL DEFAULT '{}';
ALTER TABLE visitors ADD COLUMN IF NOT EXISTS last_turn_at timestamptz;
ALTER TABLE visitors ADD COLUMN IF NOT EXISTS voice_until timestamptz;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
