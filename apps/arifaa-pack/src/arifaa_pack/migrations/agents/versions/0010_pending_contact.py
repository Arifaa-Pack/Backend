"""WP-H7 (15 Dec): the email or number the website assistant asked the visitor to confirm.

Revision ID: agents_0010
Revises: agents_0009
Create Date: 2026-12-15

* `pending_contact`: when the email or phone a visitor typed is in doubt (a slip such as "gmial.com", spelled
  out, written without its country code, several given), the assistant asks once ("Just to confirm, is ... your
  email?") and keeps the candidate here until the visitor's next message says yes, no or gives another one.
  Cleared once answered (or not answered: asked only once). The visit's row expires with the visit (90 days).

Idempotent; forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0010"
down_revision = "agents_0009"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE visitors ADD COLUMN IF NOT EXISTS pending_contact jsonb;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
