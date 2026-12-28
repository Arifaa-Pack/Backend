"""§21 dashboards per role and §20.12 exports.

Periods default to the current calendar month in the company's time zone. Definitions the SRS does not spell
out (OPEN_QUESTIONS #63):
* response time = an approval's submit -> decision, per approver;
* "quotes sent" = quote versions that reached status `sent` (created in the period);
* win rate = WON / (WON + LOST) among deals closed in the period;
* average discount from list = 1 - final quote total / first quote total, over deals won in the period
  (v1 keeps no per-line list price on quotes);
* opt-outs = deals marked Opted out in the period, with the reasons the buyers gave themselves (§8.1 step 4).
"""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

import asyncio
import csv
import io
import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Final, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from openpyxl import Workbook  # type: ignore[import-untyped]  # types-openpyxl not in uv.lock
from openpyxl.cell import WriteOnlyCell  # type: ignore[import-untyped]
from pydantic import BaseModel
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kx.core.auth import Role
from kx.core.errors import Forbidden, NotFound, RuleViolation
from kx.crm._shared.api_context import ApiContext, Manager, Staff
from kx.crm._shared.api_context import MdOnly as Md
from kx.crm.deals.api import buyer_of_deal, only_a_visit, only_repeats, visible_to
from kx.crm.models import (
    Approval,
    ChangeRequest,
    Company,
    Contact,
    Deal,
    DealRequirement,
    Order,
    Product,
    Quote,
    QuoteLine,
    QuoteVersion,
    User,
)
from kx.crm.reports.dashboards import ManagerBoard, SalespersonBoard, counts, manager_board, salesperson_board
from kx.crm.rules import OPEN_STAGES

OPEN = [st.value for st in OPEN_STAGES]
# M4: a spreadsheet runs a text cell starting with one of these as a formula (buyers choose their names)
FORMULA_LEADS: Final = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(v: object) -> str:
    """M4: one CSV value; a text cell that a spreadsheet would run as a formula gets a leading `'`."""
    if v is None:
        return ""
    if isinstance(v, str) and v.startswith(FORMULA_LEADS):
        return "'" + v
    return str(v)


def xlsx_cell(ws: Any, v: object) -> object:
    """M4: one XLSX value; text is always stored as an explicit string, never as a formula."""
    if isinstance(v, datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, str):
        cell = WriteOnlyCell(ws, value=v)
        cell.data_type = "s"  # openpyxl would store a leading `=` as a formula
        return cell
    return v


class SalesPoint(BaseModel):
    """BE-25: the deals won in one hour of the day, one day or one month (company time) and their value."""

    key: str  # "09" (an hour of the day), "2026-12-19" (a day), "2026-12" (a month)
    deals: int
    won_aed: Decimal


class BestSeller(BaseModel):
    """BE-25: one product on the final quotations of the deals won in the period."""

    product_id: uuid.UUID | None  # null: a line typed by hand
    sku: str | None
    name: str
    deals: int
    won_aed: Decimal  # the product's lines, VAT not included


class WebsiteFigures(BaseModel):
    """BE-25: what the website chat brought in the period (page visitors are not counted in v1)."""

    website_deals: int  # deals the website chat opened in the period
    became_buyers: int  # of those, the ones won so far


class MdBoard(BaseModel):
    period_from: date
    period_to: date
    pipeline_aed_by_stage: dict[str, Decimal]
    win_rate: float | None
    avg_discount_from_list: float | None
    deals_by_country: dict[str, int]
    deals_by_category: dict[str, int]
    deals_by_channel: dict[str, int]
    top_buyers: list[dict[str, Any]]  # company, won value in AED
    takeover_queue: list[uuid.UUID]  # open deals the MD has taken over
    # BE-25 (19 Dec, the frontend list)
    won_deals: int = 0
    best_sellers: list[BestSeller] = []  # the ten best by won value
    sales_by_hour: list[SalesPoint] = []
    sales_by_day: list[SalesPoint] = []
    sales_by_month: list[SalesPoint] = []
    escalated_count: int = 0  # approvals and change requests escalated to the manager in the period
    website: WebsiteFigures | None = None
    previous: MdBoard | None = None  # BE-10: `compare=previous`, the period of the same length before


