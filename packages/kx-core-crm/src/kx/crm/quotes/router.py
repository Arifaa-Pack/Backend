"""Quote versions (buyer-facing lines for staff) and MD-only cost snapshots; approval decisions."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa
from kx.core.errors import NotFound, Unavailable
from kx.crm._shared import access
from kx.crm._shared.api_context import ApiContext, Manager, MdOnly, Staff
from kx.crm._shared.pagination import Page, keyset, page_of
from kx.crm._shared.schemas import (
    ApprovalOut,
    DecisionIn,
    LineCostOut,
    OutdatedQuoteOut,
    QuoteLineOut,
    QuoteVersionOut,
    RepriceIn,
    RepriceOut,
)
from kx.crm.approvals import api as approvals
from kx.crm.deals import api as deal_svc
from kx.crm.models import Approval, Quote, QuoteLine, QuoteVersion
from kx.crm.quotes import expiry
from kx.crm.quotes import service as quotes
from kx.crm.quotes.issuing import line_packs, lines_of
from kx.crm.quotes.pdf import PdfReader, carton_figures

# D1: the salesperson, the manager or the MD on takeover; the service checks which deal (access.py)
Approver = Annotated[Principal, Depends(require_human_mfa(Role.SALES, Role.MANAGER, Role.MD))]
# D64: the one-click re-price after a price-list change approves quotes: the manager or MD, with MFA
PriceManager = Annotated[Principal, Depends(require_human_mfa(Role.MANAGER, Role.MD))]


def _line_out(
    line: QuoteLine, packs: dict[uuid.UUID, tuple[int | None, str | None]], currency: str
) -> QuoteLineOut:
    """CRM-03: the line as the PDF prints it, with the brand, pieces per carton, cartons and carton price."""
    per, brand = packs.get(line.product_id, (None, None)) if line.product_id else (None, None)
    cartons, carton_price = carton_figures(line.quantity, line.unit_price, per, currency)
    return QuoteLineOut.model_validate(line).model_copy(
        update={"brand": brand, "carton_qty": per, "cartons": cartons, "carton_price": carton_price}
    )


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(tags=["quotes"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806

    async def version_or_404(s: AsyncSession, version_id: uuid.UUID) -> QuoteVersion:
        if (v := await s.get(QuoteVersion, version_id)) is None:
            raise NotFound(f"quote version {version_id} not found")
        return v

    @r.get("/quote-versions/{version_id}", response_model=QuoteVersionOut)
    async def get_version(version_id: uuid.UUID, s: Session, p: Staff) -> QuoteVersionOut:
        """§11.3 quote approval screen: one quote version with its lines, terms, delivery and totals."""
        v = await version_or_404(s, version_id)
        quote = await s.get(Quote, v.quote_id)
        assert quote is not None  # FK
        await access.check_view(s, p, await deal_svc.get_deal(s, quote.deal_id))  # §3: own deals only
        rows = await lines_of(s, v.id)
        packs = await line_packs(s, rows)
        lines = [_line_out(ln, packs, v.currency) for ln in rows]
        return QuoteVersionOut.model_validate(v).model_copy(update={"lines": lines})

    @r.get(
        "/quote-versions/{version_id}/pdf",
        response_class=Response,
        responses={200: {"content": {"application/pdf": {}}, "description": "The PDF sent to the buyer"}},
    )
    async def get_pdf(version_id: uuid.UUID, s: Session, p: Staff) -> Response:
        """CRM-16: the exact PDF the buyer received for this version (the stored file, never a re-render), for
        staff who may see the deal. 404 `not_found` while the version has no PDF (not approved and sent yet);
        503 `unavailable` when the file store cannot be read back."""
        v = await version_or_404(s, version_id)
        quote = await s.get(Quote, v.quote_id)
        assert quote is not None  # FK
        await access.check_view(s, p, await deal_svc.get_deal(s, quote.deal_id))
        if v.pdf_s3_key is None:
            raise NotFound(f"quote version {version_id} has no PDF yet: it is made when the quote is sent")
        store = ctx.deps.uploader
        if not isinstance(store, PdfReader):
            raise Unavailable("the quote PDF store cannot be read here")
        data = await store.fetch(v.pdf_s3_key)
        name = f"{quote.number}-v{v.version_no}.pdf"
        return Response(
            data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"'}
        )

    @r.get("/quote-versions/{version_id}/costs", response_model=list[LineCostOut])
    async def get_costs(version_id: uuid.UUID, s: Session, _: MdOnly) -> list[LineCostOut]:
        """Cost build-up of each line: MD only (T3)."""
        await version_or_404(s, version_id)
        return [
            LineCostOut.model_validate(
                {
                    "line_no": line.line_no,
                    **{f: getattr(cost, f) for f in LineCostOut.model_fields if f != "line_no"},
                }
            )
            for line, cost in await quotes.costs_of(s, version_id)
        ]

    @r.get("/approvals", response_model=Page[ApprovalOut])
    async def list_approvals(
        s: Session,
        _: Manager,
        status: Literal["open", "decided"] = "open",
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> Page[ApprovalOut]:
        """Manager / MD: approvals open (with SLA deadlines, §16) or decided. Salespeople see theirs in the
        inbox."""
        cond = (
            Approval.status.in_(approvals.OPEN)
            if status == "open"
            else Approval.status.not_in(approvals.OPEN)
        )
        stmt = keyset(
            select(Approval).where(cond),
            cursor,
            limit,
            Approval.submitted_at,
            Approval.id,
            parse=(datetime.fromisoformat, uuid.UUID),
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda a: (a.submitted_at, a.id))
        return Page(items=[ApprovalOut.model_validate(a) for a in rows], next_cursor=nxt)

    @r.get("/quotes/outdated", response_model=list[OutdatedQuoteOut])
    async def outdated(s: Session, p: Manager) -> list[OutdatedQuoteOut]:
        """D64 (#100): every sent quotation (deal still waiting for the buyer) whose catalogue price is now
        different, with the lines that changed. Since 3 Dec (#131) a price change expires the list-price ones
        at once and drafts their re-quotes, so this list mostly shows the negotiated ones (`negotiated`: they
        keep their own 7 days, #130) and prices scheduled to start later."""
        rows = await expiry.outdated_quotes(s, ctx.deps.now())
        return [
            OutdatedQuoteOut(
                deal_id=o.deal_id,
                deal_number=o.deal_number,
                version_id=o.version_id,
                version_no=o.version_no,
                changed_lines=list(o.changed_lines),
                direction=o.direction,
                negotiated=o.negotiated,
            )
            for o in rows
        ]

    @r.post("/quotes/outdated/reprice", response_model=RepriceOut)
    async def reprice(body: RepriceIn, s: Session, p: PriceManager) -> RepriceOut:
        """D64 / #131 (3 Dec): one click and every buyer gets the updated quotation now: each outdated
        list-price quotation is re-priced at today's prices (a rise like a drop) and the re-quotes a price
        change drafted are approved; the click is the approval (MFA). Never a negotiated quote (#130) and
        never another item; a deal that cannot be re-priced is skipped with the reason (its salesperson
        handles it)."""
        chosen = frozenset(body.deal_ids) if body.deal_ids is not None else None
        result = await expiry.reprice_outdated(s, ctx.deps, p, chosen)
        return RepriceOut(repriced=list(result.repriced), skipped=dict(result.skipped))

    @r.post("/approvals/{approval_id}/decision", response_model=ApprovalOut)
    async def decide(approval_id: uuid.UUID, body: DecisionIn, s: Session, p: Approver) -> ApprovalOut:
        """Human + MFA only. Whose deal it is, takeover and special price are checked in the service."""
        return ApprovalOut.model_validate(
            await approvals.decide(s, ctx.deps, approval_id, p, decision=body.decision, note=body.note)
        )

    return r
