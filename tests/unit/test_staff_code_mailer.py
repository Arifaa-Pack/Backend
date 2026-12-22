"""#256 (16 Dec, Hamthan): a staff sign-in code never hangs on a mail server that does not answer. Each mail
vendor gets STAFF_CODE_TIMEOUT seconds (ARIFA-008); a silent one is skipped for the next, and when every
vendor fails the login screen gets 503 at once ("use your authenticator"), not after the client's 30 s."""

from __future__ import annotations

import asyncio
import time

import pytest

from arifaa_pack import adapters
from arifaa_pack.adapters import StaffCodeMailer
from kx.core.errors import Unavailable

REAL_TIMEOUT = adapters.STAFF_CODE_TIMEOUT  # read before the fixture shortens it for the tests


class _Silent:
    """A mail server that accepts the connection and never answers."""

    async def send(self, *, to_address: str, subject: str, body: str) -> None:
        await asyncio.Event().wait()


class _Working:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, *, to_address: str, subject: str, body: str) -> None:
        self.sent.append(to_address)


@pytest.fixture(autouse=True)
def _short_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapters, "STAFF_CODE_TIMEOUT", 0.05)


async def test_a_silent_mail_server_gives_503_quickly() -> None:
    started = time.monotonic()
    with pytest.raises(Unavailable):
        await StaffCodeMailer([_Silent(), _Silent()]).send_code("md@arifa.test", "Your code", "123456")
    assert time.monotonic() - started < 2  # two vendors at 0.05 s each, never the client's 30 s


async def test_a_silent_first_vendor_falls_back_to_the_next() -> None:
    working = _Working()
    await StaffCodeMailer([_Silent(), working]).send_code("md@arifa.test", "Your code", "123456")
    assert working.sent == ["md@arifa.test"]


def test_the_real_timeout_stays_well_under_the_clients_30_seconds() -> None:
    assert 0 < REAL_TIMEOUT <= 10
