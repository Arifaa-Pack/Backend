"""28 Dec (Hamthan, fix.md 4-6, 13, 28, 32, 34): what the buyer asked is one record, and so is the order.

Revision ID: crm_0054
Revises: crm_0053
Create Date: 2026-12-28

Before, a price below the minimum was a task (it never showed on the Requests page and was never updated), a new
quantity or date went into a revised quotation nobody could see as a request, and the change the AI read back was
kept apart from the enquiry, so the next message fell back to the old quantity.

* `change_requests`: `type` takes `price` (a price below the minimum, answered by the manager or the MD) and `status`
  takes `withdrawn` (the buyer took it back). `waits_for`: `team` (a person has to act: alert and reminders),
  `buyer` (the AI asked for their yes: shown, no alert), `approval` (a quotation with the change waits for its
  approval); `waits_since`: from when. `ask`: the price request's figures. `chat_before` and `ai_answer`: our message before the buyer's
  question and what the AI answered, for whoever checks it. `asked_again`, `asked_again_at`: the buyer asked again.
* `deals.order_check`: the order summary the buyer was shown last (which one, how often it was asked, their yes).
  `deals.pending_change` and `deals.terms_read_back_version_id` are not read any more: the enquiry holds the change.
* `deal_requirements.product_changed_at`: when the product of an enquiry line was replaced, so a quotation from
  before it is known to have the earlier product.
* `negotiation_rounds.offered_quantity`: the quantity an offer was made for (NULL: the quotation's, or the larger one
  the buyer named); `product_id`: the product it was made for when the buyer changed it (NULL: the quotation's).
* `quote_versions.buyer_confirmed_at`: the buyer's yes to the order summary this version was made from.
* `notifications.request_id`: the request a notification is about, so it opens that request.

Data (29 Dec, the review of this update): the new version reads the order from the enquiry and waits for every
open request, so both have to be true from the first minute:

* a request for another quantity, product or delivery that a later quotation answered is closed (before, only a
  request the salesperson had linked by hand was);
* the enquiry gets the quantity only the quotation knew (one typed by hand, a larger one traded for a better
  price), where nothing can be mixed up: one product on both, counted alike, no open request about it;
* a change that was read back to the buyer and waited for their yes is saved on the enquiry, as it is now;
* an open below-minimum task becomes a price request with the same id, so its reminders go on, with the product
  and the quantity it is for (from the open quantity request, when the task did not say it).
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "crm_0054"
down_revision = "crm_0053"
branch_labels = None
depends_on = None

SQL = """
SET search_path = crm, public;

DO $$
DECLARE c text;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
            WHERE conrelid = 'crm.change_requests'::regclass AND contype = 'c'
              AND (pg_get_constraintdef(oid) LIKE '%''printing''%'
                   OR pg_get_constraintdef(oid) LIKE '%''in_progress''%')
  LOOP
    EXECUTE format('ALTER TABLE change_requests DROP CONSTRAINT %I', c);
  END LOOP;
END
$$;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_type_check CHECK (type IN
    ('price','product','spec','printing','quantity','delivery','samples','payment','question','other'));
ALTER TABLE change_requests ADD CONSTRAINT change_requests_status_check CHECK (status IN
    ('open','in_progress','resolved','declined','withdrawn'));

ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS waits_for text NOT NULL DEFAULT 'team';
ALTER TABLE change_requests DROP CONSTRAINT IF EXISTS change_requests_waits_for_check;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_waits_for_check
    CHECK (waits_for IN ('team','buyer','approval'));
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS waits_since timestamptz;
UPDATE change_requests SET waits_since = created_at WHERE waits_since IS NULL;
ALTER TABLE change_requests ALTER COLUMN waits_since SET DEFAULT now();
ALTER TABLE change_requests ALTER COLUMN waits_since SET NOT NULL;
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS ask jsonb;
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS chat_before text;
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS ai_answer text;
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS asked_again integer NOT NULL DEFAULT 0;
ALTER TABLE change_requests ADD COLUMN IF NOT EXISTS asked_again_at timestamptz;
COMMENT ON COLUMN change_requests.waits_for IS
    'team: a person has to act; buyer: the AI asked for their yes; approval: a quotation with it waits';
COMMENT ON COLUMN change_requests.ask IS
    'Price request: unit_price, quantity, currency, unit, pieces_per_unit (the buyer''s figures)';

