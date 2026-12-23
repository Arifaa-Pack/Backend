"""WP-G11 (9 Dec): the runtime DEBUG switch. The server logs INFO; an admin opens DEBUG for everything or for
one deal, for at most 4 hours, without a restart.

The window lives in Redis (`kx:<company>:log_debug`, JSON, expiring with the window itself), so every process
sees the same one: each api, worker, beat and voice process reads it every 15 s in a small background thread
(`start_refresher`) and hands it to `kx.core.logging.set_debug_window`. It is opened and closed by
`kx log debug` (the CLI) or `POST/DELETE /v1/admin/logging/debug` (admin or MD, two-step login); every change
writes one WARNING line `logging.debug_window` (who, scope, until), so SigNoz shows when the server was louder
and why.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from kx.core.causes import with_why
from kx.core.logging import get_logger, set_debug_window
from kx.core.settings import CoreSettings

log = get_logger(__name__)

MAX_MINUTES: Final = 240  # 4 hours: a forgotten window closes itself
REFRESH_SECONDS: Final = 15.0


def redis_key(company: str) -> str:
    return f"kx:{company}:log_debug"


@dataclass(frozen=True, slots=True)
class Window:
    """Who sees DEBUG until when: every line (`all_until`) and / or the lines of single deals."""

    all_until: datetime | None = None
    deals: dict[str, datetime] = field(default_factory=dict)
    set_by: str | None = None

    def live(self, now: datetime) -> Window:
        """The parts still open at `now`."""
        return Window(
            self.all_until if self.all_until and self.all_until > now else None,
            {d: t for d, t in self.deals.items() if t > now},
            self.set_by,
        )

    @property
    def empty(self) -> bool:
        return self.all_until is None and not self.deals

    def last_until(self) -> datetime | None:
        times = [t for t in (self.all_until, *self.deals.values()) if t is not None]
        return max(times) if times else None

    def to_json(self) -> str:
        return json.dumps(
            {
                "all_until": self.all_until.isoformat() if self.all_until else None,
                "deals": {d: t.isoformat() for d, t in self.deals.items()},
                "set_by": self.set_by,
            }
        )

    @classmethod
    def from_json(cls, raw: str | bytes | None) -> Window:
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
            all_until = data.get("all_until")
            return cls(
                datetime.fromisoformat(all_until) if all_until else None,
                {str(d): datetime.fromisoformat(t) for d, t in (data.get("deals") or {}).items()},
                data.get("set_by"),
            )
        except ValueError, TypeError, AttributeError:  # a broken value closes the window, never crashes
            return cls()

    def describe(self) -> str:
        parts = []
        if self.all_until:
            parts.append(f"everything until {self.all_until:%d %b %H:%M} UTC")
        parts.extend(f"deal {d} until {t:%d %b %H:%M} UTC" for d, t in sorted(self.deals.items()))
        return "; ".join(parts) or "closed (INFO only)"


def opened(
    current: Window, *, deal: uuid.UUID | None, minutes: int, who: str, now: datetime | None = None
) -> Window:
    """The window with one more scope open: every line (deal None) or one deal, for `minutes` (max 4 h)."""
    if not 1 <= minutes <= MAX_MINUTES:
        raise ValueError(f"minutes must be between 1 and {MAX_MINUTES} (4 hours)")
    now = now or datetime.now(UTC)
    until = now + timedelta(minutes=minutes)
    live = current.live(now)
    if deal is None:
        return Window(until, live.deals, who)
    return Window(live.all_until, {**live.deals, str(deal): until}, who)


def closed(current: Window, *, deal: uuid.UUID | None, who: str, now: datetime | None = None) -> Window:
    """The window with one deal closed, or everything closed (deal None)."""
    if deal is None:
        return Window(set_by=who)
    live = current.live(now or datetime.now(UTC))
    return Window(live.all_until, {d: t for d, t in live.deals.items() if d != str(deal)}, who)


def _ttl(window: Window, now: datetime) -> int:
    until = window.last_until()
    return max(1, int((until - now).total_seconds()) + 1) if until else 1


def write(client: Any, company: str, window: Window, *, scope: str) -> Window:
    """Store the window (sync Redis client) and write the WARNING line that says who changed it."""
    now = datetime.now(UTC)
    if window.empty:
        client.delete(redis_key(company))
    else:
        client.set(redis_key(company), window.to_json(), ex=_ttl(window, now))
    _announce(window, scope)
    return window


async def awrite(client: Any, company: str, window: Window, *, scope: str) -> Window:
    """`write` for the API's asyncio Redis client."""
    now = datetime.now(UTC)
    if window.empty:
        await client.delete(redis_key(company))
    else:
        await client.set(redis_key(company), window.to_json(), ex=_ttl(window, now))
    _announce(window, scope)
    return window


def _announce(window: Window, scope: str) -> None:
    apply(window)  # this process at once; the others within REFRESH_SECONDS
    until = window.last_until()
    log.warning(
        "logging.debug_window",
        who=window.set_by,
        scope=scope,
        until=until.isoformat() if until else None,
        now_open=window.describe(),
    )


def read(client: Any, company: str) -> Window:
    return Window.from_json(client.get(redis_key(company)))


async def aread(client: Any, company: str) -> Window:
    return Window.from_json(await client.get(redis_key(company)))


def apply(window: Window) -> None:
    live = window.live(datetime.now(UTC))
    set_debug_window(live.all_until, live.deals)


_started: dict[str, int] = {}


def start_refresher(core: CoreSettings) -> bool:
    """Read the window from Redis every 15 s in a daemon thread, once per process (a forked Celery child
    starts its own). Returns False when it was already running in this process. A Redis outage keeps the last
    window (it still expires on its own) and is reported once."""
    if _started.get("pid") == os.getpid():
        return False
    _started["pid"] = os.getpid()
    import redis  # noqa: PLC0415 - sync client: one GET every 15 s, independent of any event loop

    client = redis.Redis.from_url(str(core.redis_url), socket_timeout=5, socket_connect_timeout=5)
    stop = threading.Event()

    def loop() -> None:
        failing = False
        while not stop.is_set():
            try:
                apply(read(client, core.company_code))
                failing = False
            except Exception as exc:  # the logs must never stop a process
                if not failing:
                    log.warning(
                        "logging.debug_window_unreadable",
                        error=f"{type(exc).__name__}: {exc}",
                        **with_why({}, exc),
                    )
                failing = True
            stop.wait(REFRESH_SECONDS)

    threading.Thread(target=loop, name="kx-log-debug-window", daemon=True).start()
    return True
