"""WP-E3 (2 Dec e2e test): published content reaches the AI even while the embedding server is down.

Revision ID: agents_0009
Revises: agents_0008
Create Date: 2026-12-02

The fallback plan answers knowledge questions with full-text search when the embedding call fails. Indexing had
no such fallback: `kb_chunks.embedding` was NOT NULL, so a publish while the embedding server was unreachable
failed five times and was dropped, and the knowledge base stayed empty (live test: 243 failed
`kb.content_published` jobs, 0 chunks). Chunks may now be stored without a vector (`embedding_model = 'none'`):
full-text search finds them at once and `kx reindex` adds the vectors when the server is back.

Idempotent. The downgrade first deletes the chunks that have no vector (the next publish or `kx reindex`
re-creates them), then restores NOT NULL.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "agents_0009"
down_revision = "agents_0008"
branch_labels = None
depends_on = None

SQL = r"""
SET search_path = agents, public;

ALTER TABLE kb_chunks ALTER COLUMN embedding DROP NOT NULL;
"""

DOWNGRADE_SQL = r"""
SET search_path = agents, public;

DELETE FROM kb_chunks WHERE embedding IS NULL;
ALTER TABLE kb_chunks ALTER COLUMN embedding SET NOT NULL;
"""


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWNGRADE_SQL)
