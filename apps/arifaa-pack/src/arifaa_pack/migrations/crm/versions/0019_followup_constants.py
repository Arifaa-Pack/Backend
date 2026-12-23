"""D62 / WP-D1: the follow-up days, the weekly cap and the LOST delay are constants in code (OPEN_QUESTIONS #99).

Revision ID: crm_0019
Revises: crm_0018
Create Date: 2026-12-02

Hamthan decided on 1 Dec that the follow-up cadence (days 2, 5, 10, 17, 24), the 2-in-7-days cap and the
14-day LOST delay are fixed in `kx.core.followups`, changed by a developer when Arifa asks: not in the CRM. The
three settings rows go so no screen shows a value the code no longer reads. `followup.weekend_days_by_country`
(#38) stays. Idempotent; the downgrade puts the rows back with their old values.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0019"
down_revision = "crm_0018"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
DELETE FROM settings WHERE key IN ('followup.cadence_days', 'followup.max_per_week', 'followup.lost_after_days');
"""

DOWN = r"""
SET search_path = crm, public;
INSERT INTO settings (key, value, description) VALUES
 ('followup.cadence_days',    '[2,5,10]', 'Follow-ups when the buyer gave no date'),
 ('followup.max_per_week',    '2',        'Max follow-ups per buyer per week'),
 ('followup.lost_after_days', '14',       'Days after the last follow-up before LOST is proposed (§16)')
ON CONFLICT (key) DO NOTHING;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
