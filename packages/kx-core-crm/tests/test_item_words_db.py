"""30 Dec (live check with the real AI): "12 units of the 8325 container" was saved as the 8325 LID, and in another
chat the container was not matched at all. The words of the line pick the catalogue item when they fit exactly one
(`deals/item_words.py`)."""

from __future__ import annotations

import random
import uuid
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deals.item_words import meant, words_of
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import DealRequirement, Product, ProductCategory, WebsiteProduct

CRM = LogicalDb.CRM
ROLE = AiRole.CONCIERGE


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("8325 Containers", {"container"}),
        ("Aluminum container (8325)", {"aluminium", "container"}),
        ("650ML PLASTIC RECT CON/LID BLACK", {"ml", "plastic", "rect", "container", "lid", "black"}),
        ("12 units of the 8325 lids", {"lid"}),
        ("حاوية 8325", set()),
        (None, set()),
    ],
)
def test_the_words_that_name_a_product(text: str | None, words: set[str]) -> None:
    assert words_of(text) == words


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("8325 lid (matching lid of the 8325 container)", "8325 lid"),
        ("8325 container (with lid)", "8325 container (with lid)"),  # it adds something
        ("Aluminium Container & Lid (8325)", "Aluminium Container & Lid (8325)"),  # the number is in it
        ("8325 container", "8325 container"),
        ("8325 container (container and lid)", "8325 container (container and lid)"),
        ("8325 container (container with our logo)", "8325 container (container with our logo)"),
    ],
)
def test_brackets_that_only_explain_the_item_are_left_out(text: str, said: str) -> None:
    assert meant(text).strip() == said


async def _shop(databases: Databases, names: tuple[str, ...]) -> tuple[str, dict[str, uuid.UUID]]:
    """A website product with these items; its reference number and the items' ids by name."""
    ref = str(random.randint(100_000, 999_999))
    ids: dict[str, uuid.UUID] = {}
    async with databases.transaction(CRM) as s:
        if await s.get(ProductCategory, "WORDS") is None:
            s.add(ProductCategory(code="WORDS", name="Words"))
            await s.flush()
        s.add(
            WebsiteProduct(cms_id=f"ac-{ref}", ref=ref, name="Aluminium Container & Lid", family="containers")
        )
        for n, name in enumerate(names):
            item = Product(
                sku=f"{ref}-{n}",
                name=f"{ref} {name}",
                category_code="WORDS",
                cms_product_id=f"ac-{ref}",
                sellable=True,
                is_active=True,
                erp_packing="1*1000 PCS",
                carton_qty=1000,
            )
            s.add(item)
            await s.flush()
            ids[name] = item.id
    return ref, ids


BOTH = ("ALUMINIUM CONTAINER", "LID")


async def _line(databases: Databases, deal_id: uuid.UUID) -> DealRequirement:
    async with databases.transaction(CRM) as s:
        return (await deals.requirements_of(s, deal_id))[0]


