"""The event loop every `kx` command starts (3 Dec: running the app from a Windows terminal).

Windows' default asyncio loop (Proactor) cannot run psycopg in async mode, which the LangGraph checkpointer
and `kx migrate` use: "Psycopg cannot use the 'ProactorEventLoop' to run in async mode". On Windows every loop
the app starts is a SelectorEventLoop; on Linux (the server and every container) nothing changes.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Coroutine
from typing import Any

WINDOWS: bool = sys.platform == "win32"


def loop_factory() -> Callable[[], asyncio.AbstractEventLoop] | None:
    """SelectorEventLoop on Windows; None (asyncio's default) elsewhere."""
    return asyncio.SelectorEventLoop if WINDOWS else None


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    """`asyncio.run` with the right loop for this platform."""
    return asyncio.run(coro, loop_factory=loop_factory())


def new_loop() -> asyncio.AbstractEventLoop:
    """`asyncio.new_event_loop` with the right loop for this platform (the Celery worker's loop)."""
    factory = loop_factory()
    return factory() if factory is not None else asyncio.new_event_loop()


# uvicorn's `loop=` (uvicorn >= 0.36): a "module:name" is used as the loop factory itself; its own "auto"
# picks Proactor on Windows
UVICORN_LOOP: str = "asyncio:SelectorEventLoop" if WINDOWS else "auto"
