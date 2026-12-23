"""WP-E10 (CMS-AUTHOR, 2 Dec end-to-end test): the version history shows a person's name, not `user:<uuid>`.

Revision ID: cms_0002
Revises: cms_0001
Create Date: 2026-12-03

* `versions.author_name`: who saved the draft, by name; `versions.published_by_name`: who put it live. Both
  come from the sign-in token's `name` claim (the CRM writes the user's full name into it), because the CMS has
  its own database and never reads the CRM's users table (D48, D54). The CMS's own writers (the website import,
  the CRM product workbook) get a fixed label.
* `author` and `published_by` stay as they are (`user:<uuid>` / `system:...`): the stable id the audit keeps.
* Older versions keep NULL (no backfill: the CMS cannot look the names up); the screens fall back to `author`.

Idempotent (the SQL can be re-run). The downgrade drops the two display columns; no other data depends on them.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "cms_0002"
down_revision = "cms_0001"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = cms, public;

ALTER TABLE versions ADD COLUMN IF NOT EXISTS author_name varchar(200);
ALTER TABLE versions ADD COLUMN IF NOT EXISTS published_by_name varchar(200);
COMMENT ON COLUMN versions.author_name IS
    'WP-E10: the readable name of who saved this version (sign-in token claim `name`); NULL before cms_0002';
COMMENT ON COLUMN versions.published_by_name IS
    'WP-E10: the readable name of who published this version; NULL before cms_0002';
"""

DOWNGRADE_SQL = r"""
SET search_path = cms, public;

ALTER TABLE versions DROP COLUMN IF EXISTS published_by_name;
ALTER TABLE versions DROP COLUMN IF EXISTS author_name;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWNGRADE_SQL)
