"""Schema migrations: one Alembic script directory per logical database (crm, automation, agents).

Revision 0001 of each applies the reviewed DDL in db/ddl (the source of truth for v1); later revisions are
ordinary Alembic ops. Migrations run as the database's owning app role over psycopg (sync driver: it runs
multi-statement DDL with $$ bodies without prepared statements), directly to Postgres (port 5432, never
through PgBouncer: `KX_MIGRATE_<DB>_DSN`). Extensions are pre-created by
`infra/server/postgres/db_bootstrap.sh`
as the superuser (CREATE EXTENSION IF NOT EXISTS is then a no-op for the app role). The LangGraph checkpoint
tables are created here too (`setup_checkpointer`), so app processes behind PgBouncer never run DDL.
"""

from __future__ import annotations

import os
import pathlib
from collections.abc import Iterable
from typing import Any, cast

import psycopg
from alembic import command, op
from alembic.config import Config

from kx.core.logging import get_logger
from kx.core.settings import CoreSettings, LogicalDb, get_settings

log = get_logger(__name__)
HERE = pathlib.Path(__file__).resolve().parent
DDL_FILES = {
    LogicalDb.CRM: "01_crm.sql",
    LogicalDb.AUTOMATION: "02_automation.sql",
    LogicalDb.AGENTS: "03_agents.sql",
}


def ddl_dir() -> pathlib.Path:
    """KX_DDL_DIR (container: /app/db/ddl) or the repo's db/ddl when running from a checkout."""
    if env := os.environ.get("KX_DDL_DIR"):
        return pathlib.Path(env)
    for parent in HERE.parents:
        candidate = parent / "db" / "ddl"
        if candidate.is_dir():
            return candidate
    raise FileNotFoundError("db/ddl not found; set KX_DDL_DIR")


def migration_dsn(db: LogicalDb, settings: CoreSettings | None = None) -> str:
    """KX_MIGRATE_<DB>_DSN override, else the app DSN switched to the psycopg driver."""
    if env := os.environ.get(f"KX_MIGRATE_{db.name}_DSN"):
        return env
    return (settings or get_settings()).dsn_for(db).replace("+asyncpg", "+psycopg", 1)


def config(db: LogicalDb, dsn: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(HERE / db.value))
    cfg.attributes["dsn"] = dsn or migration_dsn(db)
    cfg.attributes["logical_db"] = db
    return cfg


def upgrade(
    dbs: Iterable[LogicalDb] = tuple(LogicalDb),
    revision: str = "head",
    dsns: dict[LogicalDb, str] | None = None,
) -> None:
    for db in dbs:
        dsn = (dsns or {}).get(db)
        if revision == "head" and (newer := _newer(db, dsn)) is not None:
            log.warning(
                "migrate.database_newer",
                database=db.value,
                revision=newer,
                cause="older_code",
                fix="this version is older than the database (a rollback): nothing is migrated. What the "
                "newer version saved stays; docs/DEDICATED_SERVER_SETUP.md Part 7 says when to restore the "
                "copy made before the update",
            )
            continue
        command.upgrade(config(db, dsn), revision)


def _newer(db: LogicalDb, dsn: str | None = None) -> str | None:
    """The revision in the database when this code does not know it (29 Dec): the previous version is started
    again after an update. Alembic stopped there ("Can't locate revision"), so the documented way back never
    came up."""
    from alembic.script import ScriptDirectory  # noqa: PLC0415

    held, _ = status(db, dsn)
    known = {r.revision for r in ScriptDirectory.from_config(config(db, dsn)).walk_revisions()}
    return held if held is not None and held not in known else None


def setup_checkpointer(dsn: str | None = None) -> None:
    """D48: create / upgrade the LangGraph checkpoint tables in the agents database (idempotent). Runs on a
    direct connection: the saver's setup uses CREATE INDEX CONCURRENTLY, which PgBouncer transaction mode
    cannot carry."""
    from arifaa_pack import aio  # noqa: PLC0415
    from kx.agents import open_checkpointer  # noqa: PLC0415 - the app may import every package

    async def run() -> None:
        async with open_checkpointer(dsn or migration_dsn(LogicalDb.AGENTS), max_size=1, setup=True):
            pass

    aio.run(run())


def current(db: LogicalDb, dsn: str | None = None) -> None:
    command.current(config(db, dsn), verbose=True)


def status(db: LogicalDb, dsn: str | None = None) -> tuple[str | None, str | None]:
    """(revision in the database, head revision of the code) for `kx first-run` (18 Nov)."""
    from alembic.runtime.migration import MigrationContext  # noqa: PLC0415
    from alembic.script import ScriptDirectory  # noqa: PLC0415
    from sqlalchemy import create_engine  # noqa: PLC0415

    cfg = config(db, dsn)
    head = ScriptDirectory.from_config(cfg).get_current_head()
    engine = create_engine(cfg.attributes["dsn"])
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(
                conn, opts={"version_table": "alembic_version", "version_table_schema": "public"}
            )
            return ctx.get_current_revision(), head
    finally:
        engine.dispose()


def apply_ddl_file(db: LogicalDb) -> None:
    """Used by each baseline revision: execute the whole reviewed DDL file in the migration transaction."""
    execute_sql((ddl_dir() / DDL_FILES[db]).read_text(encoding="utf-8"))


def execute_sql(sql: str) -> None:
    """Run a multi-statement SQL script inside the migration transaction.

    Raw psycopg cursor with params=None: no %-placeholder or :bind parsing (the scripts contain regexes,
    LIKE '%' and ::casts), and $$ bodies run as written."""
    dbapi = cast("psycopg.Connection[Any]", op.get_bind().connection.dbapi_connection)
    with dbapi.cursor() as cur:
        cur.execute(sql.encode())