ALTER TABLE deals ADD COLUMN IF NOT EXISTS order_check jsonb;
COMMENT ON COLUMN deals.order_check IS
    'The order summary shown last: {kind, version_id, key, asks, shown_at, confirmed_at} (28 Dec)';
COMMENT ON COLUMN deals.pending_change IS 'Not used since 28 Dec: the enquiry holds the change';
COMMENT ON COLUMN deals.terms_read_back_version_id IS 'Not used since 28 Dec: see order_check';
ALTER TABLE deal_requirements ADD COLUMN IF NOT EXISTS product_changed_at timestamptz;
ALTER TABLE negotiation_rounds ADD COLUMN IF NOT EXISTS offered_quantity numeric(14,2);
ALTER TABLE negotiation_rounds ADD COLUMN IF NOT EXISTS product_id uuid REFERENCES products(id) ON DELETE SET NULL;
ALTER TABLE quote_versions ADD COLUMN IF NOT EXISTS buyer_confirmed_at timestamptz;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS request_id uuid REFERENCES change_requests(id) ON DELETE SET NULL;

-- requests a later quotation answered
UPDATE change_requests c SET status = 'resolved', closed_at = now(), resolved_version_id = n.id
  FROM (SELECT DISTINCT ON (q.deal_id) q.deal_id, v.id, v.created_at
          FROM quote_versions v JOIN quotes q ON q.id = v.quote_id
         WHERE v.status IN ('approved', 'sent')
         ORDER BY q.deal_id, v.version_no DESC) n
 WHERE c.deal_id = n.deal_id AND c.status IN ('open', 'in_progress')
   AND c.type IN ('quantity', 'product', 'delivery') AND n.created_at > c.created_at;

-- the quantity the quotation says, on an enquiry that kept another one
WITH newest AS (
  SELECT DISTINCT ON (q.deal_id) q.deal_id, v.id
    FROM quote_versions v JOIN quotes q ON q.id = v.quote_id
   WHERE v.status IN ('approved', 'sent')
   ORDER BY q.deal_id, v.version_no DESC
), line AS (
  SELECT n.deal_id, n.id AS version_id, (array_agg(l.quantity))[1] AS quantity,
         (array_agg(COALESCE(l.pieces_per_unit, 1)))[1] AS per, (array_agg(l.unit))[1] AS unit,
         (array_agg(l.product_id))[1] AS product_id
    FROM newest n JOIN quote_lines l ON l.quote_version_id = n.id AND l.line_type = 'product'
   GROUP BY n.deal_id, n.id HAVING count(*) = 1
), traded AS (
  SELECT r.quote_version_id, max(r.buyer_ask_quantity) AS quantity
    FROM negotiation_rounds r
   WHERE r.buyer_ask_quantity IS NOT NULL AND (r.traded_for = 'quantity_increase' OR r.verdict = 'accepted')
   GROUP BY r.quote_version_id
), asked AS (
  SELECT r.deal_id, (array_agg(r.id))[1] AS id
    FROM deal_requirements r WHERE r.deleted_at IS NULL
   GROUP BY r.deal_id HAVING count(*) = 1
), wanted AS (
  SELECT a.id, l.per, l.unit, l.product_id, GREATEST(l.quantity, COALESCE(t.quantity, l.quantity)) AS quantity
    FROM line l
    JOIN asked a ON a.deal_id = l.deal_id
    JOIN deals d ON d.id = l.deal_id
    LEFT JOIN traded t ON t.quote_version_id = l.version_id
   WHERE d.deleted_at IS NULL AND d.stage IN ('QUOTATION', 'NEGOTIATION', 'READY_TO_CLOSE')
     AND NOT COALESCE(d.pending_change ? 'quantities', false)
     AND NOT EXISTS (SELECT 1 FROM change_requests c
                      WHERE c.deal_id = l.deal_id AND c.status IN ('open', 'in_progress')
                        AND c.type IN ('quantity', 'product'))
)
UPDATE deal_requirements r
   SET quantity = w.quantity, pieces_per_unit = w.per,
       spec = r.spec - 'cartons' - 'carton_units' - 'carton_pcs' - 'carton_plan' - 'carton_source'
  FROM wanted w
 WHERE r.id = w.id
   AND (r.product_id IS NULL OR w.product_id IS NULL OR r.product_id = w.product_id)
   AND regexp_replace(regexp_replace(lower(COALESCE(r.unit, 'pcs')), 's$', ''), '^(pc|piece|unit|)$', 'pc')
     = regexp_replace(regexp_replace(lower(COALESCE(w.unit, 'pcs')), 's$', ''), '^(pc|piece|unit|)$', 'pc')
   AND r.quantity * COALESCE(r.pieces_per_unit, 1) IS DISTINCT FROM w.quantity * w.per;