Compare = Annotated[Literal["previous"] | None, Query()]


def _previous(tz: str, start: date, end: date) -> tuple[date, date, datetime, datetime]:
    """BE-10: the period of the same length just before (1-19 Dec -> 12-30 Nov)."""
    days = (end - start).days + 1
    last = start - timedelta(days=1)
    return _period(tz, last - timedelta(days=days - 1), last)


def _period(tz: str, start: date | None, end: date | None) -> tuple[date, date, datetime, datetime]:
    today = datetime.now(ZoneInfo(tz)).date()
    start = start or today.replace(day=1)
    end = end or today
    if end < start:  # ARIFA-009: an impossible period is refused, not answered with figures
        raise RuleViolation("the end date must be on or after the start date", reason="period")
    zone = ZoneInfo(tz)
    return (
        start,
        end,
        datetime.combine(start, time.min, zone).astimezone(UTC),
        datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(UTC),
    )


_EXPORTS: dict[str, tuple[Any, tuple[str, ...]]] = {
    "deals": (
        Deal,
        (
            "number",
            "stage",
            "source",
            "currency",
            "owner_user_id",
            "opted_out_at",
            "won_at",
            "lost_at",
            "lost_reason",
            "created_at",
        ),
    ),
    "contacts": (
        Contact,
        (
            "full_name",
            "designation",
            "email",
            "phone_e164",
            "preferred_channel",
            "language",
            "phone_status",
            "created_at",
        ),
    ),
    "companies": (
        Company,
        ("name", "country_code", "city", "customer_type", "vat_trn", "website", "created_at"),
    ),
    "orders": (
        Order,
        (
            "number",
            "status",
            "production_started_on",
            "ready_on",
            "shipped_on",
            "delivered_on",
            "tracking_ref",
            "created_at",
        ),
    ),
    "products": (
        Product,
        ("sku", "name", "category_code", "unit", "moq", "is_active", "is_quotable", "cms_published"),
    ),
}


def _query_names(dependant: Dependant) -> set[str]:
    """The query parameters a route takes, its dependencies' included."""
    names = {f.alias for f in dependant.query_params}
    for sub in dependant.dependencies:
        names |= _query_names(sub)
    return names


async def known_parameters(request: Request) -> None:
    """#257 (16 Dec): a dashboard or report given a query parameter it does not know answers 422 naming it, so
    a misspelt date (`period_form`) is never ignored silently."""
    route = request.scope.get("route")
    if not isinstance(route, APIRoute):
        return
    known = _query_names(route.dependant)
    if unknown := sorted(set(request.query_params) - known):
        raise RuleViolation(
            f"unknown query parameter{'s' if len(unknown) > 1 else ''} {', '.join(unknown)}: this report "
            f"takes {', '.join(sorted(known)) or 'none'}",
            reason="unknown_parameter",
            fields=unknown,
        )


# 4 Dec / 27 Dec: a deleted deal, and what waited on it, is in no list and no count
LIVE = Deal.deleted_at.is_(None)


def _won_quotes[*T](stmt: Select[*T], since: datetime, until: datetime) -> Select[*T]:
    """The deals won in the period with their current (final) quotation."""
    return (
        stmt.select_from(Deal)
        .join(Quote, Quote.deal_id == Deal.id)
        .join(QuoteVersion, QuoteVersion.id == Quote.current_version_id)
        .where(Deal.won_at >= since, Deal.won_at < until, LIVE)
    )


async def _sales_by(
    s: AsyncSession, fmt: str, zone: str, since: datetime, until: datetime
) -> list[SalesPoint]:
    """BE-25: the won deals and their value per hour of the day, day or month, in the company's time zone."""
    key = func.to_char(func.timezone(zone, Deal.won_at), fmt)
    stmt = _won_quotes(
        select(key, func.count(func.distinct(Deal.id)), func.coalesce(func.sum(QuoteVersion.total_aed), 0)),
        since,
        until,
    )
    rows = (await s.execute(stmt.group_by(key).order_by(key))).tuples().all()
    return [SalesPoint(key=str(k), deals=int(n), won_aed=Decimal(v)) for k, n, v in rows]


