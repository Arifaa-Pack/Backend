"""Build the data folder from what the project already has (4 Dec 2026; safe to commit since 17 Dec, #259).

Run from the repo root with the project venv, whenever the website or the ERP file changes:

    .venv/Scripts/python.exe data/build/build_data.py
    .venv/Scripts/python.exe data/build/build_data.py --website F:/somewhere/Website --erp "docs/ERP.xlsx"
    .venv/Scripts/python.exe data/build/build_data.py --only crm     # only the two CRM files

It (re)writes:
  data/cms/catalogue.json   the website's src/data/catalogue.json (product families, 78 products), with `href`
                            filled from `legacyPage` (the importer reads `href` for the old site's addresses)
  data/cms/clients.json     the website's src/data/clients.json (industries, stories, client logos)
  data/cms/cms_seed.json    the app's seed: site settings, page layouts with their section ids, tour chapters,
                            stations, family synonyms, ERP match words, which products have a photo
  data/cms/arabic.json      English -> Arabic: the app's seed dictionary, updated with the website's own
                            src/i18n/ar.ts and ar-client.ts (the website wins: it is the newer wording)
  data/crm/erp-stock.xlsx   Arifa's ERP stock list (docs/arifa-actual-current-stock.xlsx, on the PC only: git
                            ignores it) WITHOUT its cost columns: the cost is for the manager and the MD only
                            (#112), and this folder is committed for the frontend developers (#259)
  data/crm/test-prices.xlsx made-up TEST prices for every for-sale ERP item (see TEST_POINTS): never worked
                            out from the cost, so they say nothing about Arifa's costs or prices

data/automation/*.json (test channels and message templates) are written by hand, not here.
Without a website clone the app's seed copies of catalogue.json and clients.json are used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook  # type: ignore[import-untyped]
from openpyxl.styles import Font  # type: ignore[import-untyped]

from kx.crm.catalogue.erp_import import parse
from kx.crm.catalogue.items import for_sale, is_retail, item_code, measure, pack_size, pieces_per_pack

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
SEED = REPO / "apps/arifaa-pack/src/arifaa_pack/seed"

# #259 (16 Dec): the committed data holds no cost and nothing worked out from one. TEST prices are made
# up: each for-sale item gets one of these prices for one piece (or kg, roll ...) of what a buyer orders,
# chosen by a hash of its PartNo without the variant number and its unit, so an item gets the same price on
# every PC and its colour or brand variants share it (500ML-01 clear, 500ML-02 black). NOT Arifa's prices.
TEST_POINTS: dict[str, tuple[str, ...]] = {
    "pcs": ("0.05", "0.07", "0.09", "0.12", "0.15", "0.19", "0.24", "0.30", "0.38", "0.48"),
    "retail": ("0.60", "0.85", "1.10", "1.50", "2.00", "2.75"),  # packs of 20 pieces or fewer (#92)
    "kg": ("9.50", "11.00", "12.50", "14.00", "16.00", "18.50"),
    "roll": ("4.50", "6.00", "8.50", "12.00", "16.50", "22.00"),
    "carton": ("35.00", "48.00", "62.00", "80.00", "105.00"),
    "packet": ("2.25", "3.50", "5.00", "7.50", "10.00"),
}
#   (from how many ERP packs, list price = point x, minimum price = point x): room for the §12.2 price ladder.
#   #362 (26 Dec, the units standard): an item sold in packs of pieces (`1*500 PCS`) is priced per unit
#   (the piece point x the pieces, in fils) with tiers in units (1-9 units, 10 units and more); a kg pack
#   or an item sold loose keeps tiers in kg or pieces, priced per kg or piece.
TIERS: tuple[tuple[int, Decimal, Decimal], ...] = (
    (1, Decimal("1.00"), Decimal("0.90")),
    (10, Decimal("0.94"), Decimal("0.846")),
)
# The live scenarios (live-test/scripts/live_scenarios.py: MIN_650 and the buyers' asks in s02 and s03)
# quote the 650 ml clear container at these TEST figures: (list, minimum) per tier, per unit of 500 pcs
# (#362; per piece they were 0.1200 / 0.1080 and 0.1127 / 0.1016, the ones the test stacks were loaded with).
PINNED: dict[str, tuple[tuple[str, str], ...]] = {
    "650ML|1*500 PCS": (("60.00", "54.00"), ("56.35", "50.80")),
}
_VARIANT = re.compile(r"-\d{1,2}$")  # 500ML-01 / 500ML-02: one product in two colours
COST_HEADER = re.compile(r"cost", re.IGNORECASE)  # CostPrice, CostValue: never in the committed copy
PRICE_STEP = Decimal("0.0001")  # AED per piece (or kg), 4 decimals
FILS = Decimal("0.01")  # AED per unit of an item sold in packs (#362)
PRICE_COLUMNS = (
    "sku",
    "min_qty",
    "max_qty",
    "list_price",
    "min_price",
    "currency",
)  # the CRM's import format
INFO_COLUMNS = ("erp_part_no", "brand", "erp_unit", "description", "note")

# "  \"English\": \"Arabic\",": one entry of the website's TS dictionaries (comments and code lines are
# skipped)
_TS_ENTRY = re.compile(r'^\s*("(?:[^"\\]|\\.)*")\s*:\s*("(?:[^"\\]|\\.)*")\s*,?\s*$')


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def ts_dictionary(path: Path) -> dict[str, str]:
    """The entries of one of the website's Arabic dictionaries (src/i18n/ar.ts): a flat TS object literal."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if m := _TS_ENTRY.match(line):
            out[json.loads(m.group(1))] = json.loads(m.group(2))
    return out


