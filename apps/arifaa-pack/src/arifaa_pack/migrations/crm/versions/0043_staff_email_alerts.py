"""16 Dec (Hamthan, step 13 of the plan, WP-H12d): every staff member gets email alerts.

Revision ID: crm_0043
Revises: crm_0042
Create Date: 2026-12-16

* #149: "email and Telegram for staff until WhatsApp is live: every staff member gets email alerts". Email
  joins every user's alert channels and the default for new users (crm_0025 set in_app, browser, WhatsApp);
  a staff member may still turn it off in their own alert settings (D71). Telegram is per person: each starts
  the bot from the CRM's link (crm_0040).

Idempotent. The downgrade restores the old default; the users' channels stay as they are.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0043"
down_revision = "crm_0042"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
ALTER TABLE users ALTER COLUMN alert_channels SET DEFAULT ARRAY['in_app','browser','whatsapp','email'];
UPDATE users SET alert_channels = alert_channels || ARRAY['email']::text[]
 WHERE NOT ('email' = ANY (alert_channels));
"""

DOWN = """
SET search_path = crm, public;
ALTER TABLE users ALTER COLUMN alert_channels SET DEFAULT ARRAY['in_app','browser','whatsapp'];
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