async def _best_sellers(s: AsyncSession, since: datetime, until: datetime) -> list[BestSeller]:
    """BE-25: the ten products with the highest won value (their final quotation lines, in AED)."""
    value = func.coalesce(func.sum(QuoteLine.line_total * QuoteVersion.fx_rate_to_aed), 0)
    stmt = _won_quotes(
        select(
            QuoteLine.product_id,
            Product.sku,
            func.coalesce(Product.name, func.min(QuoteLine.description)),
            func.count(func.distinct(Deal.id)),
            value,
        ),
        since,
        until,
    )
    stmt = (
        stmt.join(QuoteLine, QuoteLine.quote_version_id == QuoteVersion.id)
        .outerjoin(Product, Product.id == QuoteLine.product_id)
        .where(QuoteLine.line_type == "product")
        .group_by(QuoteLine.product_id, Product.sku, Product.name)
        .order_by(value.desc())
        .limit(10)
    )
    return [
        BestSeller(product_id=pid, sku=sku, name=str(name), deals=int(n), won_aed=Decimal(v))
        for pid, sku, name, n, v in (await s.execute(stmt)).tuples().all()
    ]


async def _escalated(s: AsyncSession, since: datetime, until: datetime) -> int:
    """BE-25: approvals and change requests escalated to the manager in the period."""
    approvals = await s.scalar(
        select(func.count())
        .select_from(Approval)
        .join(QuoteVersion, QuoteVersion.id == Approval.quote_version_id)
        .join(Quote, Quote.id == QuoteVersion.quote_id)
        .join(Deal, Deal.id == Quote.deal_id)
        .where(Approval.escalated_at >= since, Approval.escalated_at < until, LIVE)
    )
    requests = await s.scalar(
        select(func.count())
        .select_from(ChangeRequest)
        .join(Deal, Deal.id == ChangeRequest.deal_id)
        .where(ChangeRequest.escalated_at >= since, ChangeRequest.escalated_at < until, LIVE)
    )
    return int(approvals or 0) + int(requests or 0)


async def _website(s: AsyncSession, since: datetime, until: datetime) -> WebsiteFigures:
    """BE-25: the deals the website chat opened in the period, and how many of them are won."""
    # #367: a chat where nobody named a product is a visit, not a deal
    created = (Deal.created_at >= since, Deal.created_at < until, LIVE, ~only_a_visit())
    web = (Deal.source == "web_chat", *created)
    opened = await s.scalar(select(func.count()).where(*web))
    won = await s.scalar(select(func.count()).where(*web, Deal.stage == "WON"))
    return WebsiteFigures(website_deals=int(opened or 0), became_buyers=int(won or 0))


