"""26 Dec (Hamthan, #376): the buyer's question gets an answer, not only a promise.

Revision ID: crm_0050
Revises: crm_0049
Create Date: 2026-12-26

* `change_requests.type` accepts `question`: something the buyer asked and the AI does not know (a certificate,
  the capacity, credit). It needs an answer from the salesperson, not a revised quotation.
* `change_requests.answer`: the salesperson's answer; the AI passes it on to the buyer and may repeat it as a
  fact. A card is resolved with a new quotation version or with an answer.

The downgrade keeps every card: an answered one becomes declined with the answer as its reason, a question
becomes `other`.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0050"
down_revision = "crm_0049"
branch_labels = None
depends_on = None

# 0002 gave the two rules on type and status no name of their own, so they are found by what they say
SQL = """
SET search_path = crm, public;

DO $$
DECLARE c text;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
            WHERE conrelid = 'crm.change_requests'::regclass AND contype = 'c'
              AND (pg_get_constraintdef(oid) LIKE '%resolved_version_id IS NOT NULL%'
                   OR pg_get_constraintdef(oid) LIKE '%''printing''%')
  LOOP
    EXECUTE format('ALTER TABLE change_requests DROP CONSTRAINT %I', c);
  END LOOP;
END
$$;

ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS answer text;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_type_check CHECK (type IN
    ('product','spec','printing','quantity','delivery','samples','payment','question','other'));
ALTER TABLE change_requests ADD CONSTRAINT change_requests_resolved_check
    CHECK (status <> 'resolved' OR resolved_version_id IS NOT NULL OR answer IS NOT NULL);
"""

DOWN = """
SET search_path = crm, public;

DO $$
DECLARE c text;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
            WHERE conrelid = 'crm.change_requests'::regclass AND contype = 'c'
              AND (pg_get_constraintdef(oid) LIKE '%resolved_version_id IS NOT NULL%'
                   OR pg_get_constraintdef(oid) LIKE '%''printing''%')
  LOOP
    EXECUTE format('ALTER TABLE change_requests DROP CONSTRAINT %I', c);
  END LOOP;
END
$$;

UPDATE change_requests SET status = 'declined', decline_reason = answer
 WHERE status = 'resolved' AND resolved_version_id IS NULL;
UPDATE change_requests SET type = 'other' WHERE type = 'question';
ALTER TABLE change_requests ADD CONSTRAINT change_requests_type_check CHECK (type IN
    ('product','spec','printing','quantity','delivery','samples','payment','other'));
ALTER TABLE change_requests ADD CONSTRAINT change_requests_resolved_check
    CHECK (status <> 'resolved' OR resolved_version_id IS NOT NULL);
ALTER TABLE change_requests DROP COLUMN IF EXISTS answer;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
