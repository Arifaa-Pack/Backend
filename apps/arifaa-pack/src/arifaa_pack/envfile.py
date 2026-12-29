"""Read `.env` for the `kx` command run from a terminal (3 Dec: "my code won't load .env").

The settings classes read only real environment variables (`KX_...`); Docker Compose puts `.env` into the
containers (`env_file`), but `uv run kx migrate` on a laptop saw none of it and fell back to the defaults
(`crm_app:dev@localhost:5432/crm`). The `kx` console script now loads `.env` from the folder it runs in before
anything else. A variable already set in the environment always wins, so a container (whose Compose
`environment:` block sets the DSNs) and a PowerShell `$env:KX_...` line behave exactly as before. Tests call
`cli.main` directly and never read a `.env`.

The format is Docker Compose's: `KEY=value`, optional `export `, values in single or double quotes, `#` lines
and ` #` comments after an unquoted value, spaces kept inside a value (`KX_AUTH__TOTP_ISSUER=Kairox CRM`).
`KX_ENV_FILE` names another file; `KX_ENV_FILE=none` reads none.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, MutableMapping
from pathlib import Path


def parse(text: str) -> dict[str, str]:
    """Every `KEY=value` of an env file, in order (a later line wins, as in Compose)."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        if not key or " " in key:
            continue
        values[key] = _value(value.strip())
    return values


def _value(value: str) -> str:
    if value[:1] in ("'", '"'):
        quote = value[0]
        end = value.find(quote, 1)
        if end > 0:
            inner = value[1:end]
            return inner.replace("\\n", "\n") if quote == '"' else inner
    if value.startswith("#"):  # `KEY=  # what it is for`: an empty value (29 Dec: the comment became it)
        return ""
    return value.split(" #", 1)[0].rstrip()


def load(
    path: str | Path | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> Path | None:
    """Put the file's values into the environment, never over one already set. Returns the file read, or
    None when there is none (no file is not an error: a container has no `.env`)."""
    env = os.environ if environ is None else environ
    chosen = path if path is not None else env.get("KX_ENV_FILE", ".env")
    if str(chosen).strip().lower() in ("", "none", "0", "false"):
        return None
    file = Path(chosen)
    if not file.is_file():
        return None
    _fill(env, parse(file.read_text(encoding="utf-8-sig")))
    return file


def _fill(env: MutableMapping[str, str], values: Mapping[str, str]) -> None:
    for key, value in values.items():
        env.setdefault(key, value)