async def md_board(s: AsyncSession, zone: str, period: tuple[date, date, datetime, datetime]) -> MdBoard:
    """§21 MD board for one period (the route adds the previous period for BE-10)."""
    start, end, since, until = period
    current = (
        select(Deal.stage, func.coalesce(func.sum(QuoteVersion.total_aed), 0))
        .join(Quote, Quote.deal_id == Deal.id)
        .join(QuoteVersion, QuoteVersion.id == Quote.current_version_id)
        .where(Deal.stage.in_(OPEN), LIVE)
        .group_by(Deal.stage)
    )
    pipeline = {str(k): Decimal(v) for k, v in (await s.execute(current)).tuples().all()}
    won = await s.scalar(select(func.count()).where(Deal.won_at >= since, Deal.won_at < until, LIVE)) or 0
    gone = (Deal.lost_at >= since, Deal.lost_at < until, LIVE, ~only_a_visit())  # #367: never a lost deal
    lost = await s.scalar(select(func.count()).where(*gone)) or 0
    created = (Deal.created_at >= since, Deal.created_at < until, LIVE, ~only_a_visit())
    v1 = aliased(QuoteVersion)
    first = (
        select(v1.total_aed)
        .where(v1.quote_id == Quote.id)
        .order_by(v1.version_no)
        .limit(1)
        .correlate(Quote)
        .scalar_subquery()
    )
    discount = await s.scalar(
        select(func.avg(1 - QuoteVersion.total_aed / func.nullif(first, 0)))
        .select_from(Deal)
        .join(Quote, Quote.deal_id == Deal.id)
        .join(QuoteVersion, QuoteVersion.id == Quote.current_version_id)
        .where(Deal.won_at >= since, Deal.won_at < until, LIVE)
    )
    top = (
        (
            await s.execute(
                select(Company.name, func.sum(QuoteVersion.total_aed))
                .join(Deal, Deal.company_id == Company.id)
                .join(Quote, Quote.deal_id == Deal.id)
                .join(QuoteVersion, QuoteVersion.id == Quote.current_version_id)
                .where(Deal.won_at >= since, Deal.won_at < until, LIVE)
                .group_by(Company.name)
                .order_by(func.sum(QuoteVersion.total_aed).desc())
                .limit(10)
            )
        )
        .tuples()
        .all()
    )
    return MdBoard(
        period_from=start,
        period_to=end,
        pipeline_aed_by_stage=pipeline,
        win_rate=won / (won + lost) if won + lost else None,
        avg_discount_from_list=float(discount) if discount is not None else None,
        deals_by_country=await counts(
            s,
            select(DealRequirement.delivery_country, func.count(func.distinct(Deal.id)))
            .join(Deal, Deal.id == DealRequirement.deal_id)
            .where(*created)
            .group_by(DealRequirement.delivery_country),
        ),
        deals_by_category=await counts(
            s,
            select(Product.category_code, func.count(func.distinct(Deal.id)))
            .join(DealRequirement, DealRequirement.product_id == Product.id)
            .join(Deal, Deal.id == DealRequirement.deal_id)
            .where(*created)
            .group_by(Product.category_code),
        ),
        deals_by_channel=await counts(
            s, select(Deal.source, func.count()).where(*created).group_by(Deal.source)
        ),
        top_buyers=[{"company": n, "won_aed": Decimal(v or 0)} for n, v in top],
        takeover_queue=list(
            (
                await s.execute(
                    select(Deal.id).where(Deal.taken_over_by.is_not(None), Deal.stage.in_(OPEN), LIVE)
                )
            ).scalars()
        ),
        won_deals=won,
        best_sellers=await _best_sellers(s, since, until),
        sales_by_hour=await _sales_by(s, "HH24", zone, since, until),
        sales_by_day=await _sales_by(s, "YYYY-MM-DD", zone, since, until),
        sales_by_month=await _sales_by(s, "YYYY-MM", zone, since, until),
        escalated_count=await _escalated(s, since, until),
        website=await _website(s, since, until),
    )


