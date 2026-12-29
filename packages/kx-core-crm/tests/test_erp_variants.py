"""D61 / WP-C9, WP-D12 (#80, #91, #92, #109, #110, #112): the ERP stock list in the CRM, and the variants of
the website products.

The sample is AppSoft's "Stock Status - Location" layout (PartNo, Item Description, Brand, Unit, Quantity,
CostPrice, CostValue), with rows from Arifa's real file of 27 Nov (the costs are made up): odd part numbers, the
same item in two brands, colours kept in Brand, a repeated header, numbers with thousands commas. The real file
is checked too: Arifa's export when this PC has it (`docs/arifa-actual-current-stock.xlsx`, kept out of git since
17 Dec: it holds the costs, #112), else the committed copy without the costs (`data/crm/erp-stock.xlsx`, #259),
the same 320 rows."""

from __future__ import annotations

import io
import json
import pathlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from openpyxl import Workbook  # type: ignore[import-untyped]  # types-openpyxl not in uv.lock
from sqlalchemy import select, text, update

from kx.core import events as ev
from kx.core.contracts import ContactPatch, RequirementPatch
from kx.core.errors import RuleViolation
from kx.core.event_payloads import ProductPublished
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.catalogue import erp_import, erp_items, items
from kx.crm.catalogue import service as catalogue
from kx.crm.catalogue.variants import (
    Candidate,
    Demand,
    availability,
    best_match,
    candidate,
    decide_link,
    item_text,
    key_terms,
    offered_item,
    remember_website_product,
    variants_of,
)
from kx.crm.models import (
    AuditEvent,
    Consent,
    ErpCost,
    ErpLinkRule,
    OutboxEvent,
    Product,
    ProductCategory,
    ProductPriceTier,
    StockItem,
    WebsiteProduct,
)

HERE = pathlib.Path(__file__).parent
ROOT = HERE.parents[2]
SAMPLE = (HERE / "erp_sample.tsv").read_bytes()
# Arifa's export (on the PC only since 17 Dec: it holds the costs, #112), else the committed copy without them (#259)
_COPIES = (ROOT / "docs" / "arifa-actual-current-stock.xlsx", ROOT / "data" / "crm" / "erp-stock.xlsx")
REAL = next((p for p in _COPIES if p.exists()), _COPIES[-1])
SEED = ROOT / "apps" / "arifaa-pack" / "src" / "arifaa_pack" / "seed"
ACTOR = Actor.system("test")
# the client's link rules as crm_0026 seeds them (#110)
RULES = {
    part: ErpLinkRule(part_no=part, cms_product_id=target, warning=f"to confirm ({part})")
    for part, target in (
        ("8389", "ac-8389-r"),
        ("2", "ac-8389-r"),
        ("83120 L - ALU CONTAINER", "ac-831120"),
        ("83120 L - LID", "ac-831120"),
    )
}


# ---------------------------------------------------------------- pure rules
def test_an_item_code_is_its_part_number_brand_and_unit() -> None:
    """#80: PartNo + Brand + Unit; the odd part numbers stay as they are."""
    assert items.item_code("8325-01", "ARF", "1*1000 PCS") == "8325-01-ARF-1X1000-PCS"
    assert items.item_code("45CM", "NJM", "1*2.000 KG") == "45CM-NJM-1X2.000-KG"
    assert items.item_code("2", "ARF", "1*1000 PCS") == "2-ARF-1X1000-PCS"
    assert items.item_code("838.9", "ARF", "1*1000 PCS") == "838.9-ARF-1X1000-PCS"
    long = items.item_code(
        "OUTER CTN 83120 L CON AC24 CON 465 L* 245 W* 360H RETAIL BOXES", "CTN-02", "PIECES"
    )
    assert len(long) <= 64 and long == items.item_code(
        "OUTER CTN 83120 L CON AC24 CON 465 L* 245 W* 360H RETAIL BOXES", "CTN-02", "PIECES"
    )


@pytest.mark.parametrize(
    ("unit", "measure", "pieces", "size"),
    [
        ("1*1000 PCS", "pcs", 1000, "1000"),
        ("4*50 PCS", "pcs", 200, "200"),
        ("24*50PCS", "pcs", 1200, "1200"),  # no space before PCS
        ("20* 25 PCS", "pcs", 500, "500"),
        ("1*1.500 KG", "kg", None, "1.500"),
        ("1*1.300KG", "kg", None, "1.300"),  # #80: no space before KG was read as pieces
        ("KILO GRAM", "kg", None, "1"),
        ("CARTON", "carton", None, "1"),
        ("PACKET", "packet", None, "1"),
        ("PIECES", "pcs", None, "1"),
    ],
)
def test_units_measures_and_pack_sizes(unit: str, measure: str, pieces: int | None, size: str) -> None:
    assert items.measure(unit) == measure
    assert items.pieces_per_pack(unit) == pieces
    assert items.pack_size(unit) == Decimal(size)


@pytest.mark.parametrize(
    ("written", "unit"),
    [
        ("pcs", "pcs"),
        ("pieces", "pcs"),
        ("PCS", "pcs"),
        ("piece", "pcs"),
        ("kg", "kg"),
        ("kgs", "kg"),
        ("kilogram", "kg"),
        ("KILO GRAM", "kg"),
        ("cartons", "carton"),
        ("boxes", None),
        ("", None),
        (None, None),
    ],
)
def test_the_unit_a_quantity_is_written_in(written: str | None, unit: str | None) -> None:
    """Review 2 Dec: "pieces" or "kgs" on a deal line must still be compared with the stock."""
    assert items.unit_of(written) == unit


def test_stock_and_cost_turn_into_pieces_or_kg() -> None:
    """#91 / #112: 1,441.4 cartons of 1,000 = 1,441,400 pieces; 43.812 per carton of 1,000 = 0.043812 a piece;
    73.176 per 1.5 kg roll = 48.784 a kg."""
    assert items.in_base_units(Decimal("1441.4"), "1*1000 PCS") == Decimal("1441400")
    assert items.per_base_unit(Decimal("43.812"), "1*1000 PCS") == Decimal("0.043812")
    assert items.per_base_unit(Decimal("73.176"), "1*1.500 KG") == Decimal("48.784")
    assert items.in_base_units(Decimal(5), "KILO GRAM") == Decimal(5)


