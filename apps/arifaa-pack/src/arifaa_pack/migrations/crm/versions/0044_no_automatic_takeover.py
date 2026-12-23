"""19 Dec (Hamthan, after his live Telegram test): a takeover is never automatic.

Revision ID: crm_0044
Revises: crm_0043
Create Date: 2026-12-19

* "Take over should not be automatic": only a person's own "take over" makes the AI quiet on a channel. The
  code no longer takes the final quote's channel at READY_TO_CLOSE (#7) or the channel of a staff reply from
  the CRM inbox. The rows those two rules left behind are removed here, so a deal that was frozen that way
  (the buyer wrote and got no answer for 12 working hours) talks again. Manual and MD takeovers stay.

Idempotent. The downgrade cannot bring the removed rows back (nothing records them); it changes nothing.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0044"
down_revision = "crm_0043"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
DELETE FROM channel_takeovers WHERE reason IN ('ready_to_close', 'staff_reply');
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    """Nothing to undo: the removed takeovers were made by rules that no longer exist."""
