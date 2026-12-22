"""Load a price file (data/crm/test-prices.xlsx) into the CRM price list. Runs INSIDE the API container
(load_data.ps1 copies the data folder there and calls it):

    python /tmp/kx-data/loaders/load_prices.py /tmp/kx-data/crm/test-prices.xlsx

The file is the CRM's price-list format (sku, min_qty, max_qty, list_price, min_price, currency), checked by
the CRM's own rules (`parse_rows`: known codes, positive numbers, minimum <= list, AED, no overlapping tiers).
Each tier is saved with `add_tier`, the same call as "Add a price tier" in Postman: it is in the audit trail
and makes an item quotable once it has a price (D8).

Only items with NO price yet are priced, so a price a manager set is never overwritten, and running it again
changes nothing. An item whose CRM code got a suffix (two PartNo spellings giving the same code) is found by
its ERP key (columns erp_part_no, brand, erp_unit).
"""

from __future__ import annotations

import asyncio
import io
import sys
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from openpyxl import load_workbook  # type: ignore[import-untyped]
from sqlalchemy import func, select

from kx.core.db import Databases
from kx.core.settings import LogicalDb, get_settings
from kx.crm import Actor
from kx.crm.models import Product, ProductPriceTier
from kx.crm.pricing.price_list_service import add_tier, parse_rows

ACTOR = Actor.system("data-load")


def read_sheet(path: str) -> tuple[list[str], list[tuple[Any, ...]]]:
    with open(path, "rb") as fh:
        sheet = load_workbook(io.BytesIO(fh.read()), read_only=True, data_only=True).active
    rows = list(sheet.iter_rows(values_only=True))
    header = [str(c or "").strip().lower() for c in rows[0]]
    return header, rows[1:]


async def load(path: str) -> int:
    header, rows = read_sheet(path)
    col = {name: i for i, name in enumerate(header)}
    now = datetime.now(UTC)
    dbs = Databases(get_settings(), only={LogicalDb.CRM})
    try:
        async with dbs.transaction(LogicalDb.CRM) as s:
            products = list((await s.execute(select(Product))).scalars())
            by_sku = {p.sku: p for p in products}
            by_key = {(p.erp_part_no, p.brand or "", p.erp_packing): p for p in products if p.erp_part_no}

            def cell(row: tuple[Any, ...], name: str) -> str:
                i = col.get(name)
                return str(row[i] or "").strip() if i is not None and i < len(row) else ""

            fixed: list[tuple[Any, ...]] = []
            for row in rows:
                sku = cell(row, "sku")
                if sku and sku not in by_sku:
                    key = (cell(row, "erp_part_no"), cell(row, "brand"), cell(row, "erp_unit"))
                    if key in by_key:
                        sku = by_key[key].sku
                fixed.append((sku, *row[1:6]))

            parsed, errors = parse_rows(fixed, set(by_sku))
            unknown = sorted({e.row for e in errors if e.field == "sku"})
            other = [e for e in errors if e.field != "sku"]
            if other:
                for e in other:
                    print(f"PROBLEM row {e.row} {e.field}: {e.error}")
                print("nothing saved")
                return 1

            priced_ids = set(
                (
                    await s.execute(select(ProductPriceTier.product_id).group_by(ProductPriceTier.product_id))
                ).scalars()
            )
            tiers_of: dict[str, list[Any]] = defaultdict(list)
            for t in parsed:
                if t.sku in by_sku:  # (a row with an unknown code is reported, not loaded)
                    tiers_of[t.sku].append(t)
            added = skipped = tiers_added = 0
            for sku, tiers in tiers_of.items():
                product = by_sku[sku]
                if product.id in priced_ids:
                    skipped += 1
                    continue
                for t in sorted(tiers, key=lambda t: t.min_qty):
                    await add_tier(
                        s,
                        product.id,
                        min_qty=t.min_qty,
                        max_qty=t.max_qty,
                        list_price=t.list_price,
                        min_price=t.min_price,
                        valid_from=None,
                        now=now,
                        actor=ACTOR,
                    )
                    tiers_added += 1
                added += 1
            quotable = await s.scalar(select(func.count()).where(Product.is_quotable.is_(True)))
        print(f"priced: {added} items ({tiers_added} tiers)")
        print(f"already had a price (left alone): {skipped}")
        print(f"not in the CRM (rows skipped; run the ERP import first): {len(unknown)}")
        print(f"quotable items now: {quotable}")
        return 0
    finally:
        await dbs.dispose()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: python load_prices.py <price file .xlsx>")
    raise SystemExit(asyncio.run(load(sys.argv[1])))
