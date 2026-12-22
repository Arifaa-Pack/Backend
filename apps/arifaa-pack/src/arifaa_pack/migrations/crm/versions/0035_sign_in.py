"""16 Dec (Hamthan, #274 / #277 / #280 / #270): staff sign-in settings the manager, the MD or the admin can
change, one-time passwords that work 24 hours, and the hint for a code from an older QR code.

Revision ID: crm_0035
Revises: crm_0034
Create Date: 2026-12-16

* `settings` rows `auth.max_failed_attempts` (5: wrong passwords or codes from one PC before that PC is
  locked out of the account), `auth.account_lock_failures` (50: from all PCs together before the whole account
  is locked) and `auth.lockout_minutes` (15): before, these were server settings (`KX_AUTH__*`).
* `staff_credentials.temp_password_expires_at`: when a one-time password stops working (24 hours after it was
  issued, #280); empty once the person has set their own password. A one-time password still waiting gets 24
  hours from this migration.
* `staff_credentials.totp_previous_enc`: the authenticator seed that a new set-up replaced (encrypted like the
  live one), used only to tell the person "scan the newest QR code" (#270); it never signs anyone in.

Idempotent. The downgrade drops the columns and the setting rows.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0035"
down_revision = "crm_0034"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
INSERT INTO settings (key, value, description) VALUES
 ('auth.max_failed_attempts', '5',
  'Wrong passwords or codes from one PC before that PC is locked out of the account (#274)'),
 ('auth.account_lock_failures', '50',
  'Wrong passwords or codes from all PCs together before the whole account is locked (#274)'),
 ('auth.lockout_minutes', '15',
  'How many minutes a lock-out lasts, for one PC or for the whole account (#274, #277)')
ON CONFLICT (key) DO NOTHING;
ALTER TABLE staff_credentials ADD COLUMN IF NOT EXISTS temp_password_expires_at timestamptz;
ALTER TABLE staff_credentials ADD COLUMN IF NOT EXISTS totp_previous_enc text;
UPDATE staff_credentials SET temp_password_expires_at = now() + interval '24 hours'
 WHERE must_change_password AND temp_password_expires_at IS NULL;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE staff_credentials DROP COLUMN IF EXISTS totp_previous_enc;
ALTER TABLE staff_credentials DROP COLUMN IF EXISTS temp_password_expires_at;
DELETE FROM settings WHERE key IN ('auth.max_failed_attempts', 'auth.account_lock_failures', 'auth.lockout_minutes');
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
