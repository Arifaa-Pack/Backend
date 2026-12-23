"""The 17 Dec review (Hamthan), the CRM's part: the delivery is asked once and kept on every new version (#335).

(#333, either the email code or the authenticator for every approval, and #334, the admin issues a one-time
password at any time, are tested in `test_auth_db.py` and `test_sign_in_16dec_db.py`.)
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from test_approvals_db import sara_deal
from test_flow_db import SARA

from kx.core.contracts import AiRole
from kx.core.db import Databases
from kx.core.settings import LogicalDb
from kx.crm import models as m
from kx.crm._shared.journal import Actor
from kx.crm.deps import CrmDeps
from kx.crm.quotes import service as quotes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("price_list")]
CRM = LogicalDb.CRM


async def _newest(databases: Databases, deal_id: object) -> m.QuoteVersion:
    async with databases.transaction(CRM) as s:
        stmt = (
            select(m.QuoteVersion)
            .join(m.Quote, m.Quote.id == m.QuoteVersion.quote_id)
            .where(m.Quote.deal_id == deal_id)
            .order_by(m.QuoteVersion.version_no.desc())
            .limit(1)
        )
        return (await s.execute(stmt)).scalar_one()


async def test_the_delivery_is_asked_once_and_kept_on_every_new_version(
    databases: Databases, deps: CrmDeps
) -> None:
    """#335 (17 Dec): the salesperson types the delivery once (Revise); a quote the CRM drafts again (Request
    quote, a re-draft after the buyer changed something) keeps it, so the CRM's Approve never waits for it
    again; changing it is a Revise away."""
    deal_id = await sara_deal(databases, deps)  # the first quote, drafted by the CRM
    edits = quotes.QuoteEdits(delivery_time_text="15 working days after order", delivery_place="Jebel Ali")
    async with databases.transaction(CRM) as s:
        await quotes.revise_quote(s, deps, deal_id, edits, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        await quotes.request_quote(s, deps, deal_id, Actor.ai(AiRole.QUOTATION))  # drafted again
    again = await _newest(databases, deal_id)
    assert (again.delivery_time_text, again.delivery_place) == ("15 working days after order", "Jebel Ali")
    changed = quotes.QuoteEdits(delivery_time_text="10 working days after order")
    async with databases.transaction(CRM) as s:
        await quotes.revise_quote(s, deps, deal_id, changed, Actor.user(SARA))
    async with databases.transaction(CRM) as s:
        await quotes.request_quote(s, deps, deal_id, Actor.ai(AiRole.QUOTATION))
    last = await _newest(databases, deal_id)
    assert (last.delivery_time_text, last.delivery_place) == ("10 working days after order", "Jebel Ali")