@pytest.mark.parametrize(
    ("part_no", "description", "sale"),
    [
        ("8325-01", "8325 ALUMINIUM CONTAINER", True),
        ("30CMFILM-01", "30 CM CLING FILM", True),
        ("1000 ML RETAIL-02", "1000ML PLASTIC RECT CON/LID BLACK", True),
        ("COMBO-03", "DISPOSABLE COMBO -FOAM/PLASTIC/PAPER", True),
        ("SPOON-01", "PLASTIC TABLE SPOON HD", True),
        ("8325PM-01", "OUTER CTN 8325 CON 530 L * 280 W * 205 H", False),  # PartNo PM
        ("FORKPM-01", "OUTER CTN FORK (1000PCS)- 365L*225W*200H", False),
        ("7148RM", "7148-MIC50-W1005 -RM ALU FOIL", False),  # PartNo RM
        ("3012", "30CM-MIC12-W300 RM ALU FOIL", False),  # RM in the description only
        ("GPPS-01", "RM POLYSTYRENE RESIN -GPPS", False),
        ("CORE-06", "PAPER CORE 31CM 150GM -30CM FOIL", False),
        ("30CMINNER-01", "30CM FOIL INNER 335L * 90W * 90H", False),
        ("LABEL-06", "STICKER 1000CC", False),
        ("SHRINKFILM-01", "SHRINK FILM 19 MIC 350MM ( 14 ) - 12 KG /ROLL", False),
        ("OIL - 01", "LUBRICANTS OIL -4300S(F) PUNCH FLUIDS", False),
        ("MSTRBTCH-BLCK", "RM MASTER BATCH", False),
        ("SCRAP-03", "ALUMINIUM SCRAP", False),
    ],
)
def test_what_is_for_sale(part_no: str, description: str, sale: bool) -> None:
    """#80: PartNo PM / RM and the packing / raw-material words mean not for sale; every brand is for sale."""
    assert items.for_sale(part_no, description) is sale


@pytest.mark.parametrize(
    ("part_no", "description", "unit", "retail"),
    [
        ("500 ML RETAIL-01", "500ML PLASTIC RECT CON/LID CLEAR", "1*5 PCS", True),  # RETAIL in the PartNo
        ("25 ALU POT ROUND RET 5 PC", "25 ALU POT ROUND RETAIL", "PACKET", True),
        ("8342-3", "8342 ALUMINIUM CONTAINER / LID", "1*10 PCS", True),  # a pack of 10: retail
        ("8389 - 5", "8389 E ALUMINIUM CON / LID", "1*1000 PCS", False),
        ("SPOON-01", "PLASTIC TABLE SPOON HD", "20* 25 PCS", False),  # 500 a pack
    ],
)
def test_retail_packs(part_no: str, description: str, unit: str, retail: bool) -> None:
    assert items.is_retail(part_no, description, unit) is retail


def test_the_appsoft_export_parses_with_its_repeated_header() -> None:
    rows, errors = erp_import.parse(SAMPLE)
    assert not errors and len(rows) == 28 and len({r.key for r in rows}) == 28
    scrap = next(r for r in rows if r.part_no == "SCRAP-03")
    assert scrap.quantity == Decimal(5569) and scrap.cost == Decimal(3)  # "5,569"
    assert {r.part_no for r in rows} >= {"2", "838.9", "83120 L - LID", "25 ALU POT ROUND RET 5 PC"}
    foil = [r for r in rows if r.part_no == "45CM"]
    assert sorted((r.brand, r.unit) for r in foil) == [
        ("ARF", "1*1.500 KG"),
        ("NJM", "1*1.500 KG"),
        ("NJM", "1*2.000 KG"),
    ]


