"""30 Dec (live check with the real AI): "12 units of the 8325 container" was saved as the 8325 LID, and in another
chat the container was not matched at all. The words of the line pick the catalogue item when they fit exactly one
(`deals/item_words.py`)."""

from __future__ import annotations

import random
import uuid
from decimal import Decimal as D

import pytest

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deals.item_words import words_of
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
    assert line.product_id == (ids[item] if item else None) and line.product_text == said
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
async def test_a_colleague_still_picks_the_item_themselves(databases: Databases) -> None:
    ref, _ = await _shop(databases, BOTH)
    async with databases.transaction(CRM) as s:
        deal = await deals.resolve_deal(s, "web_chat", None, uuid.uuid4(), Actor.system("t"))
        by_hand = Actor("user", str(uuid.uuid4()))
        line = await deals.add_line(s, deal, RequirementPatch(product_text=f"{ref} container"), by_hand)
        assert line.product_id is None
