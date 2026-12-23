"""#353 (19 Dec, Hamthan): one packing field. A product's packing text moves from `qty` into "Pieces per
unit" (`specs.pieces_per_carton`) in every stored version, drafts and history included.

Revision ID: cms_0004
Revises: cms_0003
Create Date: 2026-12-19

* The text moves word for word ("1 x 1000 pcs"), only where "Pieces per unit" is still empty; `qty` is then
  removed. The AI's knowledge text and the site map read the same words from the new place, and the public
  API keeps a read-only `qty` copy for the website (`kx.cms.content.reader.public_shape`).
* "Units per shipping carton" (`specs.units_per_carton`, #284) is not touched.

Idempotent (a version without `qty` is left alone). The downgrade copies "Pieces per unit" back into `qty`.
"""

from __future__ import annotations

from arifaa_pack.migrations import execute_sql

revision = "cms_0004"
down_revision = "cms_0003"
branch_labels = None
depends_on = None


def _move(locale: str) -> str:
    loc = f"v.data->'{locale}'"
    specs = f"(CASE WHEN jsonb_typeof({loc}->'specs') = 'object' THEN {loc}->'specs' ELSE '{{}}'::jsonb END)"
    return f"""
UPDATE versions v
SET data = jsonb_set(
    v.data, '{{{locale}}}',
    CASE WHEN coalesce({loc}->>'qty', '') <> '' AND coalesce({loc}->'specs'->>'pieces_per_carton', '') = ''
         THEN jsonb_set(({loc}) - 'qty', '{{specs}}',
                        {specs} || jsonb_build_object('pieces_per_carton', {loc}->'qty'))
         ELSE ({loc}) - 'qty'
    END)
FROM documents d
WHERE d.id = v.document_id AND d.collection = 'products'
  AND jsonb_typeof({loc}) = 'object' AND ({loc}) ? 'qty';
"""  # noqa: S608 - the two fixed locale codes, no outside input


def _back(locale: str) -> str:
    loc = f"v.data->'{locale}'"
    return f"""
UPDATE versions v
SET data = jsonb_set(v.data, '{{{locale},qty}}', {loc}->'specs'->'pieces_per_carton')
FROM documents d
WHERE d.id = v.document_id AND d.collection = 'products'
  AND jsonb_typeof({loc}) = 'object' AND NOT ({loc}) ? 'qty'
  AND coalesce({loc}->'specs'->>'pieces_per_carton', '') <> '';
"""  # noqa: S608 - the two fixed locale codes, no outside input


SQL = "SET search_path = cms, public;\n" + _move("en") + _move("ar")
DOWN = "SET search_path = cms, public;\n" + _back("en") + _back("ar")


def upgrade() -> None:
    execute_sql(SQL)


def downgrade() -> None:
    execute_sql(DOWN)
