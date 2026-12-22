"""#182 / #299 / #233 / #308 (15-16 Dec): returning website visitors and the one greeting for new ones.

* The website keeps a random key in the browser for 90 days and sends it on session start; only its hash is
  stored, and a key seen before means a returning visitor.
* A "continue the chat" link (30 days) opens the chat on the buyer's deal; a bad or old link starts an ordinary
  visit.
* A NEW visitor who has not written after about 40 seconds gets one AI-written greeting from the page, with the
  AI line (#229); a returning one gets none. The greeting creates no deal: it joins the chat when they write.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from test_website_db import LIVEKIT, Human, Limits

from kx.agents.llm.service import ModelRouter
from kx.agents.orm import Visitor
from kx.agents.runtime.service import AgentService
from kx.agents.testing import INTRO, FakeCrmGateway, ScriptedChatModel, make_deal
from kx.agents.website.router import WebsiteDeps, build_router
from kx.core.contracts import DealStage
from kx.core.errors import install_problem_handlers
from kx.core.settings import LogicalDb
from kx.core.signed import continue_token, continued_deal, sign

pytestmark = pytest.mark.db
SECRET = "website-test-secret"
GREETING = (
    "Hello! I can help you find the right container, answer questions or prepare a quotation. Which size?"
)
ON_CONTAINERS = {"page": "products", "path": "/products?family=containers", "family": "containers"}


class World:
    def __init__(self, client: httpx.AsyncClient, gateway: FakeCrmGateway, model: ScriptedChatModel) -> None:
        self.client, self.gateway, self.model = client, gateway, model

    async def start(self, **body: Any) -> dict[str, Any]:
        r = await self.client.post("/v1/public/sessions", json={"turnstile_token": "tok"} | body)
        assert r.status_code == 201, r.text
        out: dict[str, Any] = r.json()
        return out

    async def greeting_event(self, session: dict[str, Any], seconds: float = 41) -> str | None:
        r = await self.client.post(
            f"/v1/public/sessions/{session['session_id']}/events",
            json={"type": "greeting", "context": ON_CONTAINERS, "seconds": seconds},
            headers={"Authorization": f"Bearer {session['session_token']}"},
        )
        assert r.status_code == 200, r.text
        reply: str | None = r.json()["reply"]
        return reply


@pytest.fixture
async def world(databases: Any) -> AsyncIterator[World]:
    gateway = FakeCrmGateway(make_deal(DealStage.QUOTATION))
    model = ScriptedChatModel(script=[GREETING, "Sure, the 8325 fits 1 kg. How many do you need?"])
    service = AgentService(
        databases=databases, gateway=gateway, models=ModelRouter.static(model), deal_summaries=False
    )

    async def budget_left() -> bool:
        return True

    deps = WebsiteDeps(
        databases=databases,
        service=service,
        gateway=gateway,
        secret=SECRET,
        human_check=Human(),
        limits=Limits(),
        ai_budget_left=budget_left,
        livekit=LIVEKIT,
    )
    app = FastAPI()
    install_problem_handlers(app)
    app.include_router(build_router(deps))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        yield World(client, gateway, model)


def test_a_continue_token_opens_only_its_deal_for_30_days() -> None:
    now = datetime.now(UTC)
    deal = uuid.uuid4()
    token = continue_token(SECRET, deal, now=now)
    assert continued_deal(SECRET, token, now=now + timedelta(days=29)) == deal
    assert continued_deal(SECRET, token, now=now + timedelta(days=31)) is None  # expired
    assert continued_deal("another-secret", token, now=now) is None  # tampered / another site
    session = sign(SECRET, {"sid": str(deal)}, expires_at=now + timedelta(hours=1))
    assert continued_deal(SECRET, session, now=now) is None  # a session token is not a continue link


async def test_a_new_visitor_gets_one_greeting_from_the_page_and_no_deal(
    world: World, databases: Any
) -> None:
    session = await world.start(visitor_key="k" * 24, context=ON_CONTAINERS)
    assert await world.greeting_event(session, seconds=20) is None  # too early: the site's timer says 40 s
    reply = await world.greeting_event(session)
    assert (
        reply
        == f"Hello! {INTRO} I can help you find the right container, answer questions or prepare a quotation. Which size?"
    )
    assert await world.greeting_event(session) is None  # once a visit
    assert not [c for c in world.gateway.calls if c[0] == "record_message"]  # no deal touched yet
    async with databases.transaction(LogicalDb.AGENTS) as s:
        visitor = await s.get(Visitor, uuid.UUID(session["session_id"]))
        assert visitor is not None and visitor.visitor_key_hash and visitor.visitor_key_hash != "k" * 24


async def test_the_greeting_joins_the_chat_when_the_visitor_writes(world: World) -> None:
    session = await world.start(visitor_key="g" * 24, context=ON_CONTAINERS)
    assert await world.greeting_event(session)
    r = await world.client.post(
        f"/v1/public/sessions/{session['session_id']}/messages",
        json={"text": "do you have a container for 1 kg of biryani?"},
        headers={"Authorization": f"Bearer {session['session_token']}"},
    )
    assert r.status_code == 200, r.text
    assert not r.json()["reply"].startswith(INTRO)  # the AI already introduced itself in the greeting
    assert any(c[0] == "record_message" for c in world.gateway.calls)  # the greeting is on the deal now


async def test_a_returning_browser_gets_no_greeting(world: World, databases: Any) -> None:
    await world.start(visitor_key="r" * 24)
    again = await world.start(visitor_key="r" * 24, context=ON_CONTAINERS)
    assert await world.greeting_event(again) is None
    assert world.model.calls == []  # not even a model call
    async with databases.transaction(LogicalDb.AGENTS) as s:
        rows = list(
            await s.scalars(select(Visitor.visitor_key_hash).where(Visitor.visitor_key_hash.is_not(None)))
        )
    assert len(set(rows)) < len(rows)  # the same key's hash twice


async def test_a_continue_link_opens_the_chat_on_the_buyers_deal(world: World) -> None:
    deal_id = world.gateway.deal.deal_id
    token = continue_token(SECRET, deal_id, now=datetime.now(UTC))
    session = await world.start(continue_token=token, context=ON_CONTAINERS)
    assert session["continued"] is True
    assert await world.greeting_event(session) is None  # a returning buyer: no greeting
    bad = await world.start(continue_token=token[:-4] + "abcd")
    assert bad["continued"] is False  # a tampered link: an ordinary visit
