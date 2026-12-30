"""#115 (D6b, decided 1 Dec) against Postgres: one deal per product.

The AI adds a second product to a deal only when the buyer asked to keep it there or it is the matching lid
(`same_deal`); otherwise it opens a new deal for the same buyer, with the same salesperson. The AI sees the buyer's
other open deals (number, stage, products; no prices) and can move to one by its number, never to another
buyer's deal. Staff keep adding lines freely.
"""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from conftest import SALES_ID, Seed, new_phone

from kx.core.contracts import AiRole, DealStage, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import NotFound, RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = pytest.mark.db
CRM = LogicalDb.CRM
AI = AiRole.LEAD_QUALIFICATION
CONTAINER = RequirementPatch(product_text="98325 aluminium container", quantity=D(20000), unit="pcs")
FILM = RequirementPatch(product_text="cling film 31 cm", quantity=D(50), unit="rolls")


async def _buyer_deal(databases: Databases, deps: CrmDeps) -> tuple[CrmGatewayImpl, uuid.UUID]:
    """A WhatsApp buyer whose deal already has the 8325 container on it."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(deal_id, CONTAINER, AI)
    return gw, deal_id


async def _products(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> list[str | None]:
    return [r.product_text for r in (await gw.deal_context(deal_id)).requirements]


async def test_the_ai_cannot_add_a_different_product_to_a_deal(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(deal_id, FILM, AI)
    assert info.value.extra["reason"] == "new_product"
    assert await _products(gw, deal_id) == ["98325 aluminium container"]


async def test_the_matching_lid_or_a_buyer_who_asks_stays_on_the_same_deal(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    lid = RequirementPatch(product_text="98325 lid", quantity=D(20000), unit="pcs", same_deal=True)
    await gw.update_requirement(deal_id, lid, AI)
    await gw.update_requirement(deal_id, CONTAINER.model_copy(update={"quantity": D(25000)}), AI)  # same line
    assert await _products(gw, deal_id) == ["98325 aluminium container", "98325 lid"]


async def test_staff_add_lines_freely(databases: Databases, seed: Seed, deps: CrmDeps) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    async with databases.transaction(CRM) as s:
        deal = await deals.get_deal(s, deal_id, lock=True)
        await deals.patch_requirement(s, deal, FILM, Actor("user", str(SALES_ID)))
    assert await _products(gw, deal_id) == ["98325 aluminium container", "cling film 31 cm"]


async def test_a_new_product_opens_its_own_deal_for_the_same_buyer(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    async with databases.transaction(CRM) as s:  # the salesperson already owns the first deal
        (await deals.get_deal(s, first, lock=True)).owner_user_id = SALES_ID
    second = await gw.open_deal(first, FILM, AI)
    assert second != first
    async with databases.transaction(CRM) as s:
        a, b = await deals.get_deal(s, first), await deals.get_deal(s, second)
        assert (b.primary_contact_id, b.owner_user_id, b.stage, b.source, b.currency) == (
            a.primary_contact_id,
            SALES_ID,
            DealStage.NEW.value,
            a.source,
            a.currency,
        )
    assert await _products(gw, second) == ["cling film 31 cm"]
    assert await _products(gw, first) == ["98325 aluminium container"]  # nothing moved off the first deal
    ctx_a, ctx_b = await gw.deal_context(first), await gw.deal_context(second)
    assert [(o.number, o.stage, o.products) for o in ctx_a.other_open_deals] == [
        (ctx_b.number, DealStage.NEW, "cling film 31 cm x 50 rolls")
    ]
    assert [o.products for o in ctx_b.other_open_deals] == ["98325 aluminium container x 20,000 pcs"]


async def test_the_ai_moves_only_between_the_same_buyers_open_deals(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    second = await gw.open_deal(first, FILM, AI)
    assert await gw.other_deal(first, (await gw.deal_context(second)).number) == second
    assert await gw.other_deal(second, f"  {(await gw.deal_context(first)).number} ") == first
    _, stranger = await _buyer_deal(databases, deps)  # another buyer's deal: never reachable by its number
    with pytest.raises(NotFound):
        await gw.other_deal(first, (await gw.deal_context(stranger)).number)
    with pytest.raises(NotFound):  # the deal itself is not "another" deal
        await gw.other_deal(first, (await gw.deal_context(first)).number)


# ---------------------------------------------------------------- 4 Dec: the second product never replaces
OTHER_CONTAINER = RequirementPatch(product_text="98345 aluminium container", quantity=D(3000), unit="pcs")


async def _line_id(gw: CrmGatewayImpl, deal_id: uuid.UUID) -> uuid.UUID:
    return (await gw.deal_context(deal_id)).requirements[0].requirement_id


async def test_a_line_never_changes_to_another_product(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """The owner's bug (4 Dec): the AI passed the first line's id with the second product, and the 8325 line
    became the 8345 container. A different model number on a named line is refused, nothing is written."""
    gw, deal_id = await _buyer_deal(databases, deps)
    line = await _line_id(gw, deal_id)
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(deal_id, OTHER_CONTAINER.model_copy(update={"requirement_id": line}), AI)
    assert info.value.extra["reason"] == "new_product"
    ctx = await gw.deal_context(deal_id)
    assert [(r.product_text, r.quantity) for r in ctx.requirements] == [
        ("98325 aluminium container", D(20000))
    ]


async def test_the_same_words_with_another_model_number_are_another_product(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, deal_id = await _buyer_deal(databases, deps)
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(deal_id, OTHER_CONTAINER, AI)
    assert info.value.extra["reason"] == "new_product"
    # the same product named a little differently, on its own line id, is still the same line
    line = await _line_id(gw, deal_id)
    more = RequirementPatch(requirement_id=line, product_text="98325 container 750 ml", quantity=D(25000))
    await gw.update_requirement(deal_id, more, AI)
    assert [r.quantity for r in (await gw.deal_context(deal_id)).requirements] == [D(25000)]


async def test_a_product_on_another_deal_sends_the_ai_there(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    second = await gw.open_deal(first, FILM, AI)
    with pytest.raises(RuleViolation) as info:  # on the film's deal the buyer talks about the container again
        await gw.update_requirement(second, CONTAINER.model_copy(update={"quantity": D(30000)}), AI)
    assert info.value.extra == {"reason": "other_deal", "deal_number": (await gw.deal_context(first)).number}
    assert await _products(gw, second) == ["cling film 31 cm"]
    assert [r.quantity for r in (await gw.deal_context(first)).requirements] == [D(20000)]


async def test_no_second_deal_for_a_product_the_buyer_already_has(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    gw, first = await _buyer_deal(databases, deps)
    assert await gw.open_deal(first, CONTAINER, AI) == first  # already on this deal
    second = await gw.open_deal(first, FILM, AI)
    assert await gw.open_deal(second, CONTAINER, AI) == first  # the container's own deal, not a third one
    assert await gw.open_deal(first, FILM, AI) == second
    ctx = await gw.deal_context(first)
    assert len(ctx.other_open_deals) == 1


async def test_with_several_deals_a_bare_quantity_must_name_its_line(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """4 Dec: "make it 3,000" said about the first product while the chat was on the second one replaced
    the second product's quantity. With several open deals the AI names the line."""
    gw, first = await _buyer_deal(databases, deps)
    second = await gw.open_deal(first, FILM, AI)
    film_line = await _line_id(gw, second)
    with pytest.raises(RuleViolation) as info:
        await gw.update_requirement(second, RequirementPatch(quantity=D(3000)), AI)
    assert info.value.extra == {"reason": "which_line", "requirement_id": str(film_line)}
    await gw.update_requirement(second, RequirementPatch(delivery_country="AE"), AI)  # delivery: no doubt
    await gw.update_requirement(second, RequirementPatch(requirement_id=film_line, quantity=D(60)), AI)
    film = (await gw.deal_context(second)).requirements[0]
    assert (film.quantity, film.delivery_country) == (D(60), "AE")
    assert [r.quantity for r in (await gw.deal_context(first)).requirements] == [D(20000)]


