"""#138 / WP-E13 (decided 3 Dec): when the AI does not make the final quote, the staff are alerted.

Revision ID: crm_0029
Revises: crm_0028
Create Date: 2026-12-03

* `tasks.kind` accepts `final_quote_needed`: the buyer wrote on a deal whose quote was sent and the AI did not
  answer (an unverified e-mail, a taken-over channel, the AI switched off, holding on a special price or
  handed over). One open task per deal for its salesperson; it closes when a final version exists.

Idempotent (the SQL can be re-run). The downgrade refuses while such tasks exist (a task is part of the deal's
history), then puts the crm_0022 list back.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0029"
down_revision = "crm_0028"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline',
     'final_quote_needed'));
"""

DOWN = r"""
SET search_path = crm, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM tasks WHERE kind = 'final_quote_needed') THEN
    RAISE EXCEPTION 'crm_0029 downgrade refused: final_quote_needed tasks exist';
  END IF;
END
$$;

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline'));
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
