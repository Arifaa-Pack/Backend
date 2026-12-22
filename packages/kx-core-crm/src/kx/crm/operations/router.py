"""D35 kill-switch ladder: "stop marketing sends -> stop outbound calls -> text only -> hold and hand
everything to staff", and (#278, 16 Dec) one switch per channel next to it. The admin, the MD and (#168, 16
Dec) the manager set them, with the authenticator. Every change is audited."""

# No `from __future__ import annotations` here: FastAPI resolves the closure-local annotations.

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from kx.core.auth import Principal, Role, require_human_mfa, require_role
from kx.core.errors import Unavailable
from kx.core.killswitch import CHANNELS, KillChannel, KillLevel, KillSwitchLadder
from kx.crm._shared.api_context import ApiContext
from kx.crm._shared.journal import Actor, record

Reader = Annotated[Principal, Depends(require_role(Role.ADMIN, Role.MANAGER))]
Writer = Annotated[Principal, Depends(require_human_mfa(Role.ADMIN, Role.MANAGER))]  # the MD passes too


class KillSwitchOut(BaseModel):
    level: KillLevel
    marketing_stopped: bool
    calls_stopped: bool
    voice_stopped: bool  # website voice off; chat stays
    all_held: bool  # nothing leaves; staff handle every buyer
    # #278: each channel switched off on its own (True = off), whatever the level
    channels: dict[KillChannel, bool] = {}


class KillSwitchIn(BaseModel):
    level: KillLevel


class ChannelSwitchIn(BaseModel):
    off: bool  # True: nothing goes out on (or answers on) this channel; False: on again


def _out(level: KillLevel, channels: dict[KillChannel, bool] | None = None) -> KillSwitchOut:
    from kx.core.killswitch import engaged_at  # noqa: PLC0415 - tiny helper, keeps the import list short

    return KillSwitchOut(
        level=level,
        marketing_stopped=engaged_at(level, "marketing"),
        calls_stopped=engaged_at(level, "phone"),
        voice_stopped=engaged_at(level, "voice"),
        all_held=engaged_at(level, "all"),
        channels=channels or dict.fromkeys(CHANNELS, False),
    )


def router(ctx: ApiContext) -> APIRouter:
    r = APIRouter(prefix="/admin", tags=["admin"])
    Session = Annotated[AsyncSession, Depends(ctx.session, scope="function")]  # noqa: N806
    deps = ctx.deps

    def ladder() -> KillSwitchLadder:
        if deps.kill_switch is None:
            raise Unavailable("the kill switch is not configured")
        return deps.kill_switch

    @r.get("/kill-switch", response_model=KillSwitchOut)
    async def get_level(_: Reader) -> KillSwitchOut:
        """D35 kill switch: the current level, what it stops, and (#278) each channel's own switch."""
        return _out(await ladder().level(), await ladder().channels())

    @r.put("/kill-switch", response_model=KillSwitchOut)
    async def set_level(body: KillSwitchIn, s: Session, p: Writer) -> KillSwitchOut:
        """Admin, manager or MD (MFA): set the kill-switch level (off, marketing, calls, text_only, hold);
        logged."""
        before = await ladder().level()
        await ladder().set_level(body.level)
        await record(
            s,
            Actor.user(p),
            "admin.kill_switch",
            "company",
            deps.company_code,
            before={"level": before},
            after={"level": body.level},
        )
        return _out(body.level, await ladder().channels())

    @r.put("/kill-switch/channels/{channel}", response_model=KillSwitchOut)
    async def set_channel(
        channel: KillChannel, body: ChannelSwitchIn, s: Session, p: Writer
    ) -> KillSwitchOut:
        """#278 (16 Dec): switch one channel off or on, whatever the level: `whatsapp`, `email`, `telegram`,
        `phone` (calls), `web_chat` (the website assistant) or `voice` (website voice). Logged."""
        before = (await ladder().channels())[channel]
        await ladder().set_channel(channel, body.off)
        await record(
            s,
            Actor.user(p),
            "admin.kill_switch_channel",
            "company",
            deps.company_code,
            before={"channel": channel, "off": before},
            after={"channel": channel, "off": body.off},
        )
        return _out(await ladder().level(), await ladder().channels())

    return r
