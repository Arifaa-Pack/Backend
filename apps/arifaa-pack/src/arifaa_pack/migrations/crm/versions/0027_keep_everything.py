"""WP-D15 (OPEN_QUESTIONS #73, #106, decided 1 Dec): nothing is deleted or anonymised for now.

Revision ID: crm_0027
Revises: crm_0026
Create Date: 2026-12-02

The SRS §22 business rules (open-lead conversations 24 months, won customers 5 years, lost leads anonymised after
12 months) are switched off: 0 = never, ready to switch on later. `retention.audio_days` goes: no audio is stored
(calls and voice are kept as text, #106). A buyer's own deletion request (#124) still deletes. Forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0027"
down_revision = "crm_0026"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
UPDATE settings SET value = '0'::jsonb
 WHERE key IN ('retention.open_lead_chat_months', 'retention.won_customer_years', 'retention.lost_lead_months');
DELETE FROM settings WHERE key = 'retention.audio_days';
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