-- a change that was read back and waited for the buyer's yes
WITH newest AS (
  SELECT DISTINCT ON (q.deal_id) q.deal_id, v.id
    FROM quote_versions v JOIN quotes q ON q.id = v.quote_id
   WHERE v.status IN ('approved', 'sent')
   ORDER BY q.deal_id, v.version_no DESC
), line AS (
  SELECT n.deal_id, n.id AS version_id, (array_agg(l.line_no))[1] AS line_no,
         (array_agg(COALESCE(l.pieces_per_unit, 1)))[1] AS per
    FROM newest n JOIN quote_lines l ON l.quote_version_id = n.id AND l.line_type = 'product'
   GROUP BY n.deal_id, n.id HAVING count(*) = 1
), asked AS (
  SELECT r.deal_id, (array_agg(r.id))[1] AS id
    FROM deal_requirements r WHERE r.deleted_at IS NULL
   GROUP BY r.deal_id HAVING count(*) = 1
), named AS (
  SELECT a.id, l.per, d.pending_change->'quantities'->>(l.line_no::text) AS quantity
    FROM deals d JOIN line l ON l.deal_id = d.id JOIN asked a ON a.deal_id = d.id
   WHERE d.deleted_at IS NULL AND d.stage IN ('QUOTATION', 'NEGOTIATION')
     AND d.pending_change->>'version_id' = l.version_id::text
)
UPDATE deal_requirements r SET quantity = n.quantity::numeric, pieces_per_unit = n.per
  FROM named n WHERE r.id = n.id AND n.quantity ~ '^[0-9]+([.][0-9]+)?$';
UPDATE deal_requirements r SET needed_by = (d.pending_change->>'needed_by')::date
  FROM deals d
 WHERE d.id = r.deal_id AND r.deleted_at IS NULL AND d.deleted_at IS NULL
   AND d.stage IN ('QUOTATION', 'NEGOTIATION')
   AND d.pending_change->>'needed_by' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$';
UPDATE deals SET pending_change = NULL, terms_read_back_version_id = NULL
 WHERE pending_change IS NOT NULL OR terms_read_back_version_id IS NOT NULL;

-- the open below-minimum tasks become price requests of the manager
INSERT INTO change_requests (id, alert_ref, deal_id, quote_version_id, type, buyer_text, fields, status, waits_for,
                             assigned_to, sla_due_at, ask, waits_since, created_at)
SELECT t.id, t.id, t.deal_id, v.id, 'price',
       COALESCE((SELECT e.summary FROM timeline_events e
                  WHERE e.deal_id = t.deal_id AND e.kind = 'message_in' AND e.at <= t.created_at + interval '1 minute'
                  ORDER BY e.at DESC LIMIT 1), 'The buyer asked for a better price'),
       '[]'::jsonb, 'open', 'team',
       COALESCE((SELECT u.id FROM users u WHERE u.role = 'manager' AND u.is_active ORDER BY u.created_at, u.id LIMIT 1),
                (SELECT u.id FROM users u WHERE u.role = 'md' AND u.is_active ORDER BY u.created_at, u.id LIMIT 1),
                t.assigned_user_id),
       COALESCE(t.due_at, t.created_at),
       jsonb_strip_nulls(jsonb_build_object(
         'unit_price', t.payload->>'ask_unit_price',
         'quantity', COALESCE(t.payload->>'ask_quantity',
                              CASE WHEN (w.counts = 'kg' AND l.unit = 'kg')
                                     OR (w.counts LIKE 'unit%' AND l.pieces_per_unit > 1)
                                     OR (w.counts = 'pcs' AND l.unit = 'pcs' AND l.pieces_per_unit = 1)
                                   THEN w.quantity END),
         'currency', COALESCE(v.currency, d.currency), 'unit', COALESCE(l.unit, 'pcs'),
         'pieces_per_unit', COALESCE(l.pieces_per_unit, 1),
         'product', l.description, 'quoted_price', trim_scale(l.unit_price)::text,
         'quoted_quantity', trim_scale(l.quantity)::text)),
       t.created_at, t.created_at
  FROM tasks t
  JOIN deals d ON d.id = t.deal_id
  LEFT JOIN LATERAL (SELECT qv.id, qv.currency FROM quote_versions qv JOIN quotes q ON q.id = qv.quote_id
                      WHERE q.deal_id = t.deal_id AND qv.status IN ('approved','sent')
                      ORDER BY qv.version_no DESC LIMIT 1) v ON true
  LEFT JOIN LATERAL (SELECT ql.unit, COALESCE(ql.pieces_per_unit, 1) AS pieces_per_unit, ql.description,
                            ql.unit_price, ql.quantity
                       FROM quote_lines ql
                      WHERE ql.quote_version_id = v.id AND ql.line_type = 'product'
                      ORDER BY ql.line_no LIMIT 1) l ON true
  LEFT JOIN LATERAL (SELECT replace(m.said[1], ',', '') AS quantity, lower(m.said[2]) AS counts
                       FROM change_requests c
                      CROSS JOIN LATERAL jsonb_array_elements(c.fields) f
                      CROSS JOIN LATERAL (SELECT regexp_match(f->>'requested',
                                                 '^\\s*([0-9][0-9,]*(?:[.][0-9]+)?)\\s*(kg|units?|pcs)\\M', 'i') AS said) m
                      WHERE c.deal_id = t.deal_id AND c.type = 'quantity' AND c.status IN ('open', 'in_progress')
                        AND m.said IS NOT NULL
                      ORDER BY c.created_at DESC LIMIT 1) w ON true
 WHERE t.kind = 'below_range_review' AND t.status = 'open' AND t.deleted_at IS NULL
