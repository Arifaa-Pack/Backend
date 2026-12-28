"""#368 (27 Dec): which line of the enquiry a quotation line is about, and the quantity both must say.

The quotation can say another quantity than the enquiry: the salesperson edits it before approving, the buyer
trades a larger one in the negotiation. The enquiry kept the old one, so the next revision was drafted from it
("make it 100" on a quotation edited to 120 stayed 120: the enquiry said 100 already)."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.logging import get_logger
from kx.crm._shared.journal import Actor
from kx.crm.deals import api as deal_svc
from kx.crm.models import Deal, DealRequirement, QuoteLine

log = get_logger(__name__)


def match_lines(reqs: Sequence[DealRequirement], lines: Sequence[QuoteLine]) -> dict[int, DealRequirement]:
    """The enquiry line behind each quotation line, by quotation line number. First by product, when it is on
    one line of both; what is left goes in its order, a draft's own order, when nothing can be mixed up: one
    line is left (28 Dec: whatever its product, so the same item of another brand is still the buyer's line,
    #109), or every one has its product. A line that is not certain is left out (a person decides)."""
    on_deal = Counter(r.product_id for r in reqs)
    quoted = Counter(ln.product_id for ln in lines)
    found: dict[int, DealRequirement] = {}
    for line in lines:
        pid = line.product_id
        if pid is not None and on_deal[pid] == quoted[pid] == 1:
            found[line.line_no] = next(r for r in reqs if r.product_id == pid)
    taken: set[uuid.UUID] = {r.id for r in found.values()}
    open_reqs = [r for r in reqs if r.id not in taken]
    open_lines = [ln for ln in lines if ln.line_no not in found]
    if len(open_reqs) != len(open_lines):
        return found
    unknown = any(r.product_id is None for r in open_reqs) or any(ln.product_id is None for ln in open_lines)
    if unknown and len(open_lines) > 1:
        return found
    only_one = len(open_lines) == 1
    for line, req in zip(open_lines, open_reqs, strict=True):
        known = line.product_id is not None and req.product_id is not None
        if only_one or not known or line.product_id == req.product_id:
            found[line.line_no] = req
    return found


async def save_on_deal(
    session: AsyncSession,
    deal: Deal,
    lines: Sequence[QuoteLine],
    quantities: Mapping[int, Decimal],
    actor: Actor,
) -> None:
    """Write the quantities the quotation says now (by line number, in the line's own units) on the enquiry's
    lines; the other lines are not touched."""
    if not quantities:
        return
    behind = match_lines(await deal_svc.requirements_of(session, deal.id), lines)
    for line in lines:
        quantity = quantities.get(line.line_no)
        if quantity is None:
            continue
        if (req := behind.get(line.line_no)) is None:
            log.info("quote.line_not_on_deal", line_no=line.line_no)  # the quotation still says it
            continue
        await deal_svc.take_quoted_quantity(
            session,
            deal,
            req,
            quantity=quantity,
            pieces_per_unit=line.pieces_per_unit,
            unit=line.unit,
            actor=actor,
        )
