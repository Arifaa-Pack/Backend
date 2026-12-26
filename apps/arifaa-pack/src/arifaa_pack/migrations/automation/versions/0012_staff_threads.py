"""#382 (27 Dec): a notice to our own staff leaves no deal on the staff member's thread.

Revision ID: automation_0012
Revises: automation_0011
Create Date: 2026-12-27

Every approval alert and staff notice wrote its deal onto the thread of the staff member who got it. An answer the
AI started for that deal was then sent to the newest thread of the deal, which could be the salesperson's own, and a
staff member who replied to a notice was read as the buyer of that deal. New notices no longer write it
(`outbound.service`); this takes the deal off the threads that already carry one. A tester who is staff and buyer at
the same address loses nothing: without a deal on the thread the CRM finds the buyer's deal by the address, as for a
first message. Run again it changes only what a notice wrote. Nothing to put back on the way down.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "automation_0012"
down_revision = "automation_0011"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = automation, public;

UPDATE threads t SET deal_ref = NULL
WHERE t.deal_ref IS NOT NULL
  AND EXISTS (SELECT 1 FROM outbound_messages o
              WHERE o.thread_id = t.id AND o.kind IN ('approval_alert', 'md_notice'));
"""

DOWN = r"""
SET search_path = automation, public;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