async def test_the_conversation_keeps_the_deal_it_is_on(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """4 Dec: the website chat always went back to the visitor's NEWEST deal. `current` keeps the deal the
    conversation is on while it is an open deal of the same buyer; anything else falls back to the newest."""
    gw = CrmGatewayImpl(databases, deps)
    visitor = uuid.uuid4()
    first = await gw.resolve_deal("web_chat", None, visitor)
    await gw.update_requirement(first, CONTAINER, AI)
    second = await gw.open_deal(first, FILM, AI)
    assert await gw.resolve_deal("web_chat", None, visitor) == second  # no current: the newest
    assert await gw.resolve_deal("web_chat", None, visitor, current=first) == first
    _, stranger = await _buyer_deal(databases, deps)
    assert (
        await gw.resolve_deal("web_chat", None, visitor, current=stranger) == second
    )  # never another buyer's
    async with databases.transaction(CRM) as s:
        closed = await deals.get_deal(s, first, lock=True)
        closed.stage, closed.lost_reason = DealStage.LOST.value, "other"
    assert await gw.resolve_deal("web_chat", None, visitor, current=first) == second  # closed: the newest


async def test_the_same_product_named_differently_is_the_same_line(
    databases: Databases, seed: Seed, deps: CrmDeps
) -> None:
    """Live test 5 Dec: "Aluminium Container 83120" was refused as another product than "83120 aluminium
    container"; the lid of the same model is still its own product."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="983120 aluminium container", quantity=D(800)), AI
    )
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="Aluminium Container 983120", quantity=D(1200)), AI
    )
    assert [r.quantity for r in (await gw.deal_context(deal_id)).requirements] == [D(1200)]
    with pytest.raises(RuleViolation):
        await gw.update_requirement(deal_id, RequirementPatch(product_text="983120 lid", quantity=D(800)), AI)