@pytest.mark.db
@pytest.mark.usefixtures("seed")
@pytest.mark.parametrize("by_code", [True, False])  # with the website product's id, or in words alone
@pytest.mark.parametrize(
    ("text", "item"),
    [
        ("{ref} container", "ALUMINIUM CONTAINER"),
        ("aluminium containers {ref}", "ALUMINIUM CONTAINER"),
        ("{ref} lid", "LID"),
        ("{ref}", None),  # the container or the lid?
        ("{ref} container with lid", None),
        ("{ref} container with my own logo", None),  # a custom product is our salesperson's
        ("{ref} lid (matching lid of the {ref} container)", "LID"),
        ("its matching {ref} lid", "LID"),
        ("{ref} container (with lid)", None),
        ("{ref} container only", "ALUMINIUM CONTAINER"),
        ("15 units of {ref} container", "ALUMINIUM CONTAINER"),  # how many, not which
        ("model no. {ref} container", "ALUMINIUM CONTAINER"),
        ("{ref} container (container and lid)", None),
        ("{ref}, no lid", None),  # it was saved as the lid
    ],
)
async def test_the_words_pick_the_item_when_they_fit_one(
    databases: Databases, deps: CrmDeps, text: str, item: str | None, by_code: bool
) -> None:
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    said = text.format(ref=ref)
    code = f"ac-{ref}" if by_code else None
    patch = RequirementPatch(product_text=said, product_sku=code, units=D(12))
    await gw.update_requirement(deal_id, patch, ROLE)

    line = await _line(databases, deal_id)
    called = f"{ref} LID" if "(matching" in text else said  # never the container's name on the lid's line
    assert line.product_id == (ids[item] if item else None) and line.product_text == called
    view = (await gw.deal_context(deal_id)).requirements[0]
    assert view.units == 12 if item else view.quantity == 12
    assert ("product_details" in (await gw.deal_context(deal_id)).missing_fields) is (item is None)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_two_containers_of_one_reference_are_the_buyers_choice(
    databases: Databases, deps: CrmDeps
) -> None:
    """8342 comes as "ALU CONTAINER" and "R ALUMINUM CONTAINER": the words fit both."""
    ref, _ = await _shop(databases, ("ALU CONTAINER", "R ALUMINUM CONTAINER", "LID"))
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(deal_id, RequirementPatch(product_text=f"{ref} container"), ROLE)
    line = await _line(databases, deal_id)
    assert line.product_id is None and line.spec["website_product"] == f"ac-{ref}"  # its items are looked up


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_lid_is_never_saved_over_the_container(databases: Databases, deps: CrmDeps) -> None:
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    lid = f"{ref}-1"
    first = RequirementPatch(product_text=f"{ref} takeaway container", product_sku=f"ac-{ref}", units=D(12))
    await gw.update_requirement(deal_id, first, ROLE)
    line = await _line(databases, deal_id)
    assert line.product_id is None  # "takeaway" is no word of ours: the AI looks at the items

    with pytest.raises(RuleViolation) as refused:  # and picks the wrong one
        pick = RequirementPatch(requirement_id=line.id, product_sku=lid)
        await gw.update_requirement(deal_id, pick, ROLE)
    assert (refused.value.extra["reason"], refused.value.extra["product_sku"]) == ("other_item", f"{ref}-0")
    right = RequirementPatch(requirement_id=line.id, product_sku=f"{ref}-0")
    await gw.update_requirement(deal_id, right, ROLE)
    assert (await _line(databases, deal_id)).product_id == ids["ALUMINIUM CONTAINER"]

    # the lid they ask for goes beside it
    beside = RequirementPatch(product_text=f"{ref} lid", product_sku=lid, units=D(12), same_deal=True)
    await gw.update_requirement(deal_id, beside, ROLE)
    async with databases.transaction(CRM) as s:
        lines = await deals.requirements_of(s, deal_id)
        assert [r.product_id for r in lines] == [ids["ALUMINIUM CONTAINER"], ids["LID"]]


