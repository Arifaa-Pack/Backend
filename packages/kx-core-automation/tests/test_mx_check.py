"""#144 (16 Dec, Hamthan): an email's domain is checked for mail servers before it is sent."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import dns.exception
import dns.resolver
import pytest

from kx.automation.email.mx import DnsDomainCheck

RECORDS: dict[tuple[str, str], list[str] | type[Exception]] = {
    ("arifapack.com", "MX"): ["10 mail.arifapack.com."],
    ("gmial.co", "MX"): dns.resolver.NXDOMAIN,  # a mistyped domain that does not exist
    ("noreply.test", "MX"): ["0 ."],  # RFC 7505 null MX: takes no mail
    ("bare.test", "MX"): dns.resolver.NoAnswer,  # no MX but an address record: takes mail (RFC 5321)
    ("bare.test", "A"): ["192.0.2.10"],
    ("empty.test", "MX"): dns.resolver.NoAnswer,
    ("empty.test", "A"): dns.resolver.NoAnswer,
    ("empty.test", "AAAA"): dns.resolver.NoAnswer,
    ("slow.test", "MX"): dns.exception.Timeout,
}


class Lookups:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    async def __call__(self, domain: str, rtype: str) -> list[str]:
        self.asked.append((domain, rtype))
        found = RECORDS.get((domain, rtype), dns.resolver.NoAnswer)
        if isinstance(found, type):
            raise found
        return found


@pytest.mark.parametrize(
    ("domain", "verdict"),
    [
        ("arifapack.com", True),
        ("ArifaPack.COM.", True),
        ("gmial.co", False),
        ("noreply.test", False),
        ("bare.test", True),
        ("empty.test", False),
        ("slow.test", None),  # DNS did not answer: never a block
    ],
)
async def test_whether_a_domain_takes_mail(domain: str, verdict: bool | None) -> None:
    assert await DnsDomainCheck(Lookups()).takes_mail(domain) is verdict


async def test_an_answer_is_kept_for_a_day_and_an_unanswered_one_is_not() -> None:
    now = [datetime(2026, 12, 16, tzinfo=UTC)]
    lookups = Lookups()
    check = DnsDomainCheck(lookups, clock=lambda: now[0])
    for _ in range(3):
        await check.takes_mail("gmial.co")
        await check.takes_mail("slow.test")
    assert lookups.asked.count(("gmial.co", "MX")) == 1 and lookups.asked.count(("slow.test", "MX")) == 3
    now[0] += timedelta(days=1, minutes=1)
    await check.takes_mail("gmial.co")
    assert lookups.asked.count(("gmial.co", "MX")) == 2
