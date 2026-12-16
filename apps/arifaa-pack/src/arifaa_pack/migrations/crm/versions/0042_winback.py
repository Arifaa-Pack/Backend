"""16 Dec (Hamthan, step 13 of the plan, WP-H12d): one win-back message after LOST.

Revision ID: crm_0042
Revises: crm_0041
Create Date: 2026-12-16

* #232: the settings `winback.enabled` (the switch: it changes SRS §16, "no message after LOST", which Arifa
  must approve) and `winback.template` (the approved WhatsApp template for a closed 24-hour window; {{1}} the
  buyer's name, {{2}} the message). The draft itself lives on the salesperson's inbox task (`tasks.payload`), a
  new task kind `winback`.

Idempotent. The downgrade removes the two settings and the task kind (the win-back tasks go with it).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0042"
down_revision = "crm_0041"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;
INSERT INTO settings (key, value, description) VALUES
 ('winback.enabled', 'true',
  'One win-back message 3 days after LOST, drafted by the AI and sent when the salesperson approves it (#232)'),
 ('winback.template', '"winback"',
  'The approved WhatsApp template for the win-back message when the 24-hour window is closed (#232)')
ON CONFLICT (key) DO NOTHING;
ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline',
     'final_quote_needed','closing_reminder','winback'));
"""

DOWN = """
SET search_path = crm, public;
DELETE FROM settings WHERE key IN ('winback.enabled', 'winback.template');
DELETE FROM tasks WHERE kind = 'winback';
ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline',
     'final_quote_needed','closing_reminder'));
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