@pytest.mark.db
@pytest.mark.usefixtures("seed")
@pytest.mark.parametrize("lid_first", [False, True])
@pytest.mark.parametrize("name", ["Aluminium Container & Lid {ref}", "{ref} container", None])
async def test_a_container_and_its_lid_are_two_lines(
    databases: Databases, deps: CrmDeps, name: str | None, lid_first: bool
) -> None:
    """The third live round: "15 units of the 8325 container and 15 units of its lid". The AI saved both, the lid
    went over the line of the whole website product, and it told the buyer that both were noted."""
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    text = None if name is None else name.format(ref=ref)
    container = RequirementPatch(product_text=text, product_sku=f"ac-{ref}", units=D(15))
    lid = RequirementPatch(product_text=f"{ref} lid", product_sku=f"{ref}-1", units=D(12), same_deal=True)
    for patch in (lid, container) if lid_first and name is not None else (container, lid):
        try:
            await gw.update_requirement(deal_id, patch, ROLE)
        except RuleViolation as refused:  # "Container & Lid" beside the saved lid: which of the two is it?
            assert lid_first and refused.extra["reason"] == "other_item"
            code = refused.extra["product_sku"]
            await gw.update_requirement(deal_id, patch.model_copy(update={"product_sku": code}), ROLE)

    async with databases.transaction(CRM) as s:
        lines = {r.product_id: r for r in await deals.requirements_of(s, deal_id)}
    assert set(lines) == {ids["ALUMINIUM CONTAINER"], ids["LID"]}
    assert (lines[ids["ALUMINIUM CONTAINER"]].quantity, lines[ids["LID"]].quantity) == (15, 12)
    # the buyer never reads "Container & Lid" for the container alone
    assert "lid" not in (lines[ids["ALUMINIUM CONTAINER"]].product_text or "").casefold()

    # a new figure for one of them goes to that one
    more = RequirementPatch(product_text=f"{ref} lid", product_sku=f"{ref}-1", units=D(20), same_deal=True)
    await gw.update_requirement(deal_id, more, ROLE)
    async with databases.transaction(CRM) as s:
        lines = {r.product_id: r for r in await deals.requirements_of(s, deal_id)}
    assert (lines[ids["ALUMINIUM CONTAINER"]].quantity, lines[ids["LID"]].quantity) == (15, 20)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_a_line_that_says_more_than_our_names_keeps_its_words(
    databases: Databases, deps: CrmDeps
) -> None:
    """A printed container beside a plain lid is our salesperson's, and never becomes the plain container."""
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    said = f"{ref} container with my own logo"
    first = RequirementPatch(product_text=said, product_sku=f"ac-{ref}", units=D(15))
    lid = RequirementPatch(product_text=f"{ref} lid", product_sku=f"{ref}-1", units=D(12), same_deal=True)
    await gw.update_requirement(deal_id, first, ROLE)
    await gw.update_requirement(deal_id, lid, ROLE)
    async with databases.transaction(CRM) as s:
        lines = await deals.requirements_of(s, deal_id)
    assert [r.product_text for r in lines] == [said, f"{ref} lid"]
    assert [r.product_id for r in lines] == [None, ids["LID"]]

    # picked by the AI all the same: the item is saved, and the wish stays readable
    both = f"{ref} container with lid and my own logo"
    pick = RequirementPatch(requirement_id=lines[0].id, product_text=both, product_sku=f"{ref}-0")
    await gw.update_requirement(deal_id, pick, ROLE)
    line = await _line(databases, deal_id)
    assert (line.product_id, line.product_text) == (ids["ALUMINIUM CONTAINER"], both)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_item_picked_later_goes_on_its_own_line(databases: Databases, deps: CrmDeps) -> None:
    """The usual second step: the line of the website product, then its exact item, without the line's id."""
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    first = RequirementPatch(
        product_text=f"Aluminium Container & Lid ({ref})", product_sku=f"ac-{ref}", units=D(9)
    )
    await gw.update_requirement(deal_id, first, ROLE)
    await gw.update_requirement(deal_id, RequirementPatch(product_sku=f"{ref}-0"), ROLE)
    async with databases.transaction(CRM) as s:
        lines = await deals.requirements_of(s, deal_id)
    assert [(r.product_id, r.quantity, r.product_text) for r in lines] == [
        (ids["ALUMINIUM CONTAINER"], 9, f"{ref} ALUMINIUM CONTAINER")
    ]


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_only_the_lid_stays_one_line(databases: Databases, deps: CrmDeps) -> None:
    """ "20 units" on the 8325 page, "the container or the lid?", "only the lids": the containers nobody asked for
    were added, and the lids had no quantity. Without `same_deal` the item belongs on the line it was looked up for."""
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    whole = f"Aluminium Container & Lid ({ref})"
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text=whole, product_sku=f"ac-{ref}", units=D(20)), ROLE
    )
    await gw.update_requirement(deal_id, RequirementPatch(product_sku=f"{ref}-1"), ROLE)
    async with databases.transaction(CRM) as s:
        lines = await deals.requirements_of(s, deal_id)
    assert [(r.product_id, r.quantity, r.product_text) for r in lines] == [(ids["LID"], 20, f"{ref} LID")]


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_a_pot_with_its_lid_is_one_item(databases: Databases, deps: CrmDeps) -> None:
    """The website's "Aluminium Pot & Lid" is one item of ours, plain or gold: the choice goes on its own line."""
    ref = str(random.randint(100_000, 999_999))
    async with databases.transaction(CRM) as s:
        if await s.get(ProductCategory, "WORDS") is None:
            s.add(ProductCategory(code="WORDS", name="Words"))
            await s.flush()
        s.add(WebsiteProduct(cms_id=f"pot-{ref}", ref=f"L{ref}", name="Aluminium Pot & Lid", family="pots"))
        for code, name in (("P", f"{ref} ALU POT ROUND"), ("G", f"{ref} ALU POT ROUND GOLD")):
            s.add(
                Product(
                    sku=f"{ref}-{code}",
                    name=name,
                    category_code="WORDS",
                    cms_product_id=f"pot-{ref}",
                    sellable=True,
                    is_active=True,
                    erp_packing="2*38 PCS",
                    carton_qty=76,
                )
            )
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    first = RequirementPatch(product_text="Aluminium Pot & Lid (L)", product_sku=f"pot-{ref}", units=D(4))
    await gw.update_requirement(deal_id, first, ROLE)
    await gw.update_requirement(deal_id, RequirementPatch(product_sku=f"{ref}-P"), ROLE)  # "standard round"
    await gw.update_requirement(deal_id, first.model_copy(update={"units": D(6)}), ROLE)
    async with databases.transaction(CRM) as s:
        lines = await deals.requirements_of(s, deal_id)
        item = await s.get(Product, lines[0].product_id)
    assert len(lines) == 1 and item is not None and (item.sku, lines[0].quantity) == (f"{ref}-P", 6)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
