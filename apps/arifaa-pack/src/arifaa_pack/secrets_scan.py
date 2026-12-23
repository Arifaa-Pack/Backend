"""WP-G9 (9 Dec): every configured secret registered with the log scrubber before the first log line.

Hamthan's rule for the server (9 Dec): the logs, SigNoz and Phoenix show everything a local debug run shows,
"only secrets hidden". `kx.core.logging.scrub` hides any value registered here wherever it appears (a stack
trace's variables, a vendor's error message, a URL), on top of the credential formats and secret-sounding
names it knows itself. Registered: every SecretStr of the core, app and automation settings (nested groups
too), the passwords inside DSNs and URLs, and every environment variable whose name says it holds a key,
token, secret or password. Called by each process (api, worker, beat, voice) before `configure_from_settings`.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Final

from kx.core.logging import mark_secrets_scanned, register_secrets, secret_count, secrets_of
from kx.core.settings import CoreSettings

_SECRET_ENV: Final = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL", re.IGNORECASE)
_URL_ENV: Final = re.compile(r"(_DSN|_URL|_URI)$", re.IGNORECASE)
_DSN_PASSWORD: Final = re.compile(r"://[^:/@\s]*:([^@\s/]+)@")
# names that hold an identifier, not the secret itself (a key id is printed in JWT headers anyway)
_NOT_SECRET_ENV: Final = re.compile(r"(KEY_ID|_PUBLIC_KEY|KEY_FILE)$", re.IGNORECASE)


def env_secrets(environ: Mapping[str, str]) -> list[str]:
    """The secret values among environment variables: by name (…_KEY, …_TOKEN, …_SECRET, …_PASSWORD), and
    the password part of every …_DSN / …_URL. The test database's DSN is skipped (its password is a dev
    default that would erase ordinary words)."""
    found: list[str] = []
    for name, value in environ.items():
        if not value or name.upper().startswith("KX_TEST_"):
            continue
        if _URL_ENV.search(name):
            found.extend(_DSN_PASSWORD.findall(value))
        elif _SECRET_ENV.search(name) and not _NOT_SECRET_ENV.search(name):
            found.append(value)
    return found


def register_app_secrets(core: CoreSettings, environ: Mapping[str, str] | None = None) -> int:
    """Register every secret this process knows; returns how many values the scrubber now holds. A settings
    class that cannot be built here (a broken env value) is skipped: the process fails on it later, with its
    own error, and the other secrets are still registered."""
    from arifaa_pack.config import AppSettings  # noqa: PLC0415 - settings read at call time, not import time
    from kx.automation import AutomationSettings  # noqa: PLC0415

    values = secrets_of(core)
    complete = True
    for build in (AppSettings, AutomationSettings):
        try:
            values.extend(secrets_of(build()))
        except Exception:  # the process reports a bad setting itself, with a clear message
            complete = False
    values.extend(env_secrets(os.environ if environ is None else environ))
    register_secrets(values)
    if complete:  # production allows the detail switches only after a full scan (check_debug_logging)
        mark_secrets_scanned()
    return secret_count()
