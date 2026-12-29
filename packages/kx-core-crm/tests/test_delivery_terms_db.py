"""#322 (16 Dec, Hamthan): the AI asks once, optional, whether the buyer collects from the Ajman factory or
wants it delivered or shipped; the answer is saved on the requirement (crm_0032) so it is never asked again,
and the salesperson sees it to add the freight as a separate quotation line."""

from __future__ import annotations

import pytest
from conftest import new_phone

from kx.core.contracts import AiRole, RequirementPatch
from kx.core.db import Databases
from kx.crm.deps import CrmDeps
from kx.crm.gateway import CrmGatewayImpl

pytestmark = pytest.mark.db


async def test_the_buyers_answer_on_transport_is_saved_on_the_deal(
    databases: Databases, deps: CrmDeps
) -> None:
    gw = CrmGatewayImpl(databases, deps)
    deal_id = await gw.resolve_deal("whatsapp", new_phone(), None)
    await gw.update_requirement(
        deal_id, RequirementPatch(product_text="foil containers"), AiRole.LEAD_QUALIFICATION
    )
    assert [r.delivery_terms for r in (await gw.deal_context(deal_id)).requirements] == [None]
    await gw.update_requirement(
        deal_id, RequirementPatch(delivery_terms="deliver"), AiRole.LEAD_QUALIFICATION
    )
    assert [r.delivery_terms for r in (await gw.deal_context(deal_id)).requirements] == ["deliver"]