@pytest.mark.parametrize("lid_text", ["{ref} lid", "غطاء {ref}"])
async def test_the_lid_of_a_page_that_has_only_its_container(
    databases: Databases, deps: CrmDeps, lid_text: str
) -> None:
    """Our 8576 lid fits the 8582 too, so no page of the website has it: it was saved as the 8576 container, over the
    containers. In Arabic our names cannot be read, and the lid stays a line of its own for the AI to match."""
    ref, ids = await _shop(databases, ("ALUMINIUM CONTAINER",))
    async with databases.transaction(CRM) as s:
        shared = Product(
            sku=f"{ref}-LID",
            name=f"{ref}/{int(ref) + 1} LID",
            category_code="WORDS",
            sellable=True,
            is_active=True,
            erp_packing="1*500 PCS",
            carton_qty=500,
        )
        s.add(shared)
        await s.flush()
        lid_id = shared.id
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    container = RequirementPatch(product_text=f"{ref} container", product_sku=f"ac-{ref}", units=D(15))
    lid = RequirementPatch(
        product_text=lid_text.format(ref=ref), product_sku=f"ac-{ref}", units=D(12), same_deal=True
    )
    await gw.update_requirement(deal_id, container, ROLE)
    await gw.update_requirement(deal_id, lid, ROLE)
    async with databases.transaction(CRM) as s:
        one, other = await deals.requirements_of(s, deal_id)
    assert (one.product_id, one.quantity) == (ids["ALUMINIUM CONTAINER"], 15)
    assert other.quantity == 12
    assert other.product_id == (lid_id if "lid" in lid_text else None)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_words_never_overrule_the_item_a_line_has(databases: Databases, deps: CrmDeps) -> None:
    """The buyer took the NJM foil; "make it 60 kg" with "45 cm foil, 1.5 kg" was refused as another product, or
    changed the brand to ours."""
    metal, ids = await _foils(databases)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    first = RequirementPatch(
        product_text=f"{metal} foil 45 cm njm 1.5 kg",
        product_sku=f"{metal}-45-NJM",
        quantity=D(30),
        unit="kg",
    )
    await gw.update_requirement(deal_id, first, ROLE)
    line = await _line(databases, deal_id)
    more = RequirementPatch(
        requirement_id=line.id, product_text=f"45 cm {metal} foil, 1.5 kg", quantity=D(60), unit="kg"
    )
    await gw.update_requirement(deal_id, more, ROLE)
    line = await _line(databases, deal_id)
    assert (line.product_id, line.quantity) == (ids["45-NJM"], 60)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_a_lid_is_saved_while_the_container_waits_for_its_cartons(
    databases: Databases, deps: CrmDeps
) -> None:
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    cartons = RequirementPatch(
        product_text=f"Aluminium Container & Lid ({ref})",
        product_sku=f"ac-{ref}",
        quantity=D(5),
        unit="cartons",
    )
    lid = RequirementPatch(product_text=f"{ref} lid", product_sku=f"{ref}-1", units=D(5), same_deal=True)
    await gw.update_requirement(deal_id, cartons, ROLE)
    await gw.update_requirement(deal_id, lid, ROLE)
    async with databases.transaction(CRM) as s:
        one, other = await deals.requirements_of(s, deal_id)
    assert one.product_id is None and one.spec["cartons_pending"]  # asked about on its own
    assert (other.product_id, other.quantity) == (ids["LID"], 5)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_lid_goes_to_the_enquiry_of_its_container(databases: Databases, deps: CrmDeps) -> None:
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    first = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    await gw.update_requirement(first, RequirementPatch(product_text=f"{ref} container", units=D(15)), ROLE)
    other = await gw.open_deal(first, RequirementPatch(product_text="zylo platter", units=D(3)), ROLE)
    lid = RequirementPatch(product_text=f"{ref} lid", product_sku=f"ac-{ref}", units=D(12))
    assert other != first and await gw.open_deal(other, lid, ROLE) == first
    with pytest.raises(RuleViolation) as refused:
        await gw.update_requirement(other, lid, ROLE)
    assert refused.value.extra["reason"] == "other_deal"
    await gw.update_requirement(first, lid, ROLE)  # there it needs no flag: a container and its lid
    async with databases.transaction(CRM) as s:
        lines = {r.product_id: r.quantity for r in await deals.requirements_of(s, first)}
    assert lines == {ids["ALUMINIUM CONTAINER"]: 15, ids["LID"]: 12}


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_the_line_a_colleague_typed_is_never_replaced_by_the_lid(
    databases: Databases, deps: CrmDeps
) -> None:
    ref, ids = await _shop(databases, BOTH)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    async with databases.transaction(CRM) as s:
        typed = RequirementPatch(product_text=f"{ref} container and lid", units=D(15))
        deal = await deals.get_deal(s, deal_id, lock=True)
        await deals.add_line(s, deal, typed, Actor("user", str(uuid.uuid4())))
    lid = RequirementPatch(product_text=f"{ref} lid", units=D(12), same_deal=True)
    await gw.update_requirement(deal_id, lid, ROLE)
    async with databases.transaction(CRM) as s:
        one, other = await deals.requirements_of(s, deal_id)
    assert (one.product_text, one.product_id) == (f"{ref} container and lid", None)
    assert (other.product_id, other.quantity) == (ids["LID"], 12)


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_our_brand_says_nothing_about_the_item(databases: Databases, deps: CrmDeps) -> None:
    """The lid picked for "ARF 8325 takeaway container" is refused, as without "ARF"."""
    ref, _ = await _shop(databases, BOTH)
    async with databases.transaction(CRM) as s:
        for n in (0, 1):
            item = (await s.execute(select(Product).where(Product.sku == f"{ref}-{n}"))).scalar_one()
            item.brand = "ARF"
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    said = f"ARF {ref} takeaway container"
    await gw.update_requirement(deal_id, RequirementPatch(product_text=said, units=D(12)), ROLE)
    line = await _line(databases, deal_id)
    with pytest.raises(RuleViolation) as refused:
        await gw.update_requirement(
            deal_id, RequirementPatch(requirement_id=line.id, product_sku=f"{ref}-1"), ROLE
        )
    assert refused.value.extra["reason"] == "other_item"


