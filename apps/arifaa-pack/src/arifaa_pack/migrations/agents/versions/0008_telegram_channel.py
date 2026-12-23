"""#116 (1 Dec, OPEN_QUESTIONS part 3): Telegram is a buyer channel like WhatsApp, so the AI's Telegram
conversations can be stored.

Revision ID: agents_0008
Revises: agents_0007
Create Date: 2026-12-02

* `conversations.channel`: the CHECK also accepts `telegram`. The constraint is still the baseline one
  (db/ddl/03_agents.sql, `conversations_channel_check`); no later revision replaced it. No other agents table
  lists channels.

Idempotent (the constraint is dropped and added again). The downgrade puts the old list back as NOT VALID: the
Telegram conversations already stored stay (they are buyer transcripts that retention and anonymisation must
still reach) and no new Telegram conversation can be written.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0008"
down_revision = "agents_0007"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_channel_check;
ALTER TABLE conversations ADD CONSTRAINT conversations_channel_check
    CHECK (channel IN ('web_voice','web_chat','whatsapp','email','phone','telegram'));
"""

DOWNGRADE_SQL = r"""
SET search_path = agents, public;

ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_channel_check;
ALTER TABLE conversations ADD CONSTRAINT conversations_channel_check
    CHECK (channel IN ('web_voice','web_chat','whatsapp','email','phone')) NOT VALID;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWNGRADE_SQL)
