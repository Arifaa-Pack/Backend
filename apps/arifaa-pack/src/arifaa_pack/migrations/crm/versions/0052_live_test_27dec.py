"""27 Dec (the live-test list): up to six price moves; AED or US dollars only; the salesperson from the start.

Revision ID: crm_0052
Revises: crm_0051
Create Date: 2026-12-27

* `negotiation.max_steps`: 6 instead of 3. The AI moves the price one to six times inside the catalogue range
  (§12.1), as the conversation needs it. A quotation already sent keeps the number it was made with. 0 stays 0
  (the AI gives no discount).
* `quote.currency_by_country`: only the countries quoted in US dollars stay; every other country is quoted in
  AED (§10). Open deals without a sent quotation in a third currency go on in AED.
* `deals.owner_alerted_at`: a deal has its salesperson from the buyer's first message, and they are told once the
  buyer gives a name, a product or a contact detail (§9). A deal that has a salesperson today: they were told.
* `ai.assistant_name`: Zara (she introduces herself with this name on every channel); the settings screen said Sara.

Idempotent. The downgrade puts back 3 moves; the old currency list is the seed of crm_0002.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0052"
down_revision = "crm_0051"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

UPDATE settings SET value = '6', description = 'Price moves inside the catalogue range, 6 at most (§12.1)'
 WHERE key = 'negotiation.max_steps' AND value <> '0'::jsonb;

UPDATE settings SET value = COALESCE(
         (SELECT jsonb_object_agg(c.key, c.value) FROM jsonb_each_text(settings.value) AS c
           WHERE c.value IN ('AED', 'USD')), '{}'::jsonb),
       description = 'Countries quoted in US dollars without asking, e.g. {"US":"USD"}; all others in AED (§10)'
 WHERE key = 'quote.currency_by_country';

UPDATE settings SET value = '"Zara"' WHERE key = 'ai.assistant_name' AND value = '"Sara"'::jsonb;

ALTER TABLE deals ADD COLUMN IF NOT EXISTS owner_alerted_at timestamptz;
COMMENT ON COLUMN deals.owner_alerted_at IS
  'When the salesperson was told the deal is theirs; empty while the chat gave no name, product or contact';
UPDATE deals SET owner_alerted_at = COALESCE(qualified_at, created_at)
 WHERE owner_user_id IS NOT NULL AND owner_alerted_at IS NULL;

-- a deal without a sent quotation goes on in AED; what a buyer already received keeps its currency
UPDATE deals SET currency = 'AED'
 WHERE currency NOT IN ('AED', 'USD') AND stage IN ('NEW', 'QUALIFIED');
"""

DOWN = """
SET search_path = crm, public;

ALTER TABLE deals DROP COLUMN IF EXISTS owner_alerted_at;
UPDATE settings SET value = '3' WHERE key = 'negotiation.max_steps' AND value = '6'::jsonb;
UPDATE settings SET value = '"Sara"' WHERE key = 'ai.assistant_name' AND value = '"Zara"'::jsonb;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
