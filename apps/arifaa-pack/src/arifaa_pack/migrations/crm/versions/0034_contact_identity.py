"""16 Dec (Hamthan, #179 / #187 / #216 / #297): the buyer confirms their contact details (the double tick, ✓✓),
and staff correct a buyer's phone, email or Telegram id, keeping the old value as an expired detail.

Revision ID: crm_0034
Revises: crm_0033
Create Date: 2026-12-16

* `contacts.confirmed_at`: when the buyer last said their details are right (the contact check, #179); empty
  again once a confirmed detail changes.
* `contacts.contact_check`: short hashes of the details the check last showed and the buyer confirmed
  (`{"shown": {...}, "confirmed": {...}}`), so a correction shows only the changed detail again and the same
  details are never shown twice. Hashes only: the values stay in their own columns.
* `contact_expired_details`: a phone, email or Telegram id taken off a buyer (#297: "these details now belong to
  a new buyer", or a staff correction, #216), kept with the reason staff gave. Cleared when the buyer is
  anonymised.

Idempotent. The downgrade drops the table and the columns.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0034"
down_revision = "crm_0033"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS confirmed_at timestamptz;
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS contact_check jsonb NOT NULL DEFAULT '{}'::jsonb;
CREATE TABLE IF NOT EXISTS contact_expired_details (
  id uuid PRIMARY KEY,
  contact_id uuid NOT NULL REFERENCES contacts(id),
  kind text NOT NULL CHECK (kind IN ('phone', 'email', 'telegram')),
  value text,
  note text NOT NULL,
  new_contact_id uuid REFERENCES contacts(id),
  by_user_id uuid REFERENCES users(id),
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS contact_expired_details_contact_idx ON contact_expired_details (contact_id, at DESC);
"""

DOWN = """
SET search_path = crm, public;
DROP TABLE IF EXISTS contact_expired_details;
ALTER TABLE contacts DROP COLUMN IF EXISTS contact_check;
ALTER TABLE contacts DROP COLUMN IF EXISTS confirmed_at;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
