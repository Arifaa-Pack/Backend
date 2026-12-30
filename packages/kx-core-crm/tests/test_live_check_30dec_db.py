"""30 Dec: what the second round of chats with the real AI showed, on the CRM's side. Each test names the chat."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest
from conftest import LIST_CATEGORY, MGR_ID, PRICE_LIST_FROM, SALES_ID
from sqlalchemy import select
from test_buyer_changes_db import _cards, _sent
from test_flow_db import MGR, approve_and_send, decide
from test_price_list_db import units_of_500  # noqa: F401 - the units fixture

from kx.core.contracts import AiRole, CounterVerdict, CounterVerdictKind, OrderChange, RequirementPatch
from kx.core.db import Databases
from kx.core.errors import RuleViolation
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm._shared.quote_edits import LineEdit, QuoteEdits
from kx.crm.deals import service as deals
from kx.crm.deals.identity import to_check
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import Contact, DealRequirement, NegotiationRound, Product, ProductPriceTier
from kx.crm.negotiation import service as negotiation
from kx.crm.quotes import service as quotes
from kx.crm.quotes.pdf import Letterhead, SummaryDocument, SummaryLine, summary_caption, summary_labels

CRM = LogicalDb.CRM
MANAGER, SALESPERSON = Actor("user", str(MGR_ID)), Actor("user", str(SALES_ID))
CLOSER = AiRole.DEAL_CLOSER
K = CounterVerdictKind


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_the_managers_answer_stands_once_before_they_are_asked_again(
    databases: Databases, deps: CrmDeps
) -> None:
    """Sophina: "why 305, I asked for 300", seconds after the manager had looked at the 300, was a second request."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)

    async def ask(price: str) -> tuple[K, D | None, str]:
        v = await gw.evaluate_counter(deal_id, D(price), None, "telegram", words=f"{price} please")
        return v.kind, v.offer_unit_price, v.reason

    async def requests() -> list[str]:
        return [c.status for c in await _cards(databases, deal_id) if c.type == "price"]

    await ask("105.00")
    assert (await ask("100.00"))[0] is K.NEEDS_MANAGER and await requests() == ["open"]
    async with databases.transaction(CRM) as s:
        await negotiation.manager_offer(s, deps, deal_id, D("104.00"), actor=MANAGER)
    assert await requests() == ["resolved"]

    assert await ask("100.00") == (K.COUNTER, D("104.00"), "manager_price_stands")
    assert await requests() == ["resolved"]  # the manager hears nothing of it
    assert (await ask("100.00"))[0] is K.NEEDS_MANAGER  # they insist: it is the manager's again
    assert sorted(await requests()) == ["open", "resolved"]
    assert (await ask("104.00"))[0] is K.ACCEPT


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_the_managers_no_stands_once_too(databases: Databases, deps: CrmDeps) -> None:
    """Omid (third round): "why not?", right after the manager's no with its reason, became a new price request and
    the buyer read "our sales team is reviewing your special price request"."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)

    async def ask(price: str | None) -> tuple[K, D | None, str]:
        v = await gw.evaluate_counter(
            deal_id, None if price is None else D(price), None, "telegram", words="?"
        )
        return v.kind, v.offer_unit_price, v.reason

    async def requests() -> list[str]:
        return sorted(c.status for c in await _cards(databases, deal_id) if c.type == "price")

    ours = (await ask("105.00"))[1]
    assert (await ask("100.00"))[0] is K.NEEDS_MANAGER
    async with databases.transaction(CRM) as s:
        await negotiation.decline_special_price(s, deps, deal_id, "aluminium went up", actor=MANAGER)
    assert await requests() == ["declined"]

    assert await ask("100.00") == (K.COUNTER, ours, "manager_price_stands")
    assert await requests() == ["declined"]
    assert (await ask("100.00"))[0] is K.NEEDS_MANAGER  # they insist: the manager hears it
    assert await requests() == ["declined", "open"]


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_a_better_offer_after_the_no_is_a_new_request(databases: Databases, deps: CrmDeps) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.evaluate_counter(deal_id, D("105.00"), None, "telegram")
    await gw.evaluate_counter(deal_id, D("100.00"), None, "telegram")
    async with databases.transaction(CRM) as s:
        await negotiation.decline_special_price(s, deps, deal_id, "too low", actor=MANAGER)
    v = await gw.evaluate_counter(deal_id, D("103.00"), None, "telegram", words="103 then")
    assert v.kind is K.NEEDS_MANAGER


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_a_message_written_before_our_offer_moves_no_price(databases: Databases, deps: CrmDeps) -> None:
    """Nadia (third round): "can you do 300 per unit?" and, before our 336 had arrived, "we order every month": the
    AI gave in to the 300 at once."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    asked = datetime.now(UTC)
    first = await gw.evaluate_counter(deal_id, D("115.00"), None, "telegram", said_at=asked)
    assert first.kind is K.COUNTER and first.offer_unit_price is not None and first.offer_unit_price > 115

    async def again(price: str | None, at: datetime, basis: str | None = "repeat_order") -> CounterVerdict:
        ask = None if price is None else D(price)
        return await gw.evaluate_counter(deal_id, ask, None, "telegram", basis, said_at=at)

    # our reply has not left yet, and then it left a moment before they wrote
    same = (K.COUNTER, first.offer_unit_price, "offer_not_read")
    v = await again("115.00", datetime.now(UTC))
    assert (v.kind, v.offer_unit_price, v.reason) == same and v.quantity == first.quantity
    await gw.record_message(deal_id, "out", "telegram", "Our offer is ...", AiRole.DEAL_CLOSER)
    sent = datetime.now(UTC)
    for price in ("115.00", None):
        v = await again(price, sent + timedelta(seconds=1))
        assert (v.kind, v.offer_unit_price, v.reason) == same

    # a better figure of theirs, or the same one after they read our offer, is answered as always
    async with databases.transaction(CRM) as s:
        rounds = (
            await s.execute(select(NegotiationRound).where(NegotiationRound.deal_id == deal_id))
        ).scalars()
        assert len(rounds.all()) == 1  # nothing was decided by those
    v = await again("115.00", sent + timedelta(seconds=30))
    assert v.kind is K.ACCEPT and v.offer_unit_price == D("115.00")


