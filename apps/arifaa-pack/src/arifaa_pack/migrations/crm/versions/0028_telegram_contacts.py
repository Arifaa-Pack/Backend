"""#116 / WP-D16 (decided 1 Dec): Telegram is a buyer channel like WhatsApp; the CRM keeps the buyer's chat id.

Revision ID: crm_0028
Revises: crm_0027
Create Date: 2026-12-02

* `contacts.telegram_chat_id`: the buyer's private chat id with Arifa Pack's bot, digits only (the format
  `kx.core.identity.normalise_telegram` accepts). Unique like a phone or an email (one person = one record), so
  two first messages from one chat at the same moment still make one contact.
* `contacts.recipient_hashes` (generated, GIN-indexed) also holds `recipient_hash('telegram', chat id)`: the
  hash automation shares finds a Telegram buyer, a stop said on Telegram reaches the contact, and anonymising
  hands the hash on. PostgreSQL 17+ changes a generated column's expression in place (`SET EXPRESSION`; the
  stack runs 18): the table is rewritten and the index rebuilt.
* Every CHECK a Telegram row lands in accepts it: the contact's source and preferred channel, a consent or stop
  row (`consents.channel`) and a quote's single-use send grant (`quote_send_grants.channel`).
  `channel_takeovers` has accepted Telegram since crm_0022.

Idempotent (the SQL can be re-run). The downgrade refuses while Telegram data exists (a consent row is the
record of a stop, never deleted to make a downgrade fit), then puts the crm_0027 definitions back.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0028"
down_revision = "crm_0027"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;

ALTER TABLE contacts ADD COLUMN IF NOT EXISTS telegram_chat_id text;
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_telegram_chat_id_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_telegram_chat_id_check
    CHECK (telegram_chat_id ~ '^[1-9][0-9]{0,15}$');
CREATE UNIQUE INDEX IF NOT EXISTS contacts_telegram_uq ON contacts (telegram_chat_id)
    WHERE telegram_chat_id IS NOT NULL;
COMMENT ON COLUMN contacts.telegram_chat_id IS
    '#116: the buyer''s private chat id with the Telegram bot (digits); hashed in the telegram namespace';

ALTER TABLE contacts ALTER COLUMN recipient_hashes SET EXPRESSION AS (
    array_remove(ARRAY[crm.recipient_hash_of('phone', phone_e164),
                       crm.recipient_hash_of('phone', whatsapp_e164),
                       crm.recipient_hash_of('email', email::text),
                       crm.recipient_hash_of('telegram', telegram_chat_id)], NULL));

ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_preferred_channel_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_preferred_channel_check
    CHECK (preferred_channel IN ('whatsapp','email','phone','telegram'));
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_source_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_source_check CHECK (source IN
    ('web_voice','web_chat','whatsapp','email','manual','import','form','phone','telegram'));
ALTER TABLE consents DROP CONSTRAINT IF EXISTS consents_channel_check;
ALTER TABLE consents ADD CONSTRAINT consents_channel_check CHECK (channel IN
    ('whatsapp','email','call','recording','marketing','cookies','telegram'));
ALTER TABLE quote_send_grants DROP CONSTRAINT IF EXISTS quote_send_grants_channel_check;
ALTER TABLE quote_send_grants ADD CONSTRAINT quote_send_grants_channel_check
    CHECK (channel IN ('whatsapp','email','telegram'));
"""

DOWN = r"""
SET search_path = crm, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM contacts
              WHERE telegram_chat_id IS NOT NULL OR source = 'telegram' OR preferred_channel = 'telegram')
     OR EXISTS (SELECT 1 FROM consents WHERE channel = 'telegram')
     OR EXISTS (SELECT 1 FROM quote_send_grants WHERE channel = 'telegram') THEN
    RAISE EXCEPTION 'crm_0028 downgrade refused: Telegram contacts, consent rows or send grants exist'
      USING HINT = 'Move or remove them by hand first; a consent row is the record of a stop (SRS 8.1).';
  END IF;
END
$$;

ALTER TABLE quote_send_grants DROP CONSTRAINT IF EXISTS quote_send_grants_channel_check;
ALTER TABLE quote_send_grants ADD CONSTRAINT quote_send_grants_channel_check
    CHECK (channel IN ('whatsapp','email'));
ALTER TABLE consents DROP CONSTRAINT IF EXISTS consents_channel_check;
ALTER TABLE consents ADD CONSTRAINT consents_channel_check CHECK (channel IN
    ('whatsapp','email','call','recording','marketing','cookies'));
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_source_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_source_check CHECK (source IN
    ('web_voice','web_chat','whatsapp','email','manual','import','form','phone'));
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_preferred_channel_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_preferred_channel_check
    CHECK (preferred_channel IN ('whatsapp','email','phone'));

ALTER TABLE contacts ALTER COLUMN recipient_hashes SET EXPRESSION AS (
    array_remove(ARRAY[crm.recipient_hash_of('phone', phone_e164),
                       crm.recipient_hash_of('phone', whatsapp_e164),
                       crm.recipient_hash_of('email', email::text)], NULL));
DROP INDEX IF EXISTS contacts_telegram_uq;
ALTER TABLE contacts DROP COLUMN IF EXISTS telegram_chat_id;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
