"""Long-lived collaborators every CRM service needs. Build one per process and inject it."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from kx.core.auth import TokenIssuer
from kx.core.contracts import ClickToCall, MessageSender, PushSender, StaffMailer
from kx.core.killswitch import KillSwitchLadder
from kx.core.passwords import SeedBox
from kx.core.settings import AuthSettings
from kx.crm._shared.settings import SettingsService
from kx.crm.auth.api import AuthThrottle, MemoryThrottle
from kx.crm.pricing.api import FxSource
from kx.crm.quotes.api import Letterhead, PdfUploader, QuoteRenderer


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class CrmDeps:
    """`clock` is injectable so timers (approval window, staleness, retention) are testable."""

    uploader: PdfUploader
    settings: SettingsService = field(default_factory=SettingsService)
    renderer: QuoteRenderer = field(default_factory=QuoteRenderer)
    letterhead: Letterhead = field(default_factory=Letterhead)
    company_code: str = "pack"
    base_currency: str = "AED"
    clock: Callable[[], datetime] = utcnow
    # ---- staff login (D26)
    tokens: TokenIssuer | None = None
    mailer: StaffMailer | None = None
    seed_box: SeedBox | None = None
    auth: AuthSettings = field(default_factory=AuthSettings)
    throttle: AuthThrottle = field(default_factory=MemoryThrottle)  # M3: the app wires the Redis one
    # ---- §14 the salesperson writes to the buyer from the CRM inbox (through OutboundService)
    sender: MessageSender | None = None
    caller: ClickToCall | None = None  # §14 click-to-call through the company number
    fx_source: FxSource | None = None  # 18 Nov automatic daily FX rates (kx.crm.pricing.fx)
    kill_switch: KillSwitchLadder | None = None  # D35 ladder, set from the admin screen
    # #299 (16 Dec): the "continue the chat" link for a deal (the app signs it; None = no website set)
    continue_link: Callable[[uuid.UUID], str | None] | None = None
    push: PushSender | None = None  # D71 (#2): browser notifications for staff (None: VAPID not set)
    # #149 (16 Dec): the company's Telegram bot (@username) and the secret that signs a staff member's link to
    # it; None = Telegram is not set up
    telegram_bot: str | None = None
    link_secret: str | None = None
    # CRM-18 (WP-E9): production refuses to issue a quote while the printed letterhead has a placeholder;
    # local and staging send it (test data), as the startup check only warns there
    production: bool = False
    # LOCAL STACK ONLY (21 Dec): the e-mailed sign-in code is also written to the API log, so staff can
    # sign in on a PC with no mail server; the app sets it only when KX_ENV=local, never staging or production
    log_staff_codes: bool = False

    def now(self) -> datetime:
        return self.clock()