def router(ctx: ApiContext) -> APIRouter:  # noqa: PLR0915 - one small handler per route
    r = APIRouter(tags=["dashboards"], dependencies=[Depends(known_parameters)])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    async def tz(s: AsyncSession) -> str:
        return (await deps.settings.get(s)).alert_hours.tz or "Asia/Dubai"  # the company's day

    @r.get("/dashboards/salesperson", response_model=SalespersonBoard)
    async def salesperson(
        s: Session,
        p: Staff,
        *,
        user_id: uuid.UUID | None = None,
        period_from: date | None = None,
        period_to: date | None = None,
        compare: Compare = None,
    ) -> SalespersonBoard:
        """§21 salesperson: my open deals by stage, items waiting for me, response times, sent and won."""
        target = user_id or p.user_id
        if p.role is Role.SALES and target != p.user_id:
            raise Forbidden("a salesperson sees their own dashboard")
        user = await s.get(User, target) if target else None
        if user is None:  # #312: a service token, or an id that is not a staff user
            raise NotFound("no staff user with this id: pick a salesperson from the team list")
        zone = await tz(s)
        start, end, since, until = _period(zone, period_from, period_to)
        board = await salesperson_board(s, user, since, until)
        if compare:
            _, _, before, upto = _previous(zone, start, end)
            board.previous = await salesperson_board(s, user, before, upto)
        return board

    @r.get("/dashboards/manager", response_model=ManagerBoard)
    async def manager(
        s: Session,
        _: Manager,
        period_from: date | None = None,
        period_to: date | None = None,
        compare: Compare = None,
    ) -> ManagerBoard:
        """§21 manager: everyone's board, below-minimum requests, change requests by type, SLA breaches,
        price-list changes, plus opt-outs and the buyers' own reasons (§8.1)."""
        zone = await tz(s)
        start, end, since, until = _period(zone, period_from, period_to)
        board = await manager_board(s, start, end, since, until)
        if compare:
            board.previous = await manager_board(s, *_previous(zone, start, end))
        return board

    @r.get("/dashboards/md", response_model=MdBoard)
    async def md(
        s: Session,
        _: Md,
        period_from: date | None = None,
        period_to: date | None = None,
        compare: Compare = None,
    ) -> MdBoard:
        """§21 MD: pipeline by stage, win rate, average discount from list, deals by country / category /
        channel, top buyers, takeover queue; BE-25 (19 Dec): won deals, best sellers, sales by hour / day /
        month, escalations and what the website chat brought. BE-10: `compare=previous` adds `previous`, the
        same board for the period of the same length just before."""
        zone = await tz(s)
        period = _period(zone, period_from, period_to)
        board = await md_board(s, zone, period)
        if compare:
            board.previous = await md_board(s, zone, _previous(zone, period[0], period[1]))
        return board

    @r.get("/exports/{entity}", tags=["exports"])
    async def export(
        entity: Literal["deals", "contacts", "companies", "orders", "products"],
        s: Session,
        p: Staff,
        format: Literal["csv", "xlsx"] = "csv",
    ) -> Response:
        """§20.12: a list as CSV or XLSX (a salesperson exports only their own deals and orders; Admin / IT
        only the product list, L4: §3 gives it users, settings and the catalogue, not customer data)."""
        if p.role is Role.ADMIN and entity != "products":
            raise Forbidden("Admin / IT accounts export the product list only")
        model, columns = _EXPORTS[entity]
        stmt: Select[*tuple[Any, ...]] = select(*(getattr(model, c) for c in columns))
        if entity in ("contacts", "companies"):
            stmt = stmt.where(model.anonymised_at.is_(None))  # §22 retention: anonymised records stay out
        if entity == "contacts":  # 28 Dec: a visitor who only typed a saved buyer's detail is no second buyer
            stmt = stmt.where(~only_repeats())
        if p.role is Role.SALES:  # §3: a salesperson exports only what they may see
            if entity == "orders":
                stmt = visible_to(stmt.join(Deal, Deal.id == Order.deal_id), p)
            elif entity == "deals":
                stmt = visible_to(stmt, p)
            elif entity == "contacts":
                stmt = stmt.where(Contact.id.in_(visible_to(select(buyer_of_deal()).select_from(Deal), p)))
            elif entity == "companies":
                stmt = stmt.where(Company.id.in_(visible_to(select(Deal.company_id), p)))
        rows = (await s.execute(stmt.limit(50_000))).tuples().all()
        name = f"{entity}-{datetime.now(UTC):%Y%m%d}"
        # review B1 (19 Nov): up to 50,000 rows take 1-3 s of CPU; built in a thread, the API keeps serving
        body = await asyncio.to_thread(render_export, entity, columns, rows, format)
        return Response(
            body,
            media_type=_EXPORT_TYPES[format],
            headers={"Content-Disposition": f'attachment; filename="{name}.{format}"'},
        )

    return r


_EXPORT_TYPES: Final = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def render_export(
    entity: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], format: str
) -> bytes | str:
    """The export file (CSV text or XLSX bytes); pure CPU work on plain tuples, safe in a worker thread.
    Every cell goes through csv_cell / xlsx_cell (M4: never a spreadsheet formula)."""
    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(columns)
        writer.writerows([csv_cell(v) for v in row] for row in rows)
        return buf.getvalue()
    wb = Workbook(write_only=True)
    ws = wb.create_sheet(entity)
    ws.append(list(columns))
    for row in rows:
        ws.append([xlsx_cell(ws, v) for v in row])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
