"""D65 / D66 / WP-D4: the AI is never silent (OPEN_QUESTIONS #113, #101, #102, #7; decided 28 Nov - 2 Dec).

Revision ID: crm_0022
Revises: crm_0021
Create Date: 2026-12-02

* `channel_takeovers`: a salesperson (or the manager / MD) took one buyer channel over, or all of them; the AI is
  quiet there only, and after `takeover.ai_fallback_hours` working hours without a staff reply to the buyer it
  answers there with a holding line. READY_TO_CLOSE takes over the channel the final quote went to. The
  website chat is never taken over (no row can name it).
* An open request the AI cannot decide (below the minimum, a review after a guard block, a buyer asking for a
  person) no longer turns the AI off: it is the open `below_range_review` / `ai_review` task on the deal.
* `users.preferred_alert_channel`: where the 30-minute reminder of the below-minimum ladder goes.
* Deals paused before today are converted: a staff takeover becomes a takeover of every buyer channel; a
  below-minimum or exception pause just turns the AI back on (its open task is the open request). An opt-out
  stays fully silent (§8.1). Forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0022"
down_revision = "crm_0021"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;

CREATE TABLE IF NOT EXISTS channel_takeovers (
    deal_id    uuid NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
    channel    text NOT NULL CHECK (channel IN ('whatsapp','email','phone','telegram')),
    taken_by   uuid REFERENCES users(id),
    taken_at   timestamptz NOT NULL DEFAULT now(),
    reason     text NOT NULL CHECK (reason IN ('manual','ready_to_close','md_takeover','staff_reply','reopened')),
    PRIMARY KEY (deal_id, channel)
);
COMMENT ON TABLE channel_takeovers IS 'D65: buyer channels a person took over; the AI is quiet there only';

ALTER TABLE users ADD COLUMN IF NOT EXISTS preferred_alert_channel text NOT NULL DEFAULT 'whatsapp';
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_preferred_alert_channel_check;
ALTER TABLE users ADD CONSTRAINT users_preferred_alert_channel_check
    CHECK (preferred_alert_channel IN ('whatsapp','email'));

ALTER TABLE tasks DROP CONSTRAINT IF EXISTS tasks_kind_check;
ALTER TABLE tasks ADD CONSTRAINT tasks_kind_check CHECK (kind IN
    ('below_range_review','delivery_confirm','price_review','factory_visit','callback','knowledge_gap',
     'manual_followup','lane_risk_review','pricing_needed','lost_proposal',
     'optout_review','phone_unreached','call_buyer','ai_review','tell_buyer_decline'));

INSERT INTO settings (key, value, description) VALUES
 ('takeover.ai_fallback_hours', '12',
  'Working hours without a staff reply on a taken-over channel before the AI answers there with a holding line (#113)')
ON CONFLICT (key) DO NOTHING;

INSERT INTO channel_takeovers (deal_id, channel, taken_by, taken_at, reason)
SELECT d.id, c.channel, d.taken_over_by, COALESCE(d.ai_paused_at, now()),
       CASE d.ai_paused_reason WHEN 'md_takeover' THEN 'md_takeover'
                               WHEN 'handover' THEN 'ready_to_close' ELSE 'manual' END
  FROM deals d CROSS JOIN (VALUES ('whatsapp'), ('email'), ('phone')) AS c(channel)
 WHERE d.ai_enabled IS FALSE AND d.ai_paused_reason IN ('human_takeover','md_takeover','handover')
ON CONFLICT DO NOTHING;
UPDATE deals SET ai_enabled = true, ai_paused_reason = NULL, ai_paused_at = NULL
 WHERE ai_enabled IS FALSE AND ai_paused_reason IS DISTINCT FROM 'opt_out';

-- D5: the read-only reporting role may read it (classified ALLOW in crm_0013)
DO $$
DECLARE
  prefix text := regexp_replace(current_database(), 'crm$', '');
  r text;
BEGIN
  FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN (prefix || 'reporting_ro', 'reporting_ro') LOOP
    EXECUTE format('GRANT SELECT ON crm.channel_takeovers TO %I', r);
  END LOOP;
END
$$;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
