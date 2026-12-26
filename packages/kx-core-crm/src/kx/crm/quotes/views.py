"""What the quote screens read (16 Dec, Hamthan: #214, #218): each version with its lines as the PDF prints
them, its approval with the people's names, and when and where it was sent; approvals with names beside the
ids.

Read once per page (one query per kind of row, never one per version), so a deal's quotes page and the
approvals list stay fast. Staff only: no cost, minimum or tier data.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm._shared.schemas import ApprovalBrief, ApprovalOut, QuoteLineOut, QuoteVersionOut
from kx.crm.models import Approval, QuoteLine, QuoteSendGrant, QuoteVersion, User
from kx.crm.quotes.issuing import line_packs
from kx.crm.quotes.pdf import carton_figures


async def names_of(session: AsyncSession, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    """#214: the staff members' names, read once for a page."""
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = await session.execute(select(User.id, User.full_name).where(User.id.in_(wanted)))
    return {uid: name for uid, name in rows.tuples()}


def _approval_out(a: Approval, names: dict[uuid.UUID, str]) -> ApprovalOut:
    return ApprovalOut.model_validate(a).model_copy(
        update={
            "assigned_user_name": names.get(a.assigned_user_id) if a.assigned_user_id else None,
            "approver_name": names.get(a.approver_user_id) if a.approver_user_id else None,
            "decided_by_name": names.get(a.decided_by) if a.decided_by else None,
        }
    )


async def approvals_out(session: AsyncSession, rows: Sequence[Approval]) -> list[ApprovalOut]:
    """#214 (16 Dec): every approval with the names of the people beside their ids ("Approved by Zaabir")."""
    names = await names_of(
        session, [uid for a in rows for uid in (a.assigned_user_id, a.approver_user_id, a.decided_by)]
    )
    return [_approval_out(a, names) for a in rows]


async def versions_out(session: AsyncSession, versions: Sequence[QuoteVersion]) -> list[QuoteVersionOut]:
    """#218 (16 Dec): each version with its lines (as the PDF prints them), its newest approval with names,
    and when it was sent and on which channels, so the deal's quotes page compares versions side by side
    (SRS §20.4)."""
    ids = [v.id for v in versions]
    if not ids:
        return []
    lines = list(
        (
            await session.execute(
                select(QuoteLine)
                .where(QuoteLine.quote_version_id.in_(ids))
                .order_by(QuoteLine.quote_version_id, QuoteLine.line_no)
            )
        ).scalars()
    )
    packs = await line_packs(session, lines)
    approvals = list(
        (
            await session.execute(
                select(Approval)
                .where(Approval.quote_version_id.in_(ids))
                .order_by(Approval.quote_version_id, Approval.submitted_at.desc())
            )
        ).scalars()
    )
    newest: dict[uuid.UUID, Approval] = {}
    for a in approvals:
        newest.setdefault(a.quote_version_id, a)
    names = await names_of(session, [a.decided_by for a in newest.values()])
    sent = await session.execute(
        select(
            QuoteSendGrant.quote_version_id,
            func.min(QuoteSendGrant.consumed_at),
            func.array_agg(distinct(QuoteSendGrant.channel)),
        )
        .where(QuoteSendGrant.quote_version_id.in_(ids), QuoteSendGrant.consumed_at.is_not(None))
        .group_by(QuoteSendGrant.quote_version_id)
    )
    sent_by_version = {vid: (at, sorted(chs)) for vid, at, chs in sent.tuples()}
    out = []
    for v in versions:
        rows = [ln for ln in lines if ln.quote_version_id == v.id]
        appr = newest.get(v.id)
        at, channels = sent_by_version.get(v.id, (None, []))
        out.append(
            QuoteVersionOut.model_validate(v).model_copy(
                update={
                    "lines": [line_out(ln, packs, v.currency) for ln in rows],
                    "approval": ApprovalBrief(
                        kind=appr.kind,
                        status=appr.status,
                        decided_by=appr.decided_by,
                        decided_by_name=names.get(appr.decided_by) if appr.decided_by else None,
                        decided_at=appr.decided_at,
                        decision_note=appr.decision_note,
                    )
                    if appr is not None
                    else None,
                    "sent_at": at,
                    "sent_channels": channels,
                }
            )
        )
    return out


def line_out(
    line: QuoteLine, packs: dict[uuid.UUID, tuple[int | None, str | None]], currency: str
) -> QuoteLineOut:
    """CRM-03: the line as the PDF prints it, with the brand, the pieces in one unit, the units and the price
    of one unit. #362 (26 Dec): a line in units (`priced_per_unit`) has its quantity in units and its price
    per unit; `pieces` is the same quantity in pieces, shown only beside. A line issued before then is in
    pieces, with the units worked out from the item's pack, as before."""
    per, brand = packs.get(line.product_id, (None, None)) if line.product_id else (None, None)
    in_units = line.pieces_per_unit > 1
    size = line.pieces_per_unit if in_units else per
    units, unit_price = carton_figures(
        line.quantity, line.unit_price, per, currency, pieces_per_unit=line.pieces_per_unit
    )
    return QuoteLineOut.model_validate(line).model_copy(
        update={
            "brand": brand,
            "carton_qty": size,
            "cartons": units,
            "carton_price": unit_price,
            "pieces_per_unit": size,  # #282: the unit names
            "units": units,
            "unit_pack_price": unit_price,
            "priced_per_unit": in_units,
            "pieces": line.quantity * line.pieces_per_unit if in_units or per else None,
        }
    )
