"""16 Dec (Hamthan, #321): the PAYMENT stage goes. The salesperson marks WON straight from READY_TO_CLOSE once
the buyer confirmed; the advance, when there is one, is recorded on the deal (with Mark WON, or before it in
READY_TO_CLOSE, #193), and a WON deal takes later payments.

Revision ID: crm_0033
Revises: crm_0032
Create Date: 2026-12-16

* A deal still in PAYMENT moves back to READY_TO_CLOSE (its advance stays recorded; the salesperson marks it
  WON), with a stage history row that says why.
* `deals.stage` allows the seven stages left. Older stage history rows that name PAYMENT stay as they were
  (the reopen path reads them as READY_TO_CLOSE).

Idempotent. The downgrade only allows PAYMENT again (no deal moves back into it).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0033"
down_revision = "crm_0032"
branch_labels = None
depends_on = None

_STAGES = "('NEW','QUALIFIED','QUOTATION','NEGOTIATION','READY_TO_CLOSE','WON','LOST')"
_WITH_PAYMENT = "('NEW','QUALIFIED','QUOTATION','NEGOTIATION','READY_TO_CLOSE','PAYMENT','WON','LOST')"

_DROP_STAGE_CHECKS = """
DO $$
DECLARE c text;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
           WHERE conrelid = 'crm.deals'::regclass AND contype = 'c'
             AND pg_get_constraintdef(oid) LIKE '%READY_TO_CLOSE%'
  LOOP
    EXECUTE format('ALTER TABLE crm.deals DROP CONSTRAINT %I', c);
  END LOOP;
END
$$;
"""

SQL = (
    """
SET search_path = crm, public;
INSERT INTO stage_history (deal_id, from_stage, to_stage, actor_type, actor_id, reason)
SELECT id, 'PAYMENT', 'READY_TO_CLOSE', 'system', 'crm_0033', 'PAYMENT stage removed (#321): mark WON when confirmed'
  FROM deals WHERE stage = 'PAYMENT';
UPDATE deals SET stage = 'READY_TO_CLOSE' WHERE stage = 'PAYMENT';
"""
    + _DROP_STAGE_CHECKS
    + f"ALTER TABLE deals ADD CONSTRAINT deals_stage_check CHECK (stage IN {_STAGES});\n"
)

DOWN = (
    "SET search_path = crm, public;\n"
    + _DROP_STAGE_CHECKS
    + f"ALTER TABLE deals ADD CONSTRAINT deals_stage_check CHECK (stage IN {_WITH_PAYMENT});\n"
)


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
