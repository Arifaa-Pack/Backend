"""Manager/MD administration: price proposals (T12), business settings, feature flags, dashboard."""

# No `from __future__ import annotations` here: FastAPI must evaluate the closure-local `Session`
# alias; PEP 649 (Python 3.14) lazy annotations resolve it, string annotations would not.

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.errors import NotFound
from kx.crm._shared.api_context import ApiContext, HumanManager, Manager, Staff
from kx.crm._shared.journal import Actor
from kx.crm._shared.pagination import Page, keyset, page_of
from kx.crm._shared.schemas import (
    AvailabilityIn,
    DashboardSummary,
    FlagIn,
    FlagOut,
    FreshnessOut,
    RateDecisionIn,
    RateOut,
    SettingIn,
    SettingOut,
    UserOut,
)
from kx.crm._shared.settings import FLAG_INFO, RETIRED_FLAGS
from kx.crm.admin.labels import SETTING_LABELS, SETTING_PARTS
from kx.crm.approvals import api as approvals
from kx.crm.assignment import api as assignment
from kx.crm.deals.api import only_a_visit
from kx.crm.models import (
    Approval,
    ChannelTakeover,
    Deal,
    FeatureFlag,
    MaterialRate,
    Quote,
    QuoteVersion,
    Setting,
    Task,
)
from kx.crm.pricing import api as price_proposals
from kx.crm.rules import OPEN_STAGES

# §20.11: settings are for the manager, the MD and admin (MD passes wherever MANAGER is listed)
SettingsReader = Annotated[Principal, Depends(require_role(Role.ADMIN, Role.MANAGER))]
SettingsWriter = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN, Role.MANAGER))]