def _xlsx(*rows: tuple[object, ...]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(("PartNo", "Item Description", "Brand", "Unit", "Quantity", "CostPrice", "CostValue"))
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_excel_numbers_keep_their_part_numbers_and_repeats_are_reported() -> None:
    """#80: Excel stores `2` and `838.9` as numbers: they stay the part numbers 2 and 838.9."""
    data = _xlsx(
        (2, "8389 LID", "ARF", "1*1000 PCS", 3314.1, 23.124, 76636.193),
        (838.9, "8389 E ALUMINIUM CONTAINER", "ARF", "1*1000 PCS", 553, 81.81, 45240.93),
        (6175.0, "6175 ALU PLATTER", "ARF", "1*50 PCS", 254, 9.5, 2413),
        ("8389 ", "8389  ALUMINIUM CONTAINER", "ARF", "1*1000 PCS", 1, -2, -2),
        ("8389", "8389 ALUMINIUM CONTAINER", "ARF", "1*1000  PCS", 2, 1, 2),  # the same item again
    )
    rows, errors = erp_import.parse(data)
    assert [r.part_no for r in rows] == ["2", "838.9", "6175", "8389"]
    assert rows[0].quantity == Decimal("3314.1") and rows[3].description == "8389 ALUMINIUM CONTAINER"
    assert rows[3].cost is None and any("negative cost" in e for e in errors)  # never a negative cost
    assert any("listed twice" in e for e in errors)


def test_the_old_category_layout_is_refused() -> None:
    old = b"Category\tItem Description\tBrand\tUnit\tOpnStk\tIn\tOut\tClosStk\nALUMINIUM PRODUCT\t8325 X\t\t1*1000 PCS\t1\t\t\t1\n"
    rows, errors = erp_import.parse(old)
    assert not rows and "PartNo" in errors[-1]


def test_availability_is_a_word_for_the_buyers_quantity() -> None:
    """#91: never "limited", never a level: enough for the quantity (else the MOQ), or made to order."""
    assert availability(None, Decimal(10)) == "unknown"
    assert availability(Decimal(0), None) == "made_to_order"
    assert availability(Decimal(5), None) == "in_stock"
    assert availability(Decimal(15), Decimal(100)) == "made_to_order"
    assert availability(Decimal(150), Decimal(100)) == "in_stock"


# ---------------------------------------------------------------- matching (#92, #110)
def _c(cms_id: str, ref: str, family: str, retail: bool = False) -> Candidate:
    return Candidate(
        cms_id,
        tuple(key_terms(ref)),
        tuple(t for t in cms_id.upper().split("-") if not t.isdigit()),
        family,
        retail,
    )


WEB = [
    _c("ac-8325", "8325", "containers"),
    _c("ac-8342", "8342", "containers"),
    _c("sr-con-8342", "8342", "containers", retail=True),
    _c("ac-83120", "83120", "containers"),
    _c("ac-831120", "831120", "containers"),
    _c("foil-30", "30 cm", "foil"),
    _c("foil-30-blue", "30 cm", "foil"),
    _c("cling-30", "30 cm", "cling-film"),
    _c("pot-22", "22 pot", "pots"),  # the site shows XS: the CMS `erp_match` says "22 pot"
    _c("sr-pot-22", "22 pot", "pots", retail=True),
    _c("tray-3180", "3180", "cups-trays"),
    _c("mw-1000-black", "1000 cc", "microwave"),
    _c("mw-1000-clear", "1000 cc", "microwave"),
    _c("sr-mw-1000-black", "1000 cc", "microwave", retail=True),
    _c("cut-black-spoon", "spoon", "cutlery"),
    _c("cut-clear-spoon", "spoon", "cutlery"),
    _c("cut-white-spoon", "spoon", "cutlery"),
]


@pytest.mark.parametrize(
    ("description", "retail", "expected"),
    [
        ("8325 ALUMINIUM CONTAINER", False, "ac-8325"),
        ("8325 LID", False, "ac-8325"),  # the lid is a variant too: container + lid quote as two lines
        ("8342 LID", False, "ac-8342"),  # not the retail pack
        ("8342 ALUMINIUM CONTAINER / LID", True, "sr-con-8342"),  # the 1*10 PCS pack is the retail pack
        ("30 CM ALUMINIUM FOIL", False, "foil-30"),  # not Blue Line, not cling film
        ("22 ALU POT ROUND", False, "pot-22"),
        ("22 ALU POT ROUND GOLD", False, "pot-22"),  # #110 (b): the gold pot is a variant of the pot
        ("22 ALU POT ROUND RETAIL", True, "sr-pot-22"),
        ("3180 ALUMINIUM CONTAINER ROUND", False, "tray-3180"),  # a model number wins over the family word
        ("1000ML PLASTIC RECTANGULAR CONTAINER CLEAR", False, "mw-1000-clear"),  # #92: 1000 cc = 1000ML
        ("1000ML PLASTIC RECT CON/LID BLACK", True, "sr-mw-1000-black"),
        ("PLASTIC TABLE SPOON HD BLACK", False, "cut-black-spoon"),  # the colour from Brand
        ("PLASTIC TABLE SPOON HD", False, None),  # no colour: three fit, a person chooses
        ("1065 ALUMINIUM CONTAINER 1*1000", False, None),  # no website product for it
    ],
)
def test_erp_items_find_their_website_product(description: str, retail: bool, expected: str | None) -> None:
    assert best_match(description, WEB, retail=retail) == expected


def test_a_number_joins_only_a_real_unit_and_cc_is_ml() -> None:
    assert key_terms("30 cm") == ["30CM"] and key_terms("22 pot") == ["22", "POT"]
    assert key_terms("500 cc") == ["500ML"]


def test_the_colour_kept_in_brand_is_read_with_the_description() -> None:
    spoon = Product(sku="x", name="x", erp_description="PLASTIC TABLE SPOON HD", brand="BLACK")
    assert item_text(spoon) == "PLASTIC TABLE SPOON HD BLACK"
    assert item_text(
        Product(sku="y", name="y", erp_description="PLASTIC TABLE SPOON HD", brand="CTN-03")
    ) == ("PLASTIC TABLE SPOON HD")


def test_the_clients_link_rule_wins_over_the_matcher() -> None:
    """#110 (c): the matcher would put "83120 L - LID" on the 83120 page; Arifa's rule says the 831120."""
    lid = Product(
        sku="x",
        name="x",
        erp_part_no="83120 L - LID",
        erp_description="83120 L - LID",
        erp_packing="1*400 PCS",
    )
    sites = {c.cms_id for c in WEB}
    assert decide_link(lid, WEB, {}, sites).target == "ac-83120"
    ruled = decide_link(lid, WEB, RULES, sites)
    assert ruled.target == "ac-831120" and ruled.warning == "to confirm (83120 L - LID)"
    assert decide_link(lid, WEB, RULES, sites - {"ac-831120"}).target is None  # not published: no link


def _website() -> tuple[list[Candidate], set[str]]:
    cat = json.loads((SEED / "catalogue.json").read_text(encoding="utf-8"))
    match = json.loads((SEED / "cms_seed.json").read_text(encoding="utf-8"))["erp_match"]
    sites = [
        WebsiteProduct(
            cms_id=p["id"],
            ref=p.get("ref"),
            family=p.get("family"),
            name=p["name"],
            range=p.get("range") or "trade",
            match_words=match.get(p["id"], []),
        )
        for p in cat["products"]
    ]
    return [candidate(w) for w in sites], {w.cms_id for w in sites}


@pytest.mark.skipif(not REAL.exists(), reason="Arifa's real stock file is not in this checkout")
def test_the_real_stock_file_links_to_the_real_website() -> None:
    """WP-D12 on Arifa's file of 27 Nov and the website's catalogue: 320 rows, 105 for sale (#92 counted 105
    finished rows); 91 linked (66 before), 3 for a person (the 8576/8582 lid, the spoon and fork with no
    colour) and 11 with no website product yet (#111: 83185, 45 cm cling film, crystal plate ...)."""
    rows, errors = erp_import.parse(REAL.read_bytes())
    assert not errors and len(rows) == 320
    sale = [r for r in rows if items.for_sale(r.part_no, r.description)]
    assert len(sale) == 105
    cands, sites = _website()
    got: dict[tuple[str, str, str], Any] = {}
    for r in sale:
        p = Product(
            sku="x",
            name="x",
            erp_part_no=r.part_no,
            erp_description=r.description,
            brand=r.brand,
            erp_packing=r.unit,
        )
        got[r.key] = decide_link(p, cands, RULES, sites)
    linked = {k: d for k, d in got.items() if d.target}
    assert (len(linked), sum(d.ambiguous for d in got.values())) == (91, 3)
    assert (
        got[("8389", "ARF", "1*1000 PCS")].target == "ac-8389-r"
        and got[("8389", "ARF", "1*1000 PCS")].warning
    )
    assert got[("2", "ARF", "1*1000 PCS")].target == "ac-8389-r"
    assert got[("83120 L - ALU CONTAINER", "ARF", "1*400 PCS")].target == "ac-831120"
    assert got[("838.9", "ARF", "1*1000 PCS")].target == "ac-8389-e"
    assert got[("8342-3", "NESTO-0", "1*10 PCS")].target == "sr-con-8342"
    assert got[("SPOON-01", "BLACK", "1*2000 PCS")].target == "cut-black-spoon"
    assert got[("500ML-01", "ARF", "1*500 PCS")].target == "mw-500-clear"
    assert got[("SPOON-01", "CTN-03", "1*2000 PCS")].ambiguous
    assert got[("45CMFILM-01", "NJM", "1*1.300KG")].target is None


# ---------------------------------------------------------------- database
async def _clean(databases: Any) -> None:
    async with databases.transaction(LogicalDb.CRM) as s:
        await s.execute(text("DELETE FROM crm.website_products"))
        await s.execute(
            update(Product)
            .where(Product.erp_part_no.is_not(None))
            .values(cms_product_id=None, link_warning=None, link_manual=False)
        )


async def _import(databases: Any, data: bytes = SAMPLE) -> erp_import.ErpReport:
    async with databases.transaction(LogicalDb.CRM) as s:
        return await erp_import.import_erp(s, data, actor=ACTOR, now=datetime.now(UTC))


async def _by_key(s: Any, part_no: str, brand: str, unit: str) -> Product:
    q = select(Product).where(
        Product.erp_part_no == part_no, Product.brand == brand, Product.erp_packing == unit
    )
    product: Product = (await s.execute(q)).scalar_one()
    return product


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_import_keys_items_and_saves_stock_and_cost(databases: Any) -> None:
    await _clean(databases)
    report = await _import(databases)
    assert (report.rows, report.for_sale, report.not_for_sale, report.errors) == (28, 21, 7, [])
    assert report.created + report.updated + report.rekeyed == 28 and not report.website_known
    again = await _import(databases)
    assert (again.created, again.updated, again.rekeyed, again.costs_changed) == (0, 28, 0, 0)
    async with databases.transaction(LogicalDb.CRM) as s:
        foil = await _by_key(s, "45CM", "NJM", "1*1.500 KG")
        assert (foil.sku, foil.unit, foil.carton_qty, foil.is_quotable) == (
            "45CM-NJM-1X1.500-KG",
            "kg",
            None,
            False,
        )
        film = await _by_key(s, "45CMFILM-01", "NJM", "1*1.300KG")
        assert film.unit == "kg"  # #80: "1*1.300KG" is kg
        container = await _by_key(s, "8325-01", "ARF", "1*1000 PCS")
        assert container.carton_qty == 1000 and container.sellable
        stock = (await s.execute(select(StockItem).where(StockItem.product_id == container.id))).scalar_one()
        assert stock.quantity == Decimal(50) and stock.unit == "1*1000 PCS" and stock.source == "erp"
        costs = (await s.execute(select(ErpCost).where(ErpCost.product_id == container.id))).scalars().all()
        assert [c.cost_per_unit for c in costs] == [Decimal(40)]  # one row: the second import changed nothing
        box = await _by_key(s, "8325PM-01", "ARF", "PIECES")
        assert not box.sellable and not box.is_active
        spoon = await _by_key(s, "SPOON-01", "BLACK", "1*2000 PCS")
        assert spoon.name == "PLASTIC TABLE SPOON HD BLACK"

    async with databases.transaction(LogicalDb.CRM) as s:  # #105: who created which item, with what
        tray = await _by_key(s, "3180-01", "ARF", "1*500 PCS")
        made = (
            (
                await s.execute(
                    select(AuditEvent.after).where(
                        AuditEvent.action == "catalogue.erp_item_created",
                        AuditEvent.entity_id == str(tray.id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert [a["erp_part_no"] for a in made] == ["3180-01"]

    # a later list: a new cost for the container, the lid no longer listed (its stock is now 0), a renamed tray
    later = SAMPLE.replace(b"3180 ALUMINIUM CONTAINER ROUND", b"3180 ALUMINIUM CONTAINER ROUND NEW").replace(
        b"8325-01\t8325 ALUMINIUM CONTAINER\tARF\t1*1000 PCS\t50\t40",
        b"8325-01\t8325 ALUMINIUM CONTAINER\tARF\t1*1000 PCS\t50\t42",
    )
    later = b"\n".join(ln for ln in later.split(b"\n") if not ln.startswith(b"8325-02\t"))
    report = await _import(databases, later)
    assert report.costs_changed == 1 and report.missing >= 1
    async with databases.transaction(LogicalDb.CRM) as s:
        container = await _by_key(s, "8325-01", "ARF", "1*1000 PCS")
        costs = (
            await s.execute(select(ErpCost.cost_per_unit).where(ErpCost.product_id == container.id))
        ).scalars()
        assert sorted(costs) == [Decimal(40), Decimal(42)]  # the history: who imported which cost when
        lid = await _by_key(s, "8325-02", "ARF", "1*1000 PCS")
        assert (
            await s.execute(select(StockItem.quantity).where(StockItem.product_id == lid.id))
        ).scalar_one() == 0
        changed = (
            await s.execute(
                select(AuditEvent.before, AuditEvent.after).where(
                    AuditEvent.action == "catalogue.erp_item_changed", AuditEvent.entity_id == str(tray.id)
                )
            )
        ).all()
        assert [(b["erp_description"], a["erp_description"]) for b, a in changed][-1] == (
            "3180 ALUMINIUM CONTAINER ROUND",
            "3180 ALUMINIUM CONTAINER ROUND NEW",
        )  # #105: the old and the new value
    await _import(databases)  # back to the full list for the other tests


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_old_items_are_rekeyed_and_the_managers_switch_survives(databases: Any) -> None:
    tag = uuid.uuid4().hex[:6].upper()
    desc = f"9{tag} TEST CONTAINER"
    async with databases.transaction(LogicalDb.CRM) as s:  # an item of the old description-based import
        s.add(
            Product(
                sku=f"OLD-{tag}",
                name=desc,
                category_code="ALU_CONTAINER",
                unit="pcs",
                erp_description=desc,
                erp_packing="1*500 PCS",
                sellable=True,
                is_quotable=False,
                spec={},
            )
        )
        # live test 2 Dec: an old item the new list does not have (Arifa's real file has no 1.35 kg roll)
        gone = Product(
            sku=f"OLD-{tag}-GONE",
            name=f"9{tag} TEST FOIL",
            category_code="ALU_CONTAINER",
            unit="kg",
            erp_description=f"9{tag} TEST FOIL",
            erp_packing="1*1.350KG",
            sellable=True,
            is_quotable=False,
            spec={},
        )
        s.add(gone)
        await s.flush()
        s.add(
            StockItem(
                item_type="finished",
                product_id=gone.id,
                quantity=Decimal(94),
                unit="1*1.350KG",
                source="erp",
            )
        )
    data = f"PartNo\tItem Description\tBrand\tUnit\tQuantity\tCostPrice\nT{tag}-01\t{desc}\tARF\t1*500 PCS\t7\t9\n"
    report = await _import(databases, data.encode())
    assert report.rekeyed == 1 and report.created == 0 and report.missing >= 1
    async with databases.transaction(LogicalDb.CRM) as s:
        left = (
            await s.execute(select(StockItem.quantity).where(StockItem.product_id == gone.id))
        ).scalar_one()
        assert left == 0  # #91: never "available" from the old layout's last number
        item = await _by_key(s, f"T{tag}-01", "ARF", "1*500 PCS")
        assert item.sku == f"OLD-{tag}"  # the code stays: the workbook and old quotes still find it
        await erp_items.set_for_sale(s, item.sku, False, ACTOR)  # the manager takes it off sale
    await _import(databases, data.encode())
    async with databases.transaction(LogicalDb.CRM) as s:
        item = await _by_key(s, f"T{tag}-01", "ARF", "1*500 PCS")
        assert not item.sellable and not item.is_active and item.for_sale_override is False  # survives
        back = await erp_items.set_for_sale(s, item.sku, None, ACTOR)
        assert back.sellable and back.is_active  # the rule again
    await _import(databases)  # the full list again (this one emptied its stock)


def _published(
    cms_id: str, ref: str, family: str, *, retail: bool = False, words: tuple[str, ...] = ()
) -> ProductPublished:
    return ProductPublished(
        code=cms_id.upper(),
        cms_id=cms_id,
        name=cms_id,
        category_code=family,
        ref=ref,
        range="self" if retail else "trade",
        match_words=words,
    )


WEBSITE = (
    _published("ac-8325", "8325", "containers"),
    _published("tray-3180", "3180", "cups-trays"),
    _published("ac-8389-r", "8389 R", "containers"),
    _published("ac-8389-e", "8389 E", "containers"),
    _published("ac-83120", "83120", "containers"),
    _published("ac-831120", "831120", "containers"),
    _published("ac-8342", "8342", "containers"),
    _published("sr-con-8342", "8342", "containers", retail=True),
    _published("foil-45", "45 cm", "foil"),
    _published("foil-45-blue", "45 cm", "foil"),
    _published("mw-500-clear", "500 cc", "microwave"),
    _published("sr-mw-1000-black", "1000 cc", "microwave", retail=True),
    _published("cut-black-spoon", "Spoon", "cutlery"),
    _published("cut-clear-spoon", "Spoon", "cutlery"),
    _published("cut-white-spoon", "Spoon", "cutlery"),
    _published("cut-black-fork", "Fork", "cutlery"),
    _published("cut-clear-fork", "Fork", "cutlery"),
    _published("ac-8576", "8576", "containers"),
    _published("ac-8582", "8582", "containers"),
    _published("pot-25", "S", "pots", words=("25", "POT")),
    _published("sr-pot-25", "25 cm", "pots", retail=True, words=("25", "POT")),
)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_links_rules_warnings_and_the_report(databases: Any) -> None:
    """#92 / #110: the matcher links what is safe, the client's rules link the rest with a warning; every
    for-sale item left unlinked is named, and the admin and the manager are told."""
    await _clean(databases)
    async with databases.transaction(LogicalDb.CRM) as s:
        for p in WEBSITE:
            await remember_website_product(s, p)
    report = await _import(databases)
    unlinked = {(u.sku, u.reason.split(":")[0]) for u in report.unlinked}
    assert ("8576-8582-01-ARF-1X500-PCS", "two website products fit") in unlinked
    assert ("SPOON-01-CTN-03-1X2000-PCS", "two website products fit") in unlinked
    assert ("CRYSTAL24CM-ARF-1X5-PCS", "no website product") in unlinked
    assert ("45CMFILM-01-NJM-1X1.300KG", "no website product") in unlinked
    assert len(report.link_warnings) == 3  # 8389, 2 (the 8389 LID), 83120 L - LID
    async with databases.transaction(LogicalDb.CRM) as s:
        links = {
            p.sku: (p.cms_product_id, p.link_warning is not None)
            for p in (await s.execute(select(Product).where(Product.erp_part_no.is_not(None)))).scalars()
        }
        notice = (
            await s.execute(
                select(OutboxEvent.payload)
                .where(
                    OutboxEvent.event_type == ev.STAFF_NOTICE,
                    OutboxEvent.payload["key"].astext.like("erp-links:%"),
                )
                .order_by(OutboxEvent.sequence.desc())
                .limit(1)
            )
        ).scalar_one()
    assert links["2-ARF-1X1000-PCS"] == ("ac-8389-r", True)
    assert links["8389-ARF-1X1000-PCS"] == ("ac-8389-r", True)
    assert links["83120-L-LID-ARF-1X400-PCS"] == ("ac-831120", True)
    assert links["838.9-ARF-1X1000-PCS"] == ("ac-8389-e", False)
    assert links["8342-3-ARF-1X10-PCS"] == ("sr-con-8342", False)
    assert links["8342-3-NESTO-0-1X10-PCS"] == ("sr-con-8342", False)
    assert links["SPOON-01-BLACK-1X2000-PCS"] == ("cut-black-spoon", False)
    assert links["FORK-01-BLACK-24X50PCS"] == ("cut-black-fork", False)
    assert links["1000-ML-RETAIL-02-ARF-1X5-PCS"] == ("sr-mw-1000-black", False)
    assert links["500ML-01-ARF-1X500-PCS"] == ("mw-500-clear", False)
    assert links["25-ALU-POT-ROUND-RET-5-PC-ARF-PACKET"] == ("sr-pot-25", False)
    assert links["45CM-NJM-1X2.000-KG"] == ("foil-45", False)
    assert "no website link" in notice["text"] and {n["name"] for n in notice["notify"]} >= {"The Manager"}

    async with databases.transaction(LogicalDb.CRM) as s:  # a person confirms a link: the warning goes
        await erp_items.set_link(s, "2-ARF-1X1000-PCS", "ac-8389-r", ACTOR)
        with pytest.raises(RuleViolation, match="no website product"):
            await erp_items.set_link(s, "2-ARF-1X1000-PCS", "ac-9999", ACTOR)
    async with databases.transaction(LogicalDb.CRM) as s:
        lid = (await s.execute(select(Product).where(Product.sku == "2-ARF-1X1000-PCS"))).scalar_one()
        assert lid.link_warning is None and lid.cms_product_id == "ac-8389-r" and lid.link_manual
        warned = await erp_items.list_items(s, warnings=True)
        assert "2-ARF-1X1000-PCS" not in {i.sku for i in warned} and len(warned) == 2
        await erp_items.set_link(s, "838.9-ARF-1X1000-PCS", None, ACTOR)  # a person: "no link"
    await _import(databases)  # the next import (and CMS publish) leaves a person's decision alone
    async with databases.transaction(LogicalDb.CRM) as s:
        e = (await s.execute(select(Product).where(Product.sku == "838.9-ARF-1X1000-PCS"))).scalar_one()
        assert e.cms_product_id is None and e.link_manual


async def _brands(
    databases: Any, *, arf: str, njm: str, njm_priced: bool = True, njm_moq: int | None = None
) -> tuple[Product, Product, str]:
    """The same 1.5 kg foil roll in Arifa's own brand and NJM's (#109), on a website product of its own."""
    tag = uuid.uuid4().hex[:6].upper()
    web = f"foil-t{tag.lower()}"
    out = []
    async with databases.transaction(LogicalDb.CRM) as s:
        s.add(WebsiteProduct(cms_id=web, name="Test foil", ref="45 cm", family="foil", match_words=[]))
        for brand, packs, priced in (("ARF", arf, True), ("NJM", njm, njm_priced)):
            p = Product(
                sku=f"T{tag}-{brand}",
                name="45 CM ALUMINIUM FOIL",
                category_code="ALU_CONTAINER",
                unit="kg",
                erp_part_no=f"T{tag}",
                brand=brand,
                erp_packing="1*1.500 KG",
                erp_description="45 CM ALUMINIUM FOIL",
                cms_product_id=web,
                sellable=True,
                is_quotable=priced,
                moq=njm_moq if brand == "NJM" else None,
                spec={},
            )
            s.add(p)
            await s.flush()
            s.add(
                StockItem(
                    item_type="finished",
                    product_id=p.id,
                    quantity=Decimal(packs),
                    unit="1*1.500 KG",
                    source="erp",
                )
            )
            if priced:
                s.add(
                    ProductPriceTier(
                        product_id=p.id,
                        min_qty=Decimal(1),
                        max_qty=None,
                        list_price=Decimal("12.50"),
                        min_price=Decimal("11.00"),
                        currency="AED",
                    )
                )
            out.append(p)
    return out[0], out[1], web


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_arifas_own_brand_first_then_a_brand_with_stock(databases: Any) -> None:
    """#109 / #91: one line per item (Arifa's own standing for the other brands); "in stock" when a brand that
    could be quoted covers the quantity; the quote takes the brand that has it."""
    arf, njm, web = await _brands(databases, arf="10", njm="100")  # 15 kg and 150 kg
    now = datetime.now(UTC)

    def want(kg: int) -> tuple[Demand, ...]:
        return (Demand(None, Decimal(kg), "kg"),)

    async with databases.transaction(LogicalDb.CRM) as s:
        plain = await variants_of(s, web, now=now)
        assert [(v.sku, v.availability) for v in plain] == [(arf.sku, "in_stock")]  # one line: ARF's
        assert [v.availability for v in await variants_of(s, web, demand=want(100), now=now)] == ["in_stock"]
        assert [v.availability for v in await variants_of(s, web, demand=want(1000), now=now)] == [
            "made_to_order"
        ]
        # a quantity in pieces says nothing about a kg item: the MOQ (none here) decides
        pcs = (Demand(None, Decimal(1000), "pcs"),)
        assert [v.availability for v in await variants_of(s, web, demand=pcs, now=now)] == ["in_stock"]
        # review 2 Dec: "kgs" or "kilogram" is kg, so 1,000 kg is compared with the stock (made to order)
        for written in ("kgs", "kilogram", "KG"):
            heavy = (Demand(None, Decimal(1000), written),)
            assert [v.availability for v in await variants_of(s, web, demand=heavy, now=now)] == [
                "made_to_order"
            ]
        a, n = await s.get(Product, arf.id), await s.get(Product, njm.id)
        assert a is not None and n is not None
        assert (await offered_item(s, a, Decimal(10), now)).id == arf.id  # ARF has 15 kg
        assert (await offered_item(s, a, Decimal(100), now)).id == njm.id  # ARF short, NJM has 150 kg
        assert (await offered_item(s, a, Decimal(1000), now)).id == arf.id  # nobody has it: made to order
        assert (await offered_item(s, n, Decimal(1000), now)).id == njm.id  # a chosen other brand stays
        assert "12.5" not in repr(plain) and "11.0" not in repr(plain)  # never an amount

    # review 2 Dec: the deal names NJM's roll (an item someone chose stays): its own stock decides, not ARF's
    arf4, njm4, web4 = await _brands(databases, arf="200", njm="10")  # 300 kg and 15 kg
    now = datetime.now(UTC)  # after the new price lists start (an earlier time would see none)
    async with databases.transaction(LogicalDb.CRM) as s:
        named = (Demand(njm4.id, Decimal(100), "kg"),)
        assert [v.availability for v in await variants_of(s, web4, demand=named, now=now)] == [
            "made_to_order"
        ]
        # Arifa's own roll taken off sale: NJM's is quoted even though ARF's stock would cover it
        a4 = await s.get(Product, arf4.id)
        assert a4 is not None
        a4.sellable, a4.is_active = False, False
        assert (await offered_item(s, a4, Decimal(10), now)).id == njm4.id
    # NJM's roll not linked to the page (a person unlinked it): its stock still counts for the quote's brand
    _, njm5, web5 = await _brands(databases, arf="10", njm="100")
    now = datetime.now(UTC)
    async with databases.transaction(LogicalDb.CRM) as s:
        n5 = await s.get(Product, njm5.id)
        assert n5 is not None
        n5.cms_product_id = None
    async with databases.transaction(LogicalDb.CRM) as s:
        want100 = (Demand(None, Decimal(100), "kg"),)
        assert [v.availability for v in await variants_of(s, web5, demand=want100, now=now)] == ["in_stock"]

    arf2, _, web2 = await _brands(databases, arf="10", njm="100", njm_priced=False)
    arf3, _, web3 = await _brands(databases, arf="10", njm="100", njm_moq=500)
    now = datetime.now(UTC)  # NJM's price list is current: only the missing price or the MOQ stops it
    async with databases.transaction(LogicalDb.CRM) as s:
        # NJM has no price, or its MOQ (500 kg) is above the quantity: it cannot be quoted instead, so 100 kg
        # is made to order (by Arifa)
        for item, site in ((arf2, web2), (arf3, web3)):
            assert [v.availability for v in await variants_of(s, site, demand=want(100), now=now)] == [
                "made_to_order"
            ]
            mine = await s.get(Product, item.id)
            assert mine is not None and (await offered_item(s, mine, Decimal(100), now)).id == item.id


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_quote_takes_the_brand_with_stock_and_warns_below_the_erp_cost(
    databases: Any, deps: Any
) -> None:
    """#109: Arifa's own roll has 15 kg and the buyer wants 100 kg: the quote line is NJM's (150 kg). #112: NJM's
    ERP cost (30.7771 a 1.5 kg roll = 20.518 a kg) is above the 12.50 list price: the manager and the MD are told
    before anyone approves it, with no figure in the notice."""
    from conftest import complete, new_phone

    from kx.core.contracts import AiRole
    from kx.crm.gateway import CrmGatewayImpl
    from kx.crm.quotes import service as quotes
    from kx.crm.quotes.issuing import lines_of

    arf, njm, web = await _brands(databases, arf="10", njm="100")
    async with databases.transaction(LogicalDb.CRM) as s:
        s.add(
            ErpCost(
                product_id=njm.id,
                cost_per_unit=Decimal("30.7771"),  # a figure nothing else can match
                erp_unit="1*1.500 KG",
                imported_at=datetime.now(UTC),
                imported_by="test",
            )
        )
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id,
        RequirementPatch(
            product_sku=arf.sku, quantity=Decimal(100), needed_by=date(2099, 1, 31), delivery_country="AE"
        ),
        AiRole.QUOTATION,
    )
    await gw.set_contact(deal_id, ContactPatch(name="Omar", company="Gulf Catering"), AiRole.CONTACT_CAPTURE)
    await complete(gw, deal_id)
    await gw.request_quote(deal_id, AiRole.QUOTATION)
    async with databases.transaction(LogicalDb.CRM) as s:
        version = await quotes.latest_version(s, deal_id)
        assert version is not None
        (line,) = await lines_of(s, version.id)
        assert line.product_id == njm.id and njm.sku in line.description  # NJM's item, by its code
        notices = (
            (
                await s.execute(
                    select(OutboxEvent.payload).where(
                        OutboxEvent.event_type == ev.STAFF_NOTICE,
                        OutboxEvent.payload["key"].astext == f"below-erp-cost:{version.id}",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(notices) == 1 and "below the ERP cost" in notices[0]["text"]
    assert {n["name"] for n in notices[0]["notify"]} == {"The Manager", "The MD"}
    assert "AED" not in notices[0]["text"] and "30.7771" not in notices[0]["text"]  # no figure in the notice
    assert version.approver_summary is not None and "cost" not in version.approver_summary.lower()
    # #112: the ERP cost (30.7771 a roll, 20.518... a kg) is in no AI or buyer payload
    from kx.agents.tools.site import describe_variants

    ai_context = (await gw.deal_context(deal_id)).model_dump_json()
    ai_variants = describe_variants(await gw.product_variants(web, deal_id=deal_id))
    async with databases.transaction(LogicalDb.CRM) as s:
        buyer_lines = " ".join(
            f"{ln.description} {ln.unit_price} {ln.line_total}" for ln in await lines_of(s, version.id)
        )
    for text_ in (ai_context, ai_variants, buyer_lines, version.approver_summary):
        assert "30.7771" not in text_ and "20.518" not in text_


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_ais_variants_follow_the_buyers_quantity_on_the_deal(databases: Any, deps: Any) -> None:
    from kx.crm.deals import service as deal_svc
    from kx.crm.gateway import CrmGatewayImpl

    arf, _, web = await _brands(databases, arf="10", njm="100")
    gw = CrmGatewayImpl(databases, deps)
    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
        await deal_svc.patch_requirement(
            s, deal, RequirementPatch(product_sku=arf.sku, quantity=Decimal(1000)), ACTOR
        )
        deal_id = deal.id
    [view] = await gw.product_variants(web, deal_id=deal_id)
    assert view.availability == "made_to_order"  # 1,000 kg: nobody has it
    [view] = await gw.product_variants(web)
    assert view.availability == "in_stock"  # no deal: any stock at all

    other, _, _ = await _brands(databases, arf="10", njm="100")  # another product: its quantity never counts
    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
        await deal_svc.patch_requirement(
            s, deal, RequirementPatch(product_sku=other.sku, quantity=Decimal(1000)), ACTOR
        )
        deal_id = deal.id
    [view] = await gw.product_variants(web, deal_id=deal_id)
    assert view.availability == "in_stock"  # the 1,000 kg is for the other product


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_one_item_in_two_brands_is_still_one_product(databases: Any) -> None:
    """#109: a website product whose only item exists in ARF and NJM resolves to Arifa's own item, so the deal
    gets its automatic quotation (the quote then picks the brand by stock)."""
    from kx.crm.deals import service as deal_svc

    arf, _, web = await _brands(databases, arf="10", njm="100")
    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
        line = await deal_svc.patch_requirement(s, deal, RequirementPatch(product_sku=web), ACTOR)
        assert line.product_id == arf.id


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_opt_ins_are_recorded_with_their_wording(databases: Any) -> None:
    from kx.crm.deals import service as deal_svc

    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
        contact = await deal_svc.patch_contact(
            s,
            deal,
            ContactPatch(
                email=f"q{uuid.uuid4().hex[:6]}@example.com",
                whatsapp_opt_in=True,
                email_opt_in=False,
                consent_via="web_chat",
                consent_wording="Yes, WhatsApp is fine",
            ),
            ACTOR,
        )
        rows = (await s.execute(select(Consent).where(Consent.contact_id == contact.id))).scalars().all()
    granted = [(r.channel, r.status, r.wording, r.captured_via) for r in rows if r.status == "granted"]
    assert granted == [("whatsapp", "granted", "Yes, WhatsApp is fine", "web_chat")]


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_an_item_made_for_a_website_product_is_found_before_it_is_linked(databases: Any) -> None:
    """29 Dec (live check): FOIL-45-BLUE was added in the CRM with its price and waited for its website product
    to be published once more; the AI names it `foil-45-blue`, so a complete enquiry stayed without its item."""
    from kx.crm.deals import service as deal_svc

    await _clean(databases)
    async with databases.transaction(LogicalDb.CRM) as s:
        if await s.get(ProductCategory, "FOIL") is None:
            s.add(ProductCategory(code="FOIL", name="Foil"))
            await s.flush()
        item = Product(
            sku="FOIL-45-BLUE",
            name="Aluminium foil 45 cm, blue",
            category_code="FOIL",
            spec={"_cms_proposed": "foil-45-blue"},
        )
        s.add(item)
        foil = ProductPublished(
            code="FOIL-45", cms_id="foil-45-blue", name="Foil 45 cm", ref="F45B", category_code="foil"
        )
        await catalogue.mirror_product(s, foil, datetime.now(UTC))
        for linked in (None, "foil-45-blue"):  # before and after the website product is published again
            item.cms_product_id = linked
            await s.flush()
            for name in ("foil-45-blue", "Foil-45-Blue", "F45B"):  # its id in any capitals, or its reference
                deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
                line = await deal_svc.patch_requirement(s, deal, RequirementPatch(product_sku=name), ACTOR)
                assert line.product_id == item.id, (linked, name)
            found = await variants_of(s, "foil-45-blue", now=datetime.now(UTC))
            assert [v.sku for v in found] == ["FOIL-45-BLUE"], linked


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_ai_may_name_the_website_product_or_the_buyers_reference(databases: Any) -> None:
    """Live test 20 Nov: "8325" was refused as an unknown CRM code, so the AI told the buyer it did not exist."""
    from kx.crm.deals import service as deal_svc

    await _clean(databases)
    async with databases.transaction(LogicalDb.CRM) as s:
        await erp_import.import_erp(s, SAMPLE, actor=ACTOR, now=datetime.now(UTC))
        for p in (
            ProductPublished(
                code="AC-8325",
                cms_id="ac-8325",
                name="Aluminium Container & Lid",
                ref="8325",
                category_code="containers",
            ),
            ProductPublished(
                code="TRAY-3180",
                cms_id="tray-3180",
                name="Aluminium Tray",
                ref="3180",
                category_code="cups-trays",
            ),
        ):
            await catalogue.mirror_product(s, p, datetime.now(UTC))
    async with databases.transaction(LogicalDb.CRM) as s:
        deal = await deal_svc.resolve_deal(s, "web_chat", None, uuid.uuid4(), ACTOR)
        one = await deal_svc.patch_requirement(
            s, deal, RequirementPatch(product_sku="3180"), Actor.system("t")
        )
        assert one.product_id is not None  # one ERP item: it is the product
        two = await deal_svc.patch_requirement(
            s, deal, RequirementPatch(product_sku="ac-8325"), Actor.system("t")
        )
        assert (
            two.product_text == "Aluminium Container & Lid (8325)"
            and two.spec["website_product"] == "ac-8325"
            and two.id != one.id  # #115: a second product is its own line; the tray stays as it was
        )
        odd = await deal_svc.patch_requirement(
            s, deal, RequirementPatch(product_sku="9999", product_text=None), Actor.system("t")
        )
        assert odd.id not in (one.id, two.id) and odd.product_text == "9999"  # never overwrites a line
        lines = await deal_svc.requirements_of(s, deal.id)
        assert [r.product_text for r in lines][1] == "Aluminium Container & Lid (8325)"
        assert lines[0].product_id == one.product_id


@pytest.mark.db
async def test_the_erp_import_sends_each_website_products_packings_to_the_cms(databases: Any) -> None:
    """4 Dec (the owner: "after the ERP import the CMS is not updated"): one event per linked website product,
    with its sellable packings and nothing else (no price, cost or stock)."""
    await _clean(databases)
    async with databases.transaction(LogicalDb.CRM) as s:
        for p in WEBSITE:
            await remember_website_product(s, p)
    report = await _import(databases)
    async with databases.transaction(LogicalDb.CRM) as s:
        rows = (
            (
                await s.execute(
                    select(OutboxEvent.payload).where(OutboxEvent.event_type == ev.ERP_PACKINGS_CHANGED)
                )
            )
            .scalars()
            .all()
        )
    sent = {r["cms_product_id"]: r["packings"] for r in rows}
    assert report.cms_products == len(sent) > 0
    assert "1*1000 PCS" in sent.get("ac-8325", [])
    assert all(set(r) == {"cms_product_id", "packings"} for r in rows)
