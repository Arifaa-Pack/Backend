"""What the quote screens read (16 Dec, Hamthan: #214, #218): each version with its lines as the PDF prints
them, its approval with the people's names, and when and where it was sent; approvals with names beside the
ids.

Read once per page (one query per kind of row, never one per version), so a deal's quotes page and the
approvals list stay fast. Staff only: no cost, minimum or tier data.

28 Dec (fix.md 44): every approval step of a version, not only the newest, and the manager's part of it in one
place (`manager_step`), so the salesperson sees that a quotation waits for the manager, and what they decided.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.crm._shared.quote_edits import made_as
from kx.crm._shared.schemas import (
    ApprovalBrief,
    ApprovalOut,
    ManagerStepOut,
    QuoteLineOut,
    QuoteVersionOut,
    reason_text,
)
from kx.crm.approvals import api as approvals
from kx.crm.models import (
    Approval,
    Deal,
    Quote,
    QuoteLine,
    QuoteLineCost,
    QuoteLineTier,
    QuoteSendGrant,
    QuoteVersion,
    User,
)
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
    """#218 (16 Dec): each version with its lines (as the PDF prints them), its approvals with names, and when
    it was sent and on which channels, so the deal's quotes page compares versions side by side (SRS
    §20.4)."""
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
    listed = await _priced_by_system(session, ids)
    given: dict[uuid.UUID, list[Approval]] = {}
    for a in await session.scalars(
        select(Approval)
        .where(Approval.quote_version_id.in_(ids))
        .order_by(Approval.quote_version_id, Approval.submitted_at, Approval.id)
    ):
        given.setdefault(a.quote_version_id, []).append(a)
    people = await _people(session, versions, [a for steps in given.values() for a in steps])
    owners = {
        qid: owner
        for qid, owner in (
            await session.execute(
                select(Quote.id, Deal.owner_user_id)
                .join(Deal, Deal.id == Quote.deal_id)
                .where(Quote.id.in_({v.quote_id for v in versions}))
            )
        ).tuples()
    }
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
        steps = given.get(v.id, [])
        at, channels = sent_by_version.get(v.id, (None, []))
        out.append(
            QuoteVersionOut.model_validate(v).model_copy(
                update={
                    "lines": [
                        line_out(ln, packs, v.currency).model_copy(
                            update={"by_hand": ln.line_type == "product" and ln.id not in listed}
                        )
                        for ln in rows
                    ],
                    "approval": _brief(steps[-1], people) if steps else None,
                    "steps": [_brief(a, people) for a in steps if a.status != "cancelled"],
                    "manager_step": manager_step(v, steps, people, owners.get(v.quote_id)),
                    "sent_at": at,
                    "sent_channels": channels,
                }
            )
        )
    return out


async def version_made(
    session: AsyncSession, version: QuoteVersion, before: QuoteVersion | None
) -> QuoteVersionOut:
    """The answer to a quotation form. `before`: the newest version until then; the same one again means
    nothing new was made (fix.md 19)."""
    out = (await versions_out(session, [version]))[0]
    return out.model_copy(update={"unchanged": before is not None and before.id == version.id})


@dataclass(frozen=True, slots=True)
class _Person:
    name: str
    role: str


async def _people(
    session: AsyncSession, versions: Sequence[QuoteVersion], steps: Sequence[Approval]
) -> dict[uuid.UUID, _Person]:
    """Everyone named on these versions: who made them, who approves, who decided."""
    wanted = {i for a in steps for i in (a.assigned_user_id, a.decided_by) if i is not None}
    wanted |= {m for v in versions if (m := _maker(v)) is not None}
    if not wanted:
        return {}
    rows = await session.execute(select(User.id, User.full_name, User.role).where(User.id.in_(wanted)))
    return {uid: _Person(name, role) for uid, name, role in rows.tuples()}


def _maker(version: QuoteVersion) -> uuid.UUID | None:
    if version.created_by_type != "user":
        return None
    try:
        return uuid.UUID(version.created_by)
    except ValueError:
        return None


async def _priced_by_system(session: AsyncSession, version_ids: Sequence[uuid.UUID]) -> set[uuid.UUID]:
    """The lines with a price-list or a cost snapshot; a person set the price of the others."""
    found: set[uuid.UUID] = set()
    for snap in (QuoteLineTier.quote_line_id, QuoteLineCost.quote_line_id):
        rows = select(snap).join(QuoteLine, QuoteLine.id == snap)
        found |= set(await session.scalars(rows.where(QuoteLine.quote_version_id.in_(version_ids))))
    return found


def _brief(a: Approval, people: Mapping[uuid.UUID, _Person]) -> ApprovalBrief:
    waits = people.get(a.assigned_user_id) if a.assigned_user_id else None
    decided = people.get(a.decided_by) if a.decided_by else None
    return ApprovalBrief(
        id=a.id,
        kind=a.kind,
        status=a.status,
        reason=a.reason,
        required_role=a.required_role,
        assigned_user_id=a.assigned_user_id,
        assigned_user_name=waits.name if waits else None,
        submitted_at=a.submitted_at,
        deadline_at=a.deadline_at,
        decided_by=a.decided_by,
        decided_by_name=decided.name if decided else None,
        decided_at=a.decided_at,
        decision_note=a.decision_note,
    )


_DECIDED: Final[dict[str, Literal["sent", "correction", "rejected"]]] = {
    "approved": "sent",
    "correction_requested": "correction",
    "rejected": "rejected",
}


def manager_step(
    version: QuoteVersion,
    steps: Sequence[Approval],
    people: Mapping[uuid.UUID, _Person],
    owner_id: uuid.UUID | None,
) -> ManagerStepOut | None:
    """28 Dec (fix.md 44): the manager's part of this version now (`steps`: its approvals, the oldest first).
    None when the manager has no part in it, or once the salesperson took the next step."""
    done = [a for a in steps if a.status != "cancelled"]
    if not done or version.status in ("superseded", "expired"):
        return None
    last = done[-1]
    price = next((a for a in reversed(done) if a.kind == "special_price"), None)
    if last.status in approvals.OPEN:
        if last is price:
            return _step(version, "waiting", last, people)
        return _step(version, "approved", price, people) if price is not None else None
    decided_by = people.get(last.decided_by) if last.decided_by else None
    if decided_by is None or decided_by.role not in ("manager", "md") or last.decided_by == owner_id:
        return None
    return _step(version, _DECIDED[last.status], last, people, why=price)


def _step(
    version: QuoteVersion,
    state: Literal["waiting", "approved", "sent", "correction", "rejected"],
    a: Approval,
    people: Mapping[uuid.UUID, _Person],
    why: Approval | None = None,
) -> ManagerStepOut:
    waiting = state == "waiting"
    who = a.assigned_user_id if waiting else a.decided_by
    manager = people.get(who) if who else None
    maker = _maker(version)
    asked = people.get(maker) if maker else None
    reason = (why or a).reason
    return ManagerStepOut(
        state=state,
        made=made_as(version.kind, version.approver_summary),
        reason=reason,
        reason_text=reason_text(reason),  # type: ignore[arg-type]
        manager_id=who,
        manager_name=manager.name if manager else "the manager",
        manager_role=manager.role if manager else "manager",
        asked_by=maker,
        asked_by_name=asked.name if asked else None,
        at=a.submitted_at if waiting or a.decided_at is None else a.decided_at,
        due_at=a.deadline_at if waiting else None,
        note=a.decision_note,
    )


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
