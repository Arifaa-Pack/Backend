"""4 Dec (the owner): CMS deletes are soft too; the manager and the MD see what was deleted (by whom, when,
why) and restore it.

Revision ID: cms_0003
Revises: cms_0002
Create Date: 2026-12-05

* `deleted_at`, `deleted_by`, `deleted_by_name`, `delete_reason` on documents and media_assets. Deleting a
  document first takes it off the website (unpublish), so the website, the AI's knowledge and the CRM's
  product mirror drop it; restoring brings it back as a DRAFT (never live by itself).
* The unique (collection, key) stays: a deleted document keeps its key, so it can be restored; a new document
  with the same key is refused until the old one is restored or its key changes.

Idempotent. The downgrade drops the columns.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "cms_0003"
down_revision = "cms_0002"
branch_labels = None
depends_on = None

COLUMNS = (
    "ADD COLUMN IF NOT EXISTS deleted_at timestamptz, ADD COLUMN IF NOT EXISTS deleted_by text, "
    "ADD COLUMN IF NOT EXISTS deleted_by_name text, ADD COLUMN IF NOT EXISTS delete_reason text"
)
SQL = (
    f"SET search_path = cms, public;\nALTER TABLE documents {COLUMNS};\nALTER TABLE media_assets {COLUMNS};\n"
)
DROP = (
    "DROP COLUMN IF EXISTS deleted_at, DROP COLUMN IF EXISTS deleted_by, "
    "DROP COLUMN IF EXISTS deleted_by_name, DROP COLUMN IF EXISTS delete_reason"
)
DOWN = f"SET search_path = cms, public;\nALTER TABLE documents {DROP};\nALTER TABLE media_assets {DROP};\n"


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
