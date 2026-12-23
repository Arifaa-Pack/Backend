"""#116 (1 Dec): Telegram is a buyer channel; its rows fit the automation CHECK lists.

Revision ID: automation_0011
Revises: automation_0010
Create Date: 2026-12-02

Arifa Pack's Telegram bot (provider `telegram_bot`) works like a WhatsApp number: its channel account has channel
`telegram`, buyer threads hang off it, and "use email instead" written there stops Telegram only (scope
`telegram` in contact_suppressions and opt_out_log; `suppressions.channel` has no CHECK, only its comment
changes). The other tables need nothing: inbound_messages, outbound_messages, webhook_receipts and
call_attempts have no channel or provider CHECK, Telegram files are stored under the existing inbound kinds
(voice and audio -> audio, photo -> image, document -> document, the rest -> other), and message_templates keeps
whatsapp / email because Telegram has no templates (it sends the WhatsApp wording as plain text, OPEN_QUESTIONS
#139). Each list is the current one (channel_accounts.channel and both scope lists from the baseline / 0004,
the provider list from 0006) plus Telegram. Idempotent. The downgrade puts the earlier lists back NOT VALID:
Telegram rows already written stay (the opt-out log is permanent, §8.1 step 9), new ones are refused.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "automation_0011"
down_revision = "automation_0010"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = automation, public;

ALTER TABLE channel_accounts DROP CONSTRAINT IF EXISTS channel_accounts_channel_check;
ALTER TABLE channel_accounts ADD CONSTRAINT channel_accounts_channel_check CHECK (channel IN
    ('whatsapp','email','voice','sms','telegram'));
ALTER TABLE channel_accounts DROP CONSTRAINT IF EXISTS channel_accounts_provider_check;
ALTER TABLE channel_accounts ADD CONSTRAINT channel_accounts_provider_check CHECK (provider IN
    ('meta_cloud','ses','stalwart','telnyx','livekit_sip','postmark','twilio','telegram_bot'));

ALTER TABLE contact_suppressions DROP CONSTRAINT IF EXISTS contact_suppressions_scope_check;
ALTER TABLE contact_suppressions ADD CONSTRAINT contact_suppressions_scope_check CHECK (scope IN
    ('all','whatsapp','email','phone','telegram'));
ALTER TABLE opt_out_log DROP CONSTRAINT IF EXISTS opt_out_log_scope_check;
ALTER TABLE opt_out_log ADD CONSTRAINT opt_out_log_scope_check CHECK (scope IN
    ('all','whatsapp','email','phone','telegram'));

COMMENT ON COLUMN suppressions.channel IS 'scope: all, whatsapp, email, phone (calls) or telegram; §8.1 step 2 and 6';
"""

DOWN = r"""
SET search_path = automation, public;

ALTER TABLE channel_accounts DROP CONSTRAINT IF EXISTS channel_accounts_channel_check;
ALTER TABLE channel_accounts ADD CONSTRAINT channel_accounts_channel_check CHECK (channel IN
    ('whatsapp','email','voice','sms')) NOT VALID;
ALTER TABLE channel_accounts DROP CONSTRAINT IF EXISTS channel_accounts_provider_check;
ALTER TABLE channel_accounts ADD CONSTRAINT channel_accounts_provider_check CHECK (provider IN
    ('meta_cloud','ses','stalwart','telnyx','livekit_sip','postmark','twilio')) NOT VALID;

ALTER TABLE contact_suppressions DROP CONSTRAINT IF EXISTS contact_suppressions_scope_check;
ALTER TABLE contact_suppressions ADD CONSTRAINT contact_suppressions_scope_check CHECK (scope IN
    ('all','whatsapp','email','phone')) NOT VALID;
ALTER TABLE opt_out_log DROP CONSTRAINT IF EXISTS opt_out_log_scope_check;
ALTER TABLE opt_out_log ADD CONSTRAINT opt_out_log_scope_check CHECK (scope IN
    ('all','whatsapp','email','phone')) NOT VALID;

COMMENT ON COLUMN suppressions.channel IS 'scope: all, whatsapp, email or phone (calls); §8.1 step 2 and 6';
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
