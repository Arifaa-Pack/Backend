"""26 Dec (Hamthan, #365): every phone that opens the website's Telegram link joins the same buyer.

Revision ID: crm_0048
Revises: crm_0047
Create Date: 2026-12-26

Before (19 Dec, #337) only the first Telegram account that opened a link joined the website buyer; a second
phone was started as a separate buyer. Hamthan, 26 Dec: "whoever opens that link gets the chat detail and the
order detail, as many phones as open it".

* `contact_telegram_chats`: the buyer's other Telegram chats. `contacts.telegram_chat_id` stays the phone that
  wrote last (quotations and follow-ups go there), so nothing else that reads it changes. One chat belongs to
  one buyer (the primary key); `chat_hash` is the same address hash automation uses, so a message from any of
  the phones finds the buyer.

The downgrade drops the table: the buyers keep the phone that wrote last.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0048"
down_revision = "crm_0047"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
CREATE TABLE IF NOT EXISTS contact_telegram_chats (
  chat_id text PRIMARY KEY CHECK (chat_id ~ '^[1-9][0-9]{0,15}$'),
  contact_id uuid NOT NULL REFERENCES contacts(id),
  chat_hash text NOT NULL GENERATED ALWAYS AS (crm.recipient_hash_of('telegram', chat_id)) STORED,
  linked_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS contact_telegram_chats_contact_idx ON contact_telegram_chats (contact_id);
CREATE UNIQUE INDEX IF NOT EXISTS contact_telegram_chats_hash_idx ON contact_telegram_chats (chat_hash);
"""

DOWN = """
SET search_path = crm, public;
DROP TABLE IF EXISTS contact_telegram_chats;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
