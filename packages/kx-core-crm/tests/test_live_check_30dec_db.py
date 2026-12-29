"""30 Dec: what the second round of chats with the real AI showed, on the CRM's side. Each test names the chat."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal as D

import pytest
from conftest import MGR_ID
from test_buyer_changes_db import _cards, _sent
from test_price_list_db import units_of_500  # noqa: F401 - the units fixture

from kx.core.contracts import CounterVerdictKind
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm._shared.journal import Actor
from kx.crm.deals import service as deals
from kx.crm.deals.identity import to_check
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl
from kx.crm.models import Contact, DealRequirement
from kx.crm.negotiation import service as negotiation
from kx.crm.quotes.pdf import Letterhead, SummaryDocument, SummaryLine, summary_caption, summary_labels

CRM = LogicalDb.CRM
MANAGER = Actor("user", str(MGR_ID))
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