async def _range(databases: Databases) -> tuple[str, dict[str, uuid.UUID]]:
    """One number the way our real catalogue has 8389, 8342 and 83120: several containers told apart by a letter, a
    container sold with its lid, and a retail set that is the only page of the website with the bare number."""
    ref = str(random.randint(100_000, 999_999))
    ids: dict[str, uuid.UUID] = {}
    async with databases.transaction(CRM) as s:
        if await s.get(ProductCategory, "WORDS") is None:
            s.add(ProductCategory(code="WORDS", name="Words"))
            await s.flush()
        for page, page_ref, kind in (
            (f"ac-{ref}-e", f"{ref} E", "trade"),
            (f"ac-{ref}-l", f"{ref} L", "trade"),
            (f"sr-con-{ref}", ref, "self"),
        ):
            s.add(WebsiteProduct(cms_id=page, ref=page_ref, name="Aluminium Container", range=kind))
        for code, name, page in (
            ("E", f"{ref} E ALUMINIUM CONTAINER", f"ac-{ref}-e"),
            ("E-SET", f"{ref} E ALUMINIUM CON / LID", f"ac-{ref}-e"),
            ("L", f"{ref} L - ALU CONTAINER", f"ac-{ref}-l"),
            ("L-LID", f"{ref} L - LID", f"ac-{ref}-l"),
            ("RETAIL", f"{ref} ALUMINIUM CONTAINER / LID", f"sr-con-{ref}"),
        ):
            item = Product(
                sku=f"{ref}-{code}",
                name=name,
                category_code="WORDS",
                cms_product_id=page,
                sellable=True,
                is_active=True,
                erp_packing="1*10 PCS" if code == "RETAIL" else "1*1000 PCS",
                carton_qty=10 if code == "RETAIL" else 1000,
            )
            s.add(item)
            await s.flush()
            ids[code] = item.id
    return ref, ids


