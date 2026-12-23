"""19 Dec (BE-04, the frontend list): a new authenticator waits beside the active one until it is confirmed.

Revision ID: crm_0046
Revises: crm_0045
Create Date: 2026-12-19

* `staff_credentials.totp_pending_enc`: the seed of a replacement authenticator (encrypted like the live one)
  between "set up a new authenticator" and its first code. Before, starting a replacement switched the active
  authenticator off at once, so an unfinished set-up left the account with the email code only (the sign-in
  offered "email" alone, and a new set-up no longer needed the old authenticator, D4). It never signs anyone
  in; the first right code makes it the live seed.

Idempotent. The downgrade drops the column (a waiting replacement is then forgotten; the live one stays).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0046"
down_revision = "crm_0045"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE staff_credentials ADD COLUMN IF NOT EXISTS totp_pending_enc text;
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE staff_credentials DROP COLUMN IF EXISTS totp_pending_enc;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
