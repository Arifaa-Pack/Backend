"""#128 (decided 3 Dec): a deal waiting at READY_TO_CLOSE is reminded.

Revision ID: crm_0030
Revises: crm_0029
Create Date: 2026-12-03

* `tasks.kind` accepts `closing_reminder`: the deal has sat at READY_TO_CLOSE for 2 working days with no
  payment recorded; the salesperson's inbox shows it (the manager is told after 4). It closes when a payment
  is recorded or the deal leaves READY_TO_CLOSE.

Idempotent (the SQL can be re-run). The downgrade refuses while such tasks exist (a task is part of the deal's
history), then puts the crm_0029 list back.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0030"
down_revision = "crm_0029"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline',
     'final_quote_needed','closing_reminder'));
"""

DOWN = r"""
SET search_path = crm, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM tasks WHERE kind = 'closing_reminder') THEN
    RAISE EXCEPTION 'crm_0030 downgrade refused: closing_reminder tasks exist';
  END IF;
END
$$;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline',
     'final_quote_needed'));
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
