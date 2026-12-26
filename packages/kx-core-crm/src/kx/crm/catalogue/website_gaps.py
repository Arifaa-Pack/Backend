"""#381 (26 Dec, Hamthan): a priced item the website does not show.

Live tests of 23 Dec: the 8325 had a price in the CRM, but its page was not published in the CMS. The AI
offers only what the website shows, so it told every buyer that we have no such product, and nobody here
knew. A priced item for sale needs a published website product; where it has none, the staff see it:

* on the catalogue screen, beside the item (`website_warning` of the product);
* once per item, in one morning message to the manager and the admin (`tell_new_gaps`);
* at the end of a data load (`kx catalogue not-on-website`).

An item a person gave "no website product" on purpose is left alone, and so is everything while the CMS has
published nothing at all (a new database).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core import events as ev
from kx.core.event_payloads import StaffNotice
from kx.crm._shared import staff
from kx.crm._shared.journal import Actor, Emit, record
from kx.crm.catalogue.items import digest
from kx.crm.models import Product, WebsiteProduct
from kx.crm.pricing.api import current_tiers_many

# not_linked: no website product fits the item; not_published: its website product is not on the website
GapReason = Literal["not_linked", "not_published"]
_NAMED: Final = 5  # how many items the morning message names


@dataclass(frozen=True, slots=True)
class WebsiteGap:
    product: Product
    why: GapReason

    def __str__(self) -> str:
        page = self.product.cms_product_id
        return f"{self.product.sku} ({f'its page {page} is not published' if page else 'no website page'})"


async def website_gaps(
    session: AsyncSession, products: Sequence[Product], priced: Collection[uuid.UUID]
) -> dict[uuid.UUID, GapReason]:
    """Which of these products buyers cannot be offered, though they have a price now (`priced`)."""
    rows = await session.execute(
        select(func.lower(WebsiteProduct.cms_id)).where(WebsiteProduct.published.is_(True))
    )
    shown = set(rows.scalars())
    if not shown:
        return {}
    out: dict[uuid.UUID, GapReason] = {}
    for p in products:
        offered = p.sellable and p.is_active and p.is_quotable and p.deleted_at is None and p.id in priced
        if not offered or (p.cms_product_id is None and p.link_manual):
            continue
        if p.cms_product_id is None:
            out[p.id] = "not_linked"
        elif p.cms_product_id.lower() not in shown:
            out[p.id] = "not_published"
    return out


async def not_on_website(session: AsyncSession, now: datetime) -> list[WebsiteGap]:
    """Every priced item for sale that the website does not show, by code."""
    stmt = select(Product).where(
        Product.deleted_at.is_(None),
        Product.sellable.is_(True),
        Product.is_active.is_(True),
        Product.is_quotable.is_(True),
    )
    items = list((await session.execute(stmt.order_by(Product.sku))).scalars())
    tiers = await current_tiers_many(session, [p.id for p in items], now)
    gaps = await website_gaps(session, items, {pid for pid, rows in tiers.items() if rows})
    return [WebsiteGap(p, gaps[p.id]) for p in items if p.id in gaps]


async def tell_new_gaps(session: AsyncSession, now: datetime) -> int:
    """Daily: the items that joined the list since the last message, in one notice to the manager and the
    admin. An item back on the website is forgotten, so it is reported again if it ever drops off."""
    gaps = {g.product.id: g for g in await not_on_website(session, now)}
    known = select(Product).where(or_(Product.website_warned_at.is_not(None), Product.id.in_(list(gaps))))
    new: list[WebsiteGap] = []
    for product in (await session.execute(known.order_by(Product.sku).with_for_update())).scalars():
        gap = gaps.get(product.id)
        if gap is None:
            product.website_warned_at = None
        elif product.website_warned_at is None:
            product.website_warned_at = now
            new.append(gap)
    await session.flush()
    if new:
        await _tell(session, new, now)
    return len(new)


async def _tell(session: AsyncSession, gaps: Sequence[WebsiteGap], now: datetime) -> None:
    people = await staff.catalogue_keepers(session)
    named = "; ".join(str(g) for g in gaps[:_NAMED])
    more = f"; and {len(gaps) - _NAMED} more" if len(gaps) > _NAMED else ""
    what = "1 priced item is" if len(gaps) == 1 else f"{len(gaps)} priced items are"
    text = (
        f"{what} not on the website, so the AI cannot offer it to buyers: {named}{more}. Publish the page in "
        "the CMS, or link the item to its page on the catalogue screen."
    )
    skus = [g.product.sku for g in gaps]
    await record(
        session,
        Actor.system("website_gaps"),
        "catalogue.not_on_website_reported",
        "catalogue",
        "website",
        after={"items": skus},
        emit=Emit(
            ev.STAFF_NOTICE,
            "catalogue",
            "website",
            StaffNotice(
                deal_ref=None,
                notify=tuple({u.id: staff.staff_contact(u) for u in people}.values()),
                text=text,
                key=f"website-gaps:{now:%Y-%m-%d}:{digest('|'.join(skus))}",
            ),
        ),
    )