@pytest.mark.db
@pytest.mark.usefixtures("seed")
@pytest.mark.parametrize(
    ("text", "item"),
    [
        ("{ref} container", None),  # it was taken for the retail set of ten: E or L?
        ("{ref} E container", "E"),
        ("{ref} E container & lid", "E-SET"),
        ("{ref} L container", "L"),
        ("{ref} L lid", "L-LID"),
        ("{ref} container and lid retail", None),  # "and" is no word of ours
        ("{ref} container / lid retail", "RETAIL"),
        ("{ref} R container", None),
        ("1000 pcs of the {ref} E container", "E"),
    ],
)
async def test_a_letter_a_lid_and_a_retail_pack_count(
    databases: Databases, deps: CrmDeps, text: str, item: str | None
) -> None:
    ref, ids = await _range(databases)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    said = text.format(ref=ref)
    await gw.update_requirement(deal_id, RequirementPatch(product_text=said, units=D(12)), ROLE)
    line = await _line(databases, deal_id)
    assert line.product_id == (ids[item] if item else None)


async def _foils(databases: Databases) -> tuple[str, dict[str, uuid.UUID]]:
    """Foil of an unusual metal: 30 cm in one brand (the website shows a Blue Line of it too, which is not in
    our catalogue), 45 cm in two brands and two weights."""
    metal = "".join(random.choices("bcdfghjkmnpqrtvwxz", k=9))
    ids: dict[str, uuid.UUID] = {}
    async with databases.transaction(CRM) as s:
        if await s.get(ProductCategory, "WORDS") is None:
            s.add(ProductCategory(code="WORDS", name="Words"))
            await s.flush()
        for page, name in ((f"{metal}-30", "Foil"), (f"{metal}-30-blue", "Foil Blue Line")):
            s.add(WebsiteProduct(cms_id=page, ref="30 cm", name=f"{metal} {name}", family="foil"))
        for code, size, brand, kg, page in (
            ("30-NJM", 30, "NJM", "1.500", f"{metal}-30"),
            ("45-ARF", 45, "ARF", "1.500", None),
            ("45-NJM", 45, "NJM", "1.500", None),
            ("45-NJM-2", 45, "NJM", "2.000", None),
        ):
            item = Product(
                sku=f"{metal}-{code}",
                name=f"{size} CM {metal} FOIL",
                category_code="WORDS",
                cms_product_id=page,
                sellable=True,
                is_active=True,
                unit="kg",
                brand=brand,
                erp_part_no=f"{metal}-{size}",
                erp_packing=f"1*{kg} KG",
            )
            s.add(item)
            await s.flush()
            ids[code] = item.id
    return metal, ids


@pytest.mark.db
@pytest.mark.usefixtures("seed")
@pytest.mark.parametrize(
    ("text", "item"),
    [
        ("30 cm foil {m} njm", "30-NJM"),  # asked twice which one it is, though "njm" said it
        ("30 cm {m} foil", None),  # the standard one, or the Blue Line the website shows beside it?
        ("{m} foil 45 cm, 1.5 kg", "45-ARF"),  # one item in two brands: Arifa's own stands for it
        ("{m} foil 45 cm njm 2 kg roll", "45-NJM-2"),
        ("{m} foil 45 cm", None),  # two weights
        ("{m} foil", None),
        ("30 cm {m} foil njm with my logo", None),
        ("30 cm {m} foil L njm", None),  # a size letter we do not know
        ("{m} foil 47 cm njm", None),  # a size we do not have is never "how many": this was the 30 cm foil
        ("{m} foil 30x47 njm", None),
    ],
)
async def test_a_line_without_a_model_number_is_found_by_all_of_its_words(
    databases: Databases, deps: CrmDeps, text: str, item: str | None
) -> None:
    metal, ids = await _foils(databases)
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("web_chat", None, uuid.uuid4())
    said = text.format(m=metal)
    await gw.update_requirement(deal_id, RequirementPatch(product_text=said, quantity=D(20), unit="kg"), ROLE)
    line = await _line(databases, deal_id)
    assert line.product_id == (ids[item] if item else None) and line.quantity == 20


@pytest.mark.db
@pytest.mark.usefixtures("seed")
async def test_a_colleague_still_picks_the_item_themselves(databases: Databases) -> None:
    ref, _ = await _shop(databases, BOTH)
    async with databases.transaction(CRM) as s:
        deal = await deals.resolve_deal(s, "web_chat", None, uuid.uuid4(), Actor.system("t"))
        by_hand = Actor("user", str(uuid.uuid4()))
        line = await deals.add_line(s, deal, RequirementPatch(product_text=f"{ref} container"), by_hand)
        assert line.product_id is None