async def _decided(gw: CrmGatewayImpl, dbs: Databases, deps: CrmDeps, price: str | None) -> uuid.UUID:
    """The buyer asked AED 100.00 for the quoted 100 units; the manager gave `price`, or said no (None)."""
    deal_id = await _sent(gw, dbs, deps)
    for asked in ("105.00", "100.00"):
        await gw.evaluate_counter(deal_id, D(asked), None, "telegram")
    async with dbs.transaction(CRM) as s:
        if price is None:
            await negotiation.decline_special_price(s, deps, deal_id, "too low", actor=MANAGER)
        else:
            await negotiation.manager_offer(s, deps, deal_id, D(price), actor=MANAGER)
    return deal_id


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
@pytest.mark.parametrize("given", ["104.00", None])
async def test_the_answer_stands_only_for_what_the_manager_looked_at(
    databases: Databases, deps: CrmDeps, given: str | None
) -> None:
    """ "102 and we have a deal" after their 104 is more than the 100 they looked at: theirs to decide."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _decided(gw, databases, deps, given)
    v = await gw.evaluate_counter(deal_id, None, None, "telegram", words="why?")
    assert v.kind is K.COUNTER  # no new request for a question
    deal_id = await _decided(gw, databases, deps, given)
    v = await gw.evaluate_counter(deal_id, D("102.00"), None, "telegram", words="102 and we have a deal")
    assert v.kind is K.NEEDS_MANAGER
    # for another quantity nobody looked at it either
    deal_id = await _decided(gw, databases, deps, given)
    v = await gw.evaluate_counter(deal_id, D("100.00"), D(150), "telegram", words="100, for 150 units")
    assert v.kind is K.NEEDS_MANAGER


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_a_no_to_one_product_answers_nothing_about_another(databases: Databases, deps: CrmDeps) -> None:
    """The manager declined 100 for the container; "then the other one instead", "can you do 90 for those?"."""
    sku, name = f"OTHER-{uuid.uuid4().hex[:8].upper()}", f"Other container {uuid.uuid4().hex[:6]}"
    async with databases.transaction(CRM) as s:
        other = Product(
            id=uuid.uuid4(), sku=sku, name=name, category_code=LIST_CATEGORY, carton_qty=500, moq=10
        )
        s.add(other)
        await s.flush()
        s.add(
            ProductPriceTier(
                product_id=other.id,
                min_qty=D(10),
                max_qty=None,
                list_price=D("110.00"),
                min_price=D("100.00"),
                pieces_per_unit=500,
                valid_from=PRICE_LIST_FROM,
                created_by=MGR_ID,
            )
        )
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _decided(gw, databases, deps, None)
    result = await gw.change_order(deal_id, OrderChange(product_sku=sku), "then the other one", CLOSER)
    assert result.kind == "summary"
    v = await gw.evaluate_counter(deal_id, D("90.00"), None, "telegram", words="can you do 90 for those?")
    assert v.reason != "manager_price_stands"


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_a_price_approved_on_a_revised_quotation_stands_once_too(
    databases: Databases, deps: CrmDeps
) -> None:
    """Asked 100; the salesperson revises to 104, below the minimum, the manager approves that price and it is
    sent. "Why 104, I asked for 100" was a second request."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    for asked in ("105.00", "100.00"):
        await gw.evaluate_counter(deal_id, D(asked), None, "telegram")
    async with databases.transaction(CRM) as s:
        edits = QuoteEdits(lines=(LineEdit(1, unit_price=D("104.00")),))
        await quotes.revise_quote(s, deps, deal_id, edits, SALESPERSON)
    await decide(databases, deps, deal_id, MGR)  # the special price, then the quotation itself
    await approve_and_send(databases, deps, deal_id, MGR)
    assert [c.status for c in await _cards(databases, deal_id) if c.type == "price"] == ["resolved"]
    v = await gw.evaluate_counter(deal_id, D("100.00"), None, "telegram", words="why 104, I asked for 100")
    assert (v.kind, v.offer_unit_price, v.reason) == (K.COUNTER, D("104.00"), "manager_price_stands")
    v = await gw.evaluate_counter(deal_id, D("100.00"), None, "telegram", words="100 or nothing")
    assert v.kind is K.NEEDS_MANAGER


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_fewer_units_before_they_read_our_offer_lower_nothing(
    databases: Databases, deps: CrmDeps
) -> None:
    """ "118?", our counter for 150 units, and before it arrived "118, for 120 units": accepted at once."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps, qty=75_000)
    first = await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram", said_at=datetime.now(UTC))
    assert first.kind is K.COUNTER
    v = await gw.evaluate_counter(deal_id, D("118.00"), D(120), "telegram", said_at=datetime.now(UTC))
    assert (v.kind, v.reason, v.quantity) == (K.COUNTER, "offer_not_read", D(120))
    assert v.offer_unit_price is not None and v.offer_unit_price > D("118.00")
    assert v.change is not None and v.change.changed[0].field == "quantity"  # that is saved
    # more units for the same price is a better offer of theirs: answered as always
    v = await gw.evaluate_counter(deal_id, D("118.00"), D(200), "telegram", said_at=datetime.now(UTC))
    assert v.reason != "offer_not_read"


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_nothing_goes_lower_before_they_read_our_yes(databases: Databases, deps: CrmDeps) -> None:
    """ "118 please" was accepted; "we order every month, do your best", written before our yes arrived, got
    AED 117.00 right after "here are the agreed terms" at 118."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram")
    await gw.record_message(deal_id, "out", "telegram", "We can do ...", CLOSER)
    yes = await gw.evaluate_counter(deal_id, D("118.00"), None, "telegram")
    assert (yes.kind, yes.offer_unit_price) == (K.ACCEPT, D("118.00"))
    v = await gw.evaluate_counter(deal_id, None, None, "telegram", "repeat_order", said_at=datetime.now(UTC))
    assert (v.kind, v.offer_unit_price, v.reason) == (K.COUNTER, D("118.00"), "offer_not_read")


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_our_offer_counts_as_read_from_the_time_it_leaves(databases: Databases, deps: CrmDeps) -> None:
    """Six quick replies used up the buyer's limit, so our offer waited 25 seconds in the outbox: what they
    wrote meanwhile answered nothing."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    await gw.evaluate_counter(deal_id, D("115.00"), None, "telegram")
    now = datetime.now(UTC)
    leaves = now + timedelta(seconds=25)
    await gw.record_message(deal_id, "out", "telegram", "We can do ...", CLOSER, at=leaves)

    async def wrote(seconds: int) -> str:
        at = now + timedelta(seconds=seconds)
        return (await gw.evaluate_counter(deal_id, D("115.00"), None, "telegram", said_at=at)).reason

    assert await wrote(10) == "offer_not_read"
    assert await wrote(40) != "offer_not_read"


@pytest.mark.db
@pytest.mark.usefixtures("price_list")
async def test_the_next_summary_says_what_a_colleague_changed(databases: Databases, deps: CrmDeps) -> None:
    """Sara (third round): the summary said 13 units, the salesperson made it 14, she said yes. The new summary asked
    again, and nothing told her that it was not the same order."""
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await _sent(gw, databases, deps)
    assert (await gw.read_back_terms(deal_id, CLOSER)).by_our_team == ()

    async def edit(patch: RequirementPatch, actor: Actor) -> None:
        async with databases.transaction(CRM) as s:
            deal = await deals.get_deal(s, deal_id, lock=True)
            line = (await deals.requirements_of(s, deal_id))[0]
            on_line = patch.model_copy(update={"requirement_id": line.id})
            await deals.patch_requirement(s, deal, on_line, actor, after_quote=True)

    async def different() -> list[tuple[str, str | None, str]]:
        order = (await gw.deal_context(deal_id)).order
        assert order is not None
        return [(c.field, c.was, c.now) for c in order.by_our_team]

    await edit(RequirementPatch(units=D(110), delivery_city="Sharjah"), Actor("user", str(SALES_ID)))
    with pytest.raises(RuleViolation) as refused:
        await gw.mark_agreed(deal_id, CLOSER)
    assert refused.value.extra["reason"] == "terms_not_read_back"
    quantity, *place = await different()
    assert quantity == ("quantity", "100 units (50,000 pcs)", "110 units (55,000 pcs)")
    assert [(field, now.split(",")[0]) for field, _, now in place] == [("delivery_place", "Sharjah")]

    # the summary that says it is the one they answer now
    again = await gw.read_back_terms(deal_id, CLOSER)
    assert [c.field for c in again.by_our_team] == ["quantity", "delivery_place"]
    assert await different() == []

    # what the buyer changes in the chat is no news to them
    await edit(RequirementPatch(units=D(120)), Actor.ai(CLOSER))
    assert await different() == []


def test_a_country_alone_is_never_asked_about() -> None:
    """Rizu: "send to qatar", "doha", then "Country: Qatar. Is everything correct?"."""
    contact = Contact(id=uuid.uuid4(), full_name="Rizu", email="rizu@buyers.ae", contact_check={})
    everything = to_check(contact, "AE")
    assert set(everything) == {"name", "email", "country"}
    from kx.crm._shared.contact_details import detail_hash

    seen = {kind: detail_hash(kind, value) for kind, value in everything.items()}
    contact.contact_check = {"shown": seen, "confirmed": seen}
    assert to_check(contact, "QA") == {}  # the summary of the order names the place
    contact.email = "rizu@other.ae"
    assert set(to_check(contact, "QA")) == {"email", "country"}


@pytest.mark.parametrize(
    ("line", "said"),
    [
        (
            SummaryLine("34 ALU POT ROUND", "34POT", D(304), "pcs", units=D(4)),
            "4 units (304 pcs) of 34 ALU POT ROUND",
        ),
        (SummaryLine("30 CM FOIL", "30CM", D("16.50"), "kg", units=D(11)), "16.5 kg of 30 CM FOIL"),
        (SummaryLine("aluminium containers", None, D(50_000), "pcs"), "50,000 aluminium containers"),
        (SummaryLine("paper cups", None, None, "pcs"), "paper cups"),
    ],
)
def test_the_requirement_summary_counts_as_the_quotation_does(line: SummaryLine, said: str) -> None:
    """Rizu: "here's the summary of what we discussed — 304 34 ALU POT ROUND"."""
    doc = SummaryDocument(
        reference="D-1",
        issued_on=datetime(2026, 12, 30, tzinfo=UTC).date(),
        language="en",
        buyer_name="Rizu",
        buyer_company=None,
        lines=(line,),
        delivery_country="AE",
        delivery_city="Dubai",
        needed_by=date(2027, 1, 9),
        letterhead=Letterhead(),
    )
    assert f"discussed — {said}, delivery to Dubai." in summary_caption(doc)
    assert summary_caption(replace(doc, language="ar")).startswith("مرحباً Rizu")
    assert "WhatsApp" not in summary_labels("en")["next_text"]  # they may have chosen Telegram or email


@pytest.mark.parametrize(
    ("quantity", "unit", "said"),
    [
        (D("16.50"), "kg", "foil x 16.5 kg"),
        (D(40), "kg", "foil x 40 kg"),
        (D(5000), "pcs", "foil x 5,000 pcs"),
    ],
)
def test_a_quantity_without_spare_zeros(quantity: D, unit: str, said: str) -> None:
    line = DealRequirement(product_text="foil", quantity=quantity, unit=unit, pieces_per_unit=1, spec={})
    assert deals.line_text(line) == said
