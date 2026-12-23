"""16 Dec (Hamthan, step 13 of the plan, WP-H12d): staff notices on Telegram.

Revision ID: crm_0040
Revises: crm_0039
Create Date: 2026-12-16

* #149: `users.telegram_chat_id`, the staff member's own Telegram chat with the company's bot, set when they
  open the link the CRM gives them (t.me/<bot>?start=st_<token>) and start the bot; staff notices then also
  go there (useful before WhatsApp is live). One chat belongs to one user.

Idempotent. The downgrade drops the column.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0040"
down_revision = "crm_0039"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE users ADD COLUMN IF NOT EXISTS telegram_chat_id text;
CREATE UNIQUE INDEX IF NOT EXISTS users_telegram_chat_id_key ON users (telegram_chat_id)
 WHERE telegram_chat_id IS NOT NULL;
"""

DOWN = """
SET search_path = crm, public;
DROP INDEX IF EXISTS users_telegram_chat_id_key;
ALTER TABLE users DROP COLUMN IF EXISTS telegram_chat_id;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