def build_cms(website: Path | None) -> dict[str, int]:
    src = website / "src/data" if website else None
    use_site = bool(src and (src / "catalogue.json").exists())
    catalogue = read_json((src if use_site else SEED) / "catalogue.json")  # type: ignore[operator]
    for p in catalogue.get("products", []):
        if p.get("legacyPage") and not p.get("href"):
            p["href"] = p["legacyPage"]
    write_json(DATA / "cms/catalogue.json", catalogue)
    write_json(DATA / "cms/clients.json", read_json((src if use_site else SEED) / "clients.json"))  # type: ignore[operator]
    shutil.copyfile(SEED / "cms_seed.json", DATA / "cms/cms_seed.json")

    arabic: dict[str, str] = read_json(SEED / "arabic.json")
    if website:
        for name in ("ar.ts", "ar-client.ts"):
            arabic.update(ts_dictionary(website / "src/i18n" / name))
    write_json(DATA / "cms/arabic.json", arabic)
    print(f"cms: catalogue and clients from {'the website clone' if use_site else 'the app seed'}")
    return {
        "families": len(catalogue.get("families", [])),
        "products": len(catalogue.get("products", [])),
        "arabic entries": len(arabic),
    }


def _price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_STEP, rounding=ROUND_HALF_UP)


def _qty(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


def _test_point(family: str, kind: str) -> Decimal:
    """The made-up TEST price of one piece (kg, roll ...) of an item: the same for the same family everywhere,
    and nothing in it comes from the ERP cost (#259)."""
    points = TEST_POINTS.get(kind, TEST_POINTS["pcs"])
    return Decimal(points[hashlib.sha256(family.encode()).digest()[0] % len(points)])


def _test_prices(part_no: str, description: str, unit: str) -> list[tuple[Decimal, Decimal]]:
    """(list, minimum) per tier of TIERS: the pinned figures of the live scenarios, else a made-up point
    shared by the item's colour and brand variants (same PartNo without its variant number, same unit).
    #362: per unit (in fils, the minimum rounded up) for an item sold in packs of pieces, else per piece or
    kg."""
    family = f"{_VARIANT.sub('', part_no.strip().upper())}|{unit}"
    if family in PINNED:
        return [(Decimal(lst), Decimal(mn)) for lst, mn in PINNED[family]]
    point = _test_point(family, "retail" if is_retail(part_no, description, unit) else measure(unit))
    if (per := pieces_per_pack(unit) or 1) > 1:
        out = []
        for _, lst, mn in TIERS:
            list_price = (point * lst * per).quantize(FILS, rounding=ROUND_HALF_UP)
            minimum = (point * mn * per).quantize(FILS, rounding=ROUND_CEILING)
            out.append((list_price, min(minimum, list_price)))
        return out
    return [(_price(point * lst), _price(point * mn)) for _, lst, mn in TIERS]


def build_prices(erp_file: Path) -> dict[str, int]:
    """One row per tier, in the CRM's price-list columns, plus the ERP key so the loader can find an item
    whose CRM code got a suffix (two PartNo spellings giving the same code). The prices are made up (#259)."""
    rows, problems = parse(erp_file.read_bytes())
    for p in problems:
        print("erp file:", p)
    wb = Workbook()
    wb.properties.creator = "data/build/build_data.py"
    ws = wb.active
    ws.title = "Price tiers"
    ws.append(PRICE_COLUMNS + INFO_COLUMNS)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    priced = not_for_sale = 0
    for r in rows:
        if not for_sale(r.part_no, r.description):
            not_for_sale += 1
            continue
        code = item_code(r.part_no, r.brand, r.unit)
        # #362: an item sold in packs of pieces counts units (1 unit = one pack); else pieces or kg
        pack = Decimal(1) if (pieces_per_pack(r.unit) or 1) > 1 else pack_size(r.unit)
        step = Decimal(1) if pack == pack.to_integral_value() else Decimal("0.01")
        prices = _test_prices(r.part_no, r.description, r.unit)
        tiers = [(_qty(pack * n), lst, mn) for (n, _, _), (lst, mn) in zip(TIERS, prices, strict=True)]
        for i, (lo, lst, mn) in enumerate(tiers):
            hi = _qty(tiers[i + 1][0] - step) if i + 1 < len(tiers) else None
            ws.append(
                (
                    code,
                    lo,
                    hi,
                    lst,
                    mn,
                    "AED",
                    r.part_no,
                    r.brand or "",
                    r.unit,
                    r.description,
                    "made-up TEST price",
                )
            )
        priced += 1
    about = wb.create_sheet("About")
    for line in (
        "TEST PRICES - NOT ARIFA'S PRICES. For testing quotes on a test stack only; never send to a buyer.",
        f"Made {datetime.now(UTC).date().isoformat()} by data/build/build_data.py from {erp_file.name}.",
        "Made up, never worked out from a cost (#259): each item gets one of a few fixed prices per piece"
        " (kg, roll, carton, packet), chosen by a hash of its PartNo without the variant number (colour"
        " variants share it); 1 to 9 packs: that price, minimum 90% of it; 10 packs or more: 94% of it,"
        " minimum 84.6%.",
        "The 650 ml container keeps the figures the live scenarios use"
        " (live-test/scripts/live_scenarios.py).",
        "Quantities and prices are in UNITS, like the quotes (#362, 26 Dec): an item sold in packs of pieces"
        " (1*500 PCS) counts units of one pack and is priced per unit; a kg pack or an item sold loose counts"
        " kg or pieces. Every for-sale item is listed.",
        "Columns A-F are the CRM's price-list import format; G-K only help people and the loader find"
        " the item.",
        "Replace this file with Arifa's real price list when it exists (same columns A-F).",
    ):
        about.append((line,))
    out = DATA / "crm/test-prices.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    stock_rows = write_erp_copy(erp_file, DATA / "crm/erp-stock.xlsx")
    return {
        "erp rows": len(rows),
        "priced items": priced,
        "not for sale": not_for_sale,
        "stock rows": stock_rows,
    }


def write_erp_copy(source: Path, out: Path) -> int:
    """#112 / #259: the ERP stock list without its cost columns (CostPrice, CostValue: the manager and the MD
    only), in a new workbook, so none of the original file's own details (its author ...) come along. Fails
    when the CRM's own reader still finds a cost in the copy."""
    sheet = load_workbook(source, read_only=True, data_only=True).active
    rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    header = next((r for r in rows if any(str(c or "").strip() == "PartNo" for c in r)), None)
    if header is None:
        raise SystemExit(f"{source}: no header row with PartNo")
    drop = {j for j, c in enumerate(header) if COST_HEADER.search(str(c or ""))}
    wb = Workbook()
    wb.properties.creator = "data/build/build_data.py"
    ws = wb.active
    ws.title = "Stock"
    for r in rows:
        ws.append([c for j, c in enumerate(r) if j not in drop])
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    copy, _ = parse(out.read_bytes())
    first = load_workbook(out, read_only=True).active.iter_rows(max_row=1, values_only=True)
    kept = [str(c) for c in next(first)]
    if any(r.cost is not None for r in copy) or any(COST_HEADER.search(c) for c in kept):
        out.unlink()
        raise SystemExit(f"{out}: a cost column is still there; nothing written")
    return len(copy)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--website", default=str(REPO / "frontend/Website"), help="the website clone")
    ap.add_argument(
        "--erp", default=str(REPO / "docs/arifa-actual-current-stock.xlsx"), help="ERP stock list"
    )
    ap.add_argument(
        "--only", choices=("cms", "crm"), help="rebuild only the website content or the CRM files"
    )
    args = ap.parse_args()
    website = Path(args.website)
    if args.only in (None, "cms"):
        counts = build_cms(website if website.exists() else None)
        print("cms: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    if args.only in (None, "crm"):
        if not Path(args.erp).exists():
            raise SystemExit(
                f"{args.erp}: not found. Arifa's ERP export holds the costs, so it is not in git (#112):"
                " put it there (git ignores it) or name it with --erp."
            )
        counts = build_prices(Path(args.erp))
        print("crm: " + ", ".join(f"{k} {v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
