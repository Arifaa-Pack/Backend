"""#144 (16 Dec, Hamthan): a mistyped email domain is caught before the message bounces.

Before an email leaves, its domain is checked for mail servers (DNS MX records; a domain without MX that has
an address record still takes mail, RFC 5321 §5.1; a "null MX" `0 .` takes none, RFC 7505). A domain that does
not exist, or takes no mail, blocks the send with the reason `email_domain` (the message is kept as failed and
the CRM shows why). DNS that does not answer never blocks a send: a mail-server check must not stop email
during a DNS outage. Answers are kept for a day per domain (a mistyped domain stays mistyped).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Final, Protocol

import dns.asyncresolver
import dns.exception
import dns.resolver

from kx.core.logging import get_logger

log = get_logger(__name__)

TIMEOUT: Final = 3.0  # seconds for the whole lookup
KEEP: Final = timedelta(days=1)

# (domain, record type) -> the records' text; raises dns.resolver.NXDOMAIN / NoAnswer like dnspython
Lookup = Callable[[str, str], Awaitable[list[str]]]


class DomainCheck(Protocol):
    async def takes_mail(self, domain: str) -> bool | None:
        """True: the domain takes mail; False: it does not exist or takes none; None: DNS did not answer."""
        ...


async def _dns_lookup(domain: str, rtype: str) -> list[str]:
    resolver = dns.asyncresolver.Resolver()
    resolver.lifetime = TIMEOUT
    answer = await resolver.resolve(domain, rtype)
    return [r.to_text() for r in answer]


class DnsDomainCheck:
    """The outbound gate's mail-server check (`kx.automation.outbound.service.OutboundService`)."""

    def __init__(self, lookup: Lookup = _dns_lookup, clock: Callable[[], datetime] | None = None) -> None:
        self._lookup = lookup
        self._clock = clock or (lambda: datetime.now(UTC))
        self._known: dict[str, tuple[bool, datetime]] = {}

    async def takes_mail(self, domain: str) -> bool | None:
        domain = domain.strip().lower().rstrip(".")
        if not domain:
            return False
        if (kept := self._known.get(domain)) is not None and kept[1] > self._clock():
            return kept[0]
        verdict = await self._ask(domain)
        if verdict is not None:
            self._known[domain] = (verdict, self._clock() + KEEP)
        return verdict

    async def _ask(self, domain: str) -> bool | None:
        try:
            records = await self._lookup(domain, "MX")
            return not all(r.split()[-1] in {".", ""} for r in records)  # RFC 7505: "0 ." takes no mail
        except dns.resolver.NXDOMAIN:
            return False
        except dns.resolver.NoAnswer:
            return await self._has_address(domain)
        except (dns.exception.DNSException, OSError) as exc:
            log.warning(
                "email.mx_unanswered",
                domain=domain,
                error=type(exc).__name__,
                cause="dns_unanswered",
                fix="the DNS server did not answer: the email was sent unchecked; check the server's DNS",
            )
            return None

    async def _has_address(self, domain: str) -> bool | None:
        for rtype in ("A", "AAAA"):
            try:
                if await self._lookup(domain, rtype):
                    return True
            except dns.resolver.NoAnswer, dns.resolver.NXDOMAIN:
                continue
            except dns.exception.DNSException, OSError:
                return None
        return False
