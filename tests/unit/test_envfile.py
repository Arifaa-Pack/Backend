"""3 Dec: the `kx` command run from a terminal reads `.env` (Compose's format); a variable already set wins."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from arifaa_pack import envfile
from kx.core.settings import CoreSettings

ENV = """
# comment line
KX_ENV=local
KX_CRM_DSN=postgresql+asyncpg://pack_crm_app:dev@localhost:54321/pack_crm  # the docker Postgres
KX_AUTH__TOTP_ISSUER=Kairox CRM
export KX_PLATFORM_PLAN=free
KX_QUOTED="a # not a comment"
KX_SINGLE='x y'
KX_EMPTY=
KX_NOT_SET=  # only a comment: no value
NOT A LINE
"""


def test_the_compose_format_is_read() -> None:
    values = envfile.parse(ENV)
    assert values["KX_CRM_DSN"] == "postgresql+asyncpg://pack_crm_app:dev@localhost:54321/pack_crm"
    assert values["KX_AUTH__TOTP_ISSUER"] == "Kairox CRM"  # the line uv's --env-file refuses
    assert values["KX_PLATFORM_PLAN"] == "free"
    assert values["KX_QUOTED"] == "a # not a comment" and values["KX_SINGLE"] == "x y"
    assert values["KX_EMPTY"] == "" and "NOT A LINE" not in values
    assert values["KX_NOT_SET"] == ""


def test_a_variable_already_set_wins_and_a_missing_file_is_no_error(tmp_path: Path) -> None:
    file = tmp_path / ".env"
    file.write_text(ENV, encoding="utf-8")
    environ = {"KX_ENV": "production"}
    assert envfile.load(file, environ) == file
    assert environ["KX_ENV"] == "production"  # a container's (or PowerShell's) value is never replaced
    assert environ["KX_AUTH__TOTP_ISSUER"] == "Kairox CRM"
    assert envfile.load(tmp_path / "missing.env", {}) is None
    assert envfile.load(None, {"KX_ENV_FILE": "none"}) is None


def test_the_settings_see_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reason for it all: `uv run kx migrate` used `crm_app:dev@localhost:5432/crm` (the default)."""
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    keys = envfile.parse(ENV)
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("KX_ENV_FILE", raising=False)
    monkeypatch.chdir(tmp_path)  # `.env` of the folder the command runs in
    try:
        assert envfile.load() == Path(".env")
        assert ":54321/pack_crm" in str(CoreSettings().crm_dsn)
    finally:
        for key in keys:
            os.environ.pop(key, None)
