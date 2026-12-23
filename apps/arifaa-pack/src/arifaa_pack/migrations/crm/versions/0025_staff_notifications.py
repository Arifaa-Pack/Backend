"""D71 / WP-D9: staff notifications in the CRM and the browser (OPEN_QUESTIONS #2, decided 1 Dec).

Revision ID: crm_0025
Revises: crm_0024
Create Date: 2026-12-02

`notifications`: the CRM bell, one row per person and alert (`dedup_key`: a redelivered event adds nothing).
`push_subscriptions`: the browsers a person allowed notifications on (Web Push, VAPID; payload-less pushes).
Every user gets `in_app` and `browser` with WhatsApp by default; existing users get the two added. Additive;
forward-only.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0025"
down_revision = "crm_0024"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = crm, public;
CREATE TABLE IF NOT EXISTS notifications (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind        text NOT NULL,
    title       text NOT NULL,
    body        text,
    deal_id     uuid REFERENCES deals(id) ON DELETE CASCADE,
    dedup_key   text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    read_at     timestamptz,
    UNIQUE (user_id, dedup_key)
);
CREATE INDEX IF NOT EXISTS notifications_user_created_idx ON notifications (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS notifications_unread_idx ON notifications (user_id) WHERE read_at IS NULL;

CREATE TABLE IF NOT EXISTS push_subscriptions (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint    text NOT NULL UNIQUE,
    user_agent  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    last_ok_at  timestamptz,
    failures    integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS push_subscriptions_user_idx ON push_subscriptions (user_id);

ALTER TABLE users ALTER COLUMN alert_channels SET DEFAULT ARRAY['in_app','browser','whatsapp'];
UPDATE users SET alert_channels = alert_channels || ARRAY['in_app']::text[]
 WHERE NOT ('in_app' = ANY (alert_channels));
UPDATE users SET alert_channels = alert_channels || ARRAY['browser']::text[]
 WHERE NOT ('browser' = ANY (alert_channels));

-- D5: the read-only reporting role may read the notifications (classified ALLOW in crm_0013); never the
-- push endpoints (DENY)
DO $$
DECLARE
  prefix text := regexp_replace(current_database(), 'crm$', '');
  r text;
BEGIN
  FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN (prefix || 'reporting_ro', 'reporting_ro') LOOP
    EXECUTE format('GRANT SELECT ON crm.notifications TO %I', r);
  END LOOP;
END
$$;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    raise NotImplementedError("forward-only; restore from snapshot")