ON CONFLICT (id) DO NOTHING;
UPDATE tasks t SET status = 'done', done_at = now(), payload = t.payload || '{"outcome": "price_request"}'::jsonb
 WHERE t.kind = 'below_range_review' AND t.status = 'open' AND t.deleted_at IS NULL;
"""

DOWN = """
SET search_path = crm, public;

-- a price request goes back to a task; one that was answered keeps its history on the deal's timeline
INSERT INTO tasks (id, deal_id, kind, assigned_user_id, due_at, status, payload, created_at)
SELECT c.id, c.deal_id, 'below_range_review', c.assigned_to, c.sla_due_at, 'open',
       jsonb_strip_nulls(jsonb_build_object('reason', 'below_range', 'pause_reason', 'below_range',
         'ask_unit_price', c.ask->>'unit_price', 'ask_quantity', c.ask->>'quantity')), c.created_at
  FROM change_requests c
 WHERE c.type = 'price' AND c.status IN ('open','in_progress')
ON CONFLICT (id) DO UPDATE SET status = 'open', done_at = NULL;
UPDATE notifications SET request_id = NULL WHERE request_id IS NOT NULL;
DELETE FROM change_requests WHERE type = 'price';
UPDATE change_requests SET status = 'declined', decline_reason = COALESCE(decline_reason, 'The buyer took it back')
 WHERE status = 'withdrawn';

ALTER TABLE notifications DROP COLUMN IF EXISTS request_id;
ALTER TABLE quote_versions DROP COLUMN IF EXISTS buyer_confirmed_at;
ALTER TABLE negotiation_rounds DROP COLUMN IF EXISTS product_id;
ALTER TABLE negotiation_rounds DROP COLUMN IF EXISTS offered_quantity;
ALTER TABLE deal_requirements DROP COLUMN IF EXISTS product_changed_at;
ALTER TABLE deals DROP COLUMN IF EXISTS order_check;
ALTER TABLE change_requests DROP COLUMN IF EXISTS asked_again_at;
ALTER TABLE change_requests DROP COLUMN IF EXISTS asked_again;
ALTER TABLE change_requests DROP COLUMN IF EXISTS ai_answer;
ALTER TABLE change_requests DROP COLUMN IF EXISTS chat_before;
ALTER TABLE change_requests DROP COLUMN IF EXISTS ask;
ALTER TABLE change_requests DROP COLUMN IF EXISTS waits_since;
ALTER TABLE change_requests DROP COLUMN IF EXISTS waits_for;
ALTER TABLE change_requests DROP CONSTRAINT IF EXISTS change_requests_type_check;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_type_check CHECK (type IN
    ('product','spec','printing','quantity','delivery','samples','payment','question','other'));
ALTER TABLE change_requests DROP CONSTRAINT IF EXISTS change_requests_status_check;
ALTER TABLE change_requests ADD CONSTRAINT change_requests_status_check CHECK (status IN
    ('open','in_progress','resolved','declined'));
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
