"""D30 circuit breaker / fallback chain and the D34 per-model cost table (official prices, 11 Nov)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from kx.agents.runtime.runs import call_cost
from kx.core.fallback import AllVendorsFailed, CircuitBreaker, FallbackChain


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_breaker_opens_after_three_failures_in_a_minute_then_one_trial_decides() -> None:
    clock = Clock()
    b = CircuitBreaker(clock=clock)
    b.failure()
    clock.t += 61  # the first failure is out of the 60 s window
    b.failure()
    b.failure()
    assert b.state == "closed" and b.allow()
    b.failure()
    assert b.state == "open" and not b.allow()
    clock.t += 300
    assert b.allow() and not b.allow()  # exactly one trial call
    b.failure()
    assert b.state == "open"  # the trial failed: five more minutes
    clock.t += 300
    assert b.allow()
    b.success()
    assert b.state == "closed" and b.allow()


async def test_chain_switches_vendor_and_reports_the_last_resort() -> None:
    switches: list[tuple[str, str, str]] = []

    async def alert(field: str, a: str, b: str) -> None:
        switches.append((field, a, b))

    chain: FallbackChain[str] = FallbackChain("email", "pack", alert=alert)

    async def send(vendor: str) -> str:
        if vendor == "stalwart":
            raise ConnectionError("down")
        return f"sent by {vendor}"

    assert await chain.run(["stalwart", "ses"], send) == ("ses", "sent by ses")
    assert switches == [("email", "stalwart", "ses")]

    async def nothing_works(vendor: str) -> str:
        raise TimeoutError(vendor)

    with pytest.raises(AllVendorsFailed) as err:
        await chain.run(["stalwart", "ses"], nothing_works)
    assert set(err.value.errors) == {"stalwart", "ses"} and switches[-1] == (
        "email",
        "stalwart",
        "last_resort",
    )


def test_costs_follow_the_official_price_table() -> None:
    # Sonnet 5.5: in 2, 5-min write 2.50, read 0.10, out 10 USD per 1M
    sonnet = call_cost("claude-sonnet-5-5", uncached=10_000, cache_write=2_000, cache_read=50_000, output=800)
    assert sonnet == Decimal("0.038")  # 20,000 + 5,000 + 5,000 + 8,000 per 1M
    # Haiku 5.5 up to 100K prompt tokens: 0.10 / 0.125 / 0.01 / 0.50; above: 0.50 / 0.625 / 0.05 / 2.50
    assert call_cost(
        "claude-haiku-5-5", uncached=1_000_000, cache_write=0, cache_read=0, output=0
    ) == Decimal("0.50")
    small = call_cost("claude-haiku-5-5", uncached=20_000, cache_write=0, cache_read=0, output=1_000)
    assert small == Decimal("0.0025")
    # Opus 5.5 (the JUDGE tier, 2 Dec): in 4, 5-min write 5, read 0.20, out 20 USD per 1M; no call is ever free
    opus = call_cost("claude-opus-5-5", uncached=10_000, cache_write=2_000, cache_read=50_000, output=800)
    assert opus == Decimal("0.076")  # 40,000 + 10,000 + 10,000 + 16,000 per 1M
    assert call_cost("some-other-model", uncached=1, cache_write=0, cache_read=0, output=1) is None


def test_gemini_is_counted_by_family_at_the_higher_price() -> None:
    """#328 (16 Dec): the daily AI cap counts Gemini too. Gemini reports the version it ran (the alias
    gemini-pro-latest answers as gemini-3.1-pro-preview), so a Gemini model is priced by its family; Flash
    at its 1 Jan 2027 price, and a cached price the official sources do not give counts as input."""
    flash = call_cost("gemini-3.8-flash", uncached=10_000, cache_write=0, cache_read=50_000, output=800)
    assert flash == Decimal("0.0285")  # 15,000 + 7,500 + 6,000 per 1M (1.50 / 0.15 / 7.50)
    assert (
        call_cost("models/gemini-3.8-flash", uncached=10_000, cache_write=0, cache_read=50_000, output=800)
        == flash
    )
    assert call_cost(
        "gemini-flash-latest", uncached=1_000_000, cache_write=0, cache_read=0, output=0
    ) == Decimal("1.5")
    pro = call_cost("gemini-3.1-pro-preview", uncached=1_000, cache_write=0, cache_read=1_000, output=1_000)
    assert pro == Decimal("0.016")  # 2,000 + 2,000 (cached counted as input) + 12,000 per 1M
    assert (
        call_cost("gemini-pro-latest", uncached=1_000, cache_write=0, cache_read=1_000, output=1_000) == pro
    )
    long = call_cost("gemini-3.1-pro-preview", uncached=250_000, cache_write=0, cache_read=0, output=1_000)
    assert long == Decimal("1.018")  # above 200K prompt tokens: 4 in / 18 out
    lite = call_cost("gemini-3.5-flash-lite", uncached=1_000_000, cache_write=0, cache_read=0, output=0)
    assert lite == Decimal("0.3")
    assert call_cost("gemini-embedding-2", uncached=1, cache_write=0, cache_read=0, output=0) is None
