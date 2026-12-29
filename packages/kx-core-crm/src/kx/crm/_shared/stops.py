"""Where a buyer asked us to stop (§8.1; #147: a stop counts only on the channel it was said on)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm.models import Consent


async def stop_records(session: AsyncSession, contact_id: uuid.UUID) -> dict[str, Consent]:
    """The channels whose latest consent record is a stop, with that record."""
    stmt = select(Consent).where(Consent.contact_id == contact_id).order_by(Consent.at, Consent.id)
    latest = {row.channel: row for row in (await session.execute(stmt)).scalars()}  # the newest wins
    return {channel: row for channel, row in latest.items() if row.status == "revoked"}


async def stops(session: AsyncSession, contact_id: uuid.UUID) -> dict[str, datetime]:
    """The stopped channels, with the time it was said."""
    return {channel: row.at for channel, row in (await stop_records(session, contact_id)).items()}


async def stopped_channels(session: AsyncSession, contact_id: uuid.UUID) -> set[str]:
    return set(await stops(session, contact_id))
