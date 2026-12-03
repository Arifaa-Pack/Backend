"""D69 / WP-D7: no payment or advance on quotes (OPEN_QUESTIONS #7, decided 1 Dec; bank details stay, 2 Dec).

Revision ID: crm_0024
Revises: crm_0023
Create Date: 2026-12-02

In v1 nobody but the salesperson talks about payment, so the default payment terms ("Advance payment is
required before production starts.") are no longer printed on quotes. Only the old default is cleared; terms a
manager typed themselves stay. Forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0024"
down_revision = "crm_0023"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
UPDATE settings SET value = 'null'::jsonb
 WHERE key = 'quote.payment_terms_text'
   AND value = '"Advance payment is required before production starts."'::jsonb;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