def _labelled(row: SettingOut) -> SettingOut:
    """BE-27: the setting with its screen label, unit and part labels."""
    label, unit = SETTING_LABELS.get(row.key, (None, None))
    return row.model_copy(update={"label": label, "unit": unit, "parts": SETTING_PARTS.get(row.key)})


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(tags=["admin"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    async def cost_pricing(s: AsyncSession) -> bool:
        return (await deps.settings.get(s)).pricing_mode == "cost"

    async def v2_only(s: AsyncSession) -> None:
        """#207 / #204 (16 Dec): the raw-material rates feed only the v2 cost pricing; while v1 runs
        price-list mode their routes answer 404 and stay out of the API docs (the code stays for v2)."""
        if not await cost_pricing(s):
            raise NotFound(
                "not found: material rates belong to the v2 cost pricing, which v1 does not use",
                cause="v2_route",
            )

    # ------------------------------------------------------------ price proposals (v2)
    @r.get("/price-proposals", response_model=Page[RateOut], tags=["prices"], include_in_schema=False)
    async def proposals(
        s: Session,
        _: Manager,
        status: Literal["proposed", "approved", "rejected", "superseded"] = "proposed",
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> Page[RateOut]:
        """Material price proposals (from the v2 scraper or staff) waiting for the manager's decision."""
        await v2_only(s)
        stmt = keyset(
            select(MaterialRate).where(MaterialRate.status == status),
            cursor,
            limit,
            MaterialRate.proposed_at,
            MaterialRate.id,
            parse=(datetime.fromisoformat, uuid.UUID),
        )
        rows, nxt = page_of(list((await s.execute(stmt)).scalars()), limit, lambda m: (m.proposed_at, m.id))
        return Page(items=[RateOut.model_validate(m) for m in rows], next_cursor=nxt)

    @r.post(
        "/price-proposals/{rate_id}/approve", response_model=RateOut, tags=["prices"], include_in_schema=False
    )
    async def approve(rate_id: uuid.UUID, body: RateDecisionIn, s: Session, p: HumanManager) -> RateOut:
        """Manager (MFA): accept a proposed material rate (may be corrected); it becomes the current rate."""
        await v2_only(s)
        rate = await price_proposals.approve_rate(
            s, rate_id, Actor.user(p), deps.now(), rate_override=body.rate_per_unit, note=body.note
        )
        return RateOut.model_validate(rate)

    @r.post(
        "/price-proposals/{rate_id}/reject", response_model=RateOut, tags=["prices"], include_in_schema=False
    )
    async def reject(rate_id: uuid.UUID, body: RateDecisionIn, s: Session, p: HumanManager) -> RateOut:
        """Manager (MFA): reject a proposed material rate."""
        await v2_only(s)
        return RateOut.model_validate(
            await price_proposals.reject_rate(s, rate_id, Actor.user(p), deps.now(), body.note)
        )

    @r.get(
        "/materials/freshness", response_model=list[FreshnessOut], tags=["prices"], include_in_schema=False
    )
    async def freshness(s: Session, _: Manager) -> list[FreshnessOut]:
        """How old each material's approved rate is (stale rates block pricing). v2 only."""
        await v2_only(s)
        return await _freshness(s)

    async def _freshness(s: AsyncSession) -> list[FreshnessOut]:
        rows = await price_proposals.material_freshness(s, await deps.settings.get(s), deps.now())
        return [
            FreshnessOut(
                material_code=f.material_code, days_since_approval=f.days_since_approval, level=f.level
            )
            for f in rows
        ]

    # ------------------------------------------------------------ settings & flags
    @r.get("/settings", response_model=list[SettingOut], tags=["settings"])
    async def list_settings(s: Session, _: SettingsReader) -> list[SettingOut]:
        """§20.11 business settings (timers, follow-up days, VAT, Incoterm, validity, hours, opt-out rules
        ...)."""
        rows = (await s.execute(select(Setting).order_by(Setting.key))).scalars()
        return [_labelled(SettingOut.model_validate(x)) for x in rows]

    @r.put("/settings/{key}", response_model=SettingOut, tags=["settings"])
    async def put_setting(key: str, body: SettingIn, s: Session, p: SettingsWriter) -> SettingOut:
        """Manager / admin (MFA): change one business setting (validated; logged)."""
        await deps.settings.update(s, key, body.value, Actor.user(p))
        await s.flush()
        row = await s.get(Setting, key, populate_existing=True)
        return _labelled(SettingOut.model_validate(row))

    @r.get("/feature-flags", response_model=list[FlagOut], tags=["settings"])
    async def list_flags(s: Session, _: SettingsReader) -> list[FlagOut]:
        """§20.11 the feature switches and whether each is on (API test 2 Dec: the screen could switch one
        but not show its state)."""
        rows = (await s.execute(select(FeatureFlag).order_by(FeatureFlag.key))).scalars()
        return [  # #142 / #264: retired switches never shown; each one with its purpose and default
            FlagOut.model_validate(x).model_copy(
                update=dict(zip(("purpose", "default"), FLAG_INFO.get(x.key, ("", False)), strict=True))
            )
            for x in rows
            if x.key not in RETIRED_FLAGS
        ]

    @r.put("/feature-flags/{key}", status_code=204, tags=["settings"])
    async def put_flag(key: str, body: FlagIn, s: Session, p: SettingsWriter) -> None:
        """Manager / admin (MFA): switch a feature on or off (v2 features stay off in v1, D14)."""
        await deps.settings.set_flag(s, key, body.enabled, Actor.user(p))

    # ------------------------------------------------------------ dashboard
    @r.put("/users/{user_id}/availability", response_model=UserOut, tags=["users"])
    async def availability(user_id: uuid.UUID, body: AvailabilityIn, s: Session, p: Staff) -> UserOut:
        """§9.3: away / holiday with a backup (the manager, an admin, or the user themself)."""
        user = await assignment.set_availability(
            s, ctx.deps, user_id, is_away=body.is_away, backup_user_id=body.backup_user_id, p=p
        )
        return UserOut.model_validate(user)

    @r.get(
        "/dashboard/summary",
        response_model=DashboardSummary,
        tags=["dashboard"],
        response_model_exclude_none=True,
    )
    async def summary(s: Session, _: Manager) -> DashboardSummary:
        """Compact pipeline summary: deals by stage, open pipeline value, approvals pending / overdue, open
        tasks. #207 (16 Dec): the material-rate list only with the v2 cost pricing."""
        by_stage = dict(
            (
                await s.execute(
                    select(Deal.stage, func.count()).where(~only_a_visit()).group_by(Deal.stage)  # #367
                )
            )
            .tuples()
            .all()
        )
        open_stages = [st.value for st in OPEN_STAGES]
        pipeline = await s.scalar(
            select(func.coalesce(func.sum(QuoteVersion.total_aed), 0))
            .join(Quote, Quote.current_version_id == QuoteVersion.id)
            .join(Deal, Deal.id == Quote.deal_id)
            .where(Deal.stage.in_(open_stages))
        )
        appr = dict(
            (
                await s.execute(
                    select(Approval.status, func.count())
                    .where(Approval.status.in_(approvals.OPEN))
                    .group_by(Approval.status)
                )
            )
            .tuples()
            .all()
        )
        return DashboardSummary(
            deals_by_stage=by_stage,
            open_pipeline_aed=Decimal(pipeline or 0),
            approvals_pending=appr.get("pending", 0),
            approvals_overdue=appr.get("overdue", 0),
            open_tasks=await s.scalar(select(func.count()).where(Task.status == "open")) or 0,
            ai_paused_deals=await s.scalar(
                select(func.count()).where(  # D65: opted out, or a channel a person took over
                    Deal.stage.in_(open_stages),
                    or_(
                        Deal.ai_enabled.is_(False),
                        exists().where(ChannelTakeover.deal_id == Deal.id),
                    ),
                )
            )
            or 0,
            materials=await _freshness(s) if await cost_pricing(s) else None,
        )

    return r
