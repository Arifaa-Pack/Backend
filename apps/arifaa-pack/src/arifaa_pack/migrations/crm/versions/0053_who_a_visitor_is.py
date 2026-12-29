"""28 Dec (Hamthan, fix.md 1-3, 26, 47): a visitor is never joined to a saved buyer on a guess.

Revision ID: crm_0053
Revises: crm_0052
Create Date: 2026-12-28

Before, an unknown website visitor whose link was opened from a saved buyer's Telegram account became that buyer,
and so did a visitor who typed a saved buyer's phone or email. Their website chat could then reach the buyer's
enquiries and prices, and an email they typed replaced the saved one.

* `contacts.same_as_id`, `contacts.same_as_why`: every website visit keeps a record of its own. `typed`: they typed a
  phone or email of that saved buyer (staff see the enquiry under the buyer; it proves nothing). `asked`: the link
  was opened from that buyer's Telegram account and the bot asks whether they ordered before. `joined`: it is that
  buyer (they said yes from their own account, or staff joined them); the enquiries are on the buyer, this record
  keeps what was typed on the website.
* The phone and the email stay unique per buyer; a `typed` or `joined` record may repeat them.
* `deal_visits`: the enquiries a website visit may see beside those of its own record (they moved to the buyer, or
  the visit came from our own "continue the chat" link).

Data: a buyer who took over a website visit gives it back (`visitor_ref`); that visit goes on with its newest
enquiry only. `contact_check.hidden` is dropped: a website chat no longer reads the saved buyer's record.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0053"
down_revision = "crm_0052"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

ALTER TABLE contacts ADD COLUMN IF NOT EXISTS same_as_id uuid REFERENCES contacts(id) ON DELETE SET NULL;
ALTER TABLE contacts ADD COLUMN IF NOT EXISTS same_as_why text;
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_same_as_why_check;
ALTER TABLE contacts ADD CONSTRAINT contacts_same_as_why_check
  CHECK (same_as_why IN ('typed', 'asked', 'joined'));
COMMENT ON COLUMN contacts.same_as_id IS
  'The saved buyer this visitor may be (typed, asked) or is (joined); see same_as_why';
CREATE INDEX IF NOT EXISTS contacts_same_as_idx ON contacts (same_as_id) WHERE same_as_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS contacts_visitor_idx ON contacts (visitor_ref) WHERE visitor_ref IS NOT NULL;

DROP INDEX IF EXISTS contacts_phone_uq;
CREATE UNIQUE INDEX contacts_phone_uq ON contacts (phone_e164)
  WHERE phone_e164 IS NOT NULL AND COALESCE(same_as_why, '') NOT IN ('typed', 'joined');
DROP INDEX IF EXISTS contacts_email_uq;
CREATE UNIQUE INDEX contacts_email_uq ON contacts (email)
  WHERE email IS NOT NULL AND COALESCE(same_as_why, '') NOT IN ('typed', 'joined');

CREATE TABLE IF NOT EXISTS deal_visits (
  visitor_ref uuid NOT NULL,
  deal_id     uuid NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
  own_link    boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (visitor_ref, deal_id)
);
COMMENT ON TABLE deal_visits IS
  'Enquiries a website visit may see beside those of its own record (28 Dec); own_link: from our own message';
CREATE INDEX IF NOT EXISTS deal_visits_deal_idx ON deal_visits (deal_id);

-- a buyer another record was joined to: their website visit keeps its newest enquiry, and only that one
WITH took AS (
  SELECT c.id, c.visitor_ref FROM contacts c
   WHERE c.visitor_ref IS NOT NULL
     AND EXISTS (SELECT 1 FROM timeline_events t WHERE t.contact_id = c.id AND t.kind = 'contact_merged')
), kept AS (
  INSERT INTO deal_visits (visitor_ref, deal_id)
  SELECT DISTINCT ON (took.id) took.visitor_ref, d.id
    FROM took JOIN deals d ON d.primary_contact_id = took.id AND d.source IN ('web_chat', 'web_voice', 'web_form')
                          AND d.deleted_at IS NULL
   ORDER BY took.id, (d.stage IN ('WON', 'LOST')), d.created_at DESC
  ON CONFLICT DO NOTHING
)
UPDATE contacts SET visitor_ref = NULL WHERE id IN (SELECT id FROM took);

UPDATE contacts SET contact_check = contact_check - 'hidden' WHERE contact_check ? 'hidden';
"""

DOWN = """
SET search_path = crm, public;

DROP TABLE IF EXISTS deal_visits;
-- the address goes back to one buyer: a record that only repeats it lets go
UPDATE contacts c SET phone_e164 = NULL
 WHERE c.same_as_why IN ('typed', 'joined')
   AND EXISTS (SELECT 1 FROM contacts o WHERE o.id <> c.id AND o.phone_e164 = c.phone_e164);
UPDATE contacts c SET email = NULL
 WHERE c.same_as_why IN ('typed', 'joined')
   AND EXISTS (SELECT 1 FROM contacts o WHERE o.id <> c.id AND o.email = c.email);
DROP INDEX IF EXISTS contacts_phone_uq;
CREATE UNIQUE INDEX contacts_phone_uq ON contacts (phone_e164) WHERE phone_e164 IS NOT NULL;
DROP INDEX IF EXISTS contacts_email_uq;
CREATE UNIQUE INDEX contacts_email_uq ON contacts (email) WHERE email IS NOT NULL;
DROP INDEX IF EXISTS contacts_same_as_idx;
DROP INDEX IF EXISTS contacts_visitor_idx;
ALTER TABLE contacts DROP CONSTRAINT IF EXISTS contacts_same_as_why_check;
ALTER TABLE contacts DROP COLUMN IF EXISTS same_as_why;
ALTER TABLE contacts DROP COLUMN IF EXISTS same_as_id;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
